"""
TopicIntelligenceAgent

Analyses the existing PostgreSQL question bank to identify which topics are
overdue for testing and generates a structured QuestionBrief via Claude.

Pipeline
--------
1. Query question frequency per topic (board / subject / tier).
2. Compute priority scores in pure Python.
3. Send the top-10 priority topics to Claude claude-sonnet-4-20250514.
4. Parse the response into a validated QuestionBrief.
5. Persist the brief to the ``question_briefs`` table.
6. Log the full run to the "question_generation_pipeline" MLflow experiment.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set

import anthropic
import mlflow
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from sqlalchemy import func, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv()

# Ensure the question_briefs ORM model registers with Base.metadata
# before any create_all / get_session call.
from generative_agents.orm_models import QuestionBriefORM  # noqa: F401
from generative_agents.base_agent import BaseAgent
from src.database.models import Exam, Question
from src.database.session import get_session, engine
from src.database.models import Base
from src.utils.logger import get_logger

logger = get_logger(__name__)

# Auto-create question_briefs table if it does not yet exist.
Base.metadata.create_all(bind=engine)

CLAUDE_MODEL: str = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-20250514")
MLFLOW_TRACKING_URI: str = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000")
MLFLOW_EXPERIMENT: str = "question_generation_pipeline"

mlflow.set_tracking_uri(MLFLOW_TRACKING_URI)
mlflow.set_experiment(MLFLOW_EXPERIMENT)

# ---------------------------------------------------------------------------
# Priority-scoring constants
# ---------------------------------------------------------------------------

YEARS_ABSENT_WEIGHT = 10
CORE_TOPIC_MULTIPLIER = 1.5
RECENT_TOPIC_PENALTY = 20   # applied when topic appeared within last 2 years
HIGH_DIFFICULTY_MIN_MARKS = 6

# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class TopicFrequency(BaseModel):
    topic: str
    subtopic: Optional[str]
    frequency: int = Field(ge=0, description="Total questions for this topic in the bank")
    last_appeared_year: Optional[int]
    years_absent: int = Field(ge=0)
    priority_score: float


class QuestionBrief(BaseModel):
    topic: str
    subtopic: Optional[str]
    priority_reason: str
    last_appeared: Optional[int]
    suggested_marks: int = Field(ge=1, le=25)
    difficulty: str = Field(description="'low', 'medium', or 'high'")
    command_word: str = Field(description="e.g. 'Explain', 'Evaluate', 'Calculate'")
    board: str
    subject: str
    tier: Optional[str]
    related_topics_to_avoid: List[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# ---------------------------------------------------------------------------
# Priority scoring (pure Python — no LLM)
# ---------------------------------------------------------------------------


def _compute_priority_score(
    years_absent: int,
    is_core: bool,
    last_appeared_year: Optional[int],
    current_year: int,
) -> float:
    score = years_absent * YEARS_ABSENT_WEIGHT

    if is_core:
        score *= CORE_TOPIC_MULTIPLIER

    recently_appeared = (
        last_appeared_year is not None
        and (current_year - last_appeared_year) <= 2
    )
    if recently_appeared:
        score -= RECENT_TOPIC_PENALTY

    return max(score, 0.0)


def _cap_difficulty(difficulty: str, suggested_marks: int) -> str:
    """Difficulty may only be 'high' when suggested_marks >= threshold."""
    if difficulty == "high" and suggested_marks < HIGH_DIFFICULTY_MIN_MARKS:
        return "medium"
    return difficulty


# ---------------------------------------------------------------------------
# Database queries
# ---------------------------------------------------------------------------


def _query_topic_frequencies(
    session: Session,
    board: str,
    subject: str,
    tier: Optional[str],
) -> List[dict]:
    """
    Return one row per (category, subcategory) combination for the
    given board / subject / tier, including total question count and
    the most recent exam year the topic appeared.

    Maps onto the actual schema:
      exams.examboard, exams.subject, exams.tier, exams.examyear
      questions.category, questions.subcategory
    """
    q = (
        session.query(
            Question.category.label("topic"),
            Question.subcategory.label("subtopic"),
            func.count(Question.questionid).label("frequency"),
            func.max(Exam.examyear).label("last_appeared_year"),
        )
        .join(Exam, Question.examid == Exam.examid)
        .filter(
            Exam.examboard == board,
            Exam.subject == subject,
            Question.is_placeholder.is_(False),
        )
    )

    if tier:
        q = q.filter(Exam.tier == tier)

    rows = (
        q.group_by(Question.category, Question.subcategory)
        .order_by(func.count(Question.questionid).desc())
        .all()
    )

    return [row._asdict() for row in rows]


def _query_recent_coverage(
    session: Session,
    board: str,
    subject: str,
    tier: Optional[str],
    current_year: int,
) -> Set[str]:
    """
    Return the set of topic names that appeared in the last 3 years.
    Used for the 'years_absent' calculation.
    """
    cutoff = current_year - 3
    q = (
        session.query(Question.category)
        .join(Exam, Question.examid == Exam.examid)
        .filter(
            Exam.examboard == board,
            Exam.subject == subject,
            Exam.examyear >= cutoff,
            Question.is_placeholder.is_(False),
        )
    )
    if tier:
        q = q.filter(Exam.tier == tier)

    return {row[0] for row in q.distinct().all() if row[0]}


# ---------------------------------------------------------------------------
# LLM prompt helpers
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = (
    "You are an expert exam analyst with 20 years of experience analysing "
    "GCSE and A-Level papers across all major UK exam boards. Your job is to "
    "select the highest priority topic from the data provided and produce a "
    "precise question brief. Output ONLY valid JSON matching the schema "
    "provided. No preamble, no markdown."
)

_BRIEF_SCHEMA = {
    "type": "object",
    "required": [
        "topic", "subtopic", "priority_reason", "last_appeared",
        "suggested_marks", "difficulty", "command_word",
        "related_topics_to_avoid",
    ],
    "properties": {
        "topic": {"type": "string"},
        "subtopic": {"type": ["string", "null"]},
        "priority_reason": {
            "type": "string",
            "description": "1–2 sentence explanation of why this topic is highest priority",
        },
        "last_appeared": {"type": ["integer", "null"]},
        "suggested_marks": {"type": "integer", "minimum": 1, "maximum": 25},
        "difficulty": {"type": "string", "enum": ["low", "medium", "high"]},
        "command_word": {
            "type": "string",
            "description": "e.g. Explain, Evaluate, Calculate, Describe, Assess",
        },
        "related_topics_to_avoid": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Topics already recently tested that overlap with this one",
        },
    },
}


def _build_user_prompt(
    top_topics: List[TopicFrequency],
    board: str,
    subject: str,
    tier: Optional[str],
) -> str:
    tier_str = f", Tier: {tier}" if tier else ""
    topics_json = json.dumps(
        [t.model_dump() for t in top_topics],
        ensure_ascii=False,
        indent=2,
    )
    schema_json = json.dumps(_BRIEF_SCHEMA, indent=2)

    return (
        f"Board: {board}, Subject: {subject}{tier_str}\n\n"
        f"The following are the top {len(top_topics)} highest-priority topics "
        f"that are overdue for testing, ranked by priority score (descending):\n\n"
        f"{topics_json}\n\n"
        f"Select the single best topic for a new exam question and return a "
        f"QuestionBrief matching this JSON schema exactly:\n\n"
        f"{schema_json}\n\n"
        f"Return ONLY the JSON object. No markdown, no explanation."
    )


_STRICT_RETRY_SUFFIX = (
    "\n\nCRITICAL: Your previous response was not valid JSON. "
    "Return ONLY a raw JSON object. No backticks, no markdown, no text outside the JSON."
)


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------


class TopicIntelligenceAgent(BaseAgent):
    """
    Analyses question-bank coverage and produces a QuestionBrief for the
    most overdue topic for a given board / subject / tier.
    """

    AGENT_NAME = "topic_intelligence"

    def __init__(self, core_topics: Optional[Set[str]] = None) -> None:
        """
        Parameters
        ----------
        core_topics:
            Optional set of topic names considered 'core' in the spec.
            When a topic matches, its priority score is multiplied by
            CORE_TOPIC_MULTIPLIER (1.5).  Pass ``None`` to disable the
            core-topic boost.
        """
        super().__init__()
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise EnvironmentError("ANTHROPIC_API_KEY environment variable is not set.")
        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._core_topics: Set[str] = core_topics or set()

    async def run(  # type: ignore[override]
        self,
        board: str,
        subject: str,
        tier: Optional[str] = None,
    ) -> QuestionBrief:
        """
        Full pipeline for one board / subject / tier combination.

        Returns
        -------
        QuestionBrief
            Validated Pydantic model for the highest-priority topic.
            The brief is also persisted to ``question_briefs``.

        Raises
        ------
        ValueError
            If no topics are found for the given combination.
        RuntimeError
            If the LLM fails to return valid JSON after one retry.
        """
        self._log.info(
            "TopicIntelligenceAgent starting",
            extra={"board": board, "subject": subject, "tier": tier},
        )

        with mlflow.start_run(
            run_name=f"topic_intelligence_{board}_{subject}",
            tags={
                "agent": self.AGENT_NAME,
                "board": board,
            },
        ) as run:
            run_id = run.info.run_id
            try:
                brief = await self._pipeline(
                    board=board,
                    subject=subject,
                    tier=tier,
                    run_id=run_id,
                )
            except Exception as exc:
                mlflow.set_tag("error", str(exc)[:250])
                mlflow.set_tag("status", "failed")
                raise

            mlflow.set_tag("status", "success")

        return brief

    # ------------------------------------------------------------------
    # Internal pipeline
    # ------------------------------------------------------------------

    async def _pipeline(
        self,
        board: str,
        subject: str,
        tier: Optional[str],
        run_id: str,
    ) -> QuestionBrief:
        current_year = datetime.now(timezone.utc).year

        # ----------------------------------------------------------------
        # Step 1 — Query the database
        # ----------------------------------------------------------------
        with get_session() as session:
            raw_rows = _query_topic_frequencies(session, board, subject, tier)
            recent_topics = _query_recent_coverage(
                session, board, subject, tier, current_year
            )

        if not raw_rows:
            raise ValueError(
                f"No topics found for board={board!r}, subject={subject!r}, "
                f"tier={tier!r}. Verify the database contains questions for "
                "this combination."
            )

        total_topics = len(raw_rows)
        self._log.info("Topics retrieved", extra={"total": total_topics})

        mlflow.log_params(
            {
                "board": board,
                "subject": subject,
                "tier": tier or "all",
                "total_topics_analysed": total_topics,
            }
        )

        # ----------------------------------------------------------------
        # Step 2 — Priority scoring (pure Python)
        # ----------------------------------------------------------------
        topic_frequencies: List[TopicFrequency] = []
        for row in raw_rows:
            topic_name: str = row["topic"] or ""
            last_year: Optional[int] = row["last_appeared_year"]
            years_absent = (
                (current_year - last_year) if last_year else current_year - 2000
            )
            is_core = topic_name.lower() in {t.lower() for t in self._core_topics}
            score = _compute_priority_score(
                years_absent=years_absent,
                is_core=is_core,
                last_appeared_year=last_year,
                current_year=current_year,
            )
            topic_frequencies.append(
                TopicFrequency(
                    topic=topic_name,
                    subtopic=row.get("subtopic"),
                    frequency=int(row["frequency"]),
                    last_appeared_year=last_year,
                    years_absent=years_absent,
                    priority_score=score,
                )
            )

        # Sort descending by priority score
        topic_frequencies.sort(key=lambda t: t.priority_score, reverse=True)
        top_10 = topic_frequencies[:10]

        top_score = top_10[0].priority_score if top_10 else 0.0
        top_years_absent = top_10[0].years_absent if top_10 else 0

        mlflow.log_metrics(
            {
                "top_priority_score": top_score,
                "years_absent_for_selected_topic": float(top_years_absent),
            }
        )

        # ----------------------------------------------------------------
        # Step 3 — Write topic_analysis.json artifact
        # ----------------------------------------------------------------
        analysis_payload = json.dumps(
            [t.model_dump() for t in topic_frequencies],
            ensure_ascii=False,
            indent=2,
        )
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            prefix="topic_analysis_",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            tmp.write(analysis_payload)
            tmp_path = tmp.name

        mlflow.log_artifact(tmp_path, artifact_path="topic_analysis.json")
        Path(tmp_path).unlink(missing_ok=True)

        # ----------------------------------------------------------------
        # Step 4 — LLM call to generate QuestionBrief
        # ----------------------------------------------------------------
        brief = await self._call_llm(
            top_topics=top_10,
            board=board,
            subject=subject,
            tier=tier,
            run_id=run_id,
        )

        # Enforce difficulty cap
        brief = brief.model_copy(
            update={
                "difficulty": _cap_difficulty(brief.difficulty, brief.suggested_marks),
                "board": board,
                "subject": subject,
                "tier": tier,
            }
        )

        # ----------------------------------------------------------------
        # Step 5 — Persist to question_briefs
        # ----------------------------------------------------------------
        with get_session() as session:
            orm_row = QuestionBriefORM(
                topic=brief.topic,
                subtopic=brief.subtopic,
                priority_reason=brief.priority_reason,
                last_appeared=brief.last_appeared,
                suggested_marks=brief.suggested_marks,
                difficulty=brief.difficulty,
                command_word=brief.command_word,
                board=brief.board,
                subject=brief.subject,
                tier=brief.tier,
                related_topics_to_avoid=brief.related_topics_to_avoid,
                created_at=brief.created_at,
                mlflow_run_id=run_id,
            )
            session.add(orm_row)

        self._log.info(
            "QuestionBrief persisted",
            extra={"topic": brief.topic, "board": board, "run_id": run_id},
        )
        return brief

    # ------------------------------------------------------------------
    # LLM call with one-retry on bad JSON
    # ------------------------------------------------------------------

    async def _call_llm(
        self,
        top_topics: List[TopicFrequency],
        board: str,
        subject: str,
        tier: Optional[str],
        run_id: str,
    ) -> QuestionBrief:
        user_prompt = _build_user_prompt(top_topics, board, subject, tier)

        raw_text, input_tokens, output_tokens = await self._invoke_claude(
            user_prompt, attempt=1
        )

        try:
            brief = self._parse_brief(raw_text, board, subject, tier)
        except (json.JSONDecodeError, ValueError) as first_err:
            self._log.warning(
                "LLM returned invalid JSON on first attempt; retrying",
                extra={"error": str(first_err)},
            )
            mlflow.set_tag("llm_retry", "true")

            retry_prompt = user_prompt + _STRICT_RETRY_SUFFIX
            raw_text, input_tokens_r, output_tokens_r = await self._invoke_claude(
                retry_prompt, attempt=2
            )
            input_tokens += input_tokens_r
            output_tokens += output_tokens_r

            try:
                brief = self._parse_brief(raw_text, board, subject, tier)
            except (json.JSONDecodeError, ValueError) as second_err:
                mlflow.set_tag("error", f"LLM JSON parse failed: {second_err}"[:250])
                raise RuntimeError(
                    f"LLM failed to return valid JSON after 2 attempts. "
                    f"Last error: {second_err}. Last response: {raw_text[:300]}"
                ) from second_err

        self._log_llm_call(
            run=mlflow.active_run(),  # type: ignore[arg-type]
            prompt=user_prompt,
            response=raw_text,
            model=CLAUDE_MODEL,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        return brief

    async def _invoke_claude(
        self, user_prompt: str, attempt: int
    ) -> tuple[str, int, int]:
        """
        Make a single Claude API call.  Returns (raw_text, input_tokens, output_tokens).
        """
        try:
            response = await self._client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=1000,
                temperature=0.3,
                system=_SYSTEM_PROMPT,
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

    @staticmethod
    def _parse_brief(
        raw_text: str,
        board: str,
        subject: str,
        tier: Optional[str],
    ) -> QuestionBrief:
        """
        Strip optional markdown fences and parse the JSON into a QuestionBrief.
        Raises json.JSONDecodeError or pydantic.ValidationError on failure.
        """
        # Strip ```json ... ``` fences if the model added them despite instructions
        stripped = raw_text.strip()
        if stripped.startswith("```"):
            lines = stripped.splitlines()
            # Remove opening fence line and closing fence line
            inner = "\n".join(
                line for line in lines
                if not line.strip().startswith("```")
            )
            stripped = inner.strip()

        data: dict = json.loads(stripped)
        return QuestionBrief(
            board=board,
            subject=subject,
            tier=tier,
            **data,
        )
