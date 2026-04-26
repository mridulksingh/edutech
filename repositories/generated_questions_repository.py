"""
Async repository layer for the generated-questions pipeline.

One class per ORM model. All methods are async and use SQLAlchemy 2.0
ORM-style queries (select / update via mapped attributes, no raw SQL).

Session injection pattern
─────────────────────────
Every repository takes an AsyncSession at construction time so it can
participate in the caller's unit-of-work without owning the transaction:

    async with get_async_db_session() as session:
        repo = QuestionBriefRepository(session)
        brief = await repo.create(data)

For FastAPI, pass the session from Depends(get_async_db_session_dependency).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from generative_agents.generated_questions import (
    ApprovedQuestion,
    GeneratedQuestion,
    HITLReviewQueue,
    QuestionBrief,
    QuestionScaffold,
)
from generative_agents.generated_questions_schemas import (
    ApprovedQuestionCreate,
    GeneratedQuestionCreate,
    HITLReviewQueueCreate,
    QuestionBriefCreate,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.now(tz=timezone.utc).replace(tzinfo=None)


class _NotFound(Exception):
    """Raised when an expected row is missing (converted to None by callers)."""


# ---------------------------------------------------------------------------
# 1. QuestionBriefRepository
# ---------------------------------------------------------------------------

class QuestionBriefRepository:
    """
    CRUD for QuestionBrief (Topic Intelligence Agent output).

    Methods
    -------
    create(brief)             Persist a new brief row.
    get_by_id(id)             Fetch by PK; returns None if missing.
    update_status(id, status) Transition pipeline status; returns updated row.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------
    async def create(self, brief: QuestionBriefCreate) -> QuestionBrief:
        """
        Insert a new QuestionBrief row.

        Parameters
        ----------
        brief : QuestionBriefCreate
            Validated Pydantic schema — all required fields present.

        Returns
        -------
        QuestionBrief
            The persisted ORM instance (id, run_id, timestamps populated).
        """
        row = QuestionBrief(**brief.model_dump(exclude_none=False))
        self._session.add(row)
        await self._session.flush()   # populate auto-generated id / defaults
        await self._session.refresh(row)
        return row

    # ------------------------------------------------------------------
    async def get_by_id(self, id: int) -> QuestionBrief | None:
        """
        Fetch a QuestionBrief by primary key.

        Eagerly loads the downstream scaffold to avoid lazy-load errors in
        async contexts.

        Returns None when the row does not exist.
        """
        stmt = (
            select(QuestionBrief)
            .where(QuestionBrief.id == id)
            .options(selectinload(QuestionBrief.scaffold))
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    # ------------------------------------------------------------------
    async def update_status(self, id: int, status: str) -> QuestionBrief:
        """
        Update the pipeline run status for a brief.

        Valid values: 'pending' | 'in_progress' | 'completed' | 'failed'

        Raises
        ------
        ValueError
            When the row does not exist.
        """
        stmt = (
            update(QuestionBrief)
            .where(QuestionBrief.id == id)
            .values(status=status, updated_at=_utcnow())
            .returning(QuestionBrief)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            raise ValueError(f"QuestionBrief id={id} not found")
        return row


# ---------------------------------------------------------------------------
# 2. GeneratedQuestionRepository
# ---------------------------------------------------------------------------

class GeneratedQuestionRepository:
    """
    CRUD for GeneratedQuestion (Question Writer Agent output).

    Methods
    -------
    create(question)           Persist a new draft question.
    get_by_id(id)              Fetch by PK; returns None if missing.
    get_by_brief_id(brief_id)  All questions for a pipeline run (via scaffold).
    update_status(id, status)  Move question through draft→approved|rejected.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------
    async def create(self, question: GeneratedQuestionCreate) -> GeneratedQuestion:
        """
        Insert a new GeneratedQuestion row.

        The scaffold must already exist (scaffold_id FK is enforced by the DB).
        """
        row = GeneratedQuestion(**question.model_dump(exclude_none=False))
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return row

    # ------------------------------------------------------------------
    async def get_by_id(self, id: int) -> GeneratedQuestion | None:
        """Fetch a GeneratedQuestion by primary key. Returns None if absent."""
        stmt = select(GeneratedQuestion).where(GeneratedQuestion.id == id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    # ------------------------------------------------------------------
    async def get_by_brief_id(self, brief_id: int) -> list[GeneratedQuestion]:
        """
        Return all GeneratedQuestion rows for a given pipeline brief.

        Joins through QuestionScaffold (brief_id lives there).
        Results are ordered by (scaffold_id, generation_attempt) so retry
        attempts appear after their predecessor.
        """
        stmt = (
            select(GeneratedQuestion)
            .join(QuestionScaffold, GeneratedQuestion.scaffold_id == QuestionScaffold.id)
            .where(QuestionScaffold.brief_id == brief_id)
            .order_by(
                GeneratedQuestion.scaffold_id,
                GeneratedQuestion.generation_attempt,
            )
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------------------------
    async def update_status(self, id: int, status: str) -> GeneratedQuestion:
        """
        Transition a question's status to 'approved' or 'rejected'.

        Raises
        ------
        ValueError
            When the row does not exist.
        """
        stmt = (
            update(GeneratedQuestion)
            .where(GeneratedQuestion.id == id)
            .values(status=status, updated_at=_utcnow())
            .returning(GeneratedQuestion)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            raise ValueError(f"GeneratedQuestion id={id} not found")
        return row


# ---------------------------------------------------------------------------
# 3. ApprovedQuestionRepository
# ---------------------------------------------------------------------------

class ApprovedQuestionRepository:
    """
    CRUD for ApprovedQuestion (QA-passed public question store).

    Methods
    -------
    create(question)
        Persist a newly approved question.

    get_for_student_query(board, subject, tier, topic, limit)
        Filtered read for the student-facing question selector.
        Only returns rows where published=True and retired=False.

    update_performance_stats(id, times_attempted, avg_score, discrimination_index)
        Upsert performance analytics from the attempt-tracking platform.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------
    async def create(self, question: ApprovedQuestionCreate) -> ApprovedQuestion:
        """
        Insert a newly approved question into the public store.

        If approved_at is not provided it is defaulted to now().
        """
        data = question.model_dump(exclude_none=False)
        if data.get("approved_at") is None:
            data["approved_at"] = _utcnow()

        row = ApprovedQuestion(**data)
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return row

    # ------------------------------------------------------------------
    async def get_for_student_query(
        self,
        board: str,
        subject: str,
        tier: str,
        topic: str,
        limit: int = 20,
    ) -> list[ApprovedQuestion]:
        """
        Return approved, published, non-retired questions for the student UI.

        Filters
        -------
        - board / subject / tier / topic  exact match (all required)
        - published = True
        - retired   = False

        Results are ordered by approved_at DESC so the newest questions
        surface first. Use `limit` to cap page size (default 20, max 100).

        Parameters
        ----------
        board    : str   e.g. 'AQA'
        subject  : str   e.g. 'Physics'
        tier     : str   e.g. 'Higher'
        topic    : str   e.g. 'Forces'
        limit    : int   Maximum rows to return (capped at 100).
        """
        limit = min(limit, 100)

        stmt = (
            select(ApprovedQuestion)
            .where(
                and_(
                    ApprovedQuestion.board == board,
                    ApprovedQuestion.subject == subject,
                    ApprovedQuestion.tier == tier,
                    ApprovedQuestion.topic == topic,
                    ApprovedQuestion.published.is_(True),
                    ApprovedQuestion.retired.is_(False),
                )
            )
            .order_by(ApprovedQuestion.approved_at.desc())
            .limit(limit)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------------------------
    async def update_performance_stats(
        self,
        id: int,
        times_attempted: int,
        avg_score: float | None,
        discrimination_index: float | None,
    ) -> ApprovedQuestion:
        """
        Write back performance analytics from the attempt-tracking platform.

        Called periodically by a background job after aggregating attempt data.
        Only the three analytics columns are touched; all other fields are
        left unchanged.

        Parameters
        ----------
        id                   : int    PK of the ApprovedQuestion row.
        times_attempted      : int    Total number of student attempts to date.
        avg_score            : float  Mean percentage score (0–100), or None.
        discrimination_index : float  Point-biserial r (−1 to 1), or None.

        Raises
        ------
        ValueError
            When the row does not exist.
        """
        values: dict[str, Any] = {
            "times_attempted": times_attempted,
            "avg_score": avg_score,
            "discrimination_index": discrimination_index,
            "updated_at": _utcnow(),
        }

        stmt = (
            update(ApprovedQuestion)
            .where(ApprovedQuestion.id == id)
            .values(**values)
            .returning(ApprovedQuestion)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            raise ValueError(f"ApprovedQuestion id={id} not found")
        return row


# ---------------------------------------------------------------------------
# 4. HITLReviewQueueRepository
# ---------------------------------------------------------------------------

class HITLReviewQueueRepository:
    """
    CRUD for HITLReviewQueue (human review workflow).

    Methods
    -------
    create(item)
        Enqueue a new item for human review.

    get_pending_by_priority()
        Fetch all pending items ordered by priority ASC, created_at ASC
        (highest urgency first, oldest within same priority level first).

    assign_reviewer(id, reviewer_id)
        Claim an item: set reviewer_id + assigned_to (if resolvable) and
        transition status pending → in_review.

    complete_review(id, status, notes, edited_question, edited_mark_scheme)
        Record a reviewer decision.

    get_sla_breaches()
        Items where sla_breach_at < now() and status is pending or in_review.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ------------------------------------------------------------------
    async def create(self, item: HITLReviewQueueCreate) -> HITLReviewQueue:
        """
        Insert a new HITL review item.

        If sla_breach_at is not specified it remains NULL — the caller or a
        separate SLA-setting job should populate it.
        """
        row = HITLReviewQueue(**item.model_dump(exclude_none=False))
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return row

    # ------------------------------------------------------------------
    async def get_pending_by_priority(self) -> list[HITLReviewQueue]:
        """
        Return all unassigned / in-review items ordered for the reviewer queue.

        Ordering: priority ASC (1 = most urgent), then created_at ASC
        (oldest items at the same priority level come first to prevent
        starvation).

        Only 'pending' and 'in_review' rows are returned — completed items
        are excluded so the queue stays clean.
        """
        stmt = (
            select(HITLReviewQueue)
            .where(
                HITLReviewQueue.status.in_(["pending", "in_review"])
            )
            .order_by(
                HITLReviewQueue.priority.asc(),
                HITLReviewQueue.created_at.asc(),
            )
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    # ------------------------------------------------------------------
    async def assign_reviewer(
        self,
        id: int,
        reviewer_id: int,
    ) -> HITLReviewQueue:
        """
        Assign a reviewer to a queue item and move it to 'in_review'.

        Idempotent: if the item is already in_review and assigned to the same
        reviewer, it is returned unchanged. Raises ValueError if already
        assigned to a different reviewer to prevent silent reassignment.

        Parameters
        ----------
        id          : int   PK of the HITLReviewQueue row.
        reviewer_id : int   Numeric user ID from the users table.

        Raises
        ------
        ValueError
            Row not found, or already claimed by another reviewer.
        """
        stmt = select(HITLReviewQueue).where(HITLReviewQueue.id == id)
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()

        if row is None:
            raise ValueError(f"HITLReviewQueue id={id} not found")

        if (
            row.reviewer_id is not None
            and row.reviewer_id != reviewer_id
            and row.status == "in_review"
        ):
            raise ValueError(
                f"HITLReviewQueue id={id} is already assigned to reviewer "
                f"id={row.reviewer_id}"
            )

        row.reviewer_id = reviewer_id
        row.assigned_to = str(reviewer_id)   # string denormalisation for display
        row.status = "in_review"
        row.updated_at = _utcnow()

        await self._session.flush()
        await self._session.refresh(row)
        return row

    # ------------------------------------------------------------------
    async def complete_review(
        self,
        id: int,
        status: str,
        notes: str | None,
        edited_question: str | None,
        edited_mark_scheme: list[dict] | None,
    ) -> HITLReviewQueue:
        """
        Record a reviewer's decision and any inline edits.

        Parameters
        ----------
        id                  : int         PK of the HITLReviewQueue row.
        status              : str         Final status: 'approved' | 'rejected' | 'edited'.
        notes               : str | None  Reviewer commentary.
        edited_question     : str | None  Full replacement question text (for 'edited').
        edited_mark_scheme  : list | None Replacement mark scheme parts (for 'edited').

        Raises
        ------
        ValueError
            Row not found, or status is not a terminal value.
        """
        _TERMINAL = {"approved", "rejected", "edited"}
        if status not in _TERMINAL:
            raise ValueError(
                f"status must be one of {_TERMINAL}; got {status!r}"
            )

        now = _utcnow()
        values: dict[str, Any] = {
            "status": status,
            "reviewer_notes": notes,
            "reviewed_at": now,
            "updated_at": now,
        }
        if edited_question is not None:
            values["edited_question_text"] = edited_question
        if edited_mark_scheme is not None:
            values["edited_mark_scheme_parts"] = edited_mark_scheme

        stmt = (
            update(HITLReviewQueue)
            .where(HITLReviewQueue.id == id)
            .values(**values)
            .returning(HITLReviewQueue)
        )
        result = await self._session.execute(stmt)
        row = result.scalar_one_or_none()
        if row is None:
            raise ValueError(f"HITLReviewQueue id={id} not found")
        return row

    # ------------------------------------------------------------------
    async def get_sla_breaches(self) -> list[HITLReviewQueue]:
        """
        Return items that have breached their SLA deadline.

        An item is a breach when:
          - sla_breach_at IS NOT NULL
          - sla_breach_at < now()          (deadline has passed)
          - status IN ('pending', 'in_review')  (not yet resolved)

        Results are ordered by sla_breach_at ASC so the most overdue items
        appear first (useful for escalation dashboards).
        """
        now = _utcnow()
        stmt = (
            select(HITLReviewQueue)
            .where(
                and_(
                    HITLReviewQueue.sla_breach_at.is_not(None),
                    HITLReviewQueue.sla_breach_at < now,
                    HITLReviewQueue.status.in_(["pending", "in_review"]),
                )
            )
            .order_by(HITLReviewQueue.sla_breach_at.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
