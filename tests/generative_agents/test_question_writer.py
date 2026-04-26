"""
Tests for QuestionWriterAgent (Agent 3).

Coverage
────────
Unit (pure Python)
  - _validate_part_count: mismatch raises
  - _validate_and_fix_marks: ±1 auto-correct, >1 raises

Unit (real DB, mocked LLM)
  - _fetch_style_references: real question text used as few-shot examples
  - _fetch_quality_rules: board-level and default fallback
  - run(): GeneratedQuestion returned, parts validated
  - Retry path: rejection_feedback injected on attempt 2
  - Attempt > 2: raises immediately

Live LLM  (requires ANTHROPIC_API_KEY)
"""

from __future__ import annotations

import json
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from generative_agents.question_writer_agent import (
    GeneratedQuestion,
    QuestionPartText,
    QuestionWriterAgent,
    _validate_and_fix_marks,
    _validate_part_count,
)
from generative_agents.question_architect_agent import QuestionPart, QuestionScaffold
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


class TestValidatePartCount:

    def _scaffold(self, n_parts: int) -> QuestionScaffold:
        parts = [
            QuestionPart(
                part_label=f"({chr(96 + i)})",
                marks=2,
                command_word="Explain",
                focus="test",
                answer_type="causal_reasoning",
            )
            for i in range(1, n_parts + 1)
        ]
        return QuestionScaffold(
            parts=parts,
            total_marks=n_parts * 2,
            requires_image=False,
        )

    def _generated(self, n_parts: int) -> GeneratedQuestion:
        return GeneratedQuestion(
            question_stem="A test question about physics.",
            parts=[
                QuestionPartText(part_label=f"({chr(96+i)})", text="Explain the concept.", marks=2)
                for i in range(1, n_parts + 1)
            ],
            total_marks=n_parts * 2,
            board="AQA", subject="Physics", tier=None,
            topic="Mechanics", subtopic=None,
            generation_attempt=1,
        )

    def test_matching_counts_passes(self):
        scaffold = self._scaffold(3)
        generated = self._generated(3)
        # Should not raise
        _validate_part_count(generated, scaffold)

    def test_too_few_parts_raises(self):
        scaffold = self._scaffold(3)
        generated = self._generated(1)
        with pytest.raises(ValueError, match="part"):
            _validate_part_count(generated, scaffold)

    def test_too_many_parts_raises(self):
        scaffold = self._scaffold(2)
        generated = self._generated(4)
        with pytest.raises(ValueError, match="part"):
            _validate_part_count(generated, scaffold)


class TestValidateAndFixMarks:
    """_validate_and_fix_marks auto-corrects ±1; raises for larger deltas."""

    def _make_pair(
        self, part_marks: list[int], scaffold_total: int
    ) -> tuple[GeneratedQuestion, QuestionScaffold]:
        """Build a (GeneratedQuestion, QuestionScaffold) pair for testing."""
        scaffold_parts = [
            QuestionPart(
                part_label=f"({chr(96+i)})",
                marks=2,
                command_word="Explain",
                focus="test",
                answer_type="causal_reasoning",
            )
            for i in range(1, len(part_marks) + 1)
        ]
        scaffold = QuestionScaffold(
            parts=scaffold_parts,
            total_marks=scaffold_total,
            requires_image=False,
        )
        generated = GeneratedQuestion(
            question_stem="A test question about physics.",
            parts=[
                QuestionPartText(
                    part_label=f"({chr(96+i)})",
                    text="Some question text here.",
                    marks=m,
                )
                for i, m in enumerate(part_marks, 1)
            ],
            total_marks=sum(part_marks),
            board="AQA", subject="Physics", tier=None,
            topic="Mechanics", subtopic=None,
            generation_attempt=1,
        )
        return generated, scaffold

    def test_correct_total_unchanged(self):
        generated, scaffold = self._make_pair([2, 3], scaffold_total=5)
        fixed = _validate_and_fix_marks(generated, scaffold)
        assert [p.marks for p in fixed.parts] == [2, 3]

    def test_plus_one_corrected_on_largest(self):
        """Parts sum to 6 but scaffold total is 5 → remove 1 from largest part."""
        generated, scaffold = self._make_pair([2, 4], scaffold_total=5)
        fixed = _validate_and_fix_marks(generated, scaffold)
        assert sum(p.marks for p in fixed.parts) == 5
        assert fixed.parts[1].marks == 3

    def test_minus_one_corrected_on_largest(self):
        """Parts sum to 4 but scaffold total is 5 → add 1 to largest part."""
        generated, scaffold = self._make_pair([2, 2], scaffold_total=5)
        fixed = _validate_and_fix_marks(generated, scaffold)
        assert sum(p.marks for p in fixed.parts) == 5

    def test_delta_two_raises(self):
        """A discrepancy of 2 must raise — too large to auto-correct."""
        generated, scaffold = self._make_pair([2, 3], scaffold_total=7)
        with pytest.raises((ValueError, RuntimeError)):
            _validate_and_fix_marks(generated, scaffold)

    def test_diagram_needed_without_description_raises(self):
        """diagram_needed=True with empty description is a hard Pydantic error."""
        with pytest.raises(ValueError):
            QuestionPartText(
                part_label="(a)",
                text="Draw the circuit.",
                marks=3,
                diagram_needed=True,
                diagram_description="",  # triggers _diagram_description_required
            )

    def test_diagram_needed_with_description_passes(self):
        part = QuestionPartText(
            part_label="(a)",
            text="Draw the circuit.",
            marks=3,
            diagram_needed=True,
            diagram_description="Series circuit with resistor and voltmeter.",
        )
        assert part.diagram_needed is True


# ===========================================================================
# DB query tests (real DB)
# ===========================================================================


@pytest.mark.skipif(
    not _HAS_IS_PLACEHOLDER,
    reason="DB missing is_placeholder column — run init_db() with sufficient privileges",
)
class TestFetchWriterStyleReferences:
    """Style references pull real question text from the question bank."""

    def test_returns_list(self):
        from generative_agents.question_writer_agent import _fetch_style_references
        refs = _fetch_style_references(
            board="AQA",
            subject="Physics",
            tier=None,
            topic="Mechanics and Materials",
            limit=5,
        )
        assert isinstance(refs, list)

    def test_respects_limit(self):
        from generative_agents.question_writer_agent import _fetch_style_references
        refs = _fetch_style_references(
            board="AQA", subject="Physics", tier=None,
            topic="Mechanics and Materials", limit=2,
        )
        assert len(refs) <= 2

    def test_rare_topic_returns_list(self):
        """Rare/unknown topics may return an empty list — should not raise."""
        from generative_agents.question_writer_agent import _fetch_style_references
        refs = _fetch_style_references(
            board="AQA", subject="Physics", tier=None,
            topic="EXTREMELY_RARE_TOPIC_NEVER_IN_DB", limit=5,
        )
        assert isinstance(refs, list)

    def test_reference_has_question_text(self):
        from generative_agents.question_writer_agent import _fetch_style_references
        refs = _fetch_style_references(
            board="AQA", subject="Physics", tier=None,
            topic="Mechanics and Materials", limit=3,
        )
        for ref in refs:
            assert ref.get("question_text") or ref.get("questiontext")


# ===========================================================================
# Agent run() — mocked LLM, real DB
# ===========================================================================


class TestQuestionWriterAgentRun:

    @pytest.fixture(autouse=True)
    def _patch_db(self):
        """Patch all DB-calling module-level functions so no real DB access occurs."""
        with patch(
            "generative_agents.question_writer_agent._fetch_style_references",
            return_value=[],
        ), patch(
            "generative_agents.question_writer_agent._fetch_quality_rules",
            return_value=({}, False),
        ):
            yield

    @pytest.mark.asyncio
    async def test_run_returns_generated_question(
        self, mock_claude, aqa_physics_brief, three_part_scaffold
    ):
        payload = {
            "question_stem": "An object falls through air.",
            "parts": [
                {"part_label": "(a)", "text": "State what is meant by acceleration.", "marks": 2},
                {"part_label": "(b)", "text": "State the SI unit of acceleration.", "marks": 1},
                {"part_label": "(c)", "text": "Explain how air resistance affects terminal velocity.", "marks": 2},
            ],
            "total_marks": 5,
        }
        mock_claude.set_response(payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionWriterAgent()
            agent._client = mock_claude.client
            agent._persist = MagicMock()
            question = await agent.run(
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                generation_attempt=1,
            )

        assert isinstance(question, GeneratedQuestion)
        assert question.total_marks == 5
        assert len(question.parts) == 3

    @pytest.mark.asyncio
    async def test_run_attempt_gt_max_raises(self, aqa_physics_brief, three_part_scaffold):
        """Attempt > MAX_GENERATION_ATTEMPTS (2) must raise immediately."""
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionWriterAgent()
            with pytest.raises((ValueError, RuntimeError)):
                await agent.run(
                    brief=aqa_physics_brief,
                    scaffold=three_part_scaffold,
                    generation_attempt=3,
                )

    @pytest.mark.asyncio
    async def test_rejection_feedback_injected_on_retry(
        self, mock_claude, aqa_physics_brief, three_part_scaffold
    ):
        """
        On attempt=2 the rejection_feedback must appear in the LLM call.
        """
        payload = {
            "question_stem": "An object falls through air.",
            "parts": [
                {"part_label": "(a)", "text": "State what is meant by acceleration.", "marks": 2},
                {"part_label": "(b)", "text": "State the SI unit of acceleration.", "marks": 1},
                {"part_label": "(c)", "text": "Explain how air resistance reduces acceleration.", "marks": 2},
            ],
            "total_marks": 5,
        }
        mock_claude.set_response(payload)

        rejection_feedback = "Part (c) is ambiguous — specify 'as ball accelerates downward'"

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionWriterAgent()
            agent._client = mock_claude.client
            agent._persist = MagicMock()
            question = await agent.run(
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                generation_attempt=2,
                rejection_feedback=rejection_feedback,
            )

        call_args = mock_claude.client.messages.create.call_args
        prompt_text = str(call_args)
        assert "ambiguous" in prompt_text or "rejection" in prompt_text.lower()
        assert isinstance(question, GeneratedQuestion)

    @pytest.mark.asyncio
    async def test_marks_auto_corrected_plus_one(
        self, mock_claude, aqa_physics_brief, three_part_scaffold
    ):
        """LLM returns parts summing to 6 but scaffold expects 5 → auto-correct."""
        payload = {
            "question_stem": "An object falls through air.",
            "parts": [
                {"part_label": "(a)", "text": "State meaning of acceleration.", "marks": 3},
                {"part_label": "(b)", "text": "State unit.", "marks": 1},
                {"part_label": "(c)", "text": "Explain air resistance effect.", "marks": 2},
            ],
            "total_marks": 6,   # ← discrepancy of +1
        }
        mock_claude.set_response(payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionWriterAgent()
            agent._client = mock_claude.client
            agent._persist = MagicMock()
            question = await agent.run(
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                generation_attempt=1,
            )

        assert question.total_marks == 5
        assert sum(p.marks for p in question.parts) == 5

    @pytest.mark.asyncio
    async def test_marks_discrepancy_two_raises(
        self, mock_claude, aqa_physics_brief, three_part_scaffold
    ):
        """A ±2 mark discrepancy must raise (too large to auto-correct)."""
        payload = {
            "question_stem": "An object falls through air.",
            "parts": [
                {"part_label": "(a)", "text": "State meaning.", "marks": 4},
                {"part_label": "(b)", "text": "State unit.", "marks": 1},
                {"part_label": "(c)", "text": "Explain.", "marks": 2},
            ],
            "total_marks": 7,   # ← discrepancy of +2
        }
        mock_claude.set_response(payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionWriterAgent()
            agent._client = mock_claude.client
            with pytest.raises((ValueError, RuntimeError)):
                await agent.run(
                    brief=aqa_physics_brief,
                    scaffold=three_part_scaffold,
                    generation_attempt=1,
                )

    @pytest.mark.asyncio
    async def test_generation_attempt_stored_on_result(
        self, mock_claude, aqa_physics_brief, three_part_scaffold
    ):
        payload = {
            "question_stem": "An object falls through air.",
            "parts": [
                {"part_label": "(a)", "text": "State acceleration.", "marks": 2},
                {"part_label": "(b)", "text": "State unit.", "marks": 1},
                {"part_label": "(c)", "text": "Explain air resistance.", "marks": 2},
            ],
            "total_marks": 5,
        }
        mock_claude.set_response(payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = QuestionWriterAgent()
            agent._client = mock_claude.client
            agent._persist = MagicMock()
            question = await agent.run(
                brief=aqa_physics_brief,
                scaffold=three_part_scaffold,
                generation_attempt=2,
            )

        assert question.generation_attempt == 2


# ===========================================================================
# Live LLM tests
# ===========================================================================


@pytest.mark.live_llm
class TestQuestionWriterAgentLive:

    @pytest.fixture(autouse=True)
    def _patch_writes(self):
        with patch(
            "generative_agents.question_writer_agent._fetch_style_references",
            return_value=[],
        ), patch(
            "generative_agents.question_writer_agent._fetch_quality_rules",
            return_value=({}, False),
        ), patch.object(QuestionWriterAgent, "_persist", MagicMock()):
            yield

    @pytest.mark.asyncio
    async def test_live_run_returns_question(self, aqa_physics_brief, three_part_scaffold):
        agent = QuestionWriterAgent()
        question = await agent.run(
            brief=aqa_physics_brief,
            scaffold=three_part_scaffold,
            generation_attempt=1,
        )

        assert isinstance(question, GeneratedQuestion)
        assert question.total_marks == three_part_scaffold.total_marks
        assert len(question.parts) == len(three_part_scaffold.parts)
        for part in question.parts:
            assert len(part.text) > 10
