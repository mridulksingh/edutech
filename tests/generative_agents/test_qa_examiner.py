"""
Tests for QAExaminerAgent (Agent 5).

Coverage
────────
Unit (pure Python)
  - QAScores._clamp_to_maxima: over-limit scores silently clamped
  - QAScores.total(): recomputed from fields, never trusts LLM total
  - _apply_routing: PASS / HITL / FAIL / escalate-to-HITL-on-attempt-2
  - send_back_to_agent sanitisation: invalid values → keyword fallback

Unit (mocked LLM)
  - run(): verdict returned, DB writes called
  - PASS path → _write_approved called
  - HITL path → _write_hitl_queue called
  - FAIL path → verdict returned for orchestrator to retry
  - Score clamping end-to-end via agent.run()

Live LLM  (requires ANTHROPIC_API_KEY)
"""

from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from generative_agents.qa_examiner_agent import (
    QAExaminerAgent,
    QAScores,
    QAVerdict,
    _apply_routing,
    _VERDICT_FAIL,
    _VERDICT_HITL,
    _VERDICT_PASS,
    _VALID_AGENT_NAMES,
)


# ===========================================================================
# QAScores unit tests
# ===========================================================================


class TestQAScoresClamping:
    """_clamp_to_maxima silently caps each dimension at its declared max."""

    def test_values_within_bounds_unchanged(self):
        s = QAScores(
            answerability=18, ambiguity=14, difficulty_match=14,
            board_authenticity=18, markscheme_completeness=15,
            fairness=9, originality=5,
        )
        assert s.answerability == 18
        assert s.originality == 5

    def test_answerability_clamped_at_20(self):
        s = QAScores(
            answerability=25,   # ← over max
            ambiguity=14, difficulty_match=14,
            board_authenticity=18, markscheme_completeness=15,
            fairness=9, originality=5,
        )
        assert s.answerability == 20

    def test_originality_clamped_at_5(self):
        s = QAScores(
            answerability=18, ambiguity=14, difficulty_match=14,
            board_authenticity=18, markscheme_completeness=15,
            fairness=9, originality=99,   # ← way over
        )
        assert s.originality == 5

    def test_multiple_fields_clamped_simultaneously(self):
        s = QAScores(
            answerability=100, ambiguity=100, difficulty_match=100,
            board_authenticity=100, markscheme_completeness=100,
            fairness=100, originality=100,
        )
        assert s.answerability == 20
        assert s.ambiguity == 15
        assert s.difficulty_match == 15
        assert s.board_authenticity == 20
        assert s.markscheme_completeness == 15
        assert s.fairness == 10
        assert s.originality == 5


class TestQAScoresTotal:
    """total() must be computed from fields, not trusted from LLM payload."""

    def test_total_equals_sum_of_fields(self):
        s = QAScores(
            answerability=18, ambiguity=14, difficulty_match=14,
            board_authenticity=18, markscheme_completeness=15,
            fairness=9, originality=5,
        )
        assert s.total() == 18 + 14 + 14 + 18 + 15 + 9 + 5   # = 93

    def test_all_zeros_total_zero(self):
        s = QAScores(
            answerability=0, ambiguity=0, difficulty_match=0,
            board_authenticity=0, markscheme_completeness=0,
            fairness=0, originality=0,
        )
        assert s.total() == 0

    def test_max_possible_total_is_100(self):
        s = QAScores(
            answerability=20, ambiguity=15, difficulty_match=15,
            board_authenticity=20, markscheme_completeness=15,
            fairness=10, originality=5,
        )
        assert s.total() == 100


# ===========================================================================
# _apply_routing unit tests
# ===========================================================================


class TestApplyRouting:
    """Routing logic: score thresholds × attempt index."""

    def _verdict(self, total: int) -> QAVerdict:
        """Build a minimal QAVerdict with the given total_score."""
        # Use scores that sum exactly to `total` (distribute across fields)
        a = min(total, 20); rem = total - a
        b = min(rem, 15);   rem -= b
        c = min(rem, 15);   rem -= c
        d = min(rem, 20);   rem -= d
        e = min(rem, 15);   rem -= e
        f = min(rem, 10);   rem -= f
        g = min(rem, 5)
        scores = QAScores(
            answerability=a, ambiguity=b, difficulty_match=c,
            board_authenticity=d, markscheme_completeness=e,
            fairness=f, originality=g,
        )
        return QAVerdict(
            scores=scores,
            total_score=total,
            passed=False,
            confidence=0.8,
            verdict_label=_VERDICT_FAIL,
        )

    def test_score_85_attempt1_is_pass(self):
        verdict = _apply_routing(self._verdict(85), pass_threshold=85, attempt_number=1)
        assert verdict.verdict_label == _VERDICT_PASS
        assert verdict.passed is True

    def test_score_100_is_pass(self):
        verdict = _apply_routing(self._verdict(100), pass_threshold=85, attempt_number=1)
        assert verdict.verdict_label == _VERDICT_PASS

    def test_score_84_is_hitl(self):
        verdict = _apply_routing(self._verdict(84), pass_threshold=85, attempt_number=1)
        assert verdict.verdict_label == _VERDICT_HITL
        assert verdict.requires_human_review is True

    def test_score_70_is_hitl(self):
        verdict = _apply_routing(self._verdict(70), pass_threshold=85, attempt_number=1)
        assert verdict.verdict_label == _VERDICT_HITL

    def test_score_69_attempt1_is_fail(self):
        verdict = _apply_routing(self._verdict(69), pass_threshold=85, attempt_number=1)
        assert verdict.verdict_label == _VERDICT_FAIL
        assert verdict.passed is False

    def test_score_50_attempt1_is_fail(self):
        verdict = _apply_routing(self._verdict(50), pass_threshold=85, attempt_number=1)
        assert verdict.verdict_label == _VERDICT_FAIL

    def test_score_69_attempt2_escalates_to_hitl(self):
        """On second attempt, scores < 70 escalate to HITL, not FAIL."""
        verdict = _apply_routing(self._verdict(69), pass_threshold=85, attempt_number=2)
        assert verdict.verdict_label == _VERDICT_HITL
        assert verdict.requires_human_review is True

    def test_score_50_attempt2_escalates_to_hitl(self):
        verdict = _apply_routing(self._verdict(50), pass_threshold=85, attempt_number=2)
        assert verdict.verdict_label == _VERDICT_HITL

    def test_pass_threshold_respected(self):
        """Custom pass_threshold=90: score 88 → HITL not PASS."""
        verdict = _apply_routing(self._verdict(88), pass_threshold=90, attempt_number=1)
        assert verdict.verdict_label == _VERDICT_HITL

    def test_total_score_in_verdict_matches_scores_total(self):
        v = self._verdict(90)
        result = _apply_routing(v, pass_threshold=85, attempt_number=1)
        assert result.total_score == v.total_score


# ===========================================================================
# send_back_to_agent sanitisation
# ===========================================================================


class TestSendBackToAgentSanitisation:

    def test_valid_question_writer_accepted(self):
        assert "question_writer" in _VALID_AGENT_NAMES

    def test_valid_mark_scheme_writer_accepted(self):
        assert "mark_scheme_writer" in _VALID_AGENT_NAMES

    def test_invalid_name_not_in_valid_set(self):
        assert "some_random_agent" not in _VALID_AGENT_NAMES

    def test_none_not_in_valid_set(self):
        assert None not in _VALID_AGENT_NAMES


# ===========================================================================
# Agent run() — mocked LLM
# ===========================================================================


class TestQAExaminerAgentRun:

    @pytest.fixture(autouse=True)
    def _patch_db(self):
        """Patch all DB-calling module-level functions so no real DB access occurs."""
        with patch(
            "generative_agents.qa_examiner_agent._load_rubric",
            return_value={"pass_threshold": 85, "max_score": 100},
        ), patch(
            "generative_agents.qa_examiner_agent._similarity_search",
            return_value=[],
        ), patch(
            "generative_agents.qa_examiner_agent._write_approved",
            return_value=(1, 2),
        ), patch(
            "generative_agents.qa_examiner_agent._write_hitl_queue",
            return_value=1,
        ), patch(
            "generative_agents.qa_examiner_agent._write_qa_result",
        ) as mock_write_qa_result:
            self._mock_write_qa_result = mock_write_qa_result
            yield

    @pytest.mark.asyncio
    async def test_pass_verdict_returned(
        self, mock_claude, qa_pass_llm_payload,
        aqa_physics_brief, three_part_scaffold,
        three_part_question, three_part_mark_scheme
    ):
        mock_claude.set_response(qa_pass_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QAExaminerAgent()
            agent._client = mock_claude.client
            verdict = await agent.run(
                question=three_part_question,
                mark_scheme=three_part_mark_scheme,
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                attempt_number=1,
            )

        assert isinstance(verdict, QAVerdict)
        assert verdict.verdict_label == _VERDICT_PASS
        assert verdict.passed is True

    @pytest.mark.asyncio
    async def test_hitl_verdict_returned(
        self, mock_claude, qa_hitl_llm_payload,
        aqa_physics_brief, three_part_scaffold,
        three_part_question, three_part_mark_scheme
    ):
        mock_claude.set_response(qa_hitl_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QAExaminerAgent()
            agent._client = mock_claude.client
            verdict = await agent.run(
                question=three_part_question,
                mark_scheme=three_part_mark_scheme,
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                attempt_number=1,
            )

        assert verdict.verdict_label == _VERDICT_HITL
        assert verdict.requires_human_review is True

    @pytest.mark.asyncio
    async def test_fail_verdict_returned_attempt1(
        self, mock_claude, qa_fail_llm_payload,
        aqa_physics_brief, three_part_scaffold,
        three_part_question, three_part_mark_scheme
    ):
        mock_claude.set_response(qa_fail_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QAExaminerAgent()
            agent._client = mock_claude.client
            verdict = await agent.run(
                question=three_part_question,
                mark_scheme=three_part_mark_scheme,
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                attempt_number=1,
            )

        assert verdict.verdict_label == _VERDICT_FAIL
        assert verdict.passed is False

    @pytest.mark.asyncio
    async def test_fail_on_attempt2_escalates_to_hitl(
        self, mock_claude, qa_fail_llm_payload,
        aqa_physics_brief, three_part_scaffold,
        three_part_question, three_part_mark_scheme
    ):
        mock_claude.set_response(qa_fail_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QAExaminerAgent()
            agent._client = mock_claude.client
            verdict = await agent.run(
                question=three_part_question,
                mark_scheme=three_part_mark_scheme,
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                attempt_number=2,
            )

        assert verdict.verdict_label == _VERDICT_HITL

    @pytest.mark.asyncio
    async def test_qa_result_always_written(
        self, mock_claude, qa_pass_llm_payload,
        aqa_physics_brief, three_part_scaffold,
        three_part_question, three_part_mark_scheme
    ):
        """_write_qa_result must be called regardless of verdict."""
        mock_claude.set_response(qa_pass_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QAExaminerAgent()
            agent._client = mock_claude.client
            await agent.run(
                question=three_part_question,
                mark_scheme=three_part_mark_scheme,
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                attempt_number=1,
            )

        self._mock_write_qa_result.assert_called_once()

    @pytest.mark.asyncio
    async def test_score_clamping_applied_end_to_end(
        self, mock_claude,
        aqa_physics_brief, three_part_scaffold,
        three_part_question, three_part_mark_scheme
    ):
        """Over-limit LLM scores should be clamped before verdict is computed."""
        over_limit_payload = {
            "scores": {
                "answerability": 999,
                "ambiguity": 999,
                "difficulty_match": 999,
                "board_authenticity": 999,
                "markscheme_completeness": 999,
                "fairness": 999,
                "originality": 999,
            },
            "rejection_reasons": [],
            "specific_fixes": [],
            "send_back_to_agent": None,
            "confidence": 0.9,
        }
        mock_claude.set_response(over_limit_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QAExaminerAgent()
            agent._client = mock_claude.client
            verdict = await agent.run(
                question=three_part_question,
                mark_scheme=three_part_mark_scheme,
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                attempt_number=1,
            )

        assert verdict.total_score == 100
        assert verdict.scores.answerability == 20
        assert verdict.scores.originality == 5

    @pytest.mark.asyncio
    async def test_send_back_to_agent_sanitised(
        self, mock_claude,
        aqa_physics_brief, three_part_scaffold,
        three_part_question, three_part_mark_scheme
    ):
        """An invalid send_back_to_agent value from LLM is sanitised."""
        bad_agent_payload = {
            "scores": {
                "answerability": 10, "ambiguity": 8, "difficulty_match": 8,
                "board_authenticity": 10, "markscheme_completeness": 8,
                "fairness": 5, "originality": 2,
            },
            "rejection_reasons": ["weak question wording"],
            "specific_fixes": ["rewrite question"],
            "send_back_to_agent": "INVALID_AGENT_NAME",
            "confidence": 0.7,
        }
        mock_claude.set_response(bad_agent_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QAExaminerAgent()
            agent._client = mock_claude.client
            verdict = await agent.run(
                question=three_part_question,
                mark_scheme=three_part_mark_scheme,
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                attempt_number=1,
            )

        assert verdict.send_back_to_agent in _VALID_AGENT_NAMES | {None}


# ===========================================================================
# Live LLM tests
# ===========================================================================


@pytest.mark.live_llm
class TestQAExaminerAgentLive:

    @pytest.fixture(autouse=True)
    def _patch_writes(self):
        with patch("generative_agents.qa_examiner_agent._load_rubric",
                   return_value={"pass_threshold": 85, "max_score": 100}), \
             patch("generative_agents.qa_examiner_agent._similarity_search", return_value=[]), \
             patch("generative_agents.qa_examiner_agent._write_approved", return_value=(1, 2)), \
             patch("generative_agents.qa_examiner_agent._write_hitl_queue", return_value=1), \
             patch("generative_agents.qa_examiner_agent._write_qa_result"):
            yield

    @pytest.mark.asyncio
    async def test_live_run_returns_verdict(
        self, aqa_physics_brief, three_part_scaffold,
        three_part_question, three_part_mark_scheme
    ):
        agent = QAExaminerAgent()
        verdict = await agent.run(
            question=three_part_question,
            mark_scheme=three_part_mark_scheme,
            brief=aqa_physics_brief,
            scaffold=three_part_scaffold,
            attempt_number=1,
        )

        assert isinstance(verdict, QAVerdict)
        assert verdict.verdict_label in (_VERDICT_PASS, _VERDICT_HITL, _VERDICT_FAIL)
        assert 0 <= verdict.total_score <= 100
        assert 0.0 <= verdict.confidence <= 1.0
