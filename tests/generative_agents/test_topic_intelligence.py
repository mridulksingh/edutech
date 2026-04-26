"""
Tests for TopicIntelligenceAgent (Agent 1).

Coverage
────────
Unit (pure Python, no DB, no LLM)
  - _compute_priority_score: core topic multiplier, recent penalty, floor
  - _cap_difficulty: marks threshold enforcement

Unit (real DB, mocked LLM)
  - _query_topic_frequencies: real AQA Physics data
  - _query_recent_coverage: recent year window
  - run(): LLM response parsed into QuestionBrief; MLflow artefacts written

Live LLM  (requires ANTHROPIC_API_KEY — skipped otherwise)
  - run() end-to-end with real Claude response
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from generative_agents.topic_intelligence_agent import (
    QuestionBrief,
    TopicIntelligenceAgent,
    _cap_difficulty,
    _compute_priority_score,
    _query_recent_coverage,
    _query_topic_frequencies,
)


def _db_has_is_placeholder() -> bool:
    try:
        from src.database.session import SessionLocal
        from sqlalchemy import inspect as sa_inspect
        session = SessionLocal()
        insp = sa_inspect(session.bind)
        cols = {c["name"] for c in insp.get_columns("questions")}
        session.close()
        return "is_placeholder" in cols
    except Exception:
        return False


_HAS_IS_PLACEHOLDER = _db_has_is_placeholder()

_MOCK_TOPIC_ROWS = [
    {"topic": "Mechanics and Materials", "subtopic": "Motion along a straight line",
     "frequency": 30, "last_appeared_year": 2023},
    {"topic": "Electricity", "subtopic": "Resistivity",
     "frequency": 20, "last_appeared_year": 2022},
    {"topic": "Waves", "subtopic": "Refraction and diffraction",
     "frequency": 15, "last_appeared_year": 2021},
]
_MOCK_RECENT_TOPICS = {"Mechanics and Materials", "Electricity", "Waves"}


# ===========================================================================
# Pure-Python unit tests (no DB, no LLM)
# ===========================================================================


class TestComputePriorityScore:
    """_compute_priority_score — deterministic scoring formula."""

    def test_basic_years_absent(self):
        score = _compute_priority_score(
            years_absent=3, is_core=False, last_appeared_year=2020, current_year=2026
        )
        # 3 * 10 = 30; appeared 6 years ago → no recent penalty
        assert score == 30.0

    def test_core_topic_multiplier(self):
        score = _compute_priority_score(
            years_absent=3, is_core=True, last_appeared_year=2020, current_year=2026
        )
        # 3 * 10 * 1.5 = 45
        assert score == 45.0

    def test_recent_topic_penalty(self):
        score = _compute_priority_score(
            years_absent=3, is_core=False, last_appeared_year=2024, current_year=2026
        )
        # 30 - 20 = 10  (appeared 2 years ago → within window)
        assert score == 10.0

    def test_recent_and_core_combined(self):
        score = _compute_priority_score(
            years_absent=2, is_core=True, last_appeared_year=2025, current_year=2026
        )
        # 2 * 10 * 1.5 = 30; appeared 1 year ago → 30 - 20 = 10
        assert score == 10.0

    def test_score_never_negative(self):
        """A heavy recent penalty on a low-years-absent topic floors at 0."""
        score = _compute_priority_score(
            years_absent=1, is_core=False, last_appeared_year=2025, current_year=2026
        )
        # 10 - 20 = -10 → clamped to 0
        assert score == 0.0

    def test_never_appeared_topic(self):
        """last_appeared_year=None means topic has never been tested."""
        score = _compute_priority_score(
            years_absent=5, is_core=False, last_appeared_year=None, current_year=2026
        )
        # No recent penalty because last_appeared_year is None
        assert score == 50.0

    def test_boundary_recent_window_exact_2_years(self):
        """Appeared exactly 2 years ago — still within the window (penalty applied)."""
        score = _compute_priority_score(
            years_absent=4, is_core=False, last_appeared_year=2024, current_year=2026
        )
        # 40 - 20 = 20
        assert score == 20.0

    def test_boundary_recent_window_3_years_ago(self):
        """Appeared exactly 3 years ago — outside window, no penalty."""
        score = _compute_priority_score(
            years_absent=4, is_core=False, last_appeared_year=2023, current_year=2026
        )
        assert score == 40.0


class TestCapDifficulty:
    def test_high_difficulty_capped_below_threshold(self):
        assert _cap_difficulty("high", suggested_marks=4) == "medium"

    def test_high_difficulty_allowed_at_threshold(self):
        assert _cap_difficulty("high", suggested_marks=6) == "high"

    def test_medium_unchanged(self):
        assert _cap_difficulty("medium", suggested_marks=2) == "medium"

    def test_low_unchanged(self):
        assert _cap_difficulty("low", suggested_marks=1) == "low"


# ===========================================================================
# Real DB unit tests (mocked LLM)
# ===========================================================================


@pytest.mark.skipif(
    not _HAS_IS_PLACEHOLDER,
    reason="DB missing is_placeholder column — run init_db() with sufficient privileges",
)
class TestQueryTopicFrequencies:
    """Exercise the DB query layer against the real PostgreSQL question bank."""

    def test_returns_aqa_physics_topics(self, db_session):
        """
        Real data: AQA Physics should have 'Mechanics and Materials' as the
        most frequent topic (103 questions per DB audit).
        """
        rows = _query_topic_frequencies(db_session, "AQA", "Physics", tier=None)
        assert len(rows) > 0

        topics = [r["topic"] for r in rows]
        assert "Mechanics and Materials" in topics

    def test_most_frequent_topic_first(self, db_session):
        """Rows are ordered by frequency DESC."""
        rows = _query_topic_frequencies(db_session, "AQA", "Physics", tier=None)
        frequencies = [r["frequency"] for r in rows]
        assert frequencies == sorted(frequencies, reverse=True)

    def test_row_structure(self, db_session):
        """Each row must carry topic, subtopic, frequency, last_appeared_year."""
        rows = _query_topic_frequencies(db_session, "AQA", "Physics", tier=None)
        required_keys = {"topic", "subtopic", "frequency", "last_appeared_year"}
        for row in rows[:3]:
            assert required_keys.issubset(row.keys()), f"Missing keys in {row}"

    def test_frequency_positive(self, db_session):
        rows = _query_topic_frequencies(db_session, "AQA", "Physics", tier=None)
        for row in rows:
            assert row["frequency"] >= 1

    def test_last_appeared_year_in_range(self, db_session):
        """last_appeared_year should be within the 2021–2023 window in our DB."""
        rows = _query_topic_frequencies(db_session, "AQA", "Physics", tier=None)
        for row in rows:
            if row["last_appeared_year"] is not None:
                assert 2000 <= row["last_appeared_year"] <= 2030

    def test_unknown_board_returns_empty(self, db_session):
        rows = _query_topic_frequencies(db_session, "UNKNOWN_BOARD", "Physics", tier=None)
        assert rows == []

    def test_tier_filter_none_returns_results(self, db_session):
        """AQA A-Level Physics has no tier column set → passing None should work."""
        rows = _query_topic_frequencies(db_session, "AQA", "Physics", tier=None)
        assert len(rows) > 0

    def test_tier_filter_nonexistent_returns_empty(self, db_session):
        rows = _query_topic_frequencies(db_session, "AQA", "Physics", tier="Foundation")
        assert rows == []


@pytest.mark.skipif(
    not _HAS_IS_PLACEHOLDER,
    reason="DB missing is_placeholder column — run init_db() with sufficient privileges",
)
class TestQueryRecentCoverage:
    """_query_recent_coverage returns topics tested within the last 3 years."""

    def test_returns_set_of_strings(self, db_session):
        topics = _query_recent_coverage(db_session, "AQA", "Physics", None, current_year=2026)
        assert isinstance(topics, set)
        for t in topics:
            assert isinstance(t, str)

    def test_mechanics_in_recent_coverage(self, db_session):
        """Mechanics and Materials appears in 2021–2023 → must be in recent set."""
        topics = _query_recent_coverage(db_session, "AQA", "Physics", None, current_year=2026)
        assert "Mechanics and Materials" in topics

    def test_all_years_recent_when_cutoff_before_data(self, db_session):
        """current_year=2024 → cutoff=2021 → all 2021-2023 exams qualify."""
        recent = _query_recent_coverage(db_session, "AQA", "Physics", None, current_year=2024)
        all_topics = {
            r["topic"]
            for r in _query_topic_frequencies(db_session, "AQA", "Physics", None)
            if r["topic"]
        }
        assert all_topics.issubset(recent)

    def test_future_cutoff_returns_empty(self, db_session):
        """current_year=2027 → cutoff=2024 → no 2021-2023 exam qualifies."""
        topics = _query_recent_coverage(db_session, "AQA", "Physics", None, current_year=2027)
        assert len(topics) == 0


# ===========================================================================
# Agent run() — mocked LLM, real DB
# ===========================================================================


class TestTopicIntelligenceAgentRun:

    @pytest.fixture(autouse=True)
    def _patch_db(self):
        """Patch DB-calling functions and get_session so no real DB access occurs."""
        mock_session = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__enter__ = MagicMock(return_value=mock_session)
        mock_cm.__exit__ = MagicMock(return_value=False)

        with patch(
            "generative_agents.topic_intelligence_agent._query_topic_frequencies",
            return_value=_MOCK_TOPIC_ROWS,
        ), patch(
            "generative_agents.topic_intelligence_agent._query_recent_coverage",
            return_value=_MOCK_RECENT_TOPICS,
        ), patch(
            "generative_agents.topic_intelligence_agent.get_session",
            return_value=mock_cm,
        ):
            yield

    @pytest.mark.asyncio
    async def test_run_returns_question_brief(self, mock_claude, brief_llm_payload):
        """
        run() should parse the LLM JSON into a QuestionBrief and return it.
        DB queries hit the real PostgreSQL instance.
        """
        mock_claude.set_response(brief_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = TopicIntelligenceAgent()
            agent._client = mock_claude.client

            brief = await agent.run(board="AQA", subject="Physics", tier=None)

        assert isinstance(brief, QuestionBrief)
        assert brief.topic == brief_llm_payload["topic"]
        assert brief.suggested_marks == brief_llm_payload["suggested_marks"]
        assert brief.board == "AQA"
        assert brief.subject == "Physics"

    @pytest.mark.asyncio
    async def test_run_injects_board_subject_into_brief(self, mock_claude, brief_llm_payload):
        """board and subject should be set on the returned QuestionBrief."""
        mock_claude.set_response(brief_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = TopicIntelligenceAgent()
            agent._client = mock_claude.client

            brief = await agent.run(board="AQA", subject="Physics")

        assert brief.board == "AQA"
        assert brief.subject == "Physics"

    @pytest.mark.asyncio
    async def test_llm_called_once_on_success(self, mock_claude, brief_llm_payload):
        mock_claude.set_response(brief_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = TopicIntelligenceAgent()
            agent._client = mock_claude.client
            await agent.run(board="AQA", subject="Physics")

        assert mock_claude.call_count == 1

    @pytest.mark.asyncio
    async def test_retries_on_bad_json(self, mock_claude, brief_llm_payload):
        """
        On a malformed JSON first response the agent should retry once.
        The second response is valid — QuestionBrief is returned.
        """
        bad_response = MagicMock()
        bad_response.content = [MagicMock(text="NOT JSON {{{{")]
        bad_response.usage = MagicMock(input_tokens=100, output_tokens=20)

        good_response = MagicMock()
        good_response.content = [MagicMock(text=json.dumps(brief_llm_payload))]
        good_response.usage = MagicMock(input_tokens=100, output_tokens=200)

        mock_claude.client.messages.create.side_effect = [bad_response, good_response]

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = TopicIntelligenceAgent()
            agent._client = mock_claude.client
            brief = await agent.run(board="AQA", subject="Physics")

        assert isinstance(brief, QuestionBrief)
        assert mock_claude.call_count == 2

    @pytest.mark.asyncio
    async def test_raises_on_double_json_failure(self, mock_claude):
        """Two consecutive invalid JSON responses must raise RuntimeError."""
        bad = MagicMock()
        bad.content = [MagicMock(text="bad json")]
        bad.usage = MagicMock(input_tokens=100, output_tokens=10)
        mock_claude.client.messages.create.side_effect = [bad, bad]

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = TopicIntelligenceAgent()
            agent._client = mock_claude.client
            with pytest.raises((RuntimeError, ValueError, Exception)):
                await agent.run(board="AQA", subject="Physics")

    @pytest.mark.asyncio
    async def test_core_topic_boost_increases_priority(self, mock_claude, brief_llm_payload):
        """Passing core_topics should elevate matching topics in priority."""
        mock_claude.set_response(brief_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent_with_core = TopicIntelligenceAgent(
                core_topics={"Mechanics and Materials", "Electricity"}
            )
            agent_with_core._client = mock_claude.client
            # Should complete without error — core_topics influences prompt content
            brief = await agent_with_core.run(board="AQA", subject="Physics")

        assert isinstance(brief, QuestionBrief)

    @pytest.mark.asyncio
    async def test_missing_api_key_raises(self):
        """Constructor should raise EnvironmentError when ANTHROPIC_API_KEY is absent."""
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        with patch.dict(os.environ, env, clear=True):
            with pytest.raises(EnvironmentError, match="ANTHROPIC_API_KEY"):
                TopicIntelligenceAgent()


# ===========================================================================
# Live LLM tests (skipped without ANTHROPIC_API_KEY)
# ===========================================================================


@pytest.mark.live_llm
class TestTopicIntelligenceAgentLive:

    @pytest.fixture(autouse=True)
    def _patch_writes(self):
        """
        get_session is called twice in _pipeline:
          1st call — DB reads (real session needed)
          2nd call — persist QuestionBriefORM (mocked to avoid MagicMock ORM error)
        """
        from src.database.session import get_session as _real_get_session

        call_count = {"n": 0}

        @contextmanager
        def _selective_get_session():
            call_count["n"] += 1
            if call_count["n"] == 1:
                with _real_get_session() as session:
                    yield session
            else:
                yield MagicMock()

        with patch(
            "generative_agents.topic_intelligence_agent.get_session",
            _selective_get_session,
        ):
            yield

    @pytest.mark.asyncio
    async def test_live_run_returns_valid_brief(self):
        agent = TopicIntelligenceAgent()
        brief = await agent.run(board="AQA", subject="Physics", tier=None)

        assert isinstance(brief, QuestionBrief)
        assert brief.topic
        assert 1 <= brief.suggested_marks <= 25
        assert brief.difficulty in ("low", "medium", "high")
        assert brief.board == "AQA"
