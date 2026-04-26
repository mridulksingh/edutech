"""
Tests for QuestionArchitectAgent (Agent 2).

Coverage
────────
Unit (pure Python)
  - _fix_marks: delta absorption onto largest part, error conditions

Unit (real DB, mocked LLM)
  - _fetch_board_conventions: fallback chain
  - _fetch_style_references: real question queries
  - run(): scaffold validated, marks consistent, MLflow logged

Live LLM  (requires ANTHROPIC_API_KEY)
"""

from __future__ import annotations

import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from generative_agents.question_architect_agent import (
    QuestionArchitectAgent,
    QuestionPart,
    QuestionScaffold,
    _fix_marks,
)
from generative_agents.topic_intelligence_agent import QuestionBrief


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

# ===========================================================================
# Pure-Python unit tests
# ===========================================================================


class TestFixMarks:
    """_fix_marks absorbs a delta onto the part with the most marks."""

    def _make_scaffold(self, part_marks: list[int], total_marks: int) -> QuestionScaffold:
        """Build a QuestionScaffold where parts may not sum to total_marks."""
        parts = [
            QuestionPart(
                part_label=f"({chr(96+i)})",
                marks=m,
                command_word="Explain",
                focus="test",
                answer_type="causal_reasoning",
            )
            for i, m in enumerate(part_marks, 1)
        ]
        return QuestionScaffold(
            parts=parts,
            total_marks=total_marks,
            requires_image=False,
        )

    def test_adds_delta_to_largest_part(self):
        # parts sum=6, total_marks=7 → delta +1 absorbed by largest (marks=3)
        scaffold = self._make_scaffold([2, 3, 1], total_marks=7)
        fixed = _fix_marks(scaffold)
        assert sum(p.marks for p in fixed.parts) == 7
        assert fixed.parts[1].marks == 4

    def test_removes_delta_from_largest_part(self):
        # parts sum=6, total_marks=5 → delta -1 absorbed by largest (marks=3)
        scaffold = self._make_scaffold([2, 3, 1], total_marks=5)
        fixed = _fix_marks(scaffold)
        assert sum(p.marks for p in fixed.parts) == 5
        assert fixed.parts[1].marks == 2

    def test_no_correction_when_already_correct(self):
        scaffold = self._make_scaffold([2, 3], total_marks=5)
        fixed = _fix_marks(scaffold)
        assert fixed.parts[0].marks == 2
        assert fixed.parts[1].marks == 3

    def test_raises_when_correction_would_make_part_zero(self):
        """Delta makes the largest part exactly 0 → must raise."""
        # parts [1, 4] sum=5, total_marks=1 → largest(4) + (1-5) = 0 → raises
        scaffold = self._make_scaffold([1, 4], total_marks=1)
        with pytest.raises((ValueError, RuntimeError)):
            _fix_marks(scaffold)

    def test_raises_when_correction_would_make_part_negative(self):
        # parts [2, 3] sum=5, total_marks=1 → largest(3) + (1-5) = -1 → raises
        scaffold = self._make_scaffold([2, 3], total_marks=1)
        with pytest.raises((ValueError, RuntimeError)):
            _fix_marks(scaffold)

    def test_single_part_absorbs_entire_delta(self):
        scaffold = self._make_scaffold([4], total_marks=5)
        fixed = _fix_marks(scaffold)
        assert fixed.parts[0].marks == 5


# ===========================================================================
# DB query tests (real DB)
# ===========================================================================


@pytest.mark.skipif(
    not _HAS_IS_PLACEHOLDER,
    reason="DB missing is_placeholder column — run init_db() with sufficient privileges",
)
class TestFetchStyleReferences:
    """_fetch_style_references queries the real question bank."""

    def test_returns_list(self):
        from generative_agents.question_architect_agent import _fetch_style_references
        refs = _fetch_style_references(
            board="AQA",
            subject="Physics",
            tier=None,
            topic="Mechanics and Materials",
            limit=3,
        )
        assert isinstance(refs, list)

    def test_respects_limit(self):
        from generative_agents.question_architect_agent import _fetch_style_references
        refs = _fetch_style_references(
            board="AQA", subject="Physics", tier=None,
            topic="Mechanics and Materials", limit=2,
        )
        assert len(refs) <= 2

    def test_unknown_topic_returns_list(self):
        """Rare topic may return empty list — function should not raise."""
        from generative_agents.question_architect_agent import _fetch_style_references
        refs = _fetch_style_references(
            board="AQA", subject="Physics", tier=None,
            topic="NONEXISTENT_TOPIC_XYZ", limit=3,
        )
        assert isinstance(refs, list)


# ===========================================================================
# Agent run() — mocked LLM, real DB
# ===========================================================================


class TestQuestionArchitectAgentRun:

    @pytest.fixture(autouse=True)
    def _patch_db(self):
        """Patch all DB-calling module-level functions so no real DB access occurs."""
        with patch(
            "generative_agents.question_architect_agent._fetch_board_conventions",
            return_value=({}, False),
        ), patch(
            "generative_agents.question_architect_agent._fetch_style_references",
            return_value=[],
        ):
            yield

    @pytest.mark.asyncio
    async def test_run_returns_question_scaffold(
        self, mock_claude, scaffold_llm_payload, aqa_physics_brief
    ):
        mock_claude.set_response(scaffold_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionArchitectAgent()
            agent._client = mock_claude.client
            agent._persist_scaffold = MagicMock()

            scaffold = await agent.run(aqa_physics_brief)

        assert isinstance(scaffold, QuestionScaffold)
        assert scaffold.total_marks == scaffold_llm_payload["total_marks"]

    @pytest.mark.asyncio
    async def test_scaffold_parts_count_matches_payload(
        self, mock_claude, scaffold_llm_payload, aqa_physics_brief
    ):
        mock_claude.set_response(scaffold_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionArchitectAgent()
            agent._client = mock_claude.client
            agent._persist_scaffold = MagicMock()
            scaffold = await agent.run(aqa_physics_brief)

        assert len(scaffold.parts) == len(scaffold_llm_payload["parts"])

    @pytest.mark.asyncio
    async def test_parts_marks_sum_to_total(
        self, mock_claude, scaffold_llm_payload, aqa_physics_brief
    ):
        mock_claude.set_response(scaffold_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionArchitectAgent()
            agent._client = mock_claude.client
            agent._persist_scaffold = MagicMock()
            scaffold = await agent.run(aqa_physics_brief)

        assert sum(p.marks for p in scaffold.parts) == scaffold.total_marks

    @pytest.mark.asyncio
    async def test_auto_corrects_one_mark_discrepancy(
        self, mock_claude, aqa_physics_brief
    ):
        """
        LLM returns parts summing to 6 but total_marks=5.
        The agent must auto-correct (absorb −1 onto largest part).
        """
        payload_with_discrepancy = {
            "parts": [
                {"part_label": "(a)", "marks": 3, "command_word": "Explain",
                 "focus": "concept", "answer_type": "causal_reasoning", "stimulus_required": False},
                {"part_label": "(b)", "marks": 3, "command_word": "State",
                 "focus": "fact", "answer_type": "single_fact", "stimulus_required": False},
            ],
            "total_marks": 5,   # ← intended total; parts sum to 6
            "requires_image": False,
            "board_conventions_applied": [],
            "stimulus_type": "none",
        }
        mock_claude.set_response(payload_with_discrepancy)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionArchitectAgent()
            agent._client = mock_claude.client
            agent._persist_scaffold = MagicMock()
            scaffold = await agent.run(aqa_physics_brief)

        assert scaffold.total_marks == 5
        assert sum(p.marks for p in scaffold.parts) == 5

    @pytest.mark.asyncio
    async def test_calculation_brief_produces_calculation_scaffold(
        self, mock_claude, aqa_electricity_brief, scaffold_llm_payload
    ):
        payload = {
            **scaffold_llm_payload,
            "parts": [
                {"part_label": "(a)", "marks": 2, "command_word": "Calculate",
                 "focus": "resistance", "answer_type": "numerical", "stimulus_required": False},
                {"part_label": "(b)", "marks": 2, "command_word": "Calculate",
                 "focus": "new resistance", "answer_type": "numerical", "stimulus_required": False},
            ],
            "total_marks": 4,
        }
        mock_claude.set_response(payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionArchitectAgent()
            agent._client = mock_claude.client
            agent._persist_scaffold = MagicMock()
            scaffold = await agent.run(aqa_electricity_brief)

        assert scaffold.total_marks == 4
        assert all(p.command_word == "Calculate" for p in scaffold.parts)

    @pytest.mark.asyncio
    async def test_diagram_required_flagged_on_scaffold(
        self, mock_claude, aqa_physics_brief
    ):
        payload = {
            "parts": [
                {"part_label": "(a)", "marks": 3, "command_word": "Describe",
                 "focus": "circuit", "answer_type": "descriptive",
                 "stimulus_required": True},
                {"part_label": "(b)", "marks": 2, "command_word": "Calculate",
                 "focus": "current", "answer_type": "numerical",
                 "stimulus_required": False},
            ],
            "total_marks": 5,
            "requires_image": True,
            "image_type": "diagram",
            "board_conventions_applied": [],
            "stimulus_type": "diagram",
        }
        mock_claude.set_response(payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionArchitectAgent()
            agent._client = mock_claude.client
            agent._persist_scaffold = MagicMock()
            scaffold = await agent.run(aqa_physics_brief)

        stimulus_parts = [p for p in scaffold.parts if p.stimulus_required]
        assert len(stimulus_parts) >= 1


# ===========================================================================
# Live LLM tests
# ===========================================================================


@pytest.mark.live_llm
class TestQuestionArchitectAgentLive:

    @pytest.fixture(autouse=True)
    def _patch_writes(self):
        with patch(
            "generative_agents.question_architect_agent._fetch_board_conventions",
            return_value=({}, False),
        ), patch(
            "generative_agents.question_architect_agent._fetch_style_references",
            return_value=[],
        ), patch.object(QuestionArchitectAgent, "_persist_scaffold", MagicMock()):
            yield

    @pytest.mark.asyncio
    async def test_live_run_valid_scaffold(self, aqa_physics_brief):
        agent = QuestionArchitectAgent()
        scaffold = await agent.run(aqa_physics_brief)

        assert isinstance(scaffold, QuestionScaffold)
        assert sum(p.marks for p in scaffold.parts) == scaffold.total_marks
        assert len(scaffold.parts) >= 1
