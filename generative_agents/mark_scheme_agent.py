"""
MarkSchemeAgent

Generates a complete, examiner-ready mark scheme for a GeneratedQuestion.
Matches board-specific mark scheme formatting precisely.

Pipeline
--------
1. Fetch board mark scheme format rules (separator conventions, annotation
   rules, calculation format, level descriptor template).
2. Fetch 2–3 real mark schemes from the bank as style references.
3. Fetch topic-specific key terms, misconceptions, and acceptable
   alternative phrasings.
4. Call Claude claude-sonnet-4-20250514 at temperature 0.3 (precision task) to
   produce a GeneratedMarkScheme.
5. Validate:
   - total_marks == sum of all part_total_marks              → raise if not
   - extended writing (part ≥ 6 marks): is_levels_based      → raise if not
   - calculation parts: worked_solution populated             → raise if not
   - key terms present in output                             → log warning only
6. Persist to ``generated_mark_schemes``.
7. Log to parent MLflow run as a nested child.

Generation attempts
-------------------
generation_attempt is tracked externally. Attempts > MAX_GENERATION_ATTEMPTS
raises immediately so the orchestrator can route to human review. An
internal JSON retry fires once before propagating a parse failure.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import anthropic
import mlflow
from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv()

# Register all generative_agents ORM tables with Base.metadata before any
# engine call so create_all picks them up.
from generative_agents.orm_models import (  # noqa: F401
    BoardMarkschemeRulesORM,
    GeneratedMarkSchemeORM,
    TopicContentRulesORM,
)
from generative_agents.base_agent import BaseAgent
from generative_agents.topic_intelligence_agent import QuestionBrief
from generative_agents.question_writer_agent import GeneratedQuestion, QuestionPartText
from src.database.models import Answer, Base, Exam, MarkingScheme, MarkingSchemeLevel, Question
from src.database.session import engine, get_session
from src.utils.logger import get_logger

Base.metadata.create_all(bind=engine)

logger = get_logger(__name__)

CLAUDE_MODEL: str = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")
MAX_GENERATION_ATTEMPTS: int = 2
LEVELS_BASED_MARK_THRESHOLD: int = 6   # parts at or above this require level descriptors

# Calculation command words — parts whose text begins with one of these
# require a populated worked_solution field in the mark scheme.
_CALCULATION_COMMAND_WORDS: tuple[str, ...] = (
    "calculate",
    "determine",
    "find ",
    "work out",
    "show that",
    "estimate",
    "derive",
)

# ---------------------------------------------------------------------------
# Defaults — used when no DB row exists
# ---------------------------------------------------------------------------

_DEFAULT_MARKSCHEME_RULES: Dict[str, Any] = {
    "separator_conventions": {
        "point_separator": ";",
        "or_marker": "/",
        "allow_prefix": "Allow",
        "accept_prefix": "Accept",
        "reject_prefix": "Do not accept",
        "alternative_prefix": "OR",
    },
    "levels_descriptors_template": {
        "num_levels": 3,
        "label_format": "Level {n}",
        "marks_range_format": "{lo}–{hi} marks",
        "indicative_content_label": "Indicative content",
    },
    "annotation_rules": {
        "allow_format": "Allow {term} for {mark} mark",
        "accept_format": "Accept {alternative}",
        "reject_format": "Do not accept '{incorrect_term}'",
        "ecf_label": "Error carried forward",
    },
    "calculation_answer_format": {
        "show_working": True,
        "sig_figs": 3,
        "unit_penalty": True,
        "ecf_allowed": True,
        "worked_solution_required": True,
    },
}

_DEFAULT_TOPIC_CONTENT_RULES: Dict[str, Any] = {
    "key_terms_required": [],
    "common_misconceptions": [],
    "acceptable_alternative_phrasings": {},
}

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class MarkPoint(BaseModel):
    """A single scoreable point in a point-based mark scheme."""

    text: str = Field(min_length=3, description="The mark point text")
    marks_awarded: int = Field(ge=1, description="Marks credited for this point")
    accept: List[str] = Field(
        default_factory=list,
        description="Alternative phrasings that earn this mark",
    )
    reject: List[str] = Field(
        default_factory=list,
        description="Incorrect phrasings that must not earn this mark",
    )
    annotation: Optional[str] = Field(
        default=None,
        description="Examiner annotation e.g. 'Allow equivalent SI unit'",
    )


class LevelDescriptor(BaseModel):
    """One level in a levels-based extended-writing mark scheme."""

    level: int = Field(ge=1)
    marks_range: str = Field(description="e.g. '5–6 marks'")
    descriptor: str = Field(
        min_length=10,
        description="What a response at this level demonstrates",
    )


class MarkSchemePart(BaseModel):
    """Mark scheme for one question part."""

    part_label: str = Field(description="Must match the question part label e.g. '(a)'")
    part_total_marks: int = Field(
        ge=1,
        description="Total marks available for this part",
    )
    mark_points: List[MarkPoint] = Field(
        default_factory=list,
        description="Point-based mark scheme entries (empty for pure levels-based parts)",
    )
    is_levels_based: bool = Field(
        default=False,
        description="True for extended writing parts — must be True when part ≥ 6 marks",
    )
    level_descriptors: Optional[List[LevelDescriptor]] = Field(
        default=None,
        description="Required when is_levels_based=True",
    )
    worked_solution: Optional[str] = Field(
        default=None,
        description="Required for calculation parts; step-by-step solution",
    )
    examiner_notes: str = Field(
        default="",
        description="Additional guidance for examiners e.g. special cases",
    )

    @model_validator(mode="after")
    def _levels_consistency(self) -> "MarkSchemePart":
        if self.is_levels_based and not self.level_descriptors:
            raise ValueError(
                f"Part '{self.part_label}': is_levels_based=True but "
                "level_descriptors is empty or null."
            )
        return self


class GeneratedMarkScheme(BaseModel):
    """Complete mark scheme output from MarkSchemeAgent."""

    parts: List[MarkSchemePart] = Field(min_length=1)
    total_marks: int = Field(ge=1, le=25)
    board_format_applied: str = Field(
        description="Short description of the board format conventions used"
    )
    generation_attempt: int = Field(ge=1)


# ---------------------------------------------------------------------------
# JSON schema injected into the prompt
# ---------------------------------------------------------------------------

_OUTPUT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["parts", "total_marks", "board_format_applied"],
    "properties": {
        "total_marks": {"type": "integer", "minimum": 1, "maximum": 25},
        "board_format_applied": {
            "type": "string",
            "description": "One sentence: which board format conventions were applied",
        },
        "parts": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": [
                    "part_label", "part_total_marks",
                    "is_levels_based", "examiner_notes",
                ],
                "properties": {
                    "part_label": {"type": "string"},
                    "part_total_marks": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Total marks for this part only",
                    },
                    "mark_points": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["text", "marks_awarded"],
                            "properties": {
                                "text": {"type": "string"},
                                "marks_awarded": {"type": "integer", "minimum": 1},
                                "accept": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "Acceptable alternative phrasings",
                                },
                                "reject": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "Phrasings that must NOT earn marks",
                                },
                                "annotation": {"type": ["string", "null"]},
                            },
                        },
                    },
                    "is_levels_based": {
                        "type": "boolean",
                        "description": "Must be true for parts with ≥ 6 marks",
                    },
                    "level_descriptors": {
                        "type": ["array", "null"],
                        "description": "Required when is_levels_based=true",
                        "items": {
                            "type": "object",
                            "required": ["level", "marks_range", "descriptor"],
                            "properties": {
                                "level":       {"type": "integer", "minimum": 1},
                                "marks_range": {"type": "string"},
                                "descriptor":  {"type": "string", "minLength": 10},
                            },
                        },
                    },
                    "worked_solution": {
                        "type": ["string", "null"],
                        "description": (
                            "Required for calculation parts. "
                            "Full step-by-step solution with intermediate values."
                        ),
                    },
                    "examiner_notes": {
                        "type": "string",
                        "description": "Additional guidance e.g. special cases, ECF rules",
                    },
                },
            },
        },
    },
}

_STRICT_RETRY_SUFFIX = (
    "\n\nCRITICAL: Your previous response was not valid JSON. "
    "Return ONLY the raw JSON object — no backticks, no markdown, "
    "no text before the opening brace or after the closing brace."
)

# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------


def _fetch_markscheme_rules(
    board: str,
    subject: str,
) -> tuple[Dict[str, Any], bool]:
    """
    Return (markscheme_rules_dict, found_in_db).
    Priority: exact board+subject → board-only (subject IS NULL) → defaults.
    """
    with get_session() as session:
        row = (
            session.query(BoardMarkschemeRulesORM)
            .filter(
                BoardMarkschemeRulesORM.board == board,
                BoardMarkschemeRulesORM.subject == subject,
            )
            .first()
        )
        if row is None:
            row = (
                session.query(BoardMarkschemeRulesORM)
                .filter(
                    BoardMarkschemeRulesORM.board == board,
                    BoardMarkschemeRulesORM.subject.is_(None),
                )
                .first()
            )

    if row is None:
        return _DEFAULT_MARKSCHEME_RULES, False

    return {
        "separator_conventions":       row.separator_conventions       or {},
        "levels_descriptors_template": row.levels_descriptors_template or {},
        "annotation_rules":            row.annotation_rules            or {},
        "calculation_answer_format":   row.calculation_answer_format   or {},
    }, True


def _fetch_topic_content_rules(
    board: str,
    subject: str,
    topic: str,
) -> tuple[Dict[str, Any], bool]:
    """
    Return (topic_rules_dict, found_in_db).
    Falls back to defaults when the topic row is missing.
    """
    with get_session() as session:
        row = (
            session.query(TopicContentRulesORM)
            .filter(
                TopicContentRulesORM.board == board,
                TopicContentRulesORM.subject == subject,
                TopicContentRulesORM.topic == topic,
            )
            .first()
        )

    if row is None:
        return _DEFAULT_TOPIC_CONTENT_RULES, False

    return {
        "key_terms_required":              row.key_terms_required              or [],
        "common_misconceptions":           row.common_misconceptions           or [],
        "acceptable_alternative_phrasings": row.acceptable_alternative_phrasings or {},
    }, True


def _fetch_markscheme_references(
    board: str,
    subject: str,
    tier: Optional[str],
    topic: str,
    target_marks: int,
    limit: int = 3,
) -> List[Dict[str, Any]]:
    """
    Fetch up to ``limit`` real mark schemes ordered by year DESC then marks
    proximity to ``target_marks``.

    Returns structured dicts containing question text, indicative content,
    level descriptors, and answer points for each reference.
    """
    with get_session() as session:
        # Fetch candidate questions
        q = (
            session.query(
                Question.questionid,
                Question.questiontext,
                Question.marks,
                Question.category,
                Exam.examyear,
            )
            .join(Exam, Question.examid == Exam.examid)
            .filter(
                Exam.examboard == board,
                Exam.subject == subject,
                Question.is_placeholder.is_(False),
                MarkingScheme.questionid == Question.questionid,
            )
            .join(MarkingScheme, MarkingScheme.questionid == Question.questionid)
        )
        if tier:
            q = q.filter(Exam.tier == tier)

        # Prefer exact topic; fall back to any topic
        topic_rows = (
            q.filter(Question.category == topic)
            .order_by(Exam.examyear.desc())
            .limit(limit)
            .all()
        )
        if len(topic_rows) < limit:
            fallback_ids = {r.questionid for r in topic_rows}
            extra_rows = (
                q.filter(Question.questionid.notin_(fallback_ids))
                .order_by(Exam.examyear.desc())
                .limit(limit - len(topic_rows))
                .all()
            )
            all_rows = list(topic_rows) + list(extra_rows)
        else:
            all_rows = list(topic_rows)

        # Sort by marks proximity to target
        all_rows.sort(key=lambda r: abs((r.marks or 0) - target_marks))

        # Fetch full mark scheme detail for each candidate
        references: List[Dict[str, Any]] = []
        for row in all_rows[:limit]:
            ms = (
                session.query(MarkingScheme)
                .filter(MarkingScheme.questionid == row.questionid)
                .first()
            )
            if ms is None:
                continue

            levels = (
                session.query(MarkingSchemeLevel)
                .filter(MarkingSchemeLevel.markingschemeid == ms.markingschemeid)
                .order_by(MarkingSchemeLevel.level.asc())
                .all()
            )
            answers = (
                session.query(Answer)
                .filter(Answer.questionid == row.questionid)
                .all()
            )
            references.append(
                {
                    "questionid":          row.questionid,
                    "year":                row.examyear,
                    "marks":               row.marks,
                    "topic":               row.category,
                    "question_text":       row.questiontext or "",
                    "indicative_content":  ms.indicativecontent or "",
                    "level_descriptors": [
                        {
                            "level":       lvl.level,
                            "descriptor":  lvl.descriptor,
                            "marks_range": lvl.marksrange,
                        }
                        for lvl in levels
                    ],
                    "answer_points": [
                        {
                            "text":  ans.answertext,
                            "marks": ans.mark,
                            "ao":    ans.ao,
                        }
                        for ans in answers
                    ],
                }
            )

    return references


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------


def _build_system_prompt(
    brief: QuestionBrief,
    ms_rules: Dict[str, Any],
) -> str:
    tier_str = f" at {brief.tier} tier" if brief.tier else ""
    rules_inline = json.dumps(ms_rules, ensure_ascii=False, indent=2)
    return (
        f"You are a chief examiner writing mark schemes for "
        f"{brief.board} {brief.subject}{tier_str}. "
        "Mark schemes must be: unambiguous with one interpretation only, "
        "complete covering every valid answer, graduated for extended answers, "
        f"and formatted exactly to {brief.board} conventions.\n\n"
        f"{brief.board} formatting rules:\n{rules_inline}\n\n"
        "Output ONLY valid JSON matching the schema provided. "
        "No preamble, no markdown fences."
    )


def _build_user_prompt(
    brief: QuestionBrief,
    generated_question: GeneratedQuestion,
    ms_rules: Dict[str, Any],
    topic_rules: Dict[str, Any],
    ms_refs: List[Dict[str, Any]],
    rejection_feedback: Optional[str],
) -> str:
    schema_json   = json.dumps(_OUTPUT_SCHEMA,            ensure_ascii=False, indent=2)
    rules_json    = json.dumps(ms_rules,                  ensure_ascii=False, indent=2)
    topic_json    = json.dumps(topic_rules,               ensure_ascii=False, indent=2)
    refs_json     = json.dumps(ms_refs,                   ensure_ascii=False, indent=2)
    question_json = json.dumps(
        generated_question.model_dump(), ensure_ascii=False, indent=2
    )

    sections: List[str] = [
        f"## Mark scheme format conventions:\n{rules_json}",
        (
            f"## Real mark scheme examples — {len(ms_refs)} example(s)\n"
            "(match style and formatting exactly; never copy content):\n"
            + refs_json
        ),
        f"## Topic key terms and misconceptions:\n{topic_json}",
        f"## The question to mark scheme:\n{question_json}",
    ]

    if rejection_feedback:
        sections.append(
            "## IMPORTANT — Previous mark scheme was rejected\n"
            "Fix ONLY these specific issues (do not change structure or marks):\n\n"
            f"{rejection_feedback}"
        )

    sections.append(
        f"## Generate the complete mark scheme as JSON matching this schema:\n"
        + schema_json
        + "\n\nReturn ONLY the JSON object."
    )

    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _is_calculation_part(part_text: str) -> bool:
    """True if the part text begins with a calculation command word."""
    normalised = part_text.strip().lower()
    return any(normalised.startswith(cw) for cw in _CALCULATION_COMMAND_WORDS)


def _validate_total_marks(ms: GeneratedMarkScheme) -> None:
    """Raise if sum of part_total_marks does not equal ms.total_marks."""
    part_sum = sum(p.part_total_marks for p in ms.parts)
    if part_sum != ms.total_marks:
        raise ValueError(
            f"Mark scheme total_marks={ms.total_marks} but sum of "
            f"part_total_marks={part_sum}. "
            f"Parts: {[(p.part_label, p.part_total_marks) for p in ms.parts]}."
        )


def _validate_levels_based_enforcement(
    ms: GeneratedMarkScheme,
    question: GeneratedQuestion,
) -> None:
    """
    For every question part that carries ≥ LEVELS_BASED_MARK_THRESHOLD marks,
    the corresponding mark scheme part must use is_levels_based=True.
    """
    q_marks_by_label = {p.part_label: p.marks for p in question.parts}
    for ms_part in ms.parts:
        q_marks = q_marks_by_label.get(ms_part.part_label, ms_part.part_total_marks)
        if q_marks >= LEVELS_BASED_MARK_THRESHOLD and not ms_part.is_levels_based:
            raise ValueError(
                f"Part '{ms_part.part_label}' carries {q_marks} marks "
                f"(≥ {LEVELS_BASED_MARK_THRESHOLD}) and must use a "
                "levels-based mark scheme, but is_levels_based=False."
            )


def _validate_worked_solutions(
    ms: GeneratedMarkScheme,
    question: GeneratedQuestion,
) -> None:
    """
    For every question part whose text begins with a calculation command word,
    the mark scheme part must have a non-empty worked_solution.
    """
    q_text_by_label = {p.part_label: p.text for p in question.parts}
    for ms_part in ms.parts:
        q_text = q_text_by_label.get(ms_part.part_label, "")
        if _is_calculation_part(q_text):
            if not ms_part.worked_solution or not ms_part.worked_solution.strip():
                raise ValueError(
                    f"Part '{ms_part.part_label}' is a calculation question "
                    f"(text starts with a calculation command word) but "
                    "'worked_solution' is empty. A full step-by-step solution "
                    "is required."
                )


def _check_key_terms(
    ms: GeneratedMarkScheme,
    key_terms: List[str],
    run_id: str,
) -> List[str]:
    """
    Verify that required key terms appear somewhere in the mark scheme text.
    Returns the list of missing terms; logs a warning to MLflow for each.
    Missing terms are advisory only — they do not raise.
    """
    # Concatenate all text fields for a single search pass
    all_text = " ".join(
        " ".join([
            mp.text,
            " ".join(mp.accept),
            mp.annotation or "",
        ])
        for part in ms.parts
        for mp in part.mark_points
    ).lower()

    # Also include level descriptor text
    for part in ms.parts:
        if part.level_descriptors:
            for ld in part.level_descriptors:
                all_text += " " + ld.descriptor.lower()

    missing: List[str] = []
    for term in key_terms:
        if term.lower() not in all_text:
            missing.append(term)
            logger.warning(
                "Key term absent from mark scheme",
                extra={"term": term, "run_id": run_id},
            )

    if missing:
        mlflow.set_tag("missing_key_terms", json.dumps(missing)[:250])

    return missing


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class MarkSchemeAgent(BaseAgent):
    """
    Generates a board-authentic mark scheme for a GeneratedQuestion.

    All three validation rules are enforced before the output is accepted:
    marks total, levels-based enforcement, and worked solution requirement.
    Key term checks are advisory warnings only.
    """

    AGENT_NAME = "mark_scheme_writer"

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
        generated_question: GeneratedQuestion,
        brief: QuestionBrief,
        generation_attempt: int = 1,
        rejection_feedback: Optional[str] = None,
        parent_run_id: Optional[str] = None,
        generated_question_id: Optional[int] = None,
    ) -> GeneratedMarkScheme:
        """
        Generate and validate a mark scheme for ``generated_question``.

        Parameters
        ----------
        generated_question:
            Output from QuestionWriterAgent.
        brief:
            Output from TopicIntelligenceAgent (provides board/subject/tier/topic).
        generation_attempt:
            1 for first call, 2 for a rejection-feedback rewrite.
            Raises immediately when > MAX_GENERATION_ATTEMPTS.
        rejection_feedback:
            Issues from Agent 5 to address in the rewrite.
        parent_run_id:
            MLflow parent run ID for nesting.
        generated_question_id:
            DB primary key of the GeneratedQuestion row for lineage tracking.

        Returns
        -------
        GeneratedMarkScheme
            Validated, persisted mark scheme.
        """
        if generation_attempt > MAX_GENERATION_ATTEMPTS:
            raise ValueError(
                f"generation_attempt={generation_attempt} exceeds the maximum "
                f"of {MAX_GENERATION_ATTEMPTS}. Human review is required before "
                f"further mark scheme generation for topic='{brief.topic}', "
                f"board='{brief.board}'."
            )

        self._log.info(
            "MarkSchemeAgent starting",
            extra={
                "board":   brief.board,
                "subject": brief.subject,
                "topic":   brief.topic,
                "attempt": generation_attempt,
                "has_rejection_feedback": rejection_feedback is not None,
            },
        )

        with mlflow.start_run(
            run_name=(
                f"markscheme_{brief.board}_{brief.subject}_"
                f"{brief.topic[:20]}_v{generation_attempt}"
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
                ms = await self._pipeline(
                    generated_question=generated_question,
                    brief=brief,
                    generation_attempt=generation_attempt,
                    rejection_feedback=rejection_feedback,
                    run_id=run_id,
                    generated_question_id=generated_question_id,
                )
            except Exception as exc:
                mlflow.set_tag("error", str(exc)[:250])
                mlflow.set_tag("status", "failed")
                raise

            mlflow.set_tag("status", "success")

        return ms

    # ------------------------------------------------------------------
    # Internal pipeline
    # ------------------------------------------------------------------

    async def _pipeline(
        self,
        generated_question: GeneratedQuestion,
        brief: QuestionBrief,
        generation_attempt: int,
        rejection_feedback: Optional[str],
        run_id: str,
        generated_question_id: Optional[int],
    ) -> GeneratedMarkScheme:

        # ----------------------------------------------------------------
        # Step 1 — Fetch context from DB
        # ----------------------------------------------------------------
        ms_rules, rules_in_db = _fetch_markscheme_rules(
            brief.board, brief.subject
        )
        if not rules_in_db:
            logger.warning(
                "No mark scheme rules found for board=%r subject=%r; using defaults",
                brief.board, brief.subject,
            )
            mlflow.set_tag("ms_rules_source", "defaults")
        else:
            mlflow.set_tag("ms_rules_source", "database")

        topic_rules, topic_rules_in_db = _fetch_topic_content_rules(
            brief.board, brief.subject, brief.topic
        )
        if not topic_rules_in_db:
            logger.warning(
                "No topic content rules for board=%r subject=%r topic=%r",
                brief.board, brief.subject, brief.topic,
            )
            mlflow.set_tag("topic_rules_source", "defaults")
        else:
            mlflow.set_tag("topic_rules_source", "database")

        ms_refs = _fetch_markscheme_references(
            board=brief.board,
            subject=brief.subject,
            tier=brief.tier,
            topic=brief.topic,
            target_marks=generated_question.total_marks,
        )
        ref_count = len(ms_refs)
        if ref_count < 2:
            logger.warning(
                "%d mark scheme reference(s) found (wanted 2–3); "
                "proceeding with fewer",
                ref_count,
            )
        mlflow.set_tag("ms_ref_count", str(ref_count))

        # ----------------------------------------------------------------
        # Step 2 — Log rejection feedback artifact
        # ----------------------------------------------------------------
        if rejection_feedback:
            mlflow.log_param("rewrite_triggered", True)
            self._log_text_artifact(
                rejection_feedback,
                filename_prefix="rejection_feedback",
                artifact_path="rejection_feedback.txt",
            )

        # ----------------------------------------------------------------
        # Step 3 — LLM call
        # ----------------------------------------------------------------
        ms = await self._call_llm(
            brief=brief,
            generated_question=generated_question,
            ms_rules=ms_rules,
            topic_rules=topic_rules,
            ms_refs=ms_refs,
            rejection_feedback=rejection_feedback,
            generation_attempt=generation_attempt,
        )

        # ----------------------------------------------------------------
        # Step 4 — Validate (raises on hard failures)
        # ----------------------------------------------------------------
        _validate_total_marks(ms)
        _validate_levels_based_enforcement(ms, generated_question)
        _validate_worked_solutions(ms, generated_question)

        # Key-term check — advisory only
        key_terms: List[str] = topic_rules.get("key_terms_required", [])
        missing_key_terms = _check_key_terms(ms, key_terms, run_id)

        # ----------------------------------------------------------------
        # Step 5 — MLflow params
        # ----------------------------------------------------------------
        any_levels = any(p.is_levels_based for p in ms.parts)
        any_worked = any(
            p.worked_solution and p.worked_solution.strip()
            for p in ms.parts
        )
        total_mark_points = sum(len(p.mark_points) for p in ms.parts)

        mlflow.log_params(
            {
                "generation_attempt":    generation_attempt,
                "is_levels_based":       any_levels,
                "num_mark_points":       total_mark_points,
                "has_worked_solution":   any_worked,
                "num_parts":             len(ms.parts),
                "total_marks":           ms.total_marks,
                "has_rejection_feedback": rejection_feedback is not None,
                "board":                 brief.board,
                "subject":               brief.subject,
                "topic":                 brief.topic[:250],
            }
        )

        # ----------------------------------------------------------------
        # Step 6 — Log mark scheme artifact
        # ----------------------------------------------------------------
        self._log_json_artifact(
            ms.model_dump(),
            filename_prefix=f"mark_scheme_v{generation_attempt}",
            artifact_path=f"mark_scheme_v{generation_attempt}.json",
        )

        # ----------------------------------------------------------------
        # Step 7 — Persist
        # ----------------------------------------------------------------
        self._persist(
            ms=ms,
            brief=brief,
            run_id=run_id,
            generated_question_id=generated_question_id,
            has_worked_solution=any_worked,
            missing_key_terms=missing_key_terms,
        )

        self._log.info(
            "MarkSchemeAgent complete",
            extra={
                "total_marks":     ms.total_marks,
                "num_parts":       len(ms.parts),
                "is_levels_based": any_levels,
                "has_worked":      any_worked,
                "run_id":          run_id,
            },
        )
        return ms

    # ------------------------------------------------------------------
    # LLM call + JSON retry
    # ------------------------------------------------------------------

    async def _call_llm(
        self,
        brief: QuestionBrief,
        generated_question: GeneratedQuestion,
        ms_rules: Dict[str, Any],
        topic_rules: Dict[str, Any],
        ms_refs: List[Dict[str, Any]],
        rejection_feedback: Optional[str],
        generation_attempt: int,
    ) -> GeneratedMarkScheme:
        system_prompt = _build_system_prompt(brief, ms_rules)
        user_prompt = _build_user_prompt(
            brief=brief,
            generated_question=generated_question,
            ms_rules=ms_rules,
            topic_rules=topic_rules,
            ms_refs=ms_refs,
            rejection_feedback=rejection_feedback,
        )

        raw_text, input_tokens, output_tokens = await self._invoke_claude(
            system_prompt, user_prompt, attempt=1
        )

        try:
            ms = self._parse_mark_scheme(raw_text, generation_attempt)
        except Exception as first_err:
            self._log.warning(
                "LLM returned invalid mark scheme JSON on first attempt; retrying",
                extra={"error": str(first_err)},
            )
            mlflow.set_tag("llm_json_retry", "true")

            raw_text, input_r, output_r = await self._invoke_claude(
                system_prompt,
                user_prompt + _STRICT_RETRY_SUFFIX,
                attempt=2,
            )
            input_tokens  += input_r
            output_tokens += output_r

            try:
                ms = self._parse_mark_scheme(raw_text, generation_attempt)
            except Exception as second_err:
                mlflow.set_tag("error", f"JSON parse failed: {second_err}"[:250])
                raise RuntimeError(
                    f"LLM failed to return a valid GeneratedMarkScheme after "
                    f"2 JSON attempts. Last error: {second_err}. "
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
                "temperature": 0.3,
                "max_tokens":  2000,
                "attempt":     generation_attempt,
            },
        )
        return ms

    async def _invoke_claude(
        self,
        system_prompt: str,
        user_prompt: str,
        attempt: int,
    ) -> tuple[str, int, int]:
        try:
            response = await self._client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=2000,
                temperature=0.3,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}],
            )
        except anthropic.APIError as exc:
            raise RuntimeError(
                f"Claude API call failed (attempt {attempt}): {exc}"
            ) from exc

        raw_text = "".join(
            getattr(block, "text", "") for block in response.content
        ).strip()
        return raw_text, response.usage.input_tokens, response.usage.output_tokens

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_mark_scheme(
        raw_text: str,
        generation_attempt: int,
    ) -> GeneratedMarkScheme:
        """
        Strip optional markdown fences, parse JSON, build GeneratedMarkScheme.
        Raises json.JSONDecodeError or pydantic.ValidationError on failure.
        """
        stripped = raw_text.strip()
        if stripped.startswith("```"):
            stripped = "\n".join(
                line for line in stripped.splitlines()
                if not line.strip().startswith("```")
            ).strip()

        data: dict = json.loads(stripped)

        parts = [MarkSchemePart(**p) for p in data.get("parts", [])]
        return GeneratedMarkScheme(
            parts=parts,
            total_marks=data["total_marks"],
            board_format_applied=data.get("board_format_applied", ""),
            generation_attempt=generation_attempt,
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

    def _log_text_artifact(
        self,
        text: str,
        *,
        filename_prefix: str,
        artifact_path: str,
    ) -> None:
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".txt",
            prefix=f"{filename_prefix}_",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            tmp.write(text)
            tmp_path = tmp.name
        mlflow.log_artifact(tmp_path, artifact_path=artifact_path)
        Path(tmp_path).unlink(missing_ok=True)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _persist(
        self,
        ms: GeneratedMarkScheme,
        brief: QuestionBrief,
        run_id: str,
        generated_question_id: Optional[int],
        has_worked_solution: bool,
        missing_key_terms: List[str],
    ) -> None:
        any_levels = any(p.is_levels_based for p in ms.parts)
        with get_session() as session:
            row = GeneratedMarkSchemeORM(
                generated_question_id=generated_question_id,
                board=brief.board,
                subject=brief.subject,
                tier=brief.tier,
                topic=brief.topic,
                total_marks=ms.total_marks,
                board_format_applied=ms.board_format_applied,
                generation_attempt=ms.generation_attempt,
                is_levels_based=int(any_levels),
                has_worked_solution=int(has_worked_solution),
                parts_json=[p.model_dump() for p in ms.parts],
                missing_key_terms=missing_key_terms or None,
                mlflow_run_id=run_id,
                status="draft",
            )
            session.add(row)
        self._log.info(
            "GeneratedMarkScheme persisted",
            extra={
                "board":   brief.board,
                "topic":   brief.topic,
                "run_id":  run_id,
            },
        )
