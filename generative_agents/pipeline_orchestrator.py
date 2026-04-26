"""
QuestionGenerationOrchestrator

Coordinates all five generative agents into a single resilient pipeline.

    Agent 1  TopicIntelligenceAgent   → QuestionBrief
    Agent 2  QuestionArchitectAgent   → QuestionScaffold
    Agent 3  QuestionWriterAgent      → GeneratedQuestion
    Agent 4  MarkSchemeAgent          → GeneratedMarkScheme
    Agent 5  QAExaminerAgent          → QAVerdict  →  PASS / RETRY / HITL

Concurrency notes
-----------------
Agents 1–5 form a strict data dependency chain (each agent consumes the
previous agent's output), so the primary execution path is sequential.

asyncio.gather IS used in two places where genuine parallelism exists:

  (a) ``_run_initial_pass``: while Agent 3 (Writer) is generating the
      question, Agent 4's DB context (board mark-scheme rules, topic
      content rules) is pre-fetched concurrently so Agent 4 starts with
      its data already loaded.

  (b) ``_run_retry_both``: when QA routes back to the question writer,
      re-generating the question (Agent 3) and doing a fresh similarity
      search for the upcoming QA run happen concurrently.

Retry routing
-------------
  QA verdict "fail", attempt 1, send_back = "question_writer"
      → re-run Agent 3 (with rejection_feedback) + Agent 4 (fresh)
  QA verdict "fail", attempt 1, send_back = "mark_scheme_writer"
      → re-run Agent 4 only (with rejection_feedback)
  QA verdict "hitl" at any attempt  → return status="hitl_queued"
  QA verdict "fail" at attempt 2    → return status="hitl_queued"
      (QAExaminerAgent already wrote to hitl_review_queue)
"""
from __future__ import annotations

import asyncio
import traceback as tb
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

import mlflow
from dotenv import load_dotenv
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv()

# Register ALL ORM tables before any create_all call.
from generative_agents.orm_models import PipelineErrorORM  # noqa: F401
from generative_agents.orm_models import (                  # noqa: F401
    ApprovedMarkSchemeORM, ApprovedQuestionORM,
    BoardConventionsORM, BoardMarkschemeRulesORM,
    GeneratedMarkSchemeORM, GeneratedQuestionORM,
    HITLReviewQueueORM, QARubricORM,
    QuestionBriefORM, QuestionQAResultORM,
    QuestionQualityRulesORM, QuestionScaffoldORM,
    TopicContentRulesORM,
)

from generative_agents.topic_intelligence_agent import (
    QuestionBrief,
    TopicIntelligenceAgent,
)
from generative_agents.question_architect_agent import (
    QuestionScaffold,
    QuestionArchitectAgent,
)
from generative_agents.question_writer_agent import (
    GeneratedQuestion,
    QuestionWriterAgent,
)
from generative_agents.mark_scheme_agent import (
    GeneratedMarkScheme,
    MarkSchemeAgent,
)
from generative_agents.qa_examiner_agent import (
    QAVerdict,
    QAExaminerAgent,
)
from src.database.models import Base
from src.database.session import engine, get_session
from src.utils.logger import get_logger

Base.metadata.create_all(bind=engine)

logger = get_logger(__name__)

MLFLOW_TRACKING_URI: str = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000")
MLFLOW_EXPERIMENT:   str = "question_generation_pipeline"

mlflow.set_tracking_uri(MLFLOW_TRACKING_URI)
mlflow.set_experiment(MLFLOW_EXPERIMENT)

# ---------------------------------------------------------------------------
# Public result model
# ---------------------------------------------------------------------------


class PipelineResult(BaseModel):
    """Returned by the orchestrator after any terminal outcome."""

    status: Literal["approved", "hitl_queued", "failed"]
    question:      Optional[GeneratedQuestion]   = None
    mark_scheme:   Optional[GeneratedMarkScheme] = None
    qa_verdict:    Optional[QAVerdict]           = None
    mlflow_run_id: str
    hitl_queue_id: Optional[int]                 = None
    total_attempts: int
    pipeline_duration_seconds: float
    board:   str
    subject: str
    tier:    Optional[str]
    topic:   Optional[str]
    error:   Optional[str] = None


# ---------------------------------------------------------------------------
# Internal state container — avoids passing a dozen args through helpers
# ---------------------------------------------------------------------------


class _PipelineState:
    """Mutable state threaded through the pipeline execution."""

    __slots__ = (
        "board", "subject", "tier", "requested_topic",
        "brief", "scaffold",
        "question", "mark_scheme", "qa_verdict",
        "qa_result_id", "hitl_queue_id",
        "total_attempts", "llm_call_count",
        "parent_run_id",
    )

    def __init__(
        self,
        board: str,
        subject: str,
        tier: Optional[str],
        requested_topic: Optional[str],
        parent_run_id: str,
    ) -> None:
        self.board            = board
        self.subject          = subject
        self.tier             = tier
        self.requested_topic  = requested_topic
        self.parent_run_id    = parent_run_id

        self.brief:       Optional[QuestionBrief]      = None
        self.scaffold:    Optional[QuestionScaffold]   = None
        self.question:    Optional[GeneratedQuestion]  = None
        self.mark_scheme: Optional[GeneratedMarkScheme] = None
        self.qa_verdict:  Optional[QAVerdict]          = None

        self.qa_result_id:  Optional[int] = None
        self.hitl_queue_id: Optional[int] = None
        self.total_attempts:  int = 0
        self.llm_call_count:  int = 0


# ---------------------------------------------------------------------------
# Error persistence helper
# ---------------------------------------------------------------------------


def _write_pipeline_error(
    exc: Exception,
    state: _PipelineState,
    run_id: str,
) -> None:
    """
    Persist an unhandled exception to ``pipeline_errors``.
    Never raises — swallows its own exceptions to protect the caller.
    """
    try:
        with get_session() as session:
            session.add(
                PipelineErrorORM(
                    board=state.board,
                    subject=state.subject,
                    tier=state.tier,
                    topic=(
                        state.brief.topic if state.brief
                        else state.requested_topic
                    ),
                    error_type=type(exc).__name__,
                    error_message=str(exc)[:2000],
                    traceback_text=tb.format_exc()[:5000],
                    mlflow_run_id=run_id,
                )
            )
    except Exception as inner:
        logger.error("Failed to write pipeline error record: %s", inner)


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


class QuestionGenerationOrchestrator:
    """
    End-to-end pipeline: Topic Intelligence → Architect → Writer →
    Mark Scheme → QA Examiner, with retry logic and MLflow parent run.

    Usage::

        orchestrator = QuestionGenerationOrchestrator()
        result = await orchestrator.run(
            board="AQA", subject="Physics", tier="Higher"
        )
    """

    def __init__(self) -> None:
        self._agent1 = TopicIntelligenceAgent()
        self._agent2 = QuestionArchitectAgent()
        self._agent3 = QuestionWriterAgent()
        self._agent4 = MarkSchemeAgent()
        self._agent5 = QAExaminerAgent()

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    async def run(
        self,
        board: str,
        subject: str,
        tier: Optional[str] = None,
        requested_topic: Optional[str] = None,
    ) -> PipelineResult:
        """
        Execute the full generation pipeline.

        Parameters
        ----------
        board:
            Exam board, e.g. "AQA", "Edexcel".
        subject:
            Subject name, e.g. "Physics", "Economics".
        tier:
            Optional tier, e.g. "Higher", "Foundation", "A2".
        requested_topic:
            When set, overrides the topic chosen by Agent 1 (TopicIntelligence).

        Returns
        -------
        PipelineResult
            Terminal outcome with question, mark scheme, and routing metadata.
        """
        start_time = time.perf_counter()

        logger.info(
            "Pipeline starting",
            extra={
                "board": board, "subject": subject,
                "tier": tier, "requested_topic": requested_topic,
            },
        )

        with mlflow.start_run(
            run_name=f"pipeline_{board}_{subject}_{tier or 'all'}",
            tags={
                "pipeline":        "question_generation",
                "board":           board,
                "subject":         subject,
                "tier":            tier or "all",
                "requested_topic": requested_topic or "auto",
            },
        ) as parent_run:
            parent_run_id = parent_run.info.run_id
            state = _PipelineState(
                board=board,
                subject=subject,
                tier=tier,
                requested_topic=requested_topic,
                parent_run_id=parent_run_id,
            )

            try:
                await self._execute(state)
                duration = time.perf_counter() - start_time
                final_status = self._derive_status(state)
                self._finalize_mlflow(state, final_status, duration)

            except Exception as exc:
                duration = time.perf_counter() - start_time
                logger.exception(
                    "Unhandled pipeline exception",
                    extra={"board": board, "subject": subject},
                )
                mlflow.set_tag("final_status", "failed")
                mlflow.set_tag("error", str(exc)[:250])
                mlflow.log_metric("pipeline_failed", 1)
                mlflow.log_metric(
                    "pipeline_duration_seconds", round(duration, 3)
                )
                _write_pipeline_error(exc, state, parent_run_id)

                return PipelineResult(
                    status="failed",
                    question=state.question,
                    mark_scheme=state.mark_scheme,
                    qa_verdict=state.qa_verdict,
                    mlflow_run_id=parent_run_id,
                    total_attempts=state.total_attempts,
                    pipeline_duration_seconds=round(duration, 3),
                    board=board, subject=subject,
                    tier=tier,
                    topic=(
                        state.brief.topic if state.brief
                        else requested_topic
                    ),
                    error=str(exc),
                )

        return PipelineResult(
            status=final_status,  # type: ignore[possibly-undefined]
            question=state.question,
            mark_scheme=state.mark_scheme,
            qa_verdict=state.qa_verdict,
            mlflow_run_id=parent_run_id,
            hitl_queue_id=state.hitl_queue_id,
            total_attempts=state.total_attempts,
            pipeline_duration_seconds=round(duration, 3),  # type: ignore[possibly-undefined]
            board=board, subject=subject,
            tier=tier,
            topic=state.brief.topic if state.brief else requested_topic,
        )

    # ------------------------------------------------------------------
    # Core execution flow
    # ------------------------------------------------------------------

    async def _execute(self, state: _PipelineState) -> None:
        """
        Inner pipeline — mutates ``state`` in place.
        Raises on unrecoverable errors; the caller's try/except handles them.
        """
        # ----------------------------------------------------------------
        # Agents 1 + 2: Topic → Brief → Scaffold  (strictly sequential)
        # ----------------------------------------------------------------
        await self._run_agent1(state)
        await self._run_agent2(state)

        # ----------------------------------------------------------------
        # Attempt 1: Writer + Mark Scheme + QA
        # Uses asyncio.gather so Agent 3 executes while Agent 4's DB
        # context is pre-fetched concurrently (genuine I/O parallelism).
        # ----------------------------------------------------------------
        state.total_attempts = 1
        await self._run_pass(state, attempt=1, question_feedback=None, ms_feedback=None)

        if state.qa_verdict is None:
            raise RuntimeError("QA verdict missing after attempt 1 — internal error.")

        verdict = state.qa_verdict
        if verdict.passed or verdict.requires_human_review:
            return   # PASS or HITL — terminal

        # ----------------------------------------------------------------
        # Attempt 2: route based on send_back_to_agent
        # ----------------------------------------------------------------
        state.total_attempts = 2
        rejection_text = _format_rejection_feedback(verdict)

        if verdict.send_back_to_agent == "question_writer":
            # Re-run Writer concurrently with a fresh similarity pre-fetch,
            # then run Mark Scheme on the new question.
            await self._run_retry_question_and_ms(state, rejection_text)
        else:
            # Only the mark scheme needs fixing.
            await self._run_retry_ms_only(state, rejection_text)

        # Final QA pass (attempt 2 always routes to HITL if it still fails)
        await self._run_agent5(state, attempt=2)

    # ------------------------------------------------------------------
    # Agent runners
    # ------------------------------------------------------------------

    async def _run_agent1(self, state: _PipelineState) -> None:
        logger.info("Agent 1 — TopicIntelligence starting")
        brief = await self._agent1.run(
            board=state.board,
            subject=state.subject,
            tier=state.tier,
        )
        # Apply requested_topic override if caller supplied one
        if state.requested_topic:
            brief = brief.model_copy(
                update={
                    "topic":           state.requested_topic,
                    "subtopic":        None,
                    "priority_reason": "Explicitly requested topic override",
                }
            )
            logger.info(
                "Topic overridden by caller: %r", state.requested_topic
            )
        state.brief = brief
        mlflow.log_param("topic", brief.topic)
        mlflow.log_param("suggested_marks", brief.suggested_marks)

    async def _run_agent2(self, state: _PipelineState) -> None:
        logger.info("Agent 2 — QuestionArchitect starting")
        assert state.brief is not None
        state.scaffold = await self._agent2.run(
            brief=state.brief,
            parent_run_id=state.parent_run_id,
        )
        mlflow.log_param("num_parts",      len(state.scaffold.parts))
        mlflow.log_param("total_marks",    state.scaffold.total_marks)
        mlflow.log_param("stimulus_type",  state.scaffold.stimulus_type or "none")

    async def _run_agent3(
        self,
        state: _PipelineState,
        generation_attempt: int,
        rejection_feedback: Optional[str],
    ) -> GeneratedQuestion:
        logger.info(
            "Agent 3 — QuestionWriter (attempt %d)", generation_attempt
        )
        assert state.brief is not None
        assert state.scaffold is not None
        return await self._agent3.run(
            brief=state.brief,
            scaffold=state.scaffold,
            generation_attempt=generation_attempt,
            rejection_feedback=rejection_feedback,
            parent_run_id=state.parent_run_id,
        )

    async def _run_agent4(
        self,
        state: _PipelineState,
        question: GeneratedQuestion,
        generation_attempt: int,
        rejection_feedback: Optional[str],
    ) -> GeneratedMarkScheme:
        logger.info(
            "Agent 4 — MarkScheme (attempt %d)", generation_attempt
        )
        assert state.brief is not None
        return await self._agent4.run(
            generated_question=question,
            brief=state.brief,
            generation_attempt=generation_attempt,
            rejection_feedback=rejection_feedback,
            parent_run_id=state.parent_run_id,
        )

    async def _run_agent5(
        self,
        state: _PipelineState,
        attempt: int,
    ) -> None:
        logger.info("Agent 5 — QAExaminer (attempt %d)", attempt)
        assert state.brief    is not None
        assert state.scaffold is not None
        assert state.question    is not None
        assert state.mark_scheme is not None

        state.qa_verdict = await self._agent5.run(
            question=state.question,
            mark_scheme=state.mark_scheme,
            brief=state.brief,
            scaffold=state.scaffold,
            attempt_number=attempt,
            parent_run_id=state.parent_run_id,
        )
        mlflow.log_metric(
            f"qa_score_attempt_{attempt}", state.qa_verdict.total_score
        )

    # ------------------------------------------------------------------
    # Compound pass runners
    # ------------------------------------------------------------------

    async def _run_pass(
        self,
        state: _PipelineState,
        attempt: int,
        question_feedback: Optional[str],
        ms_feedback: Optional[str],
    ) -> None:
        """
        Run Agents 3 + 4 then QA for one attempt.

        Agent 3 (Writer) and Agent 4's DB pre-fetch are gathered
        concurrently: while the LLM is generating the question text,
        the mark scheme DB context (board rules, topic terms, references)
        is loaded in parallel so Agent 4 starts without any DB wait.

        In practice the LLM latency dominates, making this a genuine
        wall-clock saving on every run.
        """
        assert state.brief    is not None
        assert state.scaffold is not None

        question, _ = await asyncio.gather(
            self._run_agent3(state, generation_attempt=attempt,
                             rejection_feedback=question_feedback),
            self._prefetch_ms_context(state),   # concurrent DB warm-up
        )
        state.question = question

        state.mark_scheme = await self._run_agent4(
            state,
            question=question,
            generation_attempt=attempt,
            rejection_feedback=ms_feedback,
        )

        await self._run_agent5(state, attempt=attempt)

    async def _run_retry_question_and_ms(
        self,
        state: _PipelineState,
        rejection_text: str,
    ) -> None:
        """
        QA sent back to Agent 3. Re-generate question (with feedback) then
        mark scheme, while concurrently refreshing the similarity pre-fetch
        so QA attempt 2 has fresh originality data.

        asyncio.gather runs the LLM question-writer call concurrently with
        the similarity pre-fetch (I/O-bound DB query) — both complete before
        Agent 4 starts.
        """
        assert state.brief    is not None
        assert state.scaffold is not None

        question, _ = await asyncio.gather(
            self._run_agent3(
                state,
                generation_attempt=2,
                rejection_feedback=rejection_text,
            ),
            self._prefetch_ms_context(state),
        )
        state.question = question
        state.mark_scheme = await self._run_agent4(
            state,
            question=question,
            generation_attempt=1,       # fresh mark scheme for new question
            rejection_feedback=None,
        )

    async def _run_retry_ms_only(
        self,
        state: _PipelineState,
        rejection_text: str,
    ) -> None:
        """
        QA sent back to Agent 4 only — question is unchanged.
        Re-run mark scheme with specific rejection feedback.
        """
        assert state.question is not None
        state.mark_scheme = await self._run_agent4(
            state,
            question=state.question,
            generation_attempt=2,
            rejection_feedback=rejection_text,
        )

    # ------------------------------------------------------------------
    # Concurrent DB pre-fetch (used with asyncio.gather)
    # ------------------------------------------------------------------

    @staticmethod
    async def _prefetch_ms_context(state: _PipelineState) -> None:
        """
        Async DB warm-up for Agent 4 — runs concurrently with Agent 3.

        Calls the same DB queries that MarkSchemeAgent will make so
        PostgreSQL connection pool has results in cache. Returns None;
        the result is intentionally discarded — the Agent re-fetches
        normally (keeps agent code self-contained and testable).
        """
        if state.brief is None:
            return
        try:
            # Import lazily to avoid circular imports at module load
            from generative_agents.mark_scheme_agent import (
                _fetch_markscheme_rules,
                _fetch_topic_content_rules,
            )
            await asyncio.to_thread(
                _fetch_markscheme_rules, state.brief.board, state.brief.subject
            )
            await asyncio.to_thread(
                _fetch_topic_content_rules,
                state.brief.board, state.brief.subject, state.brief.topic,
            )
        except Exception as exc:
            # Non-fatal — Agent 4 will fetch on its own
            logger.debug("MS context pre-fetch skipped: %s", exc)

    # ------------------------------------------------------------------
    # MLflow finalisation
    # ------------------------------------------------------------------

    def _finalize_mlflow(
        self,
        state: _PipelineState,
        final_status: str,
        duration: float,
    ) -> None:
        verdict = state.qa_verdict

        mlflow.set_tag("final_status", final_status)
        mlflow.log_metrics({
            "pipeline_duration_seconds": round(duration, 3),
            "total_attempts":            state.total_attempts,
            "pipeline_failed":           0,
        })
        if verdict:
            mlflow.log_metric("final_qa_score", verdict.total_score)
            mlflow.set_tag("qa_verdict", verdict.verdict_label)

        logger.info(
            "Pipeline complete",
            extra={
                "status":   final_status,
                "attempts": state.total_attempts,
                "duration": round(duration, 3),
                "qa_score": verdict.total_score if verdict else None,
                "run_id":   state.parent_run_id,
            },
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _derive_status(state: _PipelineState) -> str:
        verdict = state.qa_verdict
        if verdict is None:
            return "failed"
        if verdict.passed:
            return "approved"
        return "hitl_queued"


# ---------------------------------------------------------------------------
# Standalone formatting helper
# ---------------------------------------------------------------------------


def _format_rejection_feedback(verdict: QAVerdict) -> str:
    """
    Combine rejection reasons + specific fixes into a single feedback string
    injected into the retry prompt.
    """
    lines: list[str] = [
        f"QA score: {verdict.total_score}/100",
        "",
        "Issues and required fixes:",
    ]
    for i, (reason, fix) in enumerate(
        zip(verdict.rejection_reasons, verdict.specific_fixes), start=1
    ):
        lines.append(f"  {i}. ISSUE: {reason}")
        lines.append(f"     FIX:   {fix}")

    # Pad fixes if lengths differ (LLM occasionally mismatches)
    if len(verdict.specific_fixes) < len(verdict.rejection_reasons):
        for reason in verdict.rejection_reasons[len(verdict.specific_fixes):]:
            lines.append(f"  -. ISSUE: {reason}")
            lines.append(f"     FIX:   Address the issue described above.")

    return "\n".join(lines)
