# orchestrators/thin_slice.py
from __future__ import annotations

from typing import List

from src.database.session import get_session
from src.database.manager import DatabaseManager, atomic_transaction
from src.utils.context_manager import ContextStore
from src.utils.domain_types import (
    ExamMetadata,
    ExtractedQuestion,
    ProcessingResult,
)
from src.utils.logger import get_logger

logger = get_logger(__name__)


class ThinSliceOrchestrator:
    """
    Very small end-to-end orchestrator to test:
    - DB Session
    - DB Manager
    - Exam creation
    - Question creation
    - Context store integration
    """

    def __init__(self):
        self.context_store = ContextStore()

    def run(self) -> ProcessingResult:
        """
        Runs a simple deterministic workflow:
          1. Create Exam
          2. Create 2 Questions
          3. Populate ContextStore
          4. Save to DB (atomic)
          5. Return ProcessingResult

        No PDF logic, no agents.
        """

        # Fake exam metadata
        metadata = ExamMetadata(
            exam_board="AQA",
            subject="Chemistry",
            tier="Higher",
            paper_number="10",
            exam_month="November",
            exam_year=2024,
        )

        # Fake extracted questions
        extracted_questions: List[ExtractedQuestion] = [
            ExtractedQuestion(
                question_number=1,
                sub_question_number=None,
                question_text="State the chemical formula of table salt.",
                marks=1,
                page_numbers=[1],
                category="Chemistry",
                subcategory="Basics",
                difficulty_level="Easy",
                tags=["formula", "basics"],
            ),
            ExtractedQuestion(
                question_number=2,
                sub_question_number=1,
                question_text="Explain why salt reacts vigorously with water.",
                marks=3,
                page_numbers=[1],
                category="Chemistry",
                subcategory="Reactivity",
                difficulty_level="Medium",
                tags=["reactivity", "sodium"],
            ),
        ]

        # Orchestrator context key
        ctx_key = "thin-slice-test"

        try:
            with get_session() as session:
                db = DatabaseManager(session)

                with atomic_transaction(session):
                    # 1. Create or find exam
                    exam = db.get_or_create_exam(metadata)
                    logger.info(f"Exam created/found with ID: {exam.examid}")

                    # 2. Initialize context store
                    ctx = self.context_store.create_context(
                        key=ctx_key,
                        exam_id=exam.examid
                    )

                    # 3. Save each question
                    for q in extracted_questions:
                        question = db.save_question(exam.examid, q)

                        # Build a question reference, e.g. "1" or "2a"
                        if q.sub_question_number:
                            ref = f"{q.question_number}{chr(96 + q.sub_question_number)}"
                        else:
                            ref = f"{q.question_number}"

                        # Register in context
                        ctx.register_question(ref, question.questionid)

                        logger.info(
                            f"Saved question {ref} → questionid={question.questionid}"
                        )

                # If code reaches here, everything committed successfully
                return ProcessingResult(
                    success=True,
                    exam_id=exam.examid,
                    questions_created=len(extracted_questions),
                    answers_created=0,
                    warnings=[],
                    errors=[],
                )

        except Exception as e:
            logger.exception("Thin slice orchestrator failed.")
            return ProcessingResult(
                success=False,
                exam_id=None,
                questions_created=0,
                answers_created=0,
                warnings=[],
                errors=[str(e)],
            )
