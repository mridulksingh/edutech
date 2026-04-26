"""
QuestionWriterAgent

Writes completely original exam question text using the QuestionBrief
(from Agent 1) and QuestionScaffold (from Agent 2) as its specification.

When called after an Agent 5 rejection it receives ``rejection_feedback``
and must address every listed issue without changing topic, marks, or
structure.

Pipeline
--------
1. Fetch 3–5 full real questions + mark-scheme summaries as style refs.
2. Fetch board-specific banned phrases / structural antipatterns.
3. Build a rich system + user prompt and call Claude claude-sonnet-4-20250514 at
   temperature 0.8 (creative writing).
4. Parse and validate the output:
   - Part count must match scaffold exactly.
   - Total marks: auto-correct ±1, raise if ∆ > 1.
   - Any part with diagram_needed=True must have a non-empty description.
5. Persist to ``generated_questions``.
6. Log to the parent MLflow run (nested child).

Generation attempts
-------------------
``generation_attempt`` is passed in by the orchestrator (1 on first call,
2 on a rejection-feedback retry).  If the caller passes attempt > 2 this
agent raises immediately — a human must intervene.  Separately, if JSON
parsing fails internally the agent retries the LLM call once with a
stricter prompt suffix before raising.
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

# Register all generative_agents ORM tables before any engine call.
from generative_agents.orm_models import (  # noqa: F401
    GeneratedQuestionORM,
    QuestionQualityRulesORM,
)
from generative_agents.base_agent import BaseAgent
from generative_agents.topic_intelligence_agent import QuestionBrief
from generative_agents.question_architect_agent import QuestionPart, QuestionScaffold
from src.database.models import Base, Exam, MarkingScheme, Question
from src.database.session import engine, get_session
from src.utils.logger import get_logger

Base.metadata.create_all(bind=engine)

logger = get_logger(__name__)

CLAUDE_MODEL: str = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")
MAX_GENERATION_ATTEMPTS: int = 2

# ---------------------------------------------------------------------------
# Default quality rules — used when no DB row exists for the board
# ---------------------------------------------------------------------------

_DEFAULT_QUALITY_RULES: Dict[str, Any] = {
    "phrases_to_avoid": [
        "clearly",
        "obviously",
        "simply",
        "just",
        "easily",
        "as you know",
        "it is well known",
        "note that",
        "trivially",
        "of course",
    ],
    "structural_antipatterns": [
        "Double-barrelled questions (two separate questions joined by 'and')",
        "Questions that require knowledge beyond the specification",
        "Leading questions that hint at the answer in the stem",
        "Ambiguous pronouns ('it', 'this', 'they') without a clear referent",
        "Questions that test recall only when AO2/AO3 marks are allocated",
        "Negative constructions ('Which of the following is NOT…') without bold/caps on NOT",
        "Vague quantity terms ('a large amount', 'significant') in calculation questions",
        "Copied or closely paraphrased sentences from style reference questions",
    ],
}

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class QuestionPartText(BaseModel):
    """The written text for one part of a multi-part question."""

    part_label: str = Field(description="Must match the scaffold label exactly, e.g. '(a)'")
    text: str = Field(min_length=5, description="The question text for this part")
    marks: int = Field(ge=1, le=20)
    diagram_needed: bool = False
    diagram_description: str = Field(
        default="",
        description="Required when diagram_needed=True; must be non-empty",
    )
    stimulus_text: Optional[str] = Field(
        default=None,
        description="Part-specific stimulus (table, data extract, etc.) if applicable",
    )

    @model_validator(mode="after")
    def _diagram_description_required(self) -> "QuestionPartText":
        if self.diagram_needed and not self.diagram_description.strip():
            raise ValueError(
                f"Part '{self.part_label}': diagram_needed=True but "
                "diagram_description is empty. A precise description is required."
            )
        return self


class GeneratedQuestion(BaseModel):
    """Complete original question text produced by QuestionWriterAgent."""

    question_stem: str = Field(
        min_length=5,
        description="The shared question stem / scenario (may be empty string if no stem)",
    )
    stimulus: Optional[str] = Field(
        default=None,
        description="Top-level stimulus text (passage, data table, etc.) shared by all parts",
    )
    parts: List[QuestionPartText] = Field(min_length=1)
    total_marks: int = Field(ge=1, le=25)
    board: str
    subject: str
    tier: Optional[str]
    topic: str
    subtopic: Optional[str]
    style_reference_ids: List[int] = Field(default_factory=list)
    generation_attempt: int = Field(ge=1)
    rejection_feedback_addressed: Optional[str] = Field(
        default=None,
        description="Brief description of how rejection feedback was resolved",
    )


# ---------------------------------------------------------------------------
# JSON schema injected into the prompt
# ---------------------------------------------------------------------------

_OUTPUT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "required": ["question_stem", "stimulus", "parts", "total_marks"],
    "properties": {
        "question_stem": {
            "type": "string",
            "description": (
                "Shared introductory text / scenario before the parts. "
                "Empty string if no stem is needed."
            ),
        },
        "stimulus": {
            "type": ["string", "null"],
            "description": "Top-level stimulus (table, passage, data). null if none.",
        },
        "parts": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["part_label", "text", "marks", "diagram_needed"],
                "properties": {
                    "part_label": {
                        "type": "string",
                        "description": "Must match the scaffold label exactly",
                    },
                    "text": {"type": "string", "minLength": 5},
                    "marks": {"type": "integer", "minimum": 1},
                    "diagram_needed": {"type": "boolean"},
                    "diagram_description": {
                        "type": "string",
                        "description": (
                            "Required when diagram_needed=true. "
                            "Use [DIAGRAM: precise description] inline in text too."
                        ),
                    },
                    "stimulus_text": {
                        "type": ["string", "null"],
                        "description": "Part-specific stimulus if needed",
                    },
                },
            },
        },
        "total_marks": {"type": "integer", "minimum": 1, "maximum": 25},
        "rejection_feedback_addressed": {
            "type": ["string", "null"],
            "description": (
                "When rewriting after rejection: one sentence summarising "
                "the specific changes made to address the feedback."
            ),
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


def _fetch_style_references(
    board: str,
    subject: str,
    tier: Optional[str],
    topic: str,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """
    Fetch up to ``limit`` full real questions with mark-scheme summaries.

    Ordered by exam year descending so the most recent style is prioritised.
    Falls back to the topic-level (category) if fewer than 3 rows exist.
    """
    with get_session() as session:
        base_q = (
            session.query(
                Question.questionid,
                Question.questiontext,
                Question.questiontextraw,
                Question.marks,
                Question.questionnumber,
                Question.subquestionnumber,
                Question.category,
                Question.subcategory,
                Question.difficultylevel,
                Exam.examyear,
                MarkingScheme.indicativecontent,
            )
            .join(Exam, Question.examid == Exam.examid)
            .outerjoin(MarkingScheme, MarkingScheme.questionid == Question.questionid)
            .filter(
                Exam.examboard == board,
                Exam.subject == subject,
                Question.is_placeholder.is_(False),
            )
        )
        if tier:
            base_q = base_q.filter(Exam.tier == tier)

        # Try exact topic first
        rows = (
            base_q.filter(Question.category == topic)
            .order_by(Exam.examyear.desc())
            .limit(limit)
            .all()
        )

        # Widen search if we have fewer than 3
        if len(rows) < 3:
            rows = (
                base_q.order_by(Exam.examyear.desc())
                .limit(limit)
                .all()
            )

    return [
        {
            "questionid":       row.questionid,
            "year":             row.examyear,
            "marks":            row.marks,
            "topic":            row.category,
            "subtopic":         row.subcategory,
            "difficulty":       row.difficultylevel,
            "question_text":    row.questiontext or row.questiontextraw or "",
            "mark_scheme_summary": row.indicativecontent or "",
        }
        for row in rows
    ]


def _fetch_quality_rules(
    board: str,
    subject: str,
) -> tuple[Dict[str, Any], bool]:
    """
    Return (quality_rules_dict, found_in_db).

    Priority: exact board+subject → board-only (subject IS NULL) → defaults.
    """
    with get_session() as session:
        row = (
            session.query(QuestionQualityRulesORM)
            .filter(
                QuestionQualityRulesORM.board == board,
                QuestionQualityRulesORM.subject == subject,
            )
            .first()
        )
        if row is None:
            row = (
                session.query(QuestionQualityRulesORM)
                .filter(
                    QuestionQualityRulesORM.board == board,
                    QuestionQualityRulesORM.subject.is_(None),
                )
                .first()
            )

    if row is None:
        return _DEFAULT_QUALITY_RULES, False

    return {
        "phrases_to_avoid":       row.phrases_to_avoid       or [],
        "structural_antipatterns": row.structural_antipatterns or [],
    }, True


# ---------------------------------------------------------------------------
# Prompt builders
# ---------------------------------------------------------------------------


def _build_system_prompt(brief: QuestionBrief) -> str:
    tier_str = f" at {brief.tier} tier" if brief.tier else ""
    return (
        f"You are an experienced question writer for {brief.board} {brief.subject}"
        f"{tier_str}. "
        f"You write completely original exam questions that have never appeared "
        f"in any past paper. Your questions are authentic to {brief.board} style "
        f"and unambiguous.\n\n"
        "Critical rules:\n"
        "- Output ONLY valid JSON. No preamble, no markdown.\n"
        "- Never copy or closely paraphrase the style reference questions\n"
        f"- Use {brief.board} command words exactly as listed in conventions\n"
        "- Mark diagram locations inline as: [DIAGRAM: precise description]\n"
        "  AND set diagram_needed=true with a matching diagram_description\n"
        "- Write in present tense\n"
        "- Never use the word 'clearly'\n"
        "- Every question must be answerable by a well-prepared student\n"
        "- The sum of part marks must equal total_marks exactly"
    )


def _build_user_prompt(
    brief: QuestionBrief,
    scaffold: QuestionScaffold,
    style_refs: List[Dict[str, Any]],
    quality_rules: Dict[str, Any],
    rejection_feedback: Optional[str],
) -> str:
    schema_json    = json.dumps(_OUTPUT_SCHEMA,         ensure_ascii=False, indent=2)
    brief_json     = json.dumps(brief.model_dump(mode="json"), ensure_ascii=False, indent=2)
    scaffold_json  = json.dumps(scaffold.model_dump(),  ensure_ascii=False, indent=2)
    rules_json     = json.dumps(quality_rules,          ensure_ascii=False, indent=2)
    refs_json      = json.dumps(style_refs,             ensure_ascii=False, indent=2)

    # Build board command-word summary from scaffold conventions_applied
    conventions_summary = (
        "\n".join(f"  - {c}" for c in scaffold.board_conventions_applied)
        if scaffold.board_conventions_applied
        else "  (see board conventions in style references)"
    )

    sections: list[str] = [
        f"## Board command word conventions you must follow:\n{conventions_summary}",
        (
            f"## Style reference questions — {len(style_refs)} example(s)\n"
            f"(match style and structural complexity; never copy content):\n"
            + refs_json
        ),
        f"## Phrases and patterns to avoid:\n{rules_json}",
        f"## Question brief:\n{brief_json}",
        f"## Question scaffold to follow exactly:\n{scaffold_json}",
    ]

    if rejection_feedback:
        sections.append(
            "## IMPORTANT — Previous attempt was rejected\n"
            "You MUST fix these specific issues:\n\n"
            f"{rejection_feedback}\n\n"
            "Do NOT change topic, total marks, number of parts, or part labels. "
            "Only fix the issues listed above. "
            "Set rejection_feedback_addressed to one sentence summarising your changes."
        )

    sections.append(
        f"## Write the complete original question as JSON matching this schema:\n"
        + schema_json
        + "\n\nReturn ONLY the JSON object."
    )

    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _validate_part_count(
    generated: GeneratedQuestion,
    scaffold: QuestionScaffold,
) -> None:
    if len(generated.parts) != len(scaffold.parts):
        raise ValueError(
            f"Part count mismatch: scaffold has {len(scaffold.parts)} parts "
            f"but generated question has {len(generated.parts)}. "
            f"Expected labels: "
            f"{[p.part_label for p in scaffold.parts]}. "
            f"Got labels: {[p.part_label for p in generated.parts]}."
        )


def _validate_and_fix_marks(
    generated: GeneratedQuestion,
    scaffold: QuestionScaffold,
) -> GeneratedQuestion:
    part_sum = sum(p.marks for p in generated.parts)
    delta = scaffold.total_marks - part_sum

    if delta == 0:
        return generated

    abs_delta = abs(delta)
    if abs_delta > 1:
        raise ValueError(
            f"Total marks mismatch is too large to auto-correct: "
            f"scaffold.total_marks={scaffold.total_marks}, "
            f"sum(part.marks)={part_sum} (delta={delta:+d}). "
            f"Human review required."
        )

    # Auto-correct ±1 by adjusting the largest part
    logger.warning(
        "Part marks sum (%d) vs scaffold.total_marks (%d); "
        "auto-correcting delta %+d on largest part",
        part_sum,
        scaffold.total_marks,
        delta,
    )
    max_idx = max(range(len(generated.parts)), key=lambda i: generated.parts[i].marks)
    new_parts = list(generated.parts)
    new_parts[max_idx] = new_parts[max_idx].model_copy(
        update={"marks": new_parts[max_idx].marks + delta}
    )
    return generated.model_copy(
        update={"parts": new_parts, "total_marks": scaffold.total_marks}
    )


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class QuestionWriterAgent(BaseAgent):
    """
    Writes original exam question text from a QuestionBrief + QuestionScaffold.

    Supports rejection-feedback rewrites by accepting optional
    ``rejection_feedback`` and ``generation_attempt`` parameters.
    """

    AGENT_NAME = "question_writer"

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
        scaffold: QuestionScaffold,
        generation_attempt: int = 1,
        rejection_feedback: Optional[str] = None,
        parent_run_id: Optional[str] = None,
        brief_id: Optional[int] = None,
        scaffold_id: Optional[int] = None,
    ) -> GeneratedQuestion:
        """
        Generate original question text.

        Parameters
        ----------
        brief:
            Output from TopicIntelligenceAgent.
        scaffold:
            Output from QuestionArchitectAgent.
        generation_attempt:
            1 for first call, 2 for a rejection-feedback rewrite.
            Raises immediately if > MAX_GENERATION_ATTEMPTS.
        rejection_feedback:
            Plain-text list of issues from Agent 5. Injected into the
            prompt when present.
        parent_run_id:
            MLflow parent run ID for nesting.
        brief_id / scaffold_id:
            DB primary keys for lineage tracking (optional).

        Returns
        -------
        GeneratedQuestion
            Validated, marks-corrected, persisted question text.
        """
        if generation_attempt > MAX_GENERATION_ATTEMPTS:
            raise ValueError(
                f"generation_attempt={generation_attempt} exceeds the maximum "
                f"of {MAX_GENERATION_ATTEMPTS}. Human review is required before "
                f"further generation for topic='{brief.topic}', board='{brief.board}'."
            )

        self._log.info(
            "QuestionWriterAgent starting",
            extra={
                "board": brief.board,
                "subject": brief.subject,
                "topic": brief.topic,
                "attempt": generation_attempt,
                "has_rejection_feedback": rejection_feedback is not None,
            },
        )

        with mlflow.start_run(
            run_name=(
                f"write_{brief.board}_{brief.subject}_"
                f"{brief.topic[:20]}_v{generation_attempt}"
            ),
            nested=parent_run_id is not None,
            tags={
                "agent": self.AGENT_NAME,
                "board": brief.board,
                "subject": brief.subject,
            },
        ) as run:
            run_id = run.info.run_id
            try:
                question = await self._pipeline(
                    brief=brief,
                    scaffold=scaffold,
                    generation_attempt=generation_attempt,
                    rejection_feedback=rejection_feedback,
                    run_id=run_id,
                    brief_id=brief_id,
                    scaffold_id=scaffold_id,
                )
            except Exception as exc:
                mlflow.set_tag("error", str(exc)[:250])
                mlflow.set_tag("status", "failed")
                raise

            mlflow.set_tag("status", "success")

        return question

    # ------------------------------------------------------------------
    # Internal pipeline
    # ------------------------------------------------------------------

    async def _pipeline(
        self,
        brief: QuestionBrief,
        scaffold: QuestionScaffold,
        generation_attempt: int,
        rejection_feedback: Optional[str],
        run_id: str,
        brief_id: Optional[int],
        scaffold_id: Optional[int],
    ) -> GeneratedQuestion:
        # ----------------------------------------------------------------
        # Step 1 — Fetch context from DB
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
                "%d style reference(s) found for board=%r subject=%r topic=%r "
                "(wanted 3–5); proceeding with fewer",
                ref_count,
                brief.board,
                brief.subject,
                brief.topic,
            )

        quality_rules, rules_in_db = _fetch_quality_rules(brief.board, brief.subject)
        if not rules_in_db:
            logger.warning(
                "No quality rules found for board=%r subject=%r; using defaults",
                brief.board,
                brief.subject,
            )
            mlflow.set_tag("quality_rules_source", "defaults")
        else:
            mlflow.set_tag("quality_rules_source", "database")

        # ----------------------------------------------------------------
        # Step 2 — Log rejection feedback artifact if present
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
        question = await self._call_llm(
            brief=brief,
            scaffold=scaffold,
            style_refs=style_refs,
            quality_rules=quality_rules,
            rejection_feedback=rejection_feedback,
            generation_attempt=generation_attempt,
            run_id=run_id,
        )

        # ----------------------------------------------------------------
        # Step 4 — Validate
        # ----------------------------------------------------------------
        _validate_part_count(question, scaffold)
        question = _validate_and_fix_marks(question, scaffold)

        # ----------------------------------------------------------------
        # Step 5 — MLflow params
        # ----------------------------------------------------------------
        has_diagram = any(p.diagram_needed for p in question.parts)
        has_stimulus = bool(question.stimulus) or any(
            p.stimulus_text for p in question.parts
        )

        mlflow.log_params(
            {
                "generation_attempt":       generation_attempt,
                "has_rejection_feedback":   rejection_feedback is not None,
                "num_style_references":     ref_count,
                "has_stimulus":             has_stimulus,
                "has_diagram":              has_diagram,
                "total_marks":              question.total_marks,
                "num_parts":                len(question.parts),
                "board":                    brief.board,
                "subject":                  brief.subject,
                "topic":                    brief.topic[:250],
            }
        )

        # ----------------------------------------------------------------
        # Step 6 — Log question artifact
        # ----------------------------------------------------------------
        self._log_json_artifact(
            question.model_dump(),
            filename_prefix=f"generated_question_v{generation_attempt}",
            artifact_path=f"generated_question_v{generation_attempt}.json",
        )

        # ----------------------------------------------------------------
        # Step 7 — Persist
        # ----------------------------------------------------------------
        self._persist(
            question=question,
            run_id=run_id,
            brief_id=brief_id,
            scaffold_id=scaffold_id,
            has_diagram=has_diagram,
            has_stimulus=has_stimulus,
        )

        self._log.info(
            "QuestionWriterAgent complete",
            extra={
                "total_marks": question.total_marks,
                "num_parts":   len(question.parts),
                "attempt":     generation_attempt,
                "run_id":      run_id,
            },
        )
        return question

    # ------------------------------------------------------------------
    # LLM call + JSON retry
    # ------------------------------------------------------------------

    async def _call_llm(
        self,
        brief: QuestionBrief,
        scaffold: QuestionScaffold,
        style_refs: List[Dict[str, Any]],
        quality_rules: Dict[str, Any],
        rejection_feedback: Optional[str],
        generation_attempt: int,
        run_id: str,
    ) -> GeneratedQuestion:
        system_prompt = _build_system_prompt(brief)
        user_prompt = _build_user_prompt(
            brief=brief,
            scaffold=scaffold,
            style_refs=style_refs,
            quality_rules=quality_rules,
            rejection_feedback=rejection_feedback,
        )

        raw_text, input_tokens, output_tokens = await self._invoke_claude(
            system_prompt, user_prompt, attempt=1
        )

        try:
            question = self._parse_question(
                raw_text=raw_text,
                brief=brief,
                scaffold=scaffold,
                generation_attempt=generation_attempt,
                rejection_feedback=rejection_feedback,
            )
        except Exception as first_err:
            self._log.warning(
                "LLM returned invalid question JSON on first attempt; retrying",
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
                question = self._parse_question(
                    raw_text=raw_text,
                    brief=brief,
                    scaffold=scaffold,
                    generation_attempt=generation_attempt,
                    rejection_feedback=rejection_feedback,
                )
            except Exception as second_err:
                mlflow.set_tag("error", f"JSON parse failed: {second_err}"[:250])
                raise RuntimeError(
                    f"LLM failed to return a valid GeneratedQuestion after 2 JSON "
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
                "temperature":  0.8,
                "max_tokens":   2000,
                "attempt":      generation_attempt,
            },
        )
        return question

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
                temperature=0.8,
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
    def _parse_question(
        raw_text: str,
        brief: QuestionBrief,
        scaffold: QuestionScaffold,
        generation_attempt: int,
        rejection_feedback: Optional[str],
    ) -> GeneratedQuestion:
        """
        Strip optional markdown fences, parse JSON, and build GeneratedQuestion.

        Raises json.JSONDecodeError or pydantic.ValidationError on failure.
        """
        stripped = raw_text.strip()
        if stripped.startswith("```"):
            stripped = "\n".join(
                line for line in stripped.splitlines()
                if not line.strip().startswith("```")
            ).strip()

        data: dict = json.loads(stripped)

        # Build QuestionPartText objects — Pydantic validates diagram rules
        parts = [QuestionPartText(**p) for p in data.get("parts", [])]

        return GeneratedQuestion(
            question_stem=data.get("question_stem", ""),
            stimulus=data.get("stimulus"),
            parts=parts,
            total_marks=data.get("total_marks", scaffold.total_marks),
            board=brief.board,
            subject=brief.subject,
            tier=brief.tier,
            topic=brief.topic,
            subtopic=brief.subtopic,
            style_reference_ids=[],     # populated by caller after DB fetch
            generation_attempt=generation_attempt,
            rejection_feedback_addressed=data.get("rejection_feedback_addressed"),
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
        question: GeneratedQuestion,
        run_id: str,
        brief_id: Optional[int],
        scaffold_id: Optional[int],
        has_diagram: bool,
        has_stimulus: bool,
    ) -> None:
        with get_session() as session:
            row = GeneratedQuestionORM(
                brief_id=brief_id,
                scaffold_id=scaffold_id,
                board=question.board,
                subject=question.subject,
                tier=question.tier,
                topic=question.topic,
                subtopic=question.subtopic,
                question_stem=question.question_stem,
                stimulus=question.stimulus,
                parts_json=[p.model_dump() for p in question.parts],
                total_marks=question.total_marks,
                generation_attempt=question.generation_attempt,
                has_diagram=int(has_diagram),
                has_stimulus=int(has_stimulus),
                style_reference_ids=question.style_reference_ids,
                rejection_feedback_addressed=question.rejection_feedback_addressed,
                mlflow_run_id=run_id,
                status="draft",
            )
            session.add(row)
        self._log.info(
            "GeneratedQuestion persisted",
            extra={"board": question.board, "topic": question.topic, "run_id": run_id},
        )
