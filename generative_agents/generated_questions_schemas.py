"""
Pydantic v2 schemas for the generated-questions pipeline.

Two layers:
  1. JSONB field schemas  — validate the nested structures stored in JSONB columns.
  2. ORM read/create/update schemas — one set per SQLAlchemy model, with
     ConfigDict(from_attributes=True) so they can be built directly from ORM rows.

Usage:
    from generative_agents.generated_questions_schemas import (
        QuestionBriefRead,
        GeneratedQuestionCreate,
        HITLReviewQueueUpdate,
        ...
    )
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# ===========================================================================
# JSONB field schemas
# ===========================================================================


class QuestionPartSchema(BaseModel):
    """Structure of each element in QuestionScaffold.parts."""

    model_config = ConfigDict(extra="forbid")

    part_label: str = Field(..., min_length=1, max_length=10, examples=["a", "b", "i"])
    marks: int = Field(..., ge=1, le=25)
    command_word: str = Field(..., min_length=1, max_length=80, examples=["Explain", "Calculate"])
    skill_assessed: str = Field(
        ..., min_length=1, max_length=200,
        description="AO1 / AO2 / AO3 or free-text skill description.",
    )
    requires_diagram: bool = False
    diagram_type: str | None = Field(
        None, max_length=100,
        description="e.g. 'circuit diagram', 'velocity-time graph'",
    )


class QuestionPartTextSchema(BaseModel):
    """Structure of each element in GeneratedQuestion.parts."""

    model_config = ConfigDict(extra="forbid")

    part_label: str = Field(..., min_length=1, max_length=10)
    text: str = Field(..., min_length=5)
    marks: int = Field(..., ge=1, le=25)
    diagram_needed: bool = False
    diagram_description: str | None = None

    @model_validator(mode="after")
    def diagram_description_required_when_needed(self) -> "QuestionPartTextSchema":
        if self.diagram_needed and not self.diagram_description:
            raise ValueError("diagram_description is required when diagram_needed=True")
        return self


class MarkPointSchema(BaseModel):
    """A single credit-worthy point in a mark scheme part."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(..., min_length=3)
    marks: int = Field(..., ge=1)
    ao: str | None = Field(None, max_length=10, examples=["AO1", "AO2"])
    is_accept: bool = Field(False, description="True for 'accept' / alternative answers.")
    is_reject: bool = Field(False, description="True for 'do not accept' / common errors.")


class LevelDescriptorSchema(BaseModel):
    """One level in a levels-based mark scheme part."""

    model_config = ConfigDict(extra="forbid")

    level: int = Field(..., ge=1)
    descriptor: str = Field(..., min_length=10)
    marks_range: str = Field(..., examples=["1-2", "3-4", "5-6"])
    indicative_content: list[str] = Field(default_factory=list)


class MarkSchemePartSchema(BaseModel):
    """Structure of each element in GeneratedMarkScheme.parts."""

    model_config = ConfigDict(extra="forbid")

    part_label: str = Field(..., min_length=1, max_length=10)
    mark_points: list[MarkPointSchema] = Field(default_factory=list)
    is_levels_based: bool = False
    levels: list[LevelDescriptorSchema] = Field(default_factory=list)
    worked_solution: str | None = None
    part_total_marks: int = Field(..., ge=1, le=25)

    @model_validator(mode="after")
    def validate_levels_consistency(self) -> "MarkSchemePartSchema":
        if self.is_levels_based and not self.levels:
            raise ValueError("levels must be non-empty when is_levels_based=True")
        if not self.is_levels_based and self.levels:
            raise ValueError("levels should be empty when is_levels_based=False")
        return self


# ===========================================================================
# QuestionBrief schemas
# ===========================================================================


class QuestionBriefCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    board: str = Field(..., max_length=50)
    subject: str = Field(..., max_length=100)
    tier: str = Field(..., max_length=20)
    topic: str = Field(..., max_length=200)
    subtopic: str | None = None
    qualification_level: Literal["gcse", "a_level"]
    difficulty_level: Literal["foundation", "higher", "standard"]
    target_marks: int = Field(..., ge=1, le=25)
    question_type: Literal["structured", "extended_response", "mcq", "calculation"]
    priority_score: float | None = None
    years_absent: int | None = None
    is_core_topic: bool | None = None
    requested_topic: str | None = None
    additional_context: dict[str, Any] | None = None
    mlflow_run_id: str | None = None


class QuestionBriefRead(QuestionBriefCreate):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    run_id: str
    created_at: datetime
    updated_at: datetime


# ===========================================================================
# QuestionScaffold schemas
# ===========================================================================


class QuestionScaffoldCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    brief_id: int
    parts: list[QuestionPartSchema]
    total_marks: int = Field(..., ge=1, le=25)
    num_parts: int = Field(..., ge=1)
    requires_diagram: bool = False
    diagram_description: str | None = None
    style_notes: str | None = None
    board_conventions_used: dict[str, Any] | None = None
    style_reference_ids: list[int] | None = None
    mlflow_run_id: str | None = None

    @model_validator(mode="after")
    def parts_match_num_parts(self) -> "QuestionScaffoldCreate":
        if len(self.parts) != self.num_parts:
            raise ValueError(
                f"num_parts={self.num_parts} but len(parts)={len(self.parts)}"
            )
        return self

    @model_validator(mode="after")
    def parts_marks_sum(self) -> "QuestionScaffoldCreate":
        total = sum(p.marks for p in self.parts)
        if total != self.total_marks:
            raise ValueError(
                f"parts marks sum to {total} but total_marks={self.total_marks}"
            )
        return self


class QuestionScaffoldRead(QuestionScaffoldCreate):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    created_at: datetime
    updated_at: datetime


# ===========================================================================
# GeneratedQuestion schemas
# ===========================================================================


class GeneratedQuestionCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    scaffold_id: int
    question_text: str = Field(..., min_length=10)
    parts: list[QuestionPartTextSchema]
    total_marks: int = Field(..., ge=1, le=25)
    generation_attempt: int = Field(1, ge=1, le=5)
    status: Literal["draft", "approved", "rejected"] = "draft"
    rejection_reasons: list[str] | None = None
    rejection_feedback_addressed: bool = False
    quality_rules_snapshot: dict[str, Any] | None = None
    mlflow_run_id: str | None = None


class GeneratedQuestionRead(GeneratedQuestionCreate):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    created_at: datetime
    updated_at: datetime


class GeneratedQuestionUpdate(BaseModel):
    """Partial update — only status and rejection fields are mutable post-creation."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["draft", "approved", "rejected"] | None = None
    rejection_reasons: list[str] | None = None
    rejection_feedback_addressed: bool | None = None


# ===========================================================================
# GeneratedMarkScheme schemas
# ===========================================================================


class GeneratedMarkSchemeCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    generated_question_id: int
    parts: list[MarkSchemePartSchema]
    total_marks: int = Field(..., ge=1, le=25)
    board: str = Field(..., max_length=50)
    subject: str = Field(..., max_length=100)
    topic: str = Field(..., max_length=200)
    missing_key_terms: list[str] | None = None
    levels_based_parts: list[str] | None = None
    generation_attempt: int = Field(1, ge=1)
    status: Literal["draft", "approved", "rejected"] = "draft"
    mlflow_run_id: str | None = None


class GeneratedMarkSchemeRead(GeneratedMarkSchemeCreate):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    created_at: datetime
    updated_at: datetime


class GeneratedMarkSchemeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["draft", "approved", "rejected"] | None = None


# ===========================================================================
# QuestionQAResult schemas
# ===========================================================================


class QuestionQAResultCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    generated_question_id: int
    generated_mark_scheme_id: int
    generation_attempt: int = Field(..., ge=1)

    score_curriculum_alignment: float | None = Field(None, ge=0, le=20)
    score_cognitive_demand: float | None = Field(None, ge=0, le=15)
    score_language_clarity: float | None = Field(None, ge=0, le=15)
    score_mark_scheme_quality: float | None = Field(None, ge=0, le=20)
    score_originality: float | None = Field(None, ge=0, le=10)
    score_board_authenticity: float | None = Field(None, ge=0, le=10)
    score_pedagogical_value: float | None = Field(None, ge=0, le=10)
    total_score: float | None = Field(None, ge=0, le=100)

    verdict: Literal["pass", "hitl", "fail"]
    confidence: float | None = Field(None, ge=0.0, le=1.0)
    send_back_to_agent: Literal["question_writer", "mark_scheme_writer"] | None = None
    rejection_reasons: list[str] | None = None
    improvement_suggestions: list[str] | None = None
    similarity_matches: list[dict[str, Any]] | None = None
    originality_checked: bool = False
    mlflow_run_id: str | None = None

    @field_validator("total_score", mode="before")
    @classmethod
    def coerce_score(cls, v: Any) -> float | None:
        if v is None:
            return None
        return round(float(v), 2)


class QuestionQAResultRead(QuestionQAResultCreate):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    created_at: datetime
    updated_at: datetime


# ===========================================================================
# ApprovedQuestion schemas
# ===========================================================================


class ApprovedQuestionCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    generated_question_id: int
    board: str = Field(..., max_length=50)
    subject: str = Field(..., max_length=100)
    tier: str = Field(..., max_length=20)
    topic: str = Field(..., max_length=200)
    qualification_level: Literal["gcse", "a_level"]
    difficulty_level: Literal["foundation", "higher", "standard"]
    question_type: Literal["structured", "extended_response", "mcq", "calculation"]
    total_marks: int = Field(..., ge=1, le=25)
    question_text: str = Field(..., min_length=10)
    parts: list[QuestionPartTextSchema]
    qa_score: float | None = Field(None, ge=0, le=100)
    approved_via: Literal["auto_qa", "hitl"]
    approved_by: str | None = None
    approved_at: datetime | None = None
    mlflow_run_id: str | None = None


class ApprovedQuestionRead(ApprovedQuestionCreate):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    created_at: datetime
    updated_at: datetime


# ===========================================================================
# ApprovedMarkScheme schemas
# ===========================================================================


class ApprovedMarkSchemeCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    approved_question_id: int
    generated_mark_scheme_id: int
    parts: list[MarkSchemePartSchema]
    total_marks: int = Field(..., ge=1, le=25)
    board: str = Field(..., max_length=50)
    subject: str = Field(..., max_length=100)
    topic: str = Field(..., max_length=200)
    missing_key_terms: list[str] | None = None
    mlflow_run_id: str | None = None


class ApprovedMarkSchemeRead(ApprovedMarkSchemeCreate):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    created_at: datetime
    updated_at: datetime


# ===========================================================================
# HITLReviewQueue schemas
# ===========================================================================


class HITLReviewQueueCreate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    generated_question_id: int
    generated_mark_scheme_id: int
    qa_score: float | None = Field(None, ge=0, le=100)
    routing_reason: str | None = None
    rejection_reasons: list[str] | None = None
    improvement_suggestions: list[str] | None = None
    status: Literal["pending", "in_review", "approved", "rejected", "edited"] = "pending"
    priority: int = Field(5, ge=1, le=10)
    assigned_to: str | None = None
    mlflow_run_id: str | None = None


class HITLReviewQueueRead(HITLReviewQueueCreate):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    id: int
    reviewed_at: datetime | None
    reviewed_by: str | None
    edited_question_text: str | None
    edited_parts: list[dict[str, Any]] | None
    edited_mark_scheme_parts: list[dict[str, Any]] | None
    reviewer_notes: str | None
    created_at: datetime
    updated_at: datetime


class HITLReviewQueueUpdate(BaseModel):
    """Fields a reviewer can change during review."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["pending", "in_review", "approved", "rejected", "edited"] | None = None
    priority: int | None = Field(None, ge=1, le=10)
    assigned_to: str | None = None
    reviewed_at: datetime | None = None
    reviewed_by: str | None = None
    edited_question_text: str | None = None
    edited_parts: list[dict[str, Any]] | None = None
    edited_mark_scheme_parts: list[dict[str, Any]] | None = None
    reviewer_notes: str | None = None
