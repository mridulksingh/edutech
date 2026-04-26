"""
SQLAlchemy 2.0 ORM models for the AI question generation pipeline.

Uses DeclarativeBase + Mapped[]/mapped_column() syntax (SQLAlchemy 2.0).
All tables are prefixed gen_ to avoid collision with the legacy question bank.

Foreign-key links to the legacy question bank:
  - source_question_id → questions.questionid (optional, for style references)

Board/subject/tier stored as plain strings to remain self-contained; no FK
to external lookup tables that may not exist in every deployment.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# ---------------------------------------------------------------------------
# Declarative base (separate from the legacy src.database.models.Base so the
# two metadata graphs never interfere with each other)
# ---------------------------------------------------------------------------

class Base(DeclarativeBase):
    """Shared declarative base for all generated-questions pipeline tables."""
    pass


# ---------------------------------------------------------------------------
# Mixin
# ---------------------------------------------------------------------------

class TimestampMixin:
    """Adds created_at / updated_at to every model."""

    created_at: Mapped[datetime] = mapped_column(
        default=func.now(),
        server_default=func.now(),
        nullable=False,
        doc="Row creation timestamp (UTC).",
    )
    updated_at: Mapped[datetime] = mapped_column(
        default=func.now(),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
        doc="Row last-update timestamp (UTC).",
    )


# ---------------------------------------------------------------------------
# 1. QuestionBrief  (Topic Intelligence Agent output)
# ---------------------------------------------------------------------------

class QuestionBrief(TimestampMixin, Base):
    """
    Persists the structured brief produced by TopicIntelligenceAgent.
    One brief drives one complete pipeline run.
    """

    __tablename__ = "gen_question_briefs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
        default=lambda: uuid.uuid4().hex,
        doc="Stable external identifier threaded through the whole pipeline run.",
    )

    # Exam metadata
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[str] = mapped_column(String(20), nullable=False)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    subtopic: Mapped[str | None] = mapped_column(String(200), nullable=True)
    qualification_level: Mapped[str] = mapped_column(
        String(20), nullable=False,
        doc="'gcse' | 'a_level'",
    )
    difficulty_level: Mapped[str] = mapped_column(
        String(20), nullable=False,
        doc="'foundation' | 'higher' | 'standard'",
    )
    target_marks: Mapped[int] = mapped_column(
        Integer, nullable=False,
        doc="Total marks the generated question should carry.",
    )
    question_type: Mapped[str] = mapped_column(
        String(50), nullable=False,
        doc="'structured' | 'extended_response' | 'mcq' | 'calculation'",
    )

    # Priority scoring (pure-Python computed, stored for auditability)
    priority_score: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    years_absent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_core_topic: Mapped[bool | None] = mapped_column(nullable=True)

    # Optional topic context passed by caller
    requested_topic: Mapped[str | None] = mapped_column(String(200), nullable=True)
    additional_context: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Pipeline run status
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending",
        doc="'pending' | 'in_progress' | 'completed' | 'failed'",
    )

    # MLflow tracking
    mlflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Downstream children
    scaffold: Mapped["QuestionScaffold | None"] = relationship(
        back_populates="brief", uselist=False
    )

    # ------------------------------------------------------------------
    __table_args__ = (
        CheckConstraint("target_marks >= 1 AND target_marks <= 25", name="ck_brief_marks"),
        CheckConstraint(
            "qualification_level IN ('gcse', 'a_level')",
            name="ck_brief_qualification",
        ),
        CheckConstraint(
            "difficulty_level IN ('foundation', 'higher', 'standard')",
            name="ck_brief_difficulty",
        ),
        CheckConstraint(
            "status IN ('pending', 'in_progress', 'completed', 'failed')",
            name="ck_brief_status",
        ),
        Index(
            "ix_gen_briefs_board_subject_topic",
            "board", "subject", "topic",
            # supports: "find briefs for a topic across all years"
        ),
        Index("ix_gen_briefs_run_id", "run_id"),
    )

    def __repr__(self) -> str:
        return (
            f"<QuestionBrief id={self.id} run={self.run_id} "
            f"board={self.board!r} topic={self.topic!r} marks={self.target_marks}>"
        )

    def to_pydantic(self) -> dict[str, Any]:
        """Return a plain dict suitable for constructing the Pydantic QuestionBrief model."""
        return {
            "id": self.id,
            "run_id": self.run_id,
            "board": self.board,
            "subject": self.subject,
            "tier": self.tier,
            "topic": self.topic,
            "subtopic": self.subtopic,
            "qualification_level": self.qualification_level,
            "difficulty_level": self.difficulty_level,
            "target_marks": self.target_marks,
            "question_type": self.question_type,
            "priority_score": float(self.priority_score) if self.priority_score else None,
            "years_absent": self.years_absent,
            "is_core_topic": self.is_core_topic,
            "requested_topic": self.requested_topic,
            "additional_context": self.additional_context,
            "mlflow_run_id": self.mlflow_run_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# 2. QuestionScaffold  (Question Architect Agent output)
# ---------------------------------------------------------------------------

class QuestionScaffold(TimestampMixin, Base):
    """
    Structural blueprint for the question — no question text yet.
    Parts are stored as a JSONB array of QuestionPartSchema objects.
    """

    __tablename__ = "gen_question_scaffolds"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    brief_id: Mapped[int] = mapped_column(
        ForeignKey("gen_question_briefs.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )

    # Structure
    parts: Mapped[list[dict]] = mapped_column(
        JSONB, nullable=False,
        doc="[{part_label, marks, command_word, skill_assessed, requires_diagram}]",
    )
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)
    num_parts: Mapped[int] = mapped_column(Integer, nullable=False)
    requires_diagram: Mapped[bool] = mapped_column(nullable=False, default=False)
    diagram_description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Contextual notes from the Architect Agent
    style_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    board_conventions_used: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    # Source question ids used as style references (FK → questions.questionid)
    style_reference_ids: Mapped[list[int] | None] = mapped_column(
        ARRAY(Integer), nullable=True,
        doc="IDs of legacy questions used as style anchors.",
    )

    mlflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Relationships
    brief: Mapped["QuestionBrief"] = relationship(back_populates="scaffold")
    generated_questions: Mapped[list["GeneratedQuestion"]] = relationship(
        back_populates="scaffold"
    )

    # ------------------------------------------------------------------
    __table_args__ = (
        CheckConstraint("total_marks >= 1 AND total_marks <= 25", name="ck_scaffold_marks"),
        CheckConstraint("num_parts >= 1", name="ck_scaffold_parts"),
        Index(
            "ix_gen_scaffolds_brief_id",
            "brief_id",
            # supports: "load scaffold for a given brief"
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<QuestionScaffold id={self.id} brief_id={self.brief_id} "
            f"parts={self.num_parts} marks={self.total_marks}>"
        )

    def to_pydantic(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "brief_id": self.brief_id,
            "parts": self.parts,
            "total_marks": self.total_marks,
            "num_parts": self.num_parts,
            "requires_diagram": self.requires_diagram,
            "diagram_description": self.diagram_description,
            "style_notes": self.style_notes,
            "board_conventions_used": self.board_conventions_used,
            "style_reference_ids": self.style_reference_ids,
            "mlflow_run_id": self.mlflow_run_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# 3. GeneratedQuestion  (Question Writer Agent output)
# ---------------------------------------------------------------------------

class GeneratedQuestion(TimestampMixin, Base):
    """
    Full question text produced by QuestionWriterAgent.
    Multiple rows per scaffold are possible (one per generation attempt).
    """

    __tablename__ = "gen_generated_questions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scaffold_id: Mapped[int] = mapped_column(
        ForeignKey("gen_question_scaffolds.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Content
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    parts: Mapped[list[dict]] = mapped_column(
        JSONB, nullable=False,
        doc="[{part_label, text, marks, diagram_needed, diagram_description}]",
    )
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)

    # Provenance
    generation_attempt: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1,
        doc="1-indexed attempt counter; capped at MAX_GENERATION_ATTEMPTS=2.",
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="draft",
        doc="'draft' | 'approved' | 'rejected'",
    )
    rejection_reasons: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    rejection_feedback_addressed: Mapped[bool] = mapped_column(nullable=False, default=False)

    # Quality rules snapshot used during generation
    quality_rules_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    mlflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Relationships
    scaffold: Mapped["QuestionScaffold"] = relationship(back_populates="generated_questions")
    mark_schemes: Mapped[list["GeneratedMarkScheme"]] = relationship(
        back_populates="generated_question"
    )
    qa_results: Mapped[list["QuestionQAResult"]] = relationship(
        back_populates="generated_question"
    )

    # ------------------------------------------------------------------
    __table_args__ = (
        CheckConstraint("total_marks >= 1 AND total_marks <= 25", name="ck_genq_marks"),
        CheckConstraint(
            "status IN ('draft', 'approved', 'rejected')",
            name="ck_genq_status",
        ),
        CheckConstraint(
            "generation_attempt >= 1 AND generation_attempt <= 5",
            name="ck_genq_attempt",
        ),
        Index(
            "ix_gen_questions_scaffold_status",
            "scaffold_id", "status",
            # supports: "find approved draft for this scaffold"
        ),
        Index(
            "ix_gen_questions_status_created",
            "status", "created_at",
            # supports: "list recent approved questions" (dashboard)
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<GeneratedQuestion id={self.id} scaffold_id={self.scaffold_id} "
            f"attempt={self.generation_attempt} status={self.status!r}>"
        )

    def to_pydantic(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scaffold_id": self.scaffold_id,
            "question_text": self.question_text,
            "parts": self.parts,
            "total_marks": self.total_marks,
            "generation_attempt": self.generation_attempt,
            "status": self.status,
            "rejection_reasons": self.rejection_reasons,
            "rejection_feedback_addressed": self.rejection_feedback_addressed,
            "quality_rules_snapshot": self.quality_rules_snapshot,
            "mlflow_run_id": self.mlflow_run_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# 4. GeneratedMarkScheme  (Mark Scheme Agent output)
# ---------------------------------------------------------------------------

class GeneratedMarkScheme(TimestampMixin, Base):
    """
    Examiner-ready mark scheme for a generated question.
    Parts mirror GeneratedQuestion.parts structure.
    """

    __tablename__ = "gen_generated_mark_schemes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generated_question_id: Mapped[int] = mapped_column(
        ForeignKey("gen_generated_questions.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Content
    parts: Mapped[list[dict]] = mapped_column(
        JSONB, nullable=False,
        doc=(
            "[{part_label, mark_points, is_levels_based, levels, "
            "worked_solution, part_total_marks}]"
        ),
    )
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)

    # Board/topic context captured at generation time
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)

    # Advisory checks
    missing_key_terms: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    levels_based_parts: Mapped[list[str] | None] = mapped_column(
        ARRAY(Text), nullable=True,
        doc="part_labels that use levels-based marking.",
    )

    # Provenance
    generation_attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="draft",
        doc="'draft' | 'approved' | 'rejected'",
    )

    mlflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Relationships
    generated_question: Mapped["GeneratedQuestion"] = relationship(
        back_populates="mark_schemes"
    )
    qa_results: Mapped[list["QuestionQAResult"]] = relationship(
        back_populates="generated_mark_scheme"
    )

    # ------------------------------------------------------------------
    __table_args__ = (
        CheckConstraint("total_marks >= 1 AND total_marks <= 25", name="ck_genms_marks"),
        CheckConstraint(
            "status IN ('draft', 'approved', 'rejected')",
            name="ck_genms_status",
        ),
        Index(
            "ix_gen_ms_question_status",
            "generated_question_id", "status",
            # supports: "find the approved mark scheme for a question"
        ),
        Index(
            "ix_gen_ms_board_subject_topic",
            "board", "subject", "topic",
            # supports: "style reference lookup during generation"
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<GeneratedMarkScheme id={self.id} "
            f"question_id={self.generated_question_id} "
            f"marks={self.total_marks} status={self.status!r}>"
        )

    def to_pydantic(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "generated_question_id": self.generated_question_id,
            "parts": self.parts,
            "total_marks": self.total_marks,
            "board": self.board,
            "subject": self.subject,
            "topic": self.topic,
            "missing_key_terms": self.missing_key_terms,
            "levels_based_parts": self.levels_based_parts,
            "generation_attempt": self.generation_attempt,
            "status": self.status,
            "mlflow_run_id": self.mlflow_run_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# 5. QuestionQAResult  (QA Examiner Agent audit log — always written)
# ---------------------------------------------------------------------------

class QuestionQAResult(TimestampMixin, Base):
    """
    Immutable audit record for every QA evaluation run.
    One row per (generated_question_id, generated_mark_scheme_id, attempt).
    """

    __tablename__ = "gen_question_qa_results"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generated_question_id: Mapped[int] = mapped_column(
        ForeignKey("gen_generated_questions.id", ondelete="CASCADE"),
        nullable=False,
    )
    generated_mark_scheme_id: Mapped[int] = mapped_column(
        ForeignKey("gen_generated_mark_schemes.id", ondelete="CASCADE"),
        nullable=False,
    )
    generation_attempt: Mapped[int] = mapped_column(Integer, nullable=False)

    # 7-dimension QA scores (stored individually for easy aggregation / dashboards)
    score_curriculum_alignment: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    score_cognitive_demand: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    score_language_clarity: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    score_mark_scheme_quality: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    score_originality: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    score_board_authenticity: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    score_pedagogical_value: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)

    # Aggregated
    total_score: Mapped[float | None] = mapped_column(
        Numeric(6, 2), nullable=True,
        doc="Sum of all 7 dimension scores (max 100).",
    )

    # Routing
    verdict: Mapped[str] = mapped_column(
        String(20), nullable=False,
        doc="'pass' | 'hitl' | 'fail'",
    )
    confidence: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    send_back_to_agent: Mapped[str | None] = mapped_column(
        String(50), nullable=True,
        doc="'question_writer' | 'mark_scheme_writer' | None",
    )
    rejection_reasons: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    improvement_suggestions: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)

    # Originality check
    similarity_matches: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    originality_checked: Mapped[bool] = mapped_column(nullable=False, default=False)

    mlflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Relationships
    generated_question: Mapped["GeneratedQuestion"] = relationship(back_populates="qa_results")
    generated_mark_scheme: Mapped["GeneratedMarkScheme"] = relationship(
        back_populates="qa_results"
    )

    # ------------------------------------------------------------------
    __table_args__ = (
        CheckConstraint(
            "verdict IN ('pass', 'hitl', 'fail')",
            name="ck_qar_verdict",
        ),
        CheckConstraint(
            "total_score IS NULL OR (total_score >= 0 AND total_score <= 100)",
            name="ck_qar_total_score",
        ),
        UniqueConstraint(
            "generated_question_id", "generated_mark_scheme_id", "generation_attempt",
            name="uq_qa_result_per_attempt",
        ),
        Index(
            "ix_gen_qar_verdict_score",
            "verdict", "total_score",
            # supports: "distribution of scores by verdict" (quality dashboard)
        ),
        Index(
            "ix_gen_qar_question_id",
            "generated_question_id",
            # supports: "fetch all QA runs for a question"
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<QuestionQAResult id={self.id} "
            f"question_id={self.generated_question_id} "
            f"attempt={self.generation_attempt} verdict={self.verdict!r} "
            f"score={self.total_score}>"
        )

    def to_pydantic(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "generated_question_id": self.generated_question_id,
            "generated_mark_scheme_id": self.generated_mark_scheme_id,
            "generation_attempt": self.generation_attempt,
            "score_curriculum_alignment": float(self.score_curriculum_alignment) if self.score_curriculum_alignment else None,
            "score_cognitive_demand": float(self.score_cognitive_demand) if self.score_cognitive_demand else None,
            "score_language_clarity": float(self.score_language_clarity) if self.score_language_clarity else None,
            "score_mark_scheme_quality": float(self.score_mark_scheme_quality) if self.score_mark_scheme_quality else None,
            "score_originality": float(self.score_originality) if self.score_originality else None,
            "score_board_authenticity": float(self.score_board_authenticity) if self.score_board_authenticity else None,
            "score_pedagogical_value": float(self.score_pedagogical_value) if self.score_pedagogical_value else None,
            "total_score": float(self.total_score) if self.total_score else None,
            "verdict": self.verdict,
            "confidence": float(self.confidence) if self.confidence else None,
            "send_back_to_agent": self.send_back_to_agent,
            "rejection_reasons": self.rejection_reasons,
            "improvement_suggestions": self.improvement_suggestions,
            "similarity_matches": self.similarity_matches,
            "originality_checked": self.originality_checked,
            "mlflow_run_id": self.mlflow_run_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# 6. ApprovedQuestion  (QA-passed questions — public-facing store)
# ---------------------------------------------------------------------------

class ApprovedQuestion(TimestampMixin, Base):
    """
    QA-passed or HITL-approved questions ready for student use.
    question_text is also stored in a tsvector column for full-text search
    and the pg_trgm originality check queries this table.
    """

    __tablename__ = "gen_approved_questions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generated_question_id: Mapped[int] = mapped_column(
        ForeignKey("gen_generated_questions.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
        doc="One-to-one: each generated question is approved at most once.",
    )

    # Denormalised exam metadata (avoids join-chain back to brief for reads)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[str] = mapped_column(String(20), nullable=False)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    qualification_level: Mapped[str] = mapped_column(String(20), nullable=False)
    difficulty_level: Mapped[str] = mapped_column(String(20), nullable=False)
    question_type: Mapped[str] = mapped_column(String(50), nullable=False)
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)

    # Content
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    parts: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)

    # Approval provenance
    qa_score: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    approved_via: Mapped[str] = mapped_column(
        String(20), nullable=False,
        doc="'auto_qa' | 'hitl'",
    )
    approved_by: Mapped[str | None] = mapped_column(
        String(100), nullable=True,
        doc="Username of human reviewer when approved_via='hitl'.",
    )
    approved_at: Mapped[datetime | None] = mapped_column(nullable=True)

    # Student-facing lifecycle flags
    published: Mapped[bool] = mapped_column(
        nullable=False, default=True,
        doc="False while under editorial hold; True once visible to students.",
    )
    retired: Mapped[bool] = mapped_column(
        nullable=False, default=False,
        doc="True when removed from active use (e.g. leaked answer).",
    )

    # Performance analytics (updated by the platform as students attempt the question)
    times_attempted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    avg_score: Mapped[float | None] = mapped_column(
        Numeric(5, 2), nullable=True,
        doc="Mean percentage score across all student attempts.",
    )
    discrimination_index: Mapped[float | None] = mapped_column(
        Numeric(5, 3), nullable=True,
        doc="Point-biserial correlation of item score with total test score. Range −1 to 1.",
    )

    mlflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Relationship
    approved_mark_scheme: Mapped["ApprovedMarkScheme | None"] = relationship(
        back_populates="approved_question", uselist=False
    )

    # ------------------------------------------------------------------
    __table_args__ = (
        CheckConstraint(
            "approved_via IN ('auto_qa', 'hitl')",
            name="ck_aq_approved_via",
        ),
        CheckConstraint("total_marks >= 1 AND total_marks <= 25", name="ck_aq_marks"),
        Index(
            "ix_gen_aq_board_subject_topic",
            "board", "subject", "topic",
            # supports: "fetch approved questions for a topic" (primary read path)
        ),
        Index(
            "ix_gen_aq_difficulty_type",
            "difficulty_level", "question_type",
            # supports: "filter by difficulty and question type" (student-facing)
        ),
        Index(
            "ix_gen_aq_approved_at",
            "approved_at",
            # supports: "recently approved" feed / pagination
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<ApprovedQuestion id={self.id} board={self.board!r} "
            f"topic={self.topic!r} marks={self.total_marks} via={self.approved_via!r}>"
        )

    def to_pydantic(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "generated_question_id": self.generated_question_id,
            "board": self.board,
            "subject": self.subject,
            "tier": self.tier,
            "topic": self.topic,
            "qualification_level": self.qualification_level,
            "difficulty_level": self.difficulty_level,
            "question_type": self.question_type,
            "total_marks": self.total_marks,
            "question_text": self.question_text,
            "parts": self.parts,
            "qa_score": float(self.qa_score) if self.qa_score else None,
            "approved_via": self.approved_via,
            "approved_by": self.approved_by,
            "approved_at": self.approved_at,
            "mlflow_run_id": self.mlflow_run_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# 7. ApprovedMarkScheme  (QA-passed mark schemes)
# ---------------------------------------------------------------------------

class ApprovedMarkScheme(TimestampMixin, Base):
    """Examiner-ready mark scheme paired with an ApprovedQuestion."""

    __tablename__ = "gen_approved_mark_schemes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    approved_question_id: Mapped[int] = mapped_column(
        ForeignKey("gen_approved_questions.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    generated_mark_scheme_id: Mapped[int] = mapped_column(
        ForeignKey("gen_generated_mark_schemes.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )

    # Content (denormalised for fast reads)
    parts: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)

    # Board context
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)

    # Advisory info preserved from generation
    missing_key_terms: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)

    mlflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # Relationship
    approved_question: Mapped["ApprovedQuestion"] = relationship(
        back_populates="approved_mark_scheme"
    )

    # ------------------------------------------------------------------
    __table_args__ = (
        CheckConstraint("total_marks >= 1 AND total_marks <= 25", name="ck_ams_marks"),
        Index(
            "ix_gen_ams_board_subject_topic",
            "board", "subject", "topic",
            # supports: "style reference lookup during mark scheme generation"
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<ApprovedMarkScheme id={self.id} "
            f"approved_question_id={self.approved_question_id} "
            f"marks={self.total_marks}>"
        )

    def to_pydantic(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "approved_question_id": self.approved_question_id,
            "generated_mark_scheme_id": self.generated_mark_scheme_id,
            "parts": self.parts,
            "total_marks": self.total_marks,
            "board": self.board,
            "subject": self.subject,
            "topic": self.topic,
            "missing_key_terms": self.missing_key_terms,
            "mlflow_run_id": self.mlflow_run_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


# ---------------------------------------------------------------------------
# 8. HITLReviewQueue  (Human-in-the-loop queue)
# ---------------------------------------------------------------------------

class HITLReviewQueue(TimestampMixin, Base):
    """
    Items routed to human review.
    status transitions: pending → in_review → approved | rejected | edited
    """

    __tablename__ = "gen_hitl_review_queue"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generated_question_id: Mapped[int] = mapped_column(
        ForeignKey("gen_generated_questions.id", ondelete="CASCADE"),
        nullable=False,
    )
    generated_mark_scheme_id: Mapped[int] = mapped_column(
        ForeignKey("gen_generated_mark_schemes.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Routing metadata
    qa_score: Mapped[float | None] = mapped_column(Numeric(6, 2), nullable=True)
    routing_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejection_reasons: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    improvement_suggestions: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)

    # Review lifecycle
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending",
        doc="'pending' | 'in_review' | 'approved' | 'rejected' | 'edited'",
    )
    priority: Mapped[int] = mapped_column(
        Integer, nullable=False, default=5,
        doc="1 (highest) – 10 (lowest); used for queue ordering.",
    )
    assigned_to: Mapped[str | None] = mapped_column(
        String(100), nullable=True,
        doc="Username of assigned reviewer.",
    )
    reviewer_id: Mapped[int | None] = mapped_column(
        Integer, nullable=True,
        doc="Numeric user ID of the assigned reviewer (FK to users table if present).",
    )
    sla_breach_at: Mapped[datetime | None] = mapped_column(
        nullable=True,
        doc="Deadline after which the item counts as an SLA breach.",
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Reviewer edits (optional structured overrides)
    edited_question_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    edited_parts: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    edited_mark_scheme_parts: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    reviewer_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    mlflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # ------------------------------------------------------------------
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'in_review', 'approved', 'rejected', 'edited')",
            name="ck_hitl_status",
        ),
        CheckConstraint("priority >= 1 AND priority <= 10", name="ck_hitl_priority"),
        Index(
            "ix_gen_hitl_status_priority",
            "status", "priority",
            # supports: "fetch next pending items for reviewer" (primary queue read)
        ),
        Index(
            "ix_gen_hitl_assigned_status",
            "assigned_to", "status",
            # supports: "my queue" view per reviewer
        ),
        Index(
            "ix_gen_hitl_created_at",
            "created_at",
            # supports: SLA age-based escalation queries
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<HITLReviewQueue id={self.id} "
            f"question_id={self.generated_question_id} "
            f"status={self.status!r} priority={self.priority}>"
        )

    def to_pydantic(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "generated_question_id": self.generated_question_id,
            "generated_mark_scheme_id": self.generated_mark_scheme_id,
            "qa_score": float(self.qa_score) if self.qa_score else None,
            "routing_reason": self.routing_reason,
            "rejection_reasons": self.rejection_reasons,
            "improvement_suggestions": self.improvement_suggestions,
            "status": self.status,
            "priority": self.priority,
            "assigned_to": self.assigned_to,
            "reviewed_at": self.reviewed_at,
            "reviewed_by": self.reviewed_by,
            "edited_question_text": self.edited_question_text,
            "edited_parts": self.edited_parts,
            "edited_mark_scheme_parts": self.edited_mark_scheme_parts,
            "reviewer_notes": self.reviewer_notes,
            "mlflow_run_id": self.mlflow_run_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
