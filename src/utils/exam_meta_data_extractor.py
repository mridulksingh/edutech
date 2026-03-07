from __future__ import annotations

import re
from typing import Optional
from src.utils.logger import get_logger
from src.utils.domain_types import ExamMetadata

logger = get_logger(__name__)


class ExamMetadataExtractor:

    BOARD_PATTERNS = {
        "aqa": "AQA",
        "edexcel": "Edexcel",
        "pearson": "Edexcel",
        "ocr": "OCR",
        "cie": "CIE",
        "cambridge": "CIE",
        "caie": "CIE",
    }

    SUBJECT_PATTERNS = {
        "chem": "Chemistry",
        "bio": "Biology",
        "phys": "Physics",
        "math": "Mathematics",
        "maths": "Mathematics",
        "econ": "Economics",
        "bus": "Business",
        "psych": "Psychology",
        "soc": "Sociology",
        "comp": "Computer Science",
        "cs": "Computer Science",
        "geo": "Geography",
        "hist": "History",
        "eng lit": "English Literature",
        "eng lang": "English Language",
    }

    QUALIFICATION_PATTERNS = {
        "gcse": "GCSE",
        "a level": "A-Level",
        "a-level": "A-Level",
        "alevel": "A-Level",
        "as level": "AS",
        "as-level": "AS",
        "international a level": "IAL",
        "ial": "IAL",
        "ial": "IAL",
    }

    MONTHS = [
        "january", "february", "march", "april", "may",
        "june", "july", "august", "september",
        "october", "november", "december"
    ]

    # ------------------------------------------------------------------

    def extract_metadata(
        self,
        pdf_path: str,
        first_page_text: Optional[str] = None,
    ) -> ExamMetadata:

        filename_meta = self.extract_from_filename(pdf_path)
        content_meta = self.extract_from_pdf_content(first_page_text or "")

        meta = self._merge(filename_meta, content_meta)
        return self._normalize(meta)

    # ------------------------------------------------------------------
    # FILENAME EXTRACTION
    # ------------------------------------------------------------------

    def extract_from_filename(self, filename: str) -> ExamMetadata:
        name = filename.lower()

        # Exam board
        exam_board = None
        for key, val in self.BOARD_PATTERNS.items():
            if key in name:
                exam_board = val

        # Subject
        subject = None
        for key, val in self.SUBJECT_PATTERNS.items():
            if key in name:
                subject = val

        # Qualification
        qualification = None
        for key, val in self.QUALIFICATION_PATTERNS.items():
            if key in name:
                qualification = val

        # Tier (GCSE only)
        tier = None
        if "higher" in name:
            tier = "Higher"
        if "foundation" in name:
            tier = "Foundation"

        # Paper number
        papernum = None
        match = re.search(r"paper[_\s-]*(\d+[a-zA-Z]?)", name)
        if match:
            papernum = match.group(1)

        # Year
        year = None
        year_match = re.search(r"(20\d{2})", name)
        if year_match:
            year = int(year_match.group(1))

        # Month
        month = None
        for m in self.MONTHS:
            if m[:3] in name:  # "jun" for June
                month = m.capitalize()

        # Spec codes: patterns like H556/02, 9EC0_01, etc.
        spec_code = None
        spec_match = re.search(r"([A-Za-z0-9]{3,5}[\-_]?\d{2,3}\/?\d{1,2})", name)
        if spec_match:
            spec_code = spec_match.group(1)

        return ExamMetadata(
            exam_board=exam_board,
            subject=subject,
            qualification_level=qualification,
            tier=tier,
            paper_number=papernum,
            spec_code=spec_code,
            exam_month=month,
            exam_year=year,
        )

    # ------------------------------------------------------------------
    # FIRST PAGE CONTENT EXTRACTION
    # ------------------------------------------------------------------

    def extract_from_pdf_content(self, text: str) -> ExamMetadata:
        t = text.lower()

        exam_board = next(
            (v for k, v in self.BOARD_PATTERNS.items() if k in t), None
        )

        subject = next(
            (v for k, v in self.SUBJECT_PATTERNS.items() if k in t), None
        )

        qualification = next(
            (v for k, v in self.QUALIFICATION_PATTERNS.items() if k in t), None
        )

        # Paper detection
        papernum = None
        match = re.search(r"paper\s*(\d+[a-zA-Z]?)", t)
        if match:
            papernum = match.group(1)

        # Spec codes
        spec_code = None
        spec_match = re.search(r"([A-Za-z0-9]{3,5}[\-_]?\d{2,3}\/?\d{1,2})", t)
        if spec_match:
            spec_code = spec_match.group(1)

        # Month
        month = next((m.capitalize() for m in self.MONTHS if m in t), None)

        # Year
        year = None
        year_match = re.search(r"(20\d{2})", t)
        if year_match:
            year = int(year_match.group(1))

        return ExamMetadata(
            exam_board=exam_board,
            subject=subject,
            qualification_level=qualification,
            paper_number=papernum,
            spec_code=spec_code,
            exam_month=month,
            exam_year=year,
        )

    # ------------------------------------------------------------------
    # MERGING / NORMALIZATION
    # ------------------------------------------------------------------

    def _merge(self, a: ExamMetadata, b: ExamMetadata) -> ExamMetadata:
        return ExamMetadata(
            exam_board=b.exam_board or a.exam_board,
            subject=b.subject or a.subject,
            qualification_level=b.qualification_level or a.qualification_level,
            tier=b.tier or a.tier,
            paper_number=b.paper_number or a.paper_number,
            spec_code=b.spec_code or a.spec_code,
            exam_month=b.exam_month or a.exam_month,
            exam_year=b.exam_year or a.exam_year,
        )

    def _normalize(self, m: ExamMetadata) -> ExamMetadata:
        # Normalize subject casing
        if m.subject:
            m.subject = m.subject.title()

        # Normalize qualification
        if m.qualification_level == "AS":
            m.qualification_level = "AS Level"
        if m.qualification_level == "IAL":
            m.qualification_level = "International A-Level"

        # Normalize paper number
        if m.paper_number:
            m.paper_number = m.paper_number.replace("paper", "").strip()

        return m
