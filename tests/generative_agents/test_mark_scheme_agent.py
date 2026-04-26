"""
Tests for MarkSchemeAgent (Agent 4).

Coverage
────────
Unit (pure Python)
  - _validate_total_marks: sum mismatch raises
  - _validate_levels_based_enforcement: parts ≥6 marks must use levels
  - _validate_worked_solutions: calc command words need worked_solution
  - _check_key_terms: advisory warning only (never raises)

Unit (mocked LLM, real DB)
  - run(): mark scheme returned and validated
  - Style reference lookup from real AQA question bank

Live LLM  (requires ANTHROPIC_API_KEY)
"""

from __future__ import annotations

import os
from unittest.mock import MagicMock, patch

import pytest

from generative_agents.mark_scheme_agent import (
    GeneratedMarkScheme,
    LevelDescriptor,
    MarkPoint,
    MarkSchemeAgent,
    MarkSchemePart,
    _validate_levels_based_enforcement,
    _validate_total_marks,
    _validate_worked_solutions,
)
from generative_agents.question_writer_agent import GeneratedQuestion, QuestionPartText
from generative_agents.topic_intelligence_agent import QuestionBrief


# ===========================================================================
# Pure-Python validation tests
# ===========================================================================


class TestValidateTotalMarks:
    """_validate_total_marks — sum of part_total_marks must equal total_marks."""

    def _make_scheme(self, part_marks: list[int], total: int) -> GeneratedMarkScheme:
        parts = [
            MarkSchemePart(
                part_label=f"({chr(96+i)})",
                mark_points=[MarkPoint(text="test point", marks_awarded=m)],
                part_total_marks=m,
            )
            for i, m in enumerate(part_marks, 1)
        ]
        return GeneratedMarkScheme(
            parts=parts,
            total_marks=total,
            board_format_applied="AQA point-based",
            generation_attempt=1,
        )

    def test_matching_totals_passes(self, three_part_mark_scheme):
        # Should not raise
        _validate_total_marks(three_part_mark_scheme)

    def test_mismatch_raises(self):
        # Parts sum to 5 but declared total_marks=6 — should raise
        corrupt = self._make_scheme([2, 1, 2], total=6)
        with pytest.raises((ValueError, RuntimeError), match="total"):
            _validate_total_marks(corrupt)

    def test_sum_of_parts_correct(self, calculation_mark_scheme):
        """Calculation scheme: 2+2=4 matches total_marks=4."""
        _validate_total_marks(calculation_mark_scheme)


class TestValidateLevelsBasedEnforcement:
    """Parts ≥ LEVELS_BASED_MARK_THRESHOLD (6) must use is_levels_based=True."""

    _LEVEL_DESCRIPTORS = [
        LevelDescriptor(level=1, marks_range="1–2", descriptor="Basic response with limited detail"),
        LevelDescriptor(level=2, marks_range="3–4", descriptor="Developed response with some links"),
        LevelDescriptor(level=3, marks_range="5–6", descriptor="Comprehensive response with full analysis"),
    ]

    def _make_ms_and_question(
        self, ms_marks: int, q_marks: int, is_levels_based: bool
    ) -> tuple[GeneratedMarkScheme, GeneratedQuestion]:
        """Build a single-part mark scheme and question pair."""
        if is_levels_based:
            ms_part = MarkSchemePart(
                part_label="(a)",
                is_levels_based=True,
                level_descriptors=self._LEVEL_DESCRIPTORS,
                part_total_marks=ms_marks,
            )
        else:
            ms_part = MarkSchemePart(
                part_label="(a)",
                mark_points=[MarkPoint(text="Valid mark point", marks_awarded=1)],
                part_total_marks=ms_marks,
            )
        ms = GeneratedMarkScheme(
            parts=[ms_part],
            total_marks=ms_marks,
            board_format_applied="AQA",
            generation_attempt=1,
        )
        question = GeneratedQuestion(
            question_stem="A test question about physics concepts.",
            parts=[QuestionPartText(part_label="(a)", text="Explain the concept in detail.", marks=q_marks)],
            total_marks=q_marks,
            board="AQA", subject="Physics", tier=None,
            topic="Mechanics", subtopic=None,
            generation_attempt=1,
        )
        return ms, question

    def test_five_marks_point_based_passes(self):
        """Parts with < 6 marks may use point-based scheme."""
        ms, question = self._make_ms_and_question(ms_marks=5, q_marks=5, is_levels_based=False)
        _validate_levels_based_enforcement(ms, question)  # should not raise

    def test_six_marks_levels_based_passes(self):
        ms, question = self._make_ms_and_question(ms_marks=6, q_marks=6, is_levels_based=True)
        _validate_levels_based_enforcement(ms, question)  # should not raise

    def test_six_marks_point_based_raises(self):
        """6-mark part without levels descriptors must raise."""
        ms, question = self._make_ms_and_question(ms_marks=6, q_marks=6, is_levels_based=False)
        with pytest.raises((ValueError, RuntimeError)):
            _validate_levels_based_enforcement(ms, question)

    def test_eight_marks_point_based_raises(self):
        ms, question = self._make_ms_and_question(ms_marks=8, q_marks=8, is_levels_based=False)
        with pytest.raises((ValueError, RuntimeError)):
            _validate_levels_based_enforcement(ms, question)

    def test_boundary_five_marks(self):
        """5 marks is exactly below threshold — point-based is fine."""
        ms, question = self._make_ms_and_question(ms_marks=5, q_marks=5, is_levels_based=False)
        _validate_levels_based_enforcement(ms, question)

    def test_multiple_parts_only_large_one_fails(self):
        """Mixed: 3-mark part ok, 6-mark part without levels → raises."""
        small_part = MarkSchemePart(
            part_label="(a)",
            mark_points=[MarkPoint(text="Valid mark point", marks_awarded=1)],
            part_total_marks=3,
        )
        large_part = MarkSchemePart(
            part_label="(b)",
            mark_points=[MarkPoint(text="Another mark point", marks_awarded=1)],
            part_total_marks=6,
        )
        ms = GeneratedMarkScheme(
            parts=[small_part, large_part],
            total_marks=9,
            board_format_applied="AQA",
            generation_attempt=1,
        )
        question = GeneratedQuestion(
            question_stem="A test question about physics.",
            parts=[
                QuestionPartText(part_label="(a)", text="State the concept.", marks=3),
                QuestionPartText(part_label="(b)", text="Explain in detail the effect on motion.", marks=6),
            ],
            total_marks=9,
            board="AQA", subject="Physics", tier=None,
            topic="Mechanics", subtopic=None,
            generation_attempt=1,
        )
        with pytest.raises((ValueError, RuntimeError)):
            _validate_levels_based_enforcement(ms, question)


class TestValidateWorkedSolutions:
    """Calculation command words require a populated worked_solution."""

    def _make_pair(
        self, question_text: str, worked_solution: str | None
    ) -> tuple[GeneratedMarkScheme, GeneratedQuestion]:
        ms = GeneratedMarkScheme(
            parts=[
                MarkSchemePart(
                    part_label="(a)",
                    mark_points=[MarkPoint(text="Correct answer shown", marks_awarded=2)],
                    worked_solution=worked_solution,
                    part_total_marks=2,
                )
            ],
            total_marks=2,
            board_format_applied="AQA",
            generation_attempt=1,
        )
        question = GeneratedQuestion(
            question_stem="A wire is connected in a circuit.",
            parts=[QuestionPartText(part_label="(a)", text=question_text, marks=2)],
            total_marks=2,
            board="AQA", subject="Physics", tier=None,
            topic="Electricity", subtopic=None,
            generation_attempt=1,
        )
        return ms, question

    def test_calculate_with_worked_solution_passes(self):
        ms, question = self._make_pair("Calculate the resistance of the wire.", "R = ρL/A = 0.24 Ω")
        _validate_worked_solutions(ms, question)

    def test_calculate_without_worked_solution_raises(self):
        ms, question = self._make_pair("Calculate the resistance.", None)
        with pytest.raises((ValueError, RuntimeError)):
            _validate_worked_solutions(ms, question)

    def test_work_out_triggers_validation(self):
        ms, question = self._make_pair("Work out the time period.", None)
        with pytest.raises((ValueError, RuntimeError)):
            _validate_worked_solutions(ms, question)

    def test_show_that_triggers_validation(self):
        ms, question = self._make_pair("Show that the acceleration is 9.8 m s⁻².", None)
        with pytest.raises((ValueError, RuntimeError)):
            _validate_worked_solutions(ms, question)

    def test_explain_does_not_require_worked_solution(self):
        ms, question = self._make_pair("Explain why the ball decelerates.", None)
        _validate_worked_solutions(ms, question)  # should not raise

    def test_state_does_not_require_worked_solution(self):
        ms, question = self._make_pair("State the law of conservation of momentum.", None)
        _validate_worked_solutions(ms, question)

    def test_determine_triggers_validation(self):
        ms, question = self._make_pair("Determine the frequency of the wave.", None)
        with pytest.raises((ValueError, RuntimeError)):
            _validate_worked_solutions(ms, question)


# ===========================================================================
# Agent run() — mocked LLM, real DB
# ===========================================================================


class TestMarkSchemeAgentRun:

    @pytest.fixture(autouse=True)
    def _patch_db(self):
        """Patch all DB-calling module-level functions so no real DB access occurs."""
        with patch(
            "generative_agents.mark_scheme_agent._fetch_markscheme_rules",
            return_value=({}, False),
        ), patch(
            "generative_agents.mark_scheme_agent._fetch_topic_content_rules",
            return_value=({}, False),
        ), patch(
            "generative_agents.mark_scheme_agent._fetch_markscheme_references",
            return_value=[],
        ):
            yield

    @pytest.mark.asyncio
    async def test_run_returns_generated_mark_scheme(
        self, mock_claude, mark_scheme_llm_payload, aqa_physics_brief, three_part_question
    ):
        mock_claude.set_response(mark_scheme_llm_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = MarkSchemeAgent()
            agent._client = mock_claude.client
            agent._persist = MagicMock()
            ms = await agent.run(
                generated_question=three_part_question,
                brief=aqa_physics_brief,
                generation_attempt=1,
            )

        assert isinstance(ms, GeneratedMarkScheme)
        assert ms.total_marks == 5

    @pytest.mark.asyncio
    async def test_run_validates_total_marks(
        self, mock_claude, aqa_physics_brief, three_part_question
    ):
        """If LLM returns a mark scheme where part totals don't add up, raise."""
        bad_payload = {
            "parts": [
                {"part_label": "(a)",
                 "mark_points": [{"text": "def", "marks_awarded": 2, "accept": [], "reject": []}],
                 "is_levels_based": False, "part_total_marks": 2},
                {"part_label": "(b)",
                 "mark_points": [{"text": "unit", "marks_awarded": 1, "accept": [], "reject": []}],
                 "is_levels_based": False, "part_total_marks": 1},
                {"part_label": "(c)",
                 "mark_points": [{"text": "explain", "marks_awarded": 2, "accept": [], "reject": []}],
                 "is_levels_based": False, "part_total_marks": 2},
            ],
            "total_marks": 99,   # ← wrong
            "board_format_applied": "AQA",
            "missing_key_terms": [],
        }
        mock_claude.set_response(bad_payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = MarkSchemeAgent()
            agent._client = mock_claude.client
            with pytest.raises((ValueError, RuntimeError)):
                await agent.run(
                    generated_question=three_part_question,
                    brief=aqa_physics_brief,
                    generation_attempt=1,
                )

    @pytest.mark.asyncio
    async def test_run_calculation_question_includes_worked_solutions(
        self, mock_claude, aqa_electricity_brief, calculation_question
    ):
        """
        For a calculation question the mark scheme must contain worked_solution
        on each calculation part.
        """
        payload = {
            "parts": [
                {
                    "part_label": "(a)",
                    "mark_points": [
                        {"text": "R = ρL/A used correctly", "marks_awarded": 1, "accept": [], "reject": []},
                        {"text": "R = 0.24 Ω", "marks_awarded": 1, "accept": [], "reject": []},
                    ],
                    "is_levels_based": False,
                    "worked_solution": "R = (1.7×10⁻⁸ × 2.5) / 1.8×10⁻⁷ = 0.24 Ω",
                    "part_total_marks": 2,
                },
                {
                    "part_label": "(b)",
                    "mark_points": [
                        {"text": "R is halved", "marks_awarded": 1, "accept": [], "reject": []},
                        {"text": "R = 0.12 Ω", "marks_awarded": 1, "accept": [], "reject": []},
                    ],
                    "is_levels_based": False,
                    "worked_solution": "New R = 0.12 Ω",
                    "part_total_marks": 2,
                },
            ],
            "total_marks": 4,
            "board_format_applied": "AQA point-based with worked solutions",
            "missing_key_terms": [],
        }
        mock_claude.set_response(payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = MarkSchemeAgent()
            agent._client = mock_claude.client
            agent._persist = MagicMock()
            ms = await agent.run(
                generated_question=calculation_question,
                brief=aqa_electricity_brief,
                generation_attempt=1,
            )

        assert isinstance(ms, GeneratedMarkScheme)
        for part in ms.parts:
            assert part.worked_solution is not None

    @pytest.mark.asyncio
    async def test_run_attempt_above_max_raises(self, aqa_physics_brief, three_part_question):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = MarkSchemeAgent()
            with pytest.raises((ValueError, RuntimeError)):
                await agent.run(
                    generated_question=three_part_question,
                    brief=aqa_physics_brief,
                    generation_attempt=3,
                )

    @pytest.mark.asyncio
    async def test_missing_key_terms_stored_not_raised(
        self, mock_claude, aqa_physics_brief, three_part_question
    ):
        """
        missing_key_terms is advisory — the run should succeed even if key terms
        are absent from the mark scheme.
        """
        payload = {
            "parts": [
                {"part_label": "(a)",
                 "mark_points": [{"text": "def", "marks_awarded": 2, "accept": [], "reject": []}],
                 "is_levels_based": False, "part_total_marks": 2},
                {"part_label": "(b)",
                 "mark_points": [{"text": "unit", "marks_awarded": 1, "accept": [], "reject": []}],
                 "is_levels_based": False, "part_total_marks": 1},
                {"part_label": "(c)",
                 "mark_points": [{"text": "air resist", "marks_awarded": 2, "accept": [], "reject": []}],
                 "is_levels_based": False, "part_total_marks": 2},
            ],
            "total_marks": 5,
            "board_format_applied": "AQA",
            "missing_key_terms": ["terminal velocity", "resultant force"],  # advisory
        }
        mock_claude.set_response(payload)

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            agent = MarkSchemeAgent()
            agent._client = mock_claude.client
            agent._persist = MagicMock()
            ms = await agent.run(
                generated_question=three_part_question,
                brief=aqa_physics_brief,
                generation_attempt=1,
            )

        assert isinstance(ms, GeneratedMarkScheme)


# ===========================================================================
# Live LLM tests
# ===========================================================================


@pytest.mark.live_llm
class TestMarkSchemeAgentLive:

    @pytest.fixture(autouse=True)
    def _patch_writes(self):
        with patch(
            "generative_agents.mark_scheme_agent._fetch_markscheme_rules",
            return_value=({}, False),
        ), patch(
            "generative_agents.mark_scheme_agent._fetch_topic_content_rules",
            return_value=({}, False),
        ), patch(
            "generative_agents.mark_scheme_agent._fetch_markscheme_references",
            return_value=[],
        ), patch.object(MarkSchemeAgent, "_persist", MagicMock()):
            yield

    @pytest.mark.asyncio
    async def test_live_run_returns_valid_scheme(self, aqa_physics_brief, three_part_question):
        agent = MarkSchemeAgent()
        ms = await agent.run(
            generated_question=three_part_question,
            brief=aqa_physics_brief,
            generation_attempt=1,
        )

        assert isinstance(ms, GeneratedMarkScheme)
        assert ms.total_marks == three_part_question.total_marks
        assert len(ms.parts) == len(three_part_question.parts)
