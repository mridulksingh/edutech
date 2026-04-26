from __future__ import annotations
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Dict


# -------------------------------
# PAGE-LEVEL DATA MODELS
# -------------------------------

@dataclass
class ImageData:
    image_bytes: bytes
    bbox: Tuple[float, float, float, float]   # left, top, right, bottom
    page: int
    index: int


@dataclass
class TableData:
    structure: List[List[str]]                # 2D list of cell values
    bbox: Tuple[float, float, float, float]
    page: int
    index: int


@dataclass
class QuestionPageData:
    page_number: int
    text: str
    images: List[ImageData]
    tables: List[TableData]


@dataclass
class AnswerPageData:
    page_number: int
    text: str
    tables: List[TableData]


# -------------------------------
# EXTRACTION MODELS (AGENT OUTPUT)
# -------------------------------

@dataclass
class ExtractedQuestion:
    question_number: int
    sub_question_number: Optional[int]
    question_text: str
    marks: Optional[int]
    page_numbers: List[int]
    question_text_raw: Optional[str] = None
    question_text_latex: Optional[str] = None
    start_position: Optional[Tuple[int, int]] = None   # (page, line)
    end_position: Optional[Tuple[int, int]] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficulty_level: Optional[str] = None
    tags: Optional[List[str]] = None
    total_marks: Optional[int] = None
    is_mcq: bool = False


@dataclass
class ExtractedAnswer:
    question_reference: str     # like "1", "1a", "3(b)"
    answer_text: str
    extra_information: Optional[str]
    mark: Optional[int]
    ao: Optional[str]
    spec_ref: Optional[str]
    page_numbers: List[int]


# -------------------------------
# MARKING SCHEME
# -------------------------------

@dataclass
class MarkingSchemeLevelData:
    level: int
    descriptor: str
    marks_range: str


@dataclass
class MarkingSchemeData:
    indicative_content: Optional[str]
    levels: List[MarkingSchemeLevelData]


# -------------------------------
# EXAM METADATA
# -------------------------------


from typing import Optional


@dataclass
class OldExamMetadata:
    exam_board: Optional[str] = None
    subject: Optional[str] = None
    level: Optional[str] = None
    exam_type: Optional[str] = None
    tier: Optional[str] = None
    paper_number: Optional[str] = None
    exam_month: Optional[str] = None
    exam_year: Optional[int] = None


@dataclass
class ExamMetadata:
    exam_board: Optional[str] = None
    subject: Optional[str] = None
    # legacy alias used across codebase
    level: Optional[str] = None
    qualification_level: Optional[str] = None
    tier: Optional[str] = None
    paper_number: Optional[str] = None
    spec_code: Optional[str] = None
    exam_month: Optional[str] = None
    exam_year: Optional[int] = None
    board_code: Optional[str] = None
# -------------------------------
# PROCESSING RESULTS
# -------------------------------

@dataclass
class ProcessingResult:
    success: bool
    exam_id: Optional[int] = None
    questions_created: int = 0
    answers_created: int = 0
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
