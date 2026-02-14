# utils/context_manager.py
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, List

from utils.logger import get_logger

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
