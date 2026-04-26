"""
generative_agents
═════════════════
AI-powered exam question generation for UK GCSE and A-Level.

Five-agent pipeline
───────────────────
  Agent 1  TopicIntelligenceAgent    Analyse question bank, produce QuestionBrief
  Agent 2  QuestionArchitectAgent    Design question structure → QuestionScaffold
  Agent 3  QuestionWriterAgent       Write original question text → GeneratedQuestion
  Agent 4  MarkSchemeAgent           Generate examiner-ready mark scheme
  Agent 5  QAExaminerAgent           Quality gate (7-dimension scoring, HITL routing)

Orchestrator
────────────
  QuestionGenerationOrchestrator    Ties all five agents into a single async call

Data layer
──────────
  generated_questions.py            SQLAlchemy 2.0 ORM models (gen_* tables)
  generated_questions_schemas.py    Pydantic v2 JSONB field + Read/Create/Update schemas
"""

from generative_agents.pipeline_orchestrator import (
    PipelineResult,
    QuestionGenerationOrchestrator,
)
from generative_agents.topic_intelligence_agent import TopicIntelligenceAgent
from generative_agents.question_architect_agent import QuestionArchitectAgent
from generative_agents.question_writer_agent import QuestionWriterAgent
from generative_agents.mark_scheme_agent import MarkSchemeAgent
from generative_agents.qa_examiner_agent import QAExaminerAgent

__all__ = [
    # Orchestrator
    "QuestionGenerationOrchestrator",
    "PipelineResult",
    # Individual agents (for direct use or testing)
    "TopicIntelligenceAgent",
    "QuestionArchitectAgent",
    "QuestionWriterAgent",
    "MarkSchemeAgent",
    "QAExaminerAgent",
]
