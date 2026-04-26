
"""
QuestionArchitectAgent

Takes a QuestionBrief and designs the question architecture — structure,
parts, marks distribution, command words, stimulus type — without writing
any question text.

Pipeline
--------
1. Fetch board conventions from ``board_conventions`` (falls back to
   defaults if the row is missing).
2. Fetch up to 3 real questions from the bank as structural style references
   (never reproduced verbatim — used as few-shot style examples only).
3. Call Claude claude-sonnet-4-20250514 to produce a QuestionScaffold.
4. Validate that part marks sum to total_marks; auto-correct if not.
5. Persist the scaffold to ``question_scaffolds``.
6. Log params, metrics, and artifacts to the parent MLflow run.
"""
from __future__ import annotations

import json
import os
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

# Register all generative_agents ORM tables with Base.metadata
from generative_agents.orm_models import (  # noqa: F401
    BoardConventionsORM,
    QuestionScaffoldORM,
)
from generative_agents.base_agent import BaseAgent
from generative_agents.topic_intelligence_agent import QuestionBrief
from src.database.models import Base, Exam, Question
from src.database.session import engine, get_session
from src.utils.logger import get_logger

Base.metadata.create_all(bind=engine)

logger = get_logger(__name__)

CLAUDE_MODEL: str = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")

# ---------------------------------------------------------------------------
# Default board conventions — used when no DB row exists for the board
# ---------------------------------------------------------------------------

_DEFAULT_CONVENTIONS: Dict[str, Any] = {
    "command_word_rules": {
        "State":     {"marks_range": [1, 2],  "answer_type": "single_fact",       "ao_codes": ["AO1"]},
        "Describe":  {"marks_range": [2, 4],  "answer_type": "descriptive",       "ao_codes": ["AO1"]},
        "Explain":   {"marks_range": [2, 6],  "answer_type": "causal_reasoning",  "ao_codes": ["AO1", "AO2"]},
        "Calculate": {"marks_range": [2, 5],  "answer_type": "numerical",         "ao_codes": ["AO2"]},
        "Evaluate":  {"marks_range": [4, 9],  "answer_type": "extended_writing",  "ao_codes": ["AO2", "AO3"]},
        "Analyse":   {"marks_range": [3, 6],  "answer_type": "analytical",        "ao_codes": ["AO2", "AO3"]},
        "Suggest":   {"marks_range": [1, 3],  "answer_type": "application",       "ao_codes": ["AO2"]},
        "Compare":   {"marks_range": [2, 4],  "answer_type": "comparative",       "ao_codes": ["AO2", "AO3"]},
    },
    "mark_range_rules": {
        "min_marks": 1,
        "max_marks": 9,
        "typical_step": 1,
        "multi_part_threshold": 4,
    },
    "stimulus_types": ["graph", "table", "diagram", "data_set", "passage", "photograph", "none"],
    "formatting_rules": {
        "part_labelling": "(a), (b), (c)",
        "sub_part_labelling": "(i), (ii), (iii)",
        "answer_space_style": "lines",
    },
}

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class QuestionPart(BaseModel):
    part_label: str = Field(
        description="e.g. '(a)', '(b)(i)' — must follow board formatting rules"
    )
    marks: int = Field(ge=1, le=20)
    command_word: str = Field(description="e.g. 'Explain', 'Calculate', 'Evaluate'")
    focus: str = Field(description="The specific concept or skill this part tests")
    answer_type: str = Field(
        description="e.g. 'causal_reasoning', 'numerical', 'extended_writing'"
    )
    stimulus_required: bool = Field(
        default=False,
        description="True if this part requires a stimulus (graph, table, etc.)",
    )
    diagram_description: Optional[str] = Field(
        default=None,
        description="What should appear in the stimulus/diagram if stimulus_required=true",
    )


class QuestionScaffold(BaseModel):
    total_marks: int = Field(ge=1, le=25)
    parts: List[QuestionPart] = Field(min_length=1)
    requires_image: bool
    image_type: Optional[str] = Field(
        default=None,
        description="e.g. 'graph', 'diagram', 'table', 'photograph'",
    )
    image_description: Optional[str] = Field(
        default=None,
        description="Precise description of what the image should show",
    )
    board_conventions_applied: List[str] = Field(
        default_factory=list,
        description="Short strings documenting which conventions were followed",
    )
    stimulus_type: Optional[str] = Field(
        default=None,
        description="Top-level stimulus type for the whole question",
    )
    style_reference_ids: List[int] = Field(
        default_factory=list,
        description="questionid values of the style references consulted",
    )

    @model_validator(mode="after")
    def _image_consistency(self) -> "QuestionScaffold":
        if self.requires_image and not self.image_type:
            raise ValueError("image_type is required when requires_image=True")
        return self


# ---------------------------------------------------------------------------
# JSON schema passed to the LLM as the expected output format
# ---------------------------------------------------------------------------

_SCAFFOLD_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["total_marks", "parts", "requires_image",
                 "board_conventions_applied", "stimulus_type"],
    "properties": {
        "total_marks": {"type": "integer", "minimum": 1, "maximum": 25},
        "parts": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": [
                    "part_label", "marks", "command_word",
                    "focus", "answer_type", "stimulus_required",
                ],
                "properties": {
                    "part_label":         {"type": "string"},
                    "marks":              {"type": "integer", "minimum": 1},
                    "command_word":       {"type": "string"},
                    "focus":              {"type": "string"},
                    "answer_type":        {"type": "string"},
                    "stimulus_required":  {"type": "boolean"},
                    "diagram_description": {"type": "string"},
                },
            },
        },
        "requires_image":           {"type": "boolean"},
        "image_type":               {"type": ["string", "null"]},
        "image_description":        {"type": ["string", "null"]},
        "board_conventions_applied": {
            "type": "array",
            "items": {"type": "string"},
        },
        "stimulus_type": {"type": ["string", "null"]},
    },
}

_STRICT_RETRY_SUFFIX = (
    "\n\nCRITICAL: Your previous response was not valid JSON. "
    "Return ONLY the raw JSON object. No backticks, no markdown, "
    "no text outside the braces."
)

# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------


def _fetch_board_conventions(
    board: str,
    subject: str,
) -> tuple[Dict[str, Any], bool]:
    """
    Return (conventions_dict, found_in_db).

    Priority: exact board+subject match → board-only row → defaults.
    """
    with get_session() as session:
        # Exact match
        row = (
            session.query(BoardConventionsORM)
            .filter(
                BoardConventionsORM.board == board,
                BoardConventionsORM.subject == subject,
            )
            .first()
        )
        if row is None:
            # Board-wide fallback (subject IS NULL)
            row = (
                session.query(BoardConventionsORM)
                .filter(
                    BoardConventionsORM.board == board,
                    BoardConventionsORM.subject.is_(None),
                )
                .first()
            )

    if row is None:
        return _DEFAULT_CONVENTIONS, False

    return {
        "command_word_rules": row.command_word_rules or {},
        "mark_range_rules":   row.mark_range_rules   or {},
        "stimulus_types":     row.stimulus_types      or [],
        "formatting_rules":   row.formatting_rules    or {},
    }, True


def _fetch_style_references(
    board: str,
    subject: str,
    tier: Optional[str],
    topic: str,
    limit: int = 3,
) -> List[Dict[str, Any]]:
    """
    Return up to ``limit`` real questions from the bank as structural
    style examples.  These are passed to the LLM as few-shot references;
    question text is included so Claude can infer structural patterns, but
    the system prompt explicitly forbids reproducing content.
    """
    with get_session() as session:
        q = (
            session.query(
                Question.questionid,
                Question.questiontext,
                Question.marks,
                Question.questionnumber,
                Question.subquestionnumber,
                Question.category,
                Question.difficultylevel,
                Exam.examyear,
            )
            .join(Exam, Question.examid == Exam.examid)
            .filter(
                Exam.examboard == board,
                Exam.subject == subject,
                Question.category == topic,
                Question.is_placeholder.is_(False),
            )
        )
        if tier:
            q = q.filter(Exam.tier == tier)

        rows = (
            q.order_by(Exam.examyear.desc())
            .limit(limit)
            .all()
        )

    return [
        {
            "questionid":        row.questionid,
            "marks":             row.marks,
            "question_number":   row.questionnumber,
            "sub_question":      row.subquestionnumber,
            "topic":             row.category,
            "difficulty":        row.difficultylevel,
            "year":              row.examyear,
            "question_text":     row.questiontext,
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------


def _build_system_prompt(brief: QuestionBrief) -> str:
    tier_str = f" at {brief.tier} tier" if brief.tier else ""
    return (
        f"You are a senior examiner for {brief.board} with deep expertise in how "
        f"{brief.subject} questions are structured{tier_str}. "
        f"You understand {brief.board}-specific conventions precisely. "
        f"You design question architecture only — you do not write the question text. "
        f"Output ONLY valid JSON matching the schema provided. "
        f"No preamble, no markdown fences."
    )


def _build_user_prompt(
    brief: QuestionBrief,
    conventions: Dict[str, Any],
    style_refs: List[Dict[str, Any]],
) -> str:
    schema_json   = json.dumps(_SCAFFOLD_SCHEMA,  ensure_ascii=False, indent=2)
    conv_json     = json.dumps(conventions,        ensure_ascii=False, indent=2)
    refs_json     = json.dumps(style_refs,         ensure_ascii=False, indent=2)
    brief_json    = json.dumps(brief.model_dump(mode="json"), ensure_ascii=False, indent=2)

    refs_note = (
        f"({len(style_refs)} reference(s) available — "
        f"use for structural patterns only, never reproduce content)"
    )

    return "\n\n".join(
        [
            "## Board conventions you must follow:\n" + conv_json,
            f"## Style references {refs_note}:\n" + refs_json,
            "## Question brief to architect:\n" + brief_json,
            (
                "## Your task:\n"
                "Design the question architecture for the brief above. "
                "Distribute marks across parts so the total equals "
                f"`suggested_marks` ({brief.suggested_marks}). "
                "Assign command words that comply with the board conventions. "
                "Decide whether a stimulus is needed and describe it precisely. "
                "\n\nReturn ONLY a JSON object matching this schema:\n" + schema_json
            ),
        ]
    )


# ---------------------------------------------------------------------------
# Marks auto-correction
# ---------------------------------------------------------------------------


def _fix_marks(scaffold: QuestionScaffold) -> QuestionScaffold:
    """
    Ensure sum(part.marks) == scaffold.total_marks.

    When the LLM distributes marks incorrectly, the delta is absorbed by
    the largest part (most "flexible" candidate).  Raises ValueError if
    correction would make a part's marks <= 0.
    """
    part_sum = sum(p.marks for p in scaffold.parts)
    if part_sum == scaffold.total_marks:
        return scaffold

    delta = scaffold.total_marks - part_sum
    logger.warning(
        "Part marks sum (%d) != total_marks (%d); applying delta %+d to largest part",
        part_sum,
        scaffold.total_marks,
        delta,
    )

    # Identify the part to absorb the delta
    max_idx = max(range(len(scaffold.parts)), key=lambda i: scaffold.parts[i].marks)
    corrected_marks = scaffold.parts[max_idx].marks + delta
    if corrected_marks <= 0:
        raise ValueError(
            f"Marks auto-correction would reduce part "
            f"'{scaffold.parts[max_idx].part_label}' to {corrected_marks}. "
            f"Manual intervention required."
        )

    new_parts = list(scaffold.parts)
    new_parts[max_idx] = new_parts[max_idx].model_copy(
        update={"marks": corrected_marks}
    )
    return scaffold.model_copy(update={"parts": new_parts})


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class QuestionArchitectAgent(BaseAgent):
    """
    Designs the structural scaffold for an exam question from a QuestionBrief.

    Outputs a QuestionScaffold — parts, marks, command words, stimulus type —
    without writing any question text.
    """

    AGENT_NAME = "question_architect"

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
        brief: QuestionBrief,
        parent_run_id: Optional[str] = None,
    ) -> QuestionScaffold:
        """
        Produce a QuestionScaffold from a QuestionBrief.

        Parameters
        ----------
        brief:
            Output from TopicIntelligenceAgent.
        parent_run_id:
            MLflow parent run ID.  When supplied this run is nested under it.

        Returns
        -------
        QuestionScaffold
            Validated and marks-corrected scaffold, persisted to DB.
        """
        self._log.info(
            "QuestionArchitectAgent starting",
            extra={
                "board": brief.board,
                "subject": brief.subject,
                "topic": brief.topic,
                "suggested_marks": brief.suggested_marks,
            },
        )

        with mlflow.start_run(
            run_name=f"architect_{brief.board}_{brief.subject}_{brief.topic[:20]}",
            nested=parent_run_id is not None,
            tags={
                "agent": self.AGENT_NAME,
                "board": brief.board,
                "subject": brief.subject,
            },
        ) as run:
            run_id = run.info.run_id
            try:
                scaffold = await self._pipeline(brief, run_id)
            except Exception as exc:
                mlflow.set_tag("error", str(exc)[:250])
                mlflow.set_tag("status", "failed")
                raise

            mlflow.set_tag("status", "success")

        return scaffold

    # ------------------------------------------------------------------
    # Internal pipeline
    # ------------------------------------------------------------------

    async def _pipeline(
        self,
        brief: QuestionBrief,
        run_id: str,
    ) -> QuestionScaffold:
        # ----------------------------------------------------------------
        # Step 1 — Board conventions
        # ----------------------------------------------------------------
        conventions, found_in_db = _fetch_board_conventions(
            brief.board, brief.subject
        )
        if not found_in_db:
            logger.warning(
                "No board conventions found for board=%r subject=%r; "
                "using defaults",
                brief.board,
                brief.subject,
            )
            mlflow.set_tag("conventions_source", "defaults")
        else:
            mlflow.set_tag("conventions_source", "database")

        # ----------------------------------------------------------------
        # Step 2 — Style references
        # ----------------------------------------------------------------
        style_refs = _fetch_style_references(
            board=brief.board,
            subject=brief.subject,
            tier=brief.tier,
            topic=brief.topic,
        )
        ref_count = len(style_refs)
        if ref_count < 3:
            logger.warning(
                "Only %d style reference(s) found for board=%r subject=%r "
                "topic=%r (wanted 3); proceeding with fewer",
                ref_count,
                brief.board,
                brief.subject,
                brief.topic,
            )
            mlflow.set_tag("style_ref_count", str(ref_count))

        style_reference_ids = [r["questionid"] for r in style_refs]

        # ----------------------------------------------------------------
        # Step 3 — Log artifacts before the LLM call
        # ----------------------------------------------------------------
        self._log_json_artifact(
            conventions,
            filename_prefix="board_conventions",
            artifact_path="board_conventions.json",
        )

        # ----------------------------------------------------------------
        # Step 4 — LLM call
        # ----------------------------------------------------------------
        scaffold = await self._call_llm(brief, conventions, style_refs, run_id)

        # Attach style reference IDs (LLM doesn't know DB primary keys)
        scaffold = scaffold.model_copy(
            update={"style_reference_ids": style_reference_ids}
        )

        # ----------------------------------------------------------------
        # Step 5 — Validate + auto-correct marks
        # ----------------------------------------------------------------
        scaffold = _fix_marks(scaffold)

        # ----------------------------------------------------------------
        # Step 6 — MLflow params + scaffold artifact
        # ----------------------------------------------------------------
        mlflow.log_params(
            {
                "total_marks":    scaffold.total_marks,
                "num_parts":      len(scaffold.parts),
                "requires_image": scaffold.requires_image,
                "stimulus_type":  scaffold.stimulus_type or "none",
                "board":          brief.board,
                "subject":        brief.subject,
                "topic":          brief.topic[:250],
            }
        )

        self._log_json_artifact(
            scaffold.model_dump(),
            filename_prefix="question_scaffold",
            artifact_path="question_scaffold.json",
        )

        # ----------------------------------------------------------------
        # Step 7 — Persist to question_scaffolds
        # ----------------------------------------------------------------
        self._persist_scaffold(scaffold, brief, run_id)

        self._log.info(
            "QuestionArchitectAgent complete",
            extra={
                "total_marks":  scaffold.total_marks,
                "num_parts":    len(scaffold.parts),
                "stimulus":     scaffold.stimulus_type,
                "run_id":       run_id,
            },
        )
        return scaffold

    # ------------------------------------------------------------------
    # LLM call + retry
    # ------------------------------------------------------------------

    async def _call_llm(
        self,
        brief: QuestionBrief,
        conventions: Dict[str, Any],
        style_refs: List[Dict[str, Any]],
        run_id: str,
    ) -> QuestionScaffold:
        system_prompt = _build_system_prompt(brief)
        user_prompt   = _build_user_prompt(brief, conventions, style_refs)

        raw_text, input_tokens, output_tokens = await self._invoke_claude(
            system_prompt, user_prompt, attempt=1
        )

        try:
            scaffold = self._parse_scaffold(raw_text)
        except (json.JSONDecodeError, ValueError, Exception) as first_err:
            self._log.warning(
                "LLM returned invalid scaffold on first attempt; retrying",
                extra={"error": str(first_err)},
            )
            mlflow.set_tag("llm_retry", "true")

            retry_prompt = user_prompt + _STRICT_RETRY_SUFFIX
            raw_text, input_tokens_r, output_tokens_r = await self._invoke_claude(
                system_prompt, retry_prompt, attempt=2
            )
            input_tokens  += input_tokens_r
            output_tokens += output_tokens_r

            try:
                scaffold = self._parse_scaffold(raw_text)
            except Exception as second_err:
                mlflow.set_tag("error", f"JSON parse failed: {second_err}"[:250])
                raise RuntimeError(
                    f"LLM failed to return a valid QuestionScaffold after 2 attempts. "
                    f"Last error: {second_err}. Last response: {raw_text[:400]}"
                ) from second_err

        self._log_llm_call(
            run=mlflow.active_run(),  # type: ignore[arg-type]
            prompt=user_prompt,
            response=raw_text,
            model=CLAUDE_MODEL,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            extra_params={
                "temperature": 0.4,
                "max_tokens": 1000,
            },
        )
        return scaffold

    async def _invoke_claude(
        self,
        system_prompt: str,
        user_prompt: str,
        attempt: int,
    ) -> tuple[str, int, int]:
        try:
            response = await self._client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=1000,
                temperature=0.4,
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
    def _parse_scaffold(raw_text: str) -> QuestionScaffold:
        """
        Strip optional markdown fences and parse into QuestionScaffold.
        Raises on invalid JSON or Pydantic validation failure.
        """
        stripped = raw_text.strip()
        if stripped.startswith("```"):
            stripped = "\n".join(
                line for line in stripped.splitlines()
                if not line.strip().startswith("```")
            ).strip()

        data: dict = json.loads(stripped)
        return QuestionScaffold(**data)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _log_json_artifact(
        self,
        data: Any,
        *,
        filename_prefix: str,
        artifact_path: str,
    ) -> None:
        """Write ``data`` as a JSON file and log it as an MLflow artifact."""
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

    def _persist_scaffold(
        self,
        scaffold: QuestionScaffold,
        brief: QuestionBrief,
        run_id: str,
    ) -> None:
        with get_session() as session:
            row = QuestionScaffoldORM(
                board=brief.board,
                subject=brief.subject,
                tier=brief.tier,
                topic=brief.topic,
                total_marks=scaffold.total_marks,
                num_parts=len(scaffold.parts),
                requires_image=int(scaffold.requires_image),
                image_type=scaffold.image_type,
                image_description=scaffold.image_description,
                stimulus_type=scaffold.stimulus_type,
                parts_json=[p.model_dump() for p in scaffold.parts],
                board_conventions_applied=scaffold.board_conventions_applied,
                style_reference_ids=scaffold.style_reference_ids,
                mlflow_run_id=run_id,
            )
            session.add(row)
        self._log.info(
            "QuestionScaffold persisted",
            extra={"board": brief.board, "topic": brief.topic, "run_id": run_id},
        )
