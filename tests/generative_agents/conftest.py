"""
Shared test fixtures for the generative_agents test suite.

Module-level stub
─────────────────
`generative_agents.orm_models` was removed during the workspace clean-up;
all agents still import from it as a side-effect (# noqa: F401) to register
ORM tables.  We inject a MagicMock into sys.modules HERE (at import time,
before pytest collects any tests) so those imports never fail.

Real DB
───────
Tests that exercise DB queries use the live PostgreSQL instance from
src.database.session.  The `init_db()` call ensures additive migrations
(notably `questions.is_placeholder`) are applied before any query runs.

MLflow
──────
All tests point MLflow at a temp file-store so no MLflow server is needed.

LLM
───
Unit tests use a pre-built AsyncMock that returns deterministic JSON.
Tests marked `@pytest.mark.live_llm` call the real Anthropic API and are
skipped when ANTHROPIC_API_KEY is absent.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from types import ModuleType
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# 1.  Stub out deleted orm_models module (MUST happen before any agent import)
# ---------------------------------------------------------------------------

_ORM_STUB_NAMES = [
    "QuestionBriefORM",
    "BoardConventionsORM",
    "QuestionScaffoldORM",
    "QuestionQualityRulesORM",
    "GeneratedQuestionORM",
    "BoardMarkschemeRulesORM",
    "TopicContentRulesORM",
    "GeneratedMarkSchemeORM",
    "QARubricORM",
    "ApprovedQuestionORM",
    "ApprovedMarkSchemeORM",
    "QuestionQAResultORM",
    "HITLReviewQueueORM",
    "PipelineErrorORM",
]

_orm_stub = ModuleType("generative_agents.orm_models")
for _name in _ORM_STUB_NAMES:
    setattr(_orm_stub, _name, MagicMock)
sys.modules["generative_agents.orm_models"] = _orm_stub


# ---------------------------------------------------------------------------
# 2.  Now it is safe to import agents
# ---------------------------------------------------------------------------

from src.database.session import SessionLocal, init_db  # noqa: E402
from generative_agents.topic_intelligence_agent import (  # noqa: E402
    QuestionBrief,
    _compute_priority_score,
)
from generative_agents.question_architect_agent import (  # noqa: E402
    QuestionPart,
    QuestionScaffold,
)
from generative_agents.question_writer_agent import (  # noqa: E402
    GeneratedQuestion,
    QuestionPartText,
)
from generative_agents.mark_scheme_agent import (  # noqa: E402
    GeneratedMarkScheme,
    LevelDescriptor,
    MarkPoint,
    MarkSchemePart,
)
from generative_agents.qa_examiner_agent import QAScores, QAVerdict  # noqa: E402


# ---------------------------------------------------------------------------
# 3.  Ensure DB schema is current (adds is_placeholder if absent, etc.)
# ---------------------------------------------------------------------------

def pytest_configure(config):
    """Apply additive migrations once per test session."""
    try:
        init_db()
    except Exception:
        # Non-fatal — if DB is unreachable the DB-dependent tests will fail
        # individually with a clear connection error.
        pass


# ---------------------------------------------------------------------------
# 4.  Pytest marks
# ---------------------------------------------------------------------------

def pytest_collection_modifyitems(items):
    """Auto-skip live_llm tests when ANTHROPIC_API_KEY is absent."""
    api_key = os.getenv("ANTHROPIC_API_KEY")
    skip_marker = pytest.mark.skip(reason="ANTHROPIC_API_KEY not set — live LLM test skipped")
    for item in items:
        if item.get_closest_marker("live_llm") and not api_key:
            item.add_marker(skip_marker)


# ---------------------------------------------------------------------------
# 5.  MLflow fixture — file-store, no server required
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def mlflow_file_store(tmp_path):
    """Point MLflow at a per-test SQLite store so no server is required."""
    import mlflow
    # Use sqlite:/// URI — works cross-platform including Windows where
    # file:// URIs are rejected by MLflow's URI validator.
    db_path = (tmp_path / "mlruns.db").as_posix()
    uri = f"sqlite:///{db_path}"
    mlflow.set_tracking_uri(uri)
    mlflow.set_experiment("test_question_generation")
    yield
    mlflow.set_tracking_uri("http://localhost:5000")


# ---------------------------------------------------------------------------
# 6.  Real DB session
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def db_session():
    """Session-scoped real PostgreSQL session (read-mostly)."""
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture()
def db_session_tx(db_session):
    """
    Per-test transaction that is always rolled back.
    Use for tests that need to write to the DB without persisting.
    """
    db_session.begin_nested()
    yield db_session
    db_session.rollback()


# ---------------------------------------------------------------------------
# 7.  Real DB data fixtures (pulled once per session)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="session")
def real_aqa_physics_exams(db_session):
    """
    All AQA Physics A-Level exams in the DB.
    Real data: examids 29-34, years 2021-2023.
    """
    from sqlalchemy import text
    rows = db_session.execute(
        text("""
            SELECT examid, examboard, subject, tier, examyear, qualificationlevel
            FROM exams
            WHERE examboard='AQA' AND subject='Physics'
            ORDER BY examyear, examid
        """)
    ).fetchall()
    return [dict(r._mapping) for r in rows]


@pytest.fixture(scope="session")
def real_aqa_questions(db_session):
    """
    Sample of real AQA Physics questions with category/marks data.
    Returns at most 20 rows to keep fixtures lightweight.
    """
    from sqlalchemy import text
    rows = db_session.execute(
        text("""
            SELECT q.questionid, q.questionnumber, q.marks, q.category,
                   q.subcategory, q.questiontext, q.difficultylevel,
                   e.examboard, e.subject, e.tier, e.examyear
            FROM questions q
            JOIN exams e ON q.examid = e.examid
            WHERE e.examboard='AQA' AND e.subject='Physics'
              AND q.questiontext IS NOT NULL
              AND q.marks IS NOT NULL AND q.marks > 0
            ORDER BY q.marks DESC, q.questionid
            LIMIT 20
        """)
    ).fetchall()
    return [dict(r._mapping) for r in rows]


@pytest.fixture(scope="session")
def real_topic_categories(db_session):
    """
    Distinct (category, count) pairs from real AQA Physics question bank.
    Reflects the actual topic distribution in the DB.
    """
    from sqlalchemy import text
    rows = db_session.execute(
        text("""
            SELECT category, COUNT(*) AS c
            FROM questions
            WHERE category IS NOT NULL
            GROUP BY category
            ORDER BY c DESC
        """)
    ).fetchall()
    return {r.category: r.c for r in rows}


# ---------------------------------------------------------------------------
# 8.  Domain-object fixtures (realistic, board-authentic)
# ---------------------------------------------------------------------------

@pytest.fixture()
def aqa_physics_brief() -> QuestionBrief:
    """
    A realistic QuestionBrief for AQA A-Level Physics — Mechanics and Materials.
    Derived from the most frequent category in the real DB.
    """
    return QuestionBrief(
        topic="Mechanics and Materials",
        subtopic="Motion along a straight line",
        priority_reason=(
            "This topic appeared in every paper between 2021–2023 but no "
            "extended-writing question (5+ marks) has been set since 2021."
        ),
        last_appeared=2023,
        suggested_marks=5,
        difficulty="high",
        command_word="Discuss",
        board="AQA",
        subject="Physics",
        tier=None,
        related_topics_to_avoid=["Projectile motion", "Newton's laws of motion"],
    )


@pytest.fixture()
def aqa_electricity_brief() -> QuestionBrief:
    """QuestionBrief for AQA Electricity — Resistivity (5-mark, higher)."""
    return QuestionBrief(
        topic="Electricity",
        subtopic="Resistivity",
        priority_reason="Calculation question on resistivity not set since 2021.",
        last_appeared=2021,
        suggested_marks=4,
        difficulty="medium",
        command_word="Calculate",
        board="AQA",
        subject="Physics",
        tier=None,
        related_topics_to_avoid=["Ohm's law", "Basics of electricity"],
    )


@pytest.fixture()
def three_part_scaffold() -> QuestionScaffold:
    """
    A realistic 3-part QuestionScaffold (5 marks total):
      (a) 2 marks  State
      (b) 1 mark   State
      (c) 2 marks  Explain
    """
    return QuestionScaffold(
        parts=[
            QuestionPart(
                part_label="(a)",
                marks=2,
                command_word="State",
                focus="Definition of acceleration",
                answer_type="single_fact",
            ),
            QuestionPart(
                part_label="(b)",
                marks=1,
                command_word="State",
                focus="Unit of acceleration",
                answer_type="single_fact",
            ),
            QuestionPart(
                part_label="(c)",
                marks=2,
                command_word="Explain",
                focus="Effect of air resistance on terminal velocity",
                answer_type="causal_reasoning",
            ),
        ],
        total_marks=5,
        requires_image=False,
        stimulus_type="none",
    )


@pytest.fixture()
def calculation_scaffold() -> QuestionScaffold:
    """Two-part calculation scaffold (4 marks)."""
    return QuestionScaffold(
        parts=[
            QuestionPart(
                part_label="(a)",
                marks=2,
                command_word="Calculate",
                focus="Resistance of a wire given resistivity and dimensions",
                answer_type="numerical",
            ),
            QuestionPart(
                part_label="(b)",
                marks=2,
                command_word="Calculate",
                focus="New resistance after change in length",
                answer_type="numerical",
            ),
        ],
        total_marks=4,
        requires_image=False,
        stimulus_type="none",
    )


@pytest.fixture()
def three_part_question() -> GeneratedQuestion:
    """A realistic GeneratedQuestion for the 3-part scaffold."""
    return GeneratedQuestion(
        question_stem="A ball is dropped from rest and falls through air.",
        parts=[
            QuestionPartText(
                part_label="(a)",
                text="State what is meant by acceleration.",
                marks=2,
            ),
            QuestionPartText(
                part_label="(b)",
                text="State the SI unit of acceleration.",
                marks=1,
            ),
            QuestionPartText(
                part_label="(c)",
                text=(
                    "A ball is dropped from rest and falls through air. "
                    "Explain how air resistance affects the acceleration of "
                    "the ball as it falls."
                ),
                marks=2,
            ),
        ],
        total_marks=5,
        board="AQA",
        subject="Physics",
        tier=None,
        topic="Mechanics and Materials",
        subtopic="Motion along a straight line",
        generation_attempt=1,
    )


@pytest.fixture()
def calculation_question() -> GeneratedQuestion:
    """A realistic GeneratedQuestion for the 2-part calculation scaffold."""
    return GeneratedQuestion(
        question_stem="A copper wire is used in an electrical circuit.",
        parts=[
            QuestionPartText(
                part_label="(a)",
                text=(
                    "A copper wire has length 2.5 m, cross-sectional area "
                    "1.8 × 10⁻⁷ m², and resistivity 1.7 × 10⁻⁸ Ω m. "
                    "Calculate the resistance of the wire."
                ),
                marks=2,
            ),
            QuestionPartText(
                part_label="(b)",
                text=(
                    "The length of the wire is halved. Calculate the new "
                    "resistance of the wire."
                ),
                marks=2,
            ),
        ],
        total_marks=4,
        board="AQA",
        subject="Physics",
        tier=None,
        topic="Electricity",
        subtopic="Resistivity",
        generation_attempt=1,
    )


@pytest.fixture()
def three_part_mark_scheme() -> GeneratedMarkScheme:
    """Realistic mark scheme for the 3-part question."""
    return GeneratedMarkScheme(
        parts=[
            MarkSchemePart(
                part_label="(a)",
                mark_points=[
                    MarkPoint(
                        text="Rate of change of velocity",
                        marks_awarded=1,
                        accept=["change in velocity per unit time"],
                    ),
                    MarkPoint(
                        text="(change in velocity) / (time taken)",
                        marks_awarded=1,
                        accept=["Δv/Δt"],
                        reject=["speed / time"],
                    ),
                ],
                part_total_marks=2,
            ),
            MarkSchemePart(
                part_label="(b)",
                mark_points=[
                    MarkPoint(text="m s⁻²", marks_awarded=1, accept=["m/s²"]),
                ],
                part_total_marks=1,
            ),
            MarkSchemePart(
                part_label="(c)",
                mark_points=[
                    MarkPoint(
                        text="Air resistance acts upwards / opposes motion",
                        marks_awarded=1,
                    ),
                    MarkPoint(
                        text="Resultant force decreases so acceleration decreases",
                        marks_awarded=1,
                        accept=["net force decreases"],
                    ),
                ],
                part_total_marks=2,
            ),
        ],
        total_marks=5,
        board_format_applied="AQA point-based mark scheme",
        generation_attempt=1,
    )


@pytest.fixture()
def calculation_mark_scheme() -> GeneratedMarkScheme:
    """Mark scheme for the 2-part calculation question with worked solutions."""
    return GeneratedMarkScheme(
        parts=[
            MarkSchemePart(
                part_label="(a)",
                mark_points=[
                    MarkPoint(text="R = ρL/A used correctly", marks_awarded=1),
                    MarkPoint(text="R = 0.24 Ω (allow 0.2–0.26 Ω)", marks_awarded=1),
                ],
                worked_solution="R = (1.7×10⁻⁸ × 2.5) / 1.8×10⁻⁷ = 0.24 Ω",
                part_total_marks=2,
            ),
            MarkSchemePart(
                part_label="(b)",
                mark_points=[
                    MarkPoint(text="R is halved when length is halved", marks_awarded=1),
                    MarkPoint(text="R = 0.12 Ω (ecf from (a))", marks_awarded=1),
                ],
                worked_solution="New length = 1.25 m → R = 0.12 Ω",
                part_total_marks=2,
            ),
        ],
        total_marks=4,
        board_format_applied="AQA point-based mark scheme with worked solutions",
        generation_attempt=1,
    )


# ---------------------------------------------------------------------------
# 9.  Mock Anthropic client helpers
# ---------------------------------------------------------------------------

def _make_claude_response(json_payload: dict) -> MagicMock:
    """
    Build a mock anthropic messages.create() response that returns
    json_payload as the text of the first content block.
    """
    content_block = MagicMock()
    content_block.text = json.dumps(json_payload)
    response = MagicMock()
    response.content = [content_block]
    response.usage = MagicMock(input_tokens=500, output_tokens=300)
    return response


@pytest.fixture()
def mock_claude():
    """
    Async mock of anthropic.AsyncAnthropic that returns a configurable response.

    Usage in tests:
        async def test_something(mock_claude):
            mock_claude.set_response({"topic": "Waves", ...})
            agent = TopicIntelligenceAgent()
            agent._client = mock_claude.client
            result = await agent.run(...)
    """
    class MockClaude:
        def __init__(self):
            self._response = None
            self.client = MagicMock()
            self.client.messages = MagicMock()
            self.client.messages.create = AsyncMock()
            self.calls = []

        def set_response(self, payload: dict):
            resp = _make_claude_response(payload)
            self.client.messages.create.return_value = resp

        def set_responses(self, payloads: list[dict]):
            """Set a sequence of responses (for retry scenarios)."""
            resps = [_make_claude_response(p) for p in payloads]
            self.client.messages.create.side_effect = resps

        @property
        def call_count(self):
            return self.client.messages.create.call_count

    return MockClaude()


# ---------------------------------------------------------------------------
# 10.  Pre-built LLM response payloads (board-authentic)
# ---------------------------------------------------------------------------

@pytest.fixture()
def brief_llm_payload() -> dict:
    """Valid LLM JSON for TopicIntelligenceAgent (AQA Physics, Waves)."""
    return {
        "topic": "Waves",
        "subtopic": "Refraction, diffraction and interference",
        "priority_reason": (
            "Waves has 30 questions in the bank but no 5-mark extended question "
            "since 2021 — 4 years absent at high difficulty."
        ),
        "last_appeared": 2023,
        "suggested_marks": 5,
        "difficulty": "medium",
        "command_word": "Explain",
        "related_topics_to_avoid": ["Progressive waves", "Stationary waves"],
    }


@pytest.fixture()
def scaffold_llm_payload() -> dict:
    """Valid LLM JSON for QuestionArchitectAgent."""
    return {
        "parts": [
            {
                "part_label": "(a)",
                "marks": 2,
                "command_word": "State",
                "focus": "Conditions for total internal reflection",
                "answer_type": "single_fact",
                "stimulus_required": False,
            },
            {
                "part_label": "(b)",
                "marks": 3,
                "command_word": "Explain",
                "focus": "Why critical angle changes with wavelength",
                "answer_type": "causal_reasoning",
                "stimulus_required": False,
            },
        ],
        "total_marks": 5,
        "requires_image": False,
        "board_conventions_applied": [],
        "stimulus_type": "none",
    }


@pytest.fixture()
def question_llm_payload() -> dict:
    """Valid LLM JSON for QuestionWriterAgent."""
    return {
        "question_stem": "Light can undergo total internal reflection at a glass-air boundary.",
        "parts": [
            {
                "part_label": "(a)",
                "text": "State the two conditions required for total internal reflection to occur.",
                "marks": 2,
                "diagram_needed": False,
            },
            {
                "part_label": "(b)",
                "text": (
                    "Light travelling from glass into air undergoes total internal reflection. "
                    "Explain why the critical angle for blue light is smaller than for red light "
                    "in the same glass."
                ),
                "marks": 3,
                "diagram_needed": False,
            },
        ],
        "total_marks": 5,
    }


@pytest.fixture()
def mark_scheme_llm_payload() -> dict:
    """Valid LLM JSON for MarkSchemeAgent (point-based, 5 marks)."""
    return {
        "parts": [
            {
                "part_label": "(a)",
                "mark_points": [
                    {"text": "Angle of incidence must exceed the critical angle", "marks_awarded": 1, "accept": [], "reject": []},
                    {"text": "Light must travel from a denser to a less dense medium", "marks_awarded": 1, "accept": ["optically denser to less dense"], "reject": []},
                ],
                "is_levels_based": False,
                "part_total_marks": 2,
            },
            {
                "part_label": "(b)",
                "mark_points": [
                    {"text": "Blue light has higher frequency / shorter wavelength than red", "marks_awarded": 1, "accept": [], "reject": []},
                    {"text": "Refractive index is greater for blue light", "marks_awarded": 1, "accept": ["n is larger"], "reject": []},
                    {"text": "sin c = 1/n so larger n gives smaller critical angle", "marks_awarded": 1, "accept": ["c = arcsin(1/n)"], "reject": []},
                ],
                "is_levels_based": False,
                "part_total_marks": 3,
            },
        ],
        "total_marks": 5,
        "board_format_applied": "AQA point-based mark scheme",
        "missing_key_terms": [],
    }


@pytest.fixture()
def qa_pass_llm_payload() -> dict:
    """QA LLM response that produces a PASS verdict (score = 90)."""
    return {
        "scores": {
            "answerability": 18,
            "ambiguity": 14,
            "difficulty_match": 14,
            "board_authenticity": 18,
            "markscheme_completeness": 15,
            "fairness": 9,
            "originality": 5,
        },
        "rejection_reasons": [],
        "specific_fixes": [],
        "send_back_to_agent": None,
        "confidence": 0.92,
    }


@pytest.fixture()
def qa_hitl_llm_payload() -> dict:
    """QA LLM response that produces a HITL verdict (score = 75)."""
    return {
        "scores": {
            "answerability": 15,
            "ambiguity": 11,
            "difficulty_match": 11,
            "board_authenticity": 15,
            "markscheme_completeness": 13,
            "fairness": 7,
            "originality": 3,
        },
        "rejection_reasons": ["Mark scheme ambiguous on part (b)"],
        "specific_fixes": ["Add explicit 'do not accept' for common misphrasings in (b)"],
        "send_back_to_agent": "mark_scheme_writer",
        "confidence": 0.71,
    }


@pytest.fixture()
def qa_fail_llm_payload() -> dict:
    """QA LLM response that produces a FAIL verdict (score = 58)."""
    return {
        "scores": {
            "answerability": 12,
            "ambiguity": 9,
            "difficulty_match": 8,
            "board_authenticity": 12,
            "markscheme_completeness": 10,
            "fairness": 5,
            "originality": 2,
        },
        "rejection_reasons": [
            "Question text is ambiguous in part (b)",
            "Command word 'Evaluate' not matched by mark scheme structure",
        ],
        "specific_fixes": [
            "Rewrite part (b) to specify the context for evaluation",
            "Replace point-based scheme with level descriptors for (b)",
        ],
        "send_back_to_agent": "question_writer",
        "confidence": 0.83,
    }
