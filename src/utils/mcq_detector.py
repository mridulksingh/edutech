from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from src.utils.context_manager import QuestionContext


@dataclass
class MCQDetectionResult:
    is_mcq_page: bool
    mcq_question_refs: List[str] = field(default_factory=list)
    has_images: bool = False
    has_tables: bool = False
    image_refs: List[dict] = field(default_factory=list)
    table_refs: List[dict] = field(default_factory=list)
    confidence: float = 0.0


_OPTION_LINE = re.compile(r"^\s*[A-D]\s+.{5,}")
_MARKS_LINE = re.compile(r"\[\s*(\d+)\s+marks?\s*\]", re.IGNORECASE)
_SUBQ_ALPHA = re.compile(r"\(\s*[a-e]\s*\)", re.IGNORECASE)
_SUBQ_ROMAN = re.compile(r"\(\s*[ivx]+\s*\)", re.IGNORECASE)
_SEC_A = re.compile(r"\bsection\s+a\b", re.IGNORECASE)

# Common MCQ question numbering patterns.
_AQA_SINGLE = re.compile(r"^\s*0\s*([1-9])\s*$")
_AQA_DOUBLE = re.compile(r"^\s*([1-3])\s*([0-9])\s*$")
_PLAIN_NUM = re.compile(r"^\s*(\d{1,2})\s*$")


def _extract_mcq_refs(lines: List[str]) -> List[Tuple[str, int]]:
    refs: List[Tuple[str, int]] = []
    seen = set()

    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line:
            continue

        qn: Optional[int] = None
        m = _AQA_SINGLE.match(line)
        if m:
            qn = int(f"0{m.group(1)}")
        else:
            m = _AQA_DOUBLE.match(line)
            if m:
                qn = int(m.group(1) + m.group(2))
            else:
                m = _PLAIN_NUM.match(line)
                if m:
                    qn = int(m.group(1))

        if qn is None:
            continue
        if not (1 <= qn <= 60):
            continue
        ref = f"{qn:02d}"
        if ref in seen:
            continue
        seen.add(ref)
        refs.append((ref, i))

    return refs


def _question_ranges(ref_idx: List[Tuple[str, int]], line_count: int, line_h: float) -> List[Tuple[float, float]]:
    ranges: List[Tuple[float, float]] = []
    for i, (_ref, idx) in enumerate(ref_idx):
        next_idx = ref_idx[i + 1][1] if i + 1 < len(ref_idx) else max(line_count - 1, idx)
        y0 = idx * line_h
        y1 = next_idx * line_h
        if y1 < y0:
            y1 = y0
        ranges.append((y0, y1))
    return ranges


def _near_any_range(y: float, ranges: List[Tuple[float, float]], margin: float = 150.0) -> bool:
    for r0, r1 in ranges:
        if (r0 - margin) <= y <= (r1 + margin):
            return True
    return False


def detect_mcq_block(page: dict, context: QuestionContext) -> MCQDetectionResult:
    page_number = int(page.get("page_number", 0))
    text = page.get("text", "") or ""
    lines = text.splitlines()
    line_h = 792.0 / max(len(lines), 1)

    confidence = 0.0

    # 1) Option patterns with 4 consecutive option lines.
    max_run = 0
    run = 0
    for line in lines:
        if _OPTION_LINE.match(line):
            run += 1
            if run > max_run:
                max_run = run
        else:
            run = 0
    has_consecutive_options = max_run >= 4
    if has_consecutive_options:
        confidence += 0.5

    # 2) Single-answer instruction text.
    low = text.lower()
    if ("circle one answer" in low) or ("shade one box" in low) or ("tick one box" in low):
        confidence += 0.2

    # 3) Section A near top of page.
    top_n = max(1, len(lines) // 4)
    top_text = "\n".join(lines[:top_n])
    if _SEC_A.search(top_text):
        confidence += 0.15

    # 4) Absence of multi-part sub-question patterns.
    if not _SUBQ_ALPHA.search(text) and not _SUBQ_ROMAN.search(text):
        confidence += 0.1

    # 5) Marks-per-question check: all marks on this page are 1.
    marks = [int(m.group(1)) for m in _MARKS_LINE.finditer(text)]
    if marks and all(m == 1 for m in marks):
        confidence += 0.1

    confidence = min(1.0, confidence)
    is_mcq_page = confidence >= 0.5

    # Extract question refs and rough y-ranges.
    ref_with_idx = _extract_mcq_refs(lines)
    mcq_question_refs = [ref for ref, _ in ref_with_idx]
    ranges = _question_ranges(ref_with_idx, len(lines), line_h)

    image_refs: List[dict] = []
    table_refs: List[dict] = []

    if is_mcq_page and ranges:
        for img in page.get("images", []) or []:
            bbox = img.get("bbox") or [0, 0, 0, 0]
            y0 = float(bbox[1]) if len(bbox) > 1 else 0.0
            if _near_any_range(y0, ranges, margin=150.0):
                image_refs.append(img)

        for tbl in page.get("tables", []) or []:
            bbox = tbl.get("bbox") or [0, 0, 0, 0]
            y0 = float(bbox[1]) if len(bbox) > 1 else 0.0
            if _near_any_range(y0, ranges, margin=150.0):
                table_refs.append(tbl)

    has_images = len(image_refs) > 0
    has_tables = len(table_refs) > 0

    # Context transitions.
    if is_mcq_page and not context.in_mcq_block:
        context.enter_mcq_block(page_number)
    elif (not is_mcq_page) and context.in_mcq_block:
        context.exit_mcq_block(page_number - 1)

    if mcq_question_refs:
        context.last_mcq_question_number = mcq_question_refs[-1]

    return MCQDetectionResult(
        is_mcq_page=is_mcq_page,
        mcq_question_refs=mcq_question_refs,
        has_images=has_images,
        has_tables=has_tables,
        image_refs=image_refs,
        table_refs=table_refs,
        confidence=round(confidence, 3),
    )
