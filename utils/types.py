from __future__ import annotations
from dataclasses import dataclass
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
    start_position: Optional[Tuple[int, int]] = None   # (page, line)
    end_position: Optional[Tuple[int, int]] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficulty_level: Optional[str] = None
    tags: Optional[List[str]] = None
    total_marks: Optional[int] = None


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


from pydantic import BaseModel, Field
from typing import Optional


@dataclass
class OldExamMetadata(BaseModel):
    exam_board: Optional[str] = Field(None, description="AQA, Edexcel, OCR, CAIE, etc.")
    subject: Optional[str] = None
    level: Optional[str] = Field(
        None,
        description="GCSE, AS, A-Level, International A-Level (IAL)"
    )
    exam_type: Optional[str] = Field(
        None,
        description="Paper 1 / Paper 2 / MS / QP / Route A / Route B, etc."
    )
    tier: Optional[str] = Field(
        None,
        description="For GCSE: Foundation/Higher; For others: null"
    )
    paper_number: Optional[str] = None
    exam_month: Optional[str] = None
    exam_year: Optional[int] = None
    

@dataclass
class ExamMetadata(BaseModel):
    exam_board: Optional[str] =  Field(None, description="AQA, Edexcel, OCR, CAIE, etc.")       # AQA, Edexcel, OCR
    subject: Optional[str] = Field(None, description = "Chemistry, Psychology, etc.")
    qualification_level: Optional[str] = Field(None, description="GCSE, AS, A-Level, International A-Level (IAL)")
    tier: Optional[str] = Field(None, description="For GCSE: Foundation/Higher; For others: null")             # Higher/Foundation (GCSE only)
    paper_number: Optional[str] = Field(None, description="Paper 1 / Paper 2 / MS / QP / Route A / Route B, etc."
    )     # "1", "2", "1H", etc.
    spec_code: Optional[str] = None        # e.g., "H556/02", "9EC0/01"
    exam_month: Optional[str] = None
    exam_year: Optional[int] = None
    board_code: Optional[str] = None        # optional field for board code
# -------------------------------
# PROCESSING RESULTS
# -------------------------------

@dataclass
class ProcessingResult(BaseModel):
    success: bool
    exam_id: Optional[int] = None
    questions_created: int = 0
    answers_created: int = 0
    warnings: List[str] = []
    errors: List[str] = []
