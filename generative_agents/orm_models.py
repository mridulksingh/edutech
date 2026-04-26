"""
SQLAlchemy 2.0 ORM models for the AI question-generation pipeline.

All tables live in the ``gen`` schema of trainingdb, keeping them cleanly
separated from the legacy question-bank tables in ``public``.

Import pattern (used by every agent):
    from generative_agents.orm_models import QuestionBriefORM, ...
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


# ---------------------------------------------------------------------------
# Declarative base — separate from the legacy src.database.models.Base so the
# two metadata graphs never interfere with each other.
# ---------------------------------------------------------------------------

class _GenBase(DeclarativeBase):
    pass


# Shorthand: all tables live in the gen schema
_SCHEMA = "gen"


# ---------------------------------------------------------------------------
# 1. QuestionBriefORM  (TopicIntelligenceAgent output)
# ---------------------------------------------------------------------------

class QuestionBriefORM(_GenBase):
    __tablename__ = "question_briefs"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    subtopic: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    priority_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    last_appeared: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    suggested_marks: Mapped[int] = mapped_column(Integer, nullable=False)
    difficulty: Mapped[str] = mapped_column(String(20), nullable=False)
    command_word: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    related_topics_to_avoid: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    mlflow_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(
        nullable=False, server_default=func.now()
    )


# ---------------------------------------------------------------------------
# 2. QuestionScaffoldORM  (QuestionArchitectAgent output)
# ---------------------------------------------------------------------------

class QuestionScaffoldORM(_GenBase):
    __tablename__ = "question_scaffolds"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)
    num_parts: Mapped[int] = mapped_column(Integer, nullable=False)
    requires_image: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    image_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    image_description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    stimulus_type: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    parts_json: Mapped[list] = mapped_column(JSONB, nullable=False)
    board_conventions_applied: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    style_reference_ids: Mapped[Optional[list]] = mapped_column(ARRAY(Integer), nullable=True)
    mlflow_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(
        nullable=False, server_default=func.now(), onupdate=func.now()
    )


# ---------------------------------------------------------------------------
# 3. GeneratedQuestionORM  (QuestionWriterAgent output)
# ---------------------------------------------------------------------------

class GeneratedQuestionORM(_GenBase):
    __tablename__ = "generated_questions"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    brief_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    scaffold_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    subtopic: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    question_stem: Mapped[str] = mapped_column(Text, nullable=False)
    stimulus: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parts_json: Mapped[list] = mapped_column(JSONB, nullable=False)
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)
    generation_attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    has_diagram: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    has_stimulus: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    style_reference_ids: Mapped[Optional[list]] = mapped_column(ARRAY(Integer), nullable=True)
    rejection_feedback_addressed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    mlflow_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(
        nullable=False, server_default=func.now(), onupdate=func.now()
    )


# ---------------------------------------------------------------------------
# 4. GeneratedMarkSchemeORM  (MarkSchemeAgent output)
# ---------------------------------------------------------------------------

class GeneratedMarkSchemeORM(_GenBase):
    __tablename__ = "generated_mark_schemes"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generated_question_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)
    board_format_applied: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    generation_attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_levels_based: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    has_worked_solution: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    parts_json: Mapped[list] = mapped_column(JSONB, nullable=False)
    missing_key_terms: Mapped[Optional[list]] = mapped_column(ARRAY(Text), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    mlflow_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(
        nullable=False, server_default=func.now(), onupdate=func.now()
    )


# ---------------------------------------------------------------------------
# 5. ApprovedQuestionORM  (QAExaminerAgent — PASS path)
# ---------------------------------------------------------------------------

class ApprovedQuestionORM(_GenBase):
    __tablename__ = "approved_questions"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generated_question_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    subtopic: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    question_stem: Mapped[str] = mapped_column(Text, nullable=False)
    parts_json: Mapped[list] = mapped_column(JSONB, nullable=False)
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)
    difficulty: Mapped[str] = mapped_column(String(20), nullable=False)
    year_generated: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    question_text_search: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    qa_score: Mapped[Optional[float]] = mapped_column(Numeric(6, 2), nullable=True)
    mlflow_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())


# ---------------------------------------------------------------------------
# 6. ApprovedMarkSchemeORM
# ---------------------------------------------------------------------------

class ApprovedMarkSchemeORM(_GenBase):
    __tablename__ = "approved_mark_schemes"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    approved_question_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    generated_mark_scheme_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    total_marks: Mapped[int] = mapped_column(Integer, nullable=False)
    board_format_applied: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    parts_json: Mapped[list] = mapped_column(JSONB, nullable=False)
    mlflow_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())


# ---------------------------------------------------------------------------
# 7. HITLReviewQueueORM
# ---------------------------------------------------------------------------

class HITLReviewQueueORM(_GenBase):
    __tablename__ = "hitl_review_queue"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generated_question_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    generated_mark_scheme_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    qa_score: Mapped[Optional[float]] = mapped_column(Numeric(6, 2), nullable=True)
    failure_reasons: Mapped[Optional[list]] = mapped_column(ARRAY(Text), nullable=True)
    specific_fixes: Mapped[Optional[list]] = mapped_column(ARRAY(Text), nullable=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    mlflow_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    agent_pipeline_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())
    updated_at: Mapped[str] = mapped_column(
        nullable=False, server_default=func.now(), onupdate=func.now()
    )


# ---------------------------------------------------------------------------
# 8. QuestionQAResultORM
# ---------------------------------------------------------------------------

class QuestionQAResultORM(_GenBase):
    __tablename__ = "question_qa_results"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    generated_question_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    generated_mark_scheme_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    score_answerability: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    score_ambiguity: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    score_difficulty_match: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    score_board_authenticity: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    score_markscheme_completeness: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    score_fairness: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    score_originality: Mapped[Optional[float]] = mapped_column(Numeric(5, 2), nullable=True)
    total_score: Mapped[Optional[float]] = mapped_column(Numeric(6, 2), nullable=True)
    passed: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    confidence: Mapped[Optional[float]] = mapped_column(Numeric(4, 3), nullable=True)
    verdict: Mapped[str] = mapped_column(String(20), nullable=False)
    rejection_reasons: Mapped[Optional[list]] = mapped_column(ARRAY(Text), nullable=True)
    specific_fixes: Mapped[Optional[list]] = mapped_column(ARRAY(Text), nullable=True)
    send_back_to_agent: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    requires_human_review: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    mlflow_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())


# ---------------------------------------------------------------------------
# 9. PipelineErrorORM
# ---------------------------------------------------------------------------

class PipelineErrorORM(_GenBase):
    __tablename__ = "pipeline_errors"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    board: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    subject: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    topic: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    error_type: Mapped[str] = mapped_column(String(100), nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    traceback_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    mlflow_run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())


# ---------------------------------------------------------------------------
# 10. BoardConventionsORM  (read-only config)
# ---------------------------------------------------------------------------

class BoardConventionsORM(_GenBase):
    __tablename__ = "board_conventions"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    command_word_rules: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    mark_range_rules: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    stimulus_types: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    formatting_rules: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())


# ---------------------------------------------------------------------------
# 11. QuestionQualityRulesORM  (read-only config)
# ---------------------------------------------------------------------------

class QuestionQualityRulesORM(_GenBase):
    __tablename__ = "question_quality_rules"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    phrases_to_avoid: Mapped[Optional[list]] = mapped_column(ARRAY(Text), nullable=True)
    structural_antipatterns: Mapped[Optional[list]] = mapped_column(ARRAY(Text), nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())


# ---------------------------------------------------------------------------
# 12. BoardMarkschemeRulesORM  (read-only config)
# ---------------------------------------------------------------------------

class BoardMarkschemeRulesORM(_GenBase):
    __tablename__ = "board_markscheme_rules"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    separator_conventions: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    levels_descriptors_template: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    annotation_rules: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    calculation_answer_format: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())


# ---------------------------------------------------------------------------
# 13. TopicContentRulesORM  (read-only config)
# ---------------------------------------------------------------------------

class TopicContentRulesORM(_GenBase):
    __tablename__ = "topic_content_rules"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    board: Mapped[str] = mapped_column(String(50), nullable=False)
    subject: Mapped[str] = mapped_column(String(100), nullable=False)
    topic: Mapped[str] = mapped_column(String(200), nullable=False)
    key_terms_required: Mapped[Optional[list]] = mapped_column(ARRAY(Text), nullable=True)
    common_misconceptions: Mapped[Optional[list]] = mapped_column(ARRAY(Text), nullable=True)
    acceptable_alternative_phrasings: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())


# ---------------------------------------------------------------------------
# 14. QARubricORM  (read-only config)
# ---------------------------------------------------------------------------

class QARubricORM(_GenBase):
    __tablename__ = "qa_rubrics"
    __table_args__ = {"schema": _SCHEMA}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    board: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    tier: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    weights: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    pass_threshold: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False, default=85)
    max_score: Mapped[float] = mapped_column(Numeric(6, 2), nullable=False, default=100)
    created_at: Mapped[str] = mapped_column(nullable=False, server_default=func.now())
