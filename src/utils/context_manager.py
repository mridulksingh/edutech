# utils/context_manager.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, List, Tuple

from src.utils.domain_types import ExamMetadata
from src.utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class QuestionContext:
    """
    Context for a single exam processing run.

    - Tracks question reference mappings, e.g. "1a" -> questionid
    - Remembers current page number
    - Can optionally store partial questions that span pages
    """
    exam_id: Optional[int] = None
    current_page: int = 0

    # "1", "1a", "3b" etc -> questionid
    question_ref_to_id: Dict[str, int] = field(default_factory=dict)

    # optional: partial questions by ref
    partial_questions: Dict[str, str] = field(default_factory=dict)

    # debug / statistics
    processed_pages: List[int] = field(default_factory=list)

    # exam-level metadata
    exam_board: Optional[str] = None
    subject: Optional[str] = None
    qualification_level: Optional[str] = None
    total_marks: Optional[int] = None

    # running extraction state
    extracted_marks_so_far: int = 0
    in_mcq_block: bool = False
    mcq_page_ranges: List[Tuple[int, int]] = field(default_factory=list)
    last_mcq_question_number: Optional[str] = None
    consecutive_llm_fallbacks: int = 0
    global_figure_registry: Dict[str, Tuple[int, int]] = field(default_factory=dict)
    global_table_registry: Dict[str, Tuple[int, int]] = field(default_factory=dict)
    question_nesting_depth: int = 0
    subject_rule_override: Optional[str] = None

    def register_question(self, question_ref: str, question_id: int) -> None:
        self.question_ref_to_id[question_ref] = question_id
        logger.debug(
            "Registered question ref",
            extra={"ref": question_ref, "questionid": question_id},
        )

    def get_question_id(self, question_ref: str) -> Optional[int]:
        return self.question_ref_to_id.get(question_ref)

    def add_partial_question(self, question_ref: str, text: str) -> None:
        self.partial_questions[question_ref] = text

    def get_partial_question(self, question_ref: str) -> Optional[str]:
        return self.partial_questions.get(question_ref)

    def mark_page_processed(self, page_number: int) -> None:
        if page_number not in self.processed_pages:
            self.processed_pages.append(page_number)
        self.current_page = page_number

    def enter_mcq_block(self, start_page: int) -> None:
        self.in_mcq_block = True
        self.mcq_page_ranges.append((start_page, start_page))

    def exit_mcq_block(self, end_page: int) -> None:
        if self.mcq_page_ranges:
            start_page, _ = self.mcq_page_ranges[-1]
            self.mcq_page_ranges[-1] = (start_page, end_page)
        self.in_mcq_block = False

    def is_page_in_mcq_block(self, page_number: int) -> bool:
        return any(start <= page_number <= end for start, end in self.mcq_page_ranges)

    def register_figure(self, label: str, page_number: int, image_index: int) -> None:
        self.global_figure_registry[label] = (page_number, image_index)

    def register_table(self, label: str, page_number: int, table_index: int) -> None:
        self.global_table_registry[label] = (page_number, table_index)

    def record_llm_fallback(self) -> None:
        self.consecutive_llm_fallbacks += 1

    def record_confident_classification(self) -> None:
        self.consecutive_llm_fallbacks = 0

    def add_extracted_marks(self, marks: int) -> None:
        self.extracted_marks_so_far += marks

    def marks_budget_remaining(self) -> Optional[int]:
        if self.total_marks is None:
            return None
        return self.total_marks - self.extracted_marks_so_far


class ContextStore:
    """
    Simple in-memory context store.

    For now we scope it to a single process-run.
    Later this can be swapped out with Redis or another persistent store
    without changing orchestrator code.
    """

    def __init__(self):
        self._contexts: Dict[str, QuestionContext] = {}

    def create_context(self, key: str, exam_id: Optional[int] = None) -> QuestionContext:
        ctx = QuestionContext(exam_id=exam_id)
        self._contexts[key] = ctx
        return ctx

    def get_context(self, key: str) -> Optional[QuestionContext]:
        return self._contexts.get(key)

    def delete_context(self, key: str) -> None:
        if key in self._contexts:
            del self._contexts[key]

    # Helper functions that map directly to the earlier “API” in your design:

    def track_question_context(
        self,
        key: str,
        current_page: int,
    ) -> QuestionContext:
        """
        Update the current page for the given context key
        and return the context.
        """
        ctx = self._contexts.setdefault(key, QuestionContext())
        ctx.mark_page_processed(current_page)
        return ctx

    def maintain_question_numbering(self, key: str) -> Dict[str, int]:
        """
        Return the mapping from question reference ("1a") to questionid
        for a given context key.
        """
        ctx = self._contexts.setdefault(key, QuestionContext())
        return ctx.question_ref_to_id

    def get_question_by_reference(self, key: str, ref: str) -> Optional[int]:
        ctx = self._contexts.get(key)
        if not ctx:
            return None
        return ctx.get_question_id(ref)

    def hydrate_from_metadata(self, key: str, metadata: ExamMetadata) -> None:
        ctx = self._contexts.setdefault(key, QuestionContext())
        ctx.exam_board = metadata.exam_board
        ctx.subject = metadata.subject
        ctx.qualification_level = metadata.qualification_level
