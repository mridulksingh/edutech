"""
QAExaminerAgent

The quality gate for the entire generation pipeline. Scores every
question + mark scheme pair against a weighted rubric, then routes the
outcome to one of four destinations:

  PASS  (score ≥ threshold)   → approved_questions + approved_mark_schemes
  HITL  (score 70–84)         → hitl_review_queue + MLflow pending tag
  RETRY (score < 70, attempt 1) → verdict returned; orchestrator re-runs
                                  Agent 3 or 4 with specific_fixes
  HUMAN (score < 70, attempt 2) → hitl_review_queue + MLflow pending tag

Pipeline
--------
1. Load QA rubric (weights + pass threshold) from DB; fall back to defaults.
2. pg_trgm similarity search on approved_questions for originality check.
3. Call Claude claude-sonnet-4-20250514 at temperature 0.1 (strict QA).
4. Parse QAVerdict, clamp scores to their declared maxima.
5. Apply routing logic and execute the appropriate DB + MLflow writes.
6. Return QAVerdict to the orchestrator.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import anthropic
import mlflow
from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv()

# Register all ORM tables so create_all picks them up.
from generative_agents.orm_models import (  # noqa: F401
    ApprovedMarkSchemeORM,
    ApprovedQuestionORM,
    HITLReviewQueueORM,
    QARubricORM,
    QuestionQAResultORM,
)
from generative_agents.base_agent import BaseAgent
from generative_agents.topic_intelligence_agent import QuestionBrief
from generative_agents.question_architect_agent import QuestionScaffold
from generative_agents.question_writer_agent import GeneratedQuestion
from generative_agents.mark_scheme_agent import GeneratedMarkScheme
from src.database.models import Base
from src.database.session import engine, get_session
from src.utils.logger import get_logger

Base.metadata.create_all(bind=engine)

logger = get_logger(__name__)

CLAUDE_MODEL: str = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")
MAX_ATTEMPTS: int = 2

# Verdict label constants
_VERDICT_PASS  = "pass"
_VERDICT_HITL  = "hitl"
_VERDICT_FAIL  = "fail"

# Score band boundaries
_HITL_LOWER_BOUND: int = 70   # [70, threshold) → HITL
                               # [0,  70)         → fail / human

# Valid agent identifiers the LLM may return in send_back_to_agent
_VALID_AGENT_NAMES: frozenset[str] = frozenset({
    "question_writer",
    "mark_scheme_writer",
})

# ---------------------------------------------------------------------------
# Default rubric — used when no QA rubric row exists in the DB
# ---------------------------------------------------------------------------

_DEFAULT_RUBRIC: Dict[str, Any] = {
    "weights": {
        "answerability":           20,
        "ambiguity":               15,
        "difficulty_match":        15,
        "board_authenticity":      20,
        "markscheme_completeness": 15,
        "fairness":                10,
        "originality":              5,
    },
    "pass_threshold": 85,
    "max_score":      100,
}

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class QAScores(BaseModel):
    """Raw dimension scores as returned by the LLM."""

    # Upper bounds are NOT enforced here — _clamp_to_maxima handles over-limit
    # values silently so the pipeline keeps moving when the LLM over-scores.
    answerability:           int = Field(ge=0)
    ambiguity:               int = Field(ge=0)
    difficulty_match:        int = Field(ge=0)
    board_authenticity:      int = Field(ge=0)
    markscheme_completeness: int = Field(ge=0)
    fairness:                int = Field(ge=0)
    originality:             int = Field(ge=0)

    @model_validator(mode="after")
    def _clamp_to_maxima(self) -> "QAScores":
        """
        Guard against the LLM exceeding a dimension's declared maximum.
        Clamps silently rather than raising so the pipeline keeps moving.
        """
        weights = _DEFAULT_RUBRIC["weights"]
        for field, cap in weights.items():
            raw = getattr(self, field)
            if raw > cap:
                object.__setattr__(self, field, cap)
        return self

    def total(self) -> int:
        return (
            self.answerability
            + self.ambiguity
            + self.difficulty_match
            + self.board_authenticity
            + self.markscheme_completeness
            + self.fairness
            + self.originality
        )


class QAVerdict(BaseModel):
    """Complete QA decision returned by QAExaminerAgent."""

    scores: QAScores
    total_score: int = Field(ge=0, le=100)
    passed: bool
    rejection_reasons: List[str] = Field(default_factory=list)
    specific_fixes: List[str] = Field(
        default_factory=list,
        description="Actionable per-issue fixes, not generic advice",
    )
    send_back_to_agent: Optional[str] = Field(
        default=None,
        description="'question_writer' or 'mark_scheme_writer' — set when retrying",
    )
    requires_human_review: bool = False
    confidence: float = Field(
        ge=0.0, le=1.0,
        description="LLM's self-reported confidence in this verdict",
    )
    verdict_label: str = Field(
        default=_VERDICT_FAIL,
        description="pass | hitl | fail",
    )


# ---------------------------------------------------------------------------
# JSON schema injected into the prompt
# ---------------------------------------------------------------------------

_OUTPUT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": [
        "scores", "rejection_reasons", "specific_fixes",
        "send_back_to_agent", "confidence",
    ],
    "properties": {
        "scores": {
            "type": "object",
            "required": [
                "answerability", "ambiguity", "difficulty_match",
                "board_authenticity", "markscheme_completeness",
                "fairness", "originality",
            ],
            "properties": {
                "answerability":            {"type": "integer", "minimum": 0, "maximum": 20},
                "ambiguity":                {"type": "integer", "minimum": 0, "maximum": 15},
                "difficulty_match":         {"type": "integer", "minimum": 0, "maximum": 15},
                "board_authenticity":       {"type": "integer", "minimum": 0, "maximum": 20},
                "markscheme_completeness":  {"type": "integer", "minimum": 0, "maximum": 15},
                "fairness":                 {"type": "integer", "minimum": 0, "maximum": 10},
                "originality":              {"type": "integer", "minimum": 0, "maximum": 5},
            },
        },
        "rejection_reasons": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Specific reasons for each dimension that lost points",
        },
        "specific_fixes": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Actionable fix for each rejection reason. "
                "Must be specific — no generic advice."
            ),
        },
        "send_back_to_agent": {
            "type": ["string", "null"],
            "enum": ["question_writer", "mark_scheme_writer", None],
            "description": (
                "'question_writer' if the question text needs fixing; "
                "'mark_scheme_writer' if only the mark scheme needs fixing; "
                "null if passing."
            ),
        },
        "confidence": {
            "type": "number",
            "minimum": 0.0,
            "maximum": 1.0,
            "description": "Your confidence in this verdict (0.0–1.0)",
        },
    },
}

_STRICT_RETRY_SUFFIX = (
    "\n\nCRITICAL: Your previous response was not valid JSON. "
    "Return ONLY the raw JSON object — no backticks, no markdown, "
    "no text before the opening brace or after the closing brace."
)

# ---------------------------------------------------------------------------
# pg_trgm setup
# ---------------------------------------------------------------------------


def _ensure_pg_trgm() -> bool:
    """
    Attempt to enable the pg_trgm extension (idempotent).
    Returns True if available, False otherwise (similarity search degrades).
    """
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        return True
    except Exception as exc:
        logger.warning("pg_trgm extension unavailable: %s", exc)
        return False


_TRGM_AVAILABLE: bool = _ensure_pg_trgm()

# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------


def _load_rubric(board: str, tier: Optional[str]) -> Dict[str, Any]:
    """
    Load QA rubric for board + tier with two-level fallback:
      exact match → board-only (tier IS NULL) → global default
    """
    with get_session() as session:
        row = (
            session.query(QARubricORM)
            .filter(
                QARubricORM.board == board,
                QARubricORM.tier == tier,
            )
            .first()
        )
        if row is None and tier:
            row = (
                session.query(QARubricORM)
                .filter(
                    QARubricORM.board == board,
                    QARubricORM.tier.is_(None),
                )
                .first()
            )
        if row is None:
            row = (
                session.query(QARubricORM)
                .filter(
                    QARubricORM.board.is_(None),
                    QARubricORM.tier.is_(None),
                )
                .first()
            )

    if row is None:
        return _DEFAULT_RUBRIC

    return {
        "weights":         row.weights or _DEFAULT_RUBRIC["weights"],
        "pass_threshold":  row.pass_threshold,
        "max_score":       row.max_score,
    }


def _similarity_search(
    question_text_search: str,
    board: str,
    subject: str,
    limit: int = 3,
) -> List[Dict[str, Any]]:
    """
    Return up to ``limit`` approved questions ranked by text similarity.

    Uses pg_trgm when available; falls back to an empty list (which causes
    the originality check to score neutrally).
    """
    if not _TRGM_AVAILABLE or not question_text_search.strip():
        return []

    with get_session() as session:
        try:
            sim_expr = func.similarity(
                ApprovedQuestionORM.question_text_search,
                question_text_search,
            )
            rows = (
                session.query(
                    ApprovedQuestionORM.id,
                    ApprovedQuestionORM.topic,
                    ApprovedQuestionORM.question_stem,
                    ApprovedQuestionORM.total_marks,
                    ApprovedQuestionORM.year_generated,
                    sim_expr.label("similarity"),
                )
                .filter(
                    ApprovedQuestionORM.board == board,
                    ApprovedQuestionORM.subject == subject,
                    sim_expr > 0.05,
                )
                .order_by(sim_expr.desc())
                .limit(limit)
                .all()
            )
        except Exception as exc:
            logger.warning("Similarity search failed: %s", exc)
            return []

    return [
        {
            "approved_question_id": row.id,
            "topic":                row.topic,
            "question_stem":        row.question_stem[:300],
            "total_marks":          row.total_marks,
            "year_generated":       row.year_generated,
            "similarity_score":     round(float(row.similarity), 4),
        }
        for row in rows
    ]


def _build_question_text_search(q: GeneratedQuestion) -> str:
    """Concatenate stem + all part texts for pg_trgm indexing."""
    parts_text = " ".join(p.text for p in q.parts)
    return f"{q.question_stem} {parts_text}".strip()


def _write_approved(
    question: GeneratedQuestion,
    mark_scheme: GeneratedMarkScheme,
    verdict: QAVerdict,
    brief: QuestionBrief,
    run_id: str,
    generated_question_id: Optional[int],
    generated_ms_id: Optional[int],
) -> tuple[int, int]:
    """
    Persist to approved_questions + approved_mark_schemes.
    Returns (approved_question_id, approved_ms_id).
    """
    with get_session() as session:
        aq = ApprovedQuestionORM(
            generated_question_id=generated_question_id,
            board=brief.board,
            subject=brief.subject,
            tier=brief.tier,
            topic=brief.topic,
            subtopic=brief.subtopic,
            question_stem=question.question_stem,
            parts_json=[p.model_dump() for p in question.parts],
            total_marks=question.total_marks,
            difficulty=brief.difficulty.value,
            year_generated=datetime.now(timezone.utc).year,
            question_text_search=_build_question_text_search(question),
            qa_score=verdict.total_score,
            mlflow_run_id=run_id,
        )
        session.add(aq)
        session.flush()
        aq_id = aq.id

        ams = ApprovedMarkSchemeORM(
            approved_question_id=aq_id,
            generated_mark_scheme_id=generated_ms_id,
            board=brief.board,
            subject=brief.subject,
            total_marks=mark_scheme.total_marks,
            board_format_applied=mark_scheme.board_format_applied,
            parts_json=[p.model_dump() for p in mark_scheme.parts],
            mlflow_run_id=run_id,
        )
        session.add(ams)
        session.flush()
        ams_id = ams.id

    return aq_id, ams_id


def _write_hitl_queue(
    verdict: QAVerdict,
    brief: QuestionBrief,
    attempt_number: int,
    run_id: str,
    parent_run_id: Optional[str],
    generated_question_id: Optional[int],
    generated_ms_id: Optional[int],
) -> int:
    """Insert into hitl_review_queue and return the new row id."""
    with get_session() as session:
        row = HITLReviewQueueORM(
            generated_question_id=generated_question_id,
            generated_mark_scheme_id=generated_ms_id,
            board=brief.board,
            subject=brief.subject,
            tier=brief.tier,
            topic=brief.topic,
            qa_score=verdict.total_score,
            failure_reasons=verdict.rejection_reasons,
            specific_fixes=verdict.specific_fixes,
            attempt_number=attempt_number,
            status="pending",
            mlflow_run_id=run_id,
            agent_pipeline_run_id=parent_run_id,
        )
        session.add(row)
        session.flush()
        return row.id


def _write_qa_result(
    verdict: QAVerdict,
    brief: QuestionBrief,
    attempt_number: int,
    run_id: str,
    generated_question_id: Optional[int],
    generated_ms_id: Optional[int],
) -> None:
    """Append one row to question_qa_results (always called)."""
    with get_session() as session:
        session.add(
            QuestionQAResultORM(
                generated_question_id=generated_question_id,
                generated_mark_scheme_id=generated_ms_id,
                board=brief.board,
                subject=brief.subject,
                tier=brief.tier,
                topic=brief.topic,
                attempt_number=attempt_number,
                score_answerability=verdict.scores.answerability,
                score_ambiguity=verdict.scores.ambiguity,
                score_difficulty_match=verdict.scores.difficulty_match,
                score_board_authenticity=verdict.scores.board_authenticity,
                score_markscheme_completeness=verdict.scores.markscheme_completeness,
                score_fairness=verdict.scores.fairness,
                score_originality=verdict.scores.originality,
                total_score=verdict.total_score,
                passed=int(verdict.passed),
                confidence=verdict.confidence,
                verdict=verdict.verdict_label,
                rejection_reasons=verdict.rejection_reasons,
                specific_fixes=verdict.specific_fixes,
                send_back_to_agent=verdict.send_back_to_agent,
                requires_human_review=int(verdict.requires_human_review),
                mlflow_run_id=run_id,
            )
        )


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------


def _build_system_prompt(brief: QuestionBrief) -> str:
    tier_str = f" at {brief.tier} tier" if brief.tier else ""
    return (
        f"You are a strict chief examiner performing quality control on exam "
        f"questions before publication. You reject more than you pass. "
        f"You think step by step through every criterion before scoring.\n\n"
        "Scoring criteria:\n"
        f"- answerability (0–20): Can the question be fully answered using "
        f"the mark scheme alone?\n"
        f"- ambiguity (0–15): Is there exactly one valid interpretation?\n"
        f"- difficulty_match (0–15): Does difficulty match the stated level?\n"
        f"- board_authenticity (0–20): Does this feel like a real "
        f"{brief.board}{tier_str} question?\n"
        f"- markscheme_completeness (0–15): Are all valid answers covered?\n"
        f"- fairness (0–10): Could a well-prepared student answer this?\n"
        f"- originality (0–5): Is this sufficiently different from past papers?\n\n"
        "For each rejection reason, provide a SPECIFIC fix — not generic advice.\n"
        "A score of 75/100 is a FAIL. Be harsh.\n"
        "Output ONLY valid JSON. No preamble."
    )


def _build_user_prompt(
    question: GeneratedQuestion,
    mark_scheme: GeneratedMarkScheme,
    brief: QuestionBrief,
    scaffold: QuestionScaffold,
    similar_questions: List[Dict[str, Any]],
) -> str:
    schema_json   = json.dumps(_OUTPUT_SCHEMA,            ensure_ascii=False, indent=2)
    question_json = json.dumps(question.model_dump(),     ensure_ascii=False, indent=2)
    ms_json       = json.dumps(mark_scheme.model_dump(),  ensure_ascii=False, indent=2)
    brief_json    = json.dumps(brief.model_dump(mode="json"), ensure_ascii=False, indent=2)
    similar_json  = json.dumps(similar_questions,         ensure_ascii=False, indent=2)

    sections: List[str] = [
        f"## Question to review:\n{question_json}",
        f"## Mark scheme to review:\n{ms_json}",
        f"## Intended brief (check difficulty/topic match):\n{brief_json}",
        (
            f"## Similar approved questions — check originality against these "
            f"({len(similar_questions)} result(s), "
            f"higher similarity_score = more similar):\n{similar_json}"
        ),
        (
            "## Instructions:\n"
            "Think through each criterion step by step. "
            "For every mark deducted, write a specific rejection_reason "
            "AND a specific_fix.\n\n"
            f"Output your verdict as JSON matching this schema:\n{schema_json}\n\n"
            "Return ONLY the JSON object."
        ),
    ]
    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# Routing logic
# ---------------------------------------------------------------------------


def _apply_routing(
    verdict: QAVerdict,
    pass_threshold: int,
    attempt_number: int,
) -> QAVerdict:
    """
    Augment the verdict with routing fields based on score + attempt.

    Does not perform any DB writes — that is the agent's responsibility.
    """
    total = verdict.total_score

    if total >= pass_threshold:
        return verdict.model_copy(update={
            "passed":              True,
            "requires_human_review": False,
            "verdict_label":       _VERDICT_PASS,
            "send_back_to_agent":  None,
        })

    if total >= _HITL_LOWER_BOUND:
        # Borderline — send to human regardless of attempt
        return verdict.model_copy(update={
            "passed":              False,
            "requires_human_review": True,
            "verdict_label":       _VERDICT_HITL,
        })

    # score < 70
    if attempt_number < MAX_ATTEMPTS:
        # Validate / sanitise send_back_to_agent
        agent = verdict.send_back_to_agent
        if agent not in _VALID_AGENT_NAMES:
            # Default: if mark scheme issues dominate, send to mark scheme agent
            reasons_lower = " ".join(verdict.rejection_reasons).lower()
            agent = (
                "mark_scheme_writer"
                if "mark scheme" in reasons_lower or "markscheme" in reasons_lower
                else "question_writer"
            )
        return verdict.model_copy(update={
            "passed":              False,
            "requires_human_review": False,
            "verdict_label":       _VERDICT_FAIL,
            "send_back_to_agent":  agent,
        })

    # attempt >= MAX_ATTEMPTS
    return verdict.model_copy(update={
        "passed":              False,
        "requires_human_review": True,
        "verdict_label":       _VERDICT_HITL,
        "send_back_to_agent":  None,
    })


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class QAExaminerAgent(BaseAgent):
    """
    Quality gate for the generation pipeline.

    Scores question + mark scheme, routes the result, performs all DB and
    MLflow writes, and returns a QAVerdict to the orchestrator.
    """

    AGENT_NAME = "qa_examiner"

    def __init__(self) -> None:
        super().__init__()
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise EnvironmentError(
                "ANTHROPIC_API_KEY environment variable is not set."
            )
        self._client = anthropic.AsyncAnthropic(api_key=api_key)

    async def run(  # type: ignore[override]
        self,
        question: GeneratedQuestion,
        mark_scheme: GeneratedMarkScheme,
        brief: QuestionBrief,
        scaffold: QuestionScaffold,
        attempt_number: int = 1,
        parent_run_id: Optional[str] = None,
        generated_question_id: Optional[int] = None,
        generated_ms_id: Optional[int] = None,
    ) -> QAVerdict:
        """
        Run QA on a question + mark scheme pair.

        Parameters
        ----------
        question:
            Output from QuestionWriterAgent.
        mark_scheme:
            Output from MarkSchemeAgent.
        brief:
            Original QuestionBrief from TopicIntelligenceAgent.
        scaffold:
            QuestionScaffold from QuestionArchitectAgent (for context).
        attempt_number:
            Incremented by the orchestrator on each retry cycle.
        parent_run_id:
            MLflow parent run ID for nesting.
        generated_question_id / generated_ms_id:
            DB primary keys for lineage in all writes.

        Returns
        -------
        QAVerdict
            Complete verdict including routing instructions and scores.
        """
        self._log.info(
            "QAExaminerAgent starting",
            extra={
                "board":   brief.board,
                "subject": brief.subject,
                "topic":   brief.topic,
                "attempt": attempt_number,
            },
        )

        with mlflow.start_run(
            run_name=(
                f"qa_{brief.board}_{brief.subject}_"
                f"{brief.topic[:20]}_v{attempt_number}"
            ),
            nested=parent_run_id is not None,
            tags={
                "agent":   self.AGENT_NAME,
                "board":   brief.board,
                "subject": brief.subject,
            },
        ) as run:
            run_id = run.info.run_id
            try:
                verdict = await self._pipeline(
                    question=question,
                    mark_scheme=mark_scheme,
                    brief=brief,
                    scaffold=scaffold,
                    attempt_number=attempt_number,
                    parent_run_id=parent_run_id,
                    run_id=run_id,
                    generated_question_id=generated_question_id,
                    generated_ms_id=generated_ms_id,
                )
            except Exception as exc:
                mlflow.set_tag("error", str(exc)[:250])
                mlflow.set_tag("status", "failed")
                raise

        return verdict

    # ------------------------------------------------------------------
    # Internal pipeline
    # ------------------------------------------------------------------

    async def _pipeline(
        self,
        question: GeneratedQuestion,
        mark_scheme: GeneratedMarkScheme,
        brief: QuestionBrief,
        scaffold: QuestionScaffold,
        attempt_number: int,
        parent_run_id: Optional[str],
        run_id: str,
        generated_question_id: Optional[int],
        generated_ms_id: Optional[int],
    ) -> QAVerdict:

        # ----------------------------------------------------------------
        # Step 1 — Load rubric
        # ----------------------------------------------------------------
        rubric = _load_rubric(brief.board, brief.tier)
        pass_threshold: int = rubric["pass_threshold"]
        mlflow.log_param("pass_threshold", pass_threshold)

        if rubric is _DEFAULT_RUBRIC:
            mlflow.set_tag("rubric_source", "defaults")
            logger.warning(
                "No QA rubric found for board=%r tier=%r; using defaults",
                brief.board, brief.tier,
            )
        else:
            mlflow.set_tag("rubric_source", "database")

        # ----------------------------------------------------------------
        # Step 2 — Originality similarity search
        # ----------------------------------------------------------------
        search_text = _build_question_text_search(question)
        similar_questions = _similarity_search(
            search_text,
            board=brief.board,
            subject=brief.subject,
        )
        self._log_json_artifact(
            similar_questions,
            filename_prefix="similarity_scores",
            artifact_path="similarity_scores.json",
        )
        mlflow.log_param("num_similar_found", len(similar_questions))
        if similar_questions:
            mlflow.log_metric(
                "max_similarity_score",
                max(s["similarity_score"] for s in similar_questions),
            )

        # ----------------------------------------------------------------
        # Step 3 — LLM scoring call
        # ----------------------------------------------------------------
        raw_verdict = await self._call_llm(
            question=question,
            mark_scheme=mark_scheme,
            brief=brief,
            scaffold=scaffold,
            similar_questions=similar_questions,
            attempt_number=attempt_number,
        )

        # ----------------------------------------------------------------
        # Step 4 — Apply routing logic
        # ----------------------------------------------------------------
        verdict = _apply_routing(raw_verdict, pass_threshold, attempt_number)

        # ----------------------------------------------------------------
        # Step 5 — MLflow metrics + tags
        # ----------------------------------------------------------------
        self._log_mlflow_scores(verdict, attempt_number, parent_run_id)

        # ----------------------------------------------------------------
        # Step 6 — Log verdict artifact
        # ----------------------------------------------------------------
        self._log_json_artifact(
            verdict.model_dump(),
            filename_prefix=f"qa_verdict_v{attempt_number}",
            artifact_path=f"qa_verdict_v{attempt_number}.json",
        )

        # ----------------------------------------------------------------
        # Step 7 — Route to correct DB writes
        # ----------------------------------------------------------------
        await self._route(
            verdict=verdict,
            question=question,
            mark_scheme=mark_scheme,
            brief=brief,
            attempt_number=attempt_number,
            run_id=run_id,
            parent_run_id=parent_run_id,
            generated_question_id=generated_question_id,
            generated_ms_id=generated_ms_id,
        )

        # ----------------------------------------------------------------
        # Step 8 — Audit log (always written)
        # ----------------------------------------------------------------
        _write_qa_result(
            verdict=verdict,
            brief=brief,
            attempt_number=attempt_number,
            run_id=run_id,
            generated_question_id=generated_question_id,
            generated_ms_id=generated_ms_id,
        )

        self._log.info(
            "QA complete",
            extra={
                "verdict":     verdict.verdict_label,
                "total_score": verdict.total_score,
                "threshold":   pass_threshold,
                "run_id":      run_id,
            },
        )
        return verdict

    # ------------------------------------------------------------------
    # LLM call + JSON retry
    # ------------------------------------------------------------------

    async def _call_llm(
        self,
        question: GeneratedQuestion,
        mark_scheme: GeneratedMarkScheme,
        brief: QuestionBrief,
        scaffold: QuestionScaffold,
        similar_questions: List[Dict[str, Any]],
        attempt_number: int,
    ) -> QAVerdict:
        system_prompt = _build_system_prompt(brief)
        user_prompt = _build_user_prompt(
            question=question,
            mark_scheme=mark_scheme,
            brief=brief,
            scaffold=scaffold,
            similar_questions=similar_questions,
        )

        raw_text, input_tokens, output_tokens = await self._invoke_claude(
            system_prompt, user_prompt, call_attempt=1
        )

        try:
            verdict = self._parse_verdict(raw_text, attempt_number)
        except Exception as first_err:
            self._log.warning(
                "LLM returned invalid verdict JSON on first attempt; retrying",
                extra={"error": str(first_err)},
            )
            mlflow.set_tag("llm_json_retry", "true")

            raw_text, input_r, output_r = await self._invoke_claude(
                system_prompt,
                user_prompt + _STRICT_RETRY_SUFFIX,
                call_attempt=2,
            )
            input_tokens  += input_r
            output_tokens += output_r

            try:
                verdict = self._parse_verdict(raw_text, attempt_number)
            except Exception as second_err:
                mlflow.set_tag("error", f"JSON parse: {second_err}"[:250])
                raise RuntimeError(
                    f"LLM failed to return a valid QAVerdict after 2 JSON "
                    f"attempts. Last error: {second_err}. "
                    f"Last response: {raw_text[:400]}"
                ) from second_err

        self._log_llm_call(
            run=mlflow.active_run(),  # type: ignore[arg-type]
            prompt=user_prompt,
            response=raw_text,
            model=CLAUDE_MODEL,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            extra_params={
                "temperature":    0.1,
                "max_tokens":     2000,
                "attempt_number": attempt_number,
            },
        )
        return verdict

    async def _invoke_claude(
        self,
        system_prompt: str,
        user_prompt: str,
        call_attempt: int,
    ) -> tuple[str, int, int]:
        try:
            response = await self._client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=2000,
                temperature=0.1,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
        except anthropic.APIError as exc:
            raise RuntimeError(
                f"Claude API call failed (call attempt {call_attempt}): {exc}"
            ) from exc

        raw_text = "".join(
            getattr(b, "text", "") for b in response.content
        ).strip()
        return raw_text, response.usage.input_tokens, response.usage.output_tokens

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_verdict(raw_text: str, attempt_number: int) -> QAVerdict:
        """
        Strip optional markdown fences, parse JSON, build QAVerdict.
        total_score is computed from the scores object, not trusted from LLM.
        """
        stripped = raw_text.strip()
        if stripped.startswith("```"):
            stripped = "\n".join(
                line for line in stripped.splitlines()
                if not line.strip().startswith("```")
            ).strip()

        data: dict = json.loads(stripped)

        scores = QAScores(**data["scores"])
        total  = scores.total()

        # Sanitise send_back_to_agent: must be a known agent name or None
        agent = data.get("send_back_to_agent")
        if agent not in _VALID_AGENT_NAMES and agent is not None:
            agent = None

        return QAVerdict(
            scores=scores,
            total_score=total,
            passed=False,                       # routing logic sets this
            rejection_reasons=data.get("rejection_reasons", []),
            specific_fixes=data.get("specific_fixes", []),
            send_back_to_agent=agent,
            requires_human_review=False,        # routing logic sets this
            confidence=float(data.get("confidence", 0.5)),
            verdict_label=_VERDICT_FAIL,        # routing logic sets this
        )

    # ------------------------------------------------------------------
    # MLflow helpers
    # ------------------------------------------------------------------

    def _log_mlflow_scores(
        self,
        verdict: QAVerdict,
        attempt_number: int,
        parent_run_id: Optional[str],
    ) -> None:
        s = verdict.scores
        mlflow.log_metrics({
            "qa_answerability":            s.answerability,
            "qa_ambiguity":                s.ambiguity,
            "qa_difficulty_match":         s.difficulty_match,
            "qa_board_authenticity":       s.board_authenticity,
            "qa_markscheme_completeness":  s.markscheme_completeness,
            "qa_fairness":                 s.fairness,
            "qa_originality":              s.originality,
            "qa_total_score":              verdict.total_score,
            "qa_passed":                   int(verdict.passed),
            "human_review_required":       int(verdict.requires_human_review),
        })
        mlflow.log_param("attempt_number", attempt_number)
        mlflow.set_tag("verdict", verdict.verdict_label)
        mlflow.set_tag("qa_score", str(verdict.total_score))
        mlflow.set_tag(
            "failure_reasons",
            ", ".join(verdict.rejection_reasons)[:250],
        )
        if parent_run_id:
            mlflow.set_tag("agent_pipeline_run_id", parent_run_id)

    # ------------------------------------------------------------------
    # Routing execution
    # ------------------------------------------------------------------

    async def _route(
        self,
        verdict: QAVerdict,
        question: GeneratedQuestion,
        mark_scheme: GeneratedMarkScheme,
        brief: QuestionBrief,
        attempt_number: int,
        run_id: str,
        parent_run_id: Optional[str],
        generated_question_id: Optional[int],
        generated_ms_id: Optional[int],
    ) -> None:
        """Execute DB + MLflow writes determined by the routing decision."""

        if verdict.verdict_label == _VERDICT_PASS:
            aq_id, ams_id = _write_approved(
                question=question,
                mark_scheme=mark_scheme,
                verdict=verdict,
                brief=brief,
                run_id=run_id,
                generated_question_id=generated_question_id,
                generated_ms_id=generated_ms_id,
            )
            mlflow.set_tag("review_status", "approved")
            mlflow.log_metric("approved_question_id", aq_id)
            self._log.info(
                "Question PASSED QA — saved to approved_questions",
                extra={
                    "approved_question_id": aq_id,
                    "approved_ms_id":       ams_id,
                    "total_score":          verdict.total_score,
                },
            )
            return

        if verdict.requires_human_review:
            queue_id = _write_hitl_queue(
                verdict=verdict,
                brief=brief,
                attempt_number=attempt_number,
                run_id=run_id,
                parent_run_id=parent_run_id,
                generated_question_id=generated_question_id,
                generated_ms_id=generated_ms_id,
            )
            mlflow.set_tag("review_status", "pending_human_review")
            mlflow.log_metric("human_review_required", 1)
            mlflow.log_param(
                "hitl_reason",
                "borderline" if verdict.total_score >= _HITL_LOWER_BOUND
                else "max_attempts_reached",
            )
            self._log.info(
                "Question routed to HITL queue",
                extra={
                    "hitl_queue_id": queue_id,
                    "total_score":   verdict.total_score,
                    "attempt":       attempt_number,
                },
            )
            return

        # FAIL + retry: just log — orchestrator handles the re-run
        mlflow.set_tag("review_status", "retry")
        mlflow.set_tag(
            "retry_target_agent",
            verdict.send_back_to_agent or "unknown",
        )
        self._log.info(
            "Question FAILED QA — retry routed to %s",
            verdict.send_back_to_agent,
            extra={
                "total_score": verdict.total_score,
                "attempt":     attempt_number,
                "fixes":       verdict.specific_fixes,
            },
        )

    # ------------------------------------------------------------------
    # Artifact helpers
    # ------------------------------------------------------------------

    def _log_json_artifact(
        self,
        data: Any,
        *,
        filename_prefix: str,
        artifact_path: str,
    ) -> None:
        payload = json.dumps(data, ensure_ascii=False, indent=2, default=str)
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            prefix=f"{filename_prefix}_",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            tmp.write(payload)
            tmp_path = tmp.name
        mlflow.log_artifact(tmp_path, artifact_path=artifact_path)
        Path(tmp_path).unlink(missing_ok=True)
