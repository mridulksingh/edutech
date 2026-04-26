from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import openai
import requests
from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError

# Ensure project root is importable when running as a script.
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.database.manager import DatabaseManager, atomic_transaction
from src.database.models import HITLReview
from src.database.session import get_session, init_db
from src.utils.domain_types import ExamMetadata, ExtractedQuestion
from src.utils.exam_meta_data_extractor import ExamMetadataExtractor
from src.utils.feedback_framework_client import FeedbackFrameworkClient
from src.utils.logger import get_logger
import mlflow

mlflow.set_tracking_uri("http://localhost:5000")
mlflow.set_experiment("Edtech")
mlflow.autolog()

logger = get_logger(__name__)

_RE_AQA = re.compile(r"^\s*0\s*([1-9])\s*(?:\.\s*([1-9][0-9]?))?(?:\s|$)")
_RE_AQA_MCQ = re.compile(r"^\s*([0-3])\s*([0-9])(?:\s|$)")
_RE_ALPHA_SUB = re.compile(r"^\s*([1-9][0-9]?)\s*\(\s*([a-z])\s*\)")
_RE_PLAIN = re.compile(r"^\s*([1-9][0-9]?)\s*[.)]\s+\S")
_RE_Q_PREFIX = re.compile(r"^\s*[Qq]uestion\s+([1-9][0-9]?)\b|^\s*[Qq]\.?\s*([1-9][0-9]?)\s*[.)]")


class ExamOutputModel(BaseModel):
    exam_board: Optional[str] = None
    subject: Optional[str] = None
    qualification_level: Optional[str] = None
    tier: Optional[str] = None
    paper_number: Optional[str] = None
    spec_code: Optional[str] = None
    board_code: Optional[str] = None
    exam_month: Optional[str] = None
    exam_year: Optional[int] = None


class ImageRefModel(BaseModel):
    page_number: int
    image_index: int


class TableRefModel(BaseModel):
    page_number: int
    table_index: int


class QuestionOutputModel(BaseModel):
    question_number: Optional[int] = None
    sub_question_number: Optional[int] = None
    question_text: str = Field(min_length=5)
    marks: Optional[int] = None
    total_marks: Optional[int] = None
    page_numbers: List[int] = Field(default_factory=list)
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficulty_level: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    image_refs: List[ImageRefModel] = Field(default_factory=list)
    table_refs: List[TableRefModel] = Field(default_factory=list)
    evidence_start: Optional[str] = None
    evidence_end: Optional[str] = None


class ReviewItemModel(BaseModel):
    review_type: str
    reason: str
    page_from: Optional[int] = None
    page_to: Optional[int] = None
    payload: Dict[str, Any] = Field(default_factory=dict)


class ChunkOutputModel(BaseModel):
    questions: List[QuestionOutputModel] = Field(default_factory=list)
    review_items: List[ReviewItemModel] = Field(default_factory=list)


class LLMQuestionDraft(BaseModel):
    """Output of Pass 1 (LLM extraction). No refs or taxonomy yet."""
    question_number: Optional[int] = None
    sub_question_number: Optional[int] = None
    question_text: str = Field(min_length=5)
    marks: Optional[int] = None
    total_marks: Optional[int] = None
    page_numbers: List[int] = Field(default_factory=list)
    evidence_start: Optional[str] = None
    evidence_end: Optional[str] = None


class LLMChunkDraft(BaseModel):
    questions: List[LLMQuestionDraft] = Field(default_factory=list)
    review_items: List[ReviewItemModel] = Field(default_factory=list)


BASE_EXTRACTION_PROMPT = """You are a structured exam question extractor for UK A-Level and GCSE exam papers
(AQA, Edexcel, OCR, WJEC, CCEA).

## Your ONLY job in this pass
Extract the question structure and verbatim question text.
Do NOT classify topics, do NOT link images or tables.
Return ONLY valid JSON with keys: "questions", "review_items".

## Output schema - each question object
{
  "question_number"      : int | null,
  "sub_question_number"  : int | null,
  "question_text"        : string,
  "marks"                : int | null,
  "total_marks"          : int | null,
  "page_numbers"         : [int],
  "evidence_start"       : string,
  "evidence_end"         : string
}

## Numbering conventions by board
- AQA:     "0 1" = Q1, "0 1 . 2" = Q1 sub-part 2, "0 7"..."3 1" = MCQ Q7-Q31.
            sub_question_number follows the digit after the dot (1, 2, 3 ...).
- Edexcel: "1(a)" = Q1 sub-part 1, "1(b)" = Q1 sub-part 2.
- OCR:     "1 (a)", "2 (b)" same pattern.
- WJEC:    "1.", "1 (a) (i)" - treat each bracketed letter as a new sub-part index.
- Always emit a STEM row (sub_question_number=null) for each question_number even if
  the stem is just an introduction paragraph before sub-parts.
- If context from a previous chunk is in parse_state.last_stem, and the window begins
  mid-question, carry that stem text into the earliest sub-question text.

## question_text rules (LaTeX mode)
- Render ALL math/science notation as LaTeX inline ($...$) or display ($$...$$).
- CRITICAL: every LaTeX command (\\frac, \\sqrt, ^{}, _{}, \\alpha, \\circ, etc.) MUST be inside $...$ delimiters. Never emit a bare \\command outside $.
- Glyph->LaTeX map for UK physics/chemistry PDF artefacts:
    "4\\n2He", "4\\n2 He"           ->  $^{4}_{2}\\text{He}$
    "238\\n92U"                     ->  $^{238}_{92}\\text{U}$
    "3\\n1H"                        ->  $^{3}_{1}\\text{H}$
    "β−", "\\u03b2\\u2212"         ->  $\\beta^{-}$
    "α", "\\u03b1"                 ->  $\\alpha$
    "γ", "\\u03b3"                 ->  $\\gamma$
    "Ω", "\\u2126"                 ->  $\\Omega$
    "−" (unicode minus \\u2212)    ->  $-$ inside math
    "×" (\\u00d7)                  ->  $\\times$
    "5.0 × 10−14"                  ->  $5.0 \\times 10^{-14}$
    "°" (\\u00b0)                  ->  $^{\\circ}$ (always wrap the entire number+unit: "100 °C" -> $100\\,^{\\circ}\\text{C}$)
    "→"                            ->  $\\rightarrow$
    "√x"                           ->  $\\sqrt{x}$
    Superscript on separate line: reconstruct as LaTeX super/subscript.
- Preserve ALL prose text verbatim outside math regions.
- Do NOT add any text that is not in the source pages.
- Include full context/stem text before each sub-part.

## evidence_start and evidence_end rules
- These must be plain-text (no LaTeX), copied verbatim from the source page text.
- evidence_start: the first ~12 words of the question before any math region.
- evidence_end:   the last ~12 words after any answer blanks or mark allocations.
- Used by downstream code to locate the question in the source - must be exact.

## MCQ-specific rules
- MCQ answer options A / B / C / D are part of the PARENT question_text.
  Do NOT emit them as separate question rows.
- Format options inside question_text exactly as:
    A  <option text>
    B  <option text>
    C  <option text>
    D  <option text>
- marks is always 1 for MCQ questions. sub_question_number is always null.

## Marks extraction
- Marks are stated in square brackets: "[2 marks]" -> marks=2.
- "Show that ..." questions carry marks even when no calculation is required.
- total_marks on a stem row = sum of marks of all its sub-parts if determinable;
  otherwise null.

## review_items
Emit a review_item if:
- A question cannot be fully reconstructed from text (e.g. equation is image-only).
- evidence_start or evidence_end could not be set verbatim.
- A question number appears non-monotonically.

## What NOT to emit
- Do NOT emit image_refs or table_refs - a later pass handles this.
- Do NOT emit category, subcategory, difficulty_level, tags - a later pass handles this.
"""

LATEX_RENDERING_APPENDIX = """## Rendering mode
question_text_format is "latex".
- Render ALL math/science notation as LaTeX inline ($...$) or display ($$...$$).
- Keep prose verbatim outside math spans.
- evidence_start and evidence_end must stay verbatim plain-text (no LaTeX).
"""

PLAIN_RENDERING_APPENDIX = """## Rendering mode
question_text_format is "plain".
- question_text must be verbatim plain-text from source pages.
- Do NOT rewrite notation into LaTeX.
- evidence_start and evidence_end must be verbatim plain-text.
"""

EQUATION_HEAVY_SUBJECTS = {
    "physics",
    "chemistry",
    "mathematics",
    "maths",
    "further mathematics",
    "further maths",
    "additional mathematics",
    "mechanics",
}


def _normalize_for_substring_match(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def _resolve_question_text_format(requested: str, subject: Optional[str]) -> str:
    req = (requested or "auto").strip().lower()
    if req in {"latex", "plain"}:
        return req
    subj = (subject or "").strip().lower()
    return "latex" if subj in EQUATION_HEAVY_SUBJECTS else "plain"


def _strip_latex_to_plain(text: str) -> str:
    if not text:
        return ""
    out = text
    out = re.sub(r"\$\$(.*?)\$\$", r"\1", out, flags=re.DOTALL)
    out = re.sub(r"\$(.*?)\$", r"\1", out, flags=re.DOTALL)
    out = re.sub(r"\\text\{([^{}]*)\}", r"\1", out)
    out = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"\1/\2", out)
    out = re.sub(r"\\sqrt\{([^{}]*)\}", r"sqrt(\1)", out)
    out = re.sub(r"\\([A-Za-z]+)", r"\1", out)
    out = re.sub(r"[{}]", "", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out


def _has_latex_like_artifacts(text: str) -> bool:
    if not text:
        return False
    return bool(re.search(r"\\\[|\\\]|\^\{|\_\{", text))


def _collect_text_fidelity_issues(
    chunk: LLMChunkDraft,
    page_chunk: List[Dict[str, Any]],
    question_text_format: str = "plain",
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    source_text = "\n".join((p.get("text", "") or "") for p in page_chunk)
    source_norm = _normalize_for_substring_match(source_text)

    for q in chunk.questions:
        key = {"question_number": q.question_number, "sub_question_number": q.sub_question_number}

        if question_text_format == "plain":
            q_norm = _normalize_for_substring_match(q.question_text or "")
            if q_norm and q_norm not in source_norm:
                issues.append(
                    {
                        "type": "non_verbatim_question_text",
                        "reason": "question_text not found verbatim in source pages",
                        "key": key,
                        "preview": (q.question_text or "")[:180],
                    }
                )
            if _has_latex_like_artifacts(q.question_text or "") and not _has_latex_like_artifacts(source_text):
                issues.append(
                    {
                        "type": "latex_artifact_detected",
                        "reason": "question_text contains latex-like artifacts not present in source",
                        "key": key,
                        "preview": (q.question_text or "")[:180],
                    }
                )
        else:
            # latex mode: only check evidence anchors
            start_ok = bool(
                q.evidence_start and _normalize_for_substring_match(q.evidence_start) in source_norm
            )
            end_ok = bool(
                q.evidence_end and _normalize_for_substring_match(q.evidence_end) in source_norm
            )
            if not (start_ok and end_ok):
                issues.append(
                    {
                        "type": "missing_source_evidence",
                        "reason": "evidence_start or evidence_end not found in source pages",
                        "key": key,
                        "evidence_start": q.evidence_start,
                        "evidence_end": q.evidence_end,
                    }
                )
    return issues


def _extract_mcq_question_candidates(pages: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    candidates: Dict[int, Dict[str, Any]] = {}
    in_mcq_section = False
    current_qn: Optional[int] = None
    current_lines: List[str] = []
    current_pages: set[int] = set()

    def _flush_current() -> None:
        nonlocal current_qn, current_lines, current_pages
        if current_qn is None:
            return
        text = "\n".join([ln for ln in current_lines if ln.strip()]).strip()
        if text:
            candidates[current_qn] = {"question_text": text, "page_numbers": sorted(current_pages)}
        current_qn = None
        current_lines = []
        current_pages = set()

    for page in pages:
        page_num = int(page["page_number"])
        lines = (page.get("text", "") or "").splitlines()
        for raw in lines:
            line = raw.strip()
            if not line:
                continue
            low = line.lower()
            if "section b" in low or "questions 07 to 31" in low or "only one answer per question" in low:
                in_mcq_section = True

            if not in_mcq_section and not _is_mcq_page(page.get("text", "")):
                continue

            # Try AQA spaced MCQ numbering first ("0 7", "1 2", "3 1")
            m_aqa = re.match(r"^0\s*([7-9])\s*(.*)$", line) or re.match(r"^([1-3])\s*([0-9])\s*(.*)$", line)
            if m_aqa:
                if m_aqa.lastindex == 2:
                    qn = int(f"0{m_aqa.group(1)}")
                    rest = (m_aqa.group(2) or "").strip()
                else:
                    qn = int(m_aqa.group(1) + m_aqa.group(2))
                    rest = (m_aqa.group(3) or "").strip()
                if 7 <= qn <= 60:
                    _flush_current()
                    current_qn = qn
                    current_pages = {page_num}
                    current_lines = [rest] if rest else []
                    continue

            # Plain numeric MCQ numbering ("7", "12", "31")
            m_plain = re.match(r"^(\d{1,2})(?:\s+(.+))?$", line)
            if m_plain:
                qn = int(m_plain.group(1))
                if 7 <= qn <= 60:
                    _flush_current()
                    current_qn = qn
                    current_pages = {page_num}
                    rest = (m_plain.group(2) or "").strip()
                    current_lines = [rest] if rest else []
                    continue

            if current_qn is not None:
                current_pages.add(page_num)
                current_lines.append(line)

    _flush_current()
    return candidates


def _backfill_missing_mcq_questions(
    questions: List[QuestionOutputModel],
    expected_question_numbers: List[int],
    pages: List[Dict[str, Any]],
) -> Tuple[List[QuestionOutputModel], List[ReviewItemModel]]:
    reviews: List[ReviewItemModel] = []
    existing_top = {q.question_number for q in questions if q.question_number is not None and q.sub_question_number is None}
    missing = [q for q in expected_question_numbers if q not in existing_top and q >= 7]
    if not missing:
        return questions, reviews

    mcq_candidates = _extract_mcq_question_candidates(pages)
    added = 0
    for qn in missing:
        cand = mcq_candidates.get(qn)
        if not cand:
            continue
        q_text = (cand.get("question_text") or "").strip()
        if len(q_text) < 10:
            continue
        questions.append(
            QuestionOutputModel(
                question_number=qn,
                sub_question_number=None,
                question_text=q_text,
                marks=1,
                total_marks=None,
                page_numbers=[int(p) for p in cand.get("page_numbers", [])],
                tags=[],
                image_refs=[],
                table_refs=[],
                evidence_start=q_text[:80],
                evidence_end=q_text[-80:],
            )
        )
        added += 1

    if added > 0:
        reviews.append(
            ReviewItemModel(
                review_type="mcq_backfill_applied",
                reason="Missing MCQ top-level questions were deterministically backfilled from source text",
                payload={"missing_candidates": missing, "added_count": added},
            )
        )
    return questions, reviews


def _validate_extracted_questions(questions: List[QuestionOutputModel]) -> Dict[str, Any]:
    errors: List[str] = []
    warnings: List[str] = []

    seen_keys: set[Tuple[int, Optional[int]]] = set()
    duplicate_keys: set[Tuple[int, Optional[int]]] = set()
    top_level_order: List[int] = []
    top_level_counts: Dict[int, int] = {}

    for q in questions:
        if q.question_number is None:
            warnings.append("missing_question_number_detected")
            continue
        key = (q.question_number, q.sub_question_number)
        if key in seen_keys:
            duplicate_keys.add(key)
        seen_keys.add(key)

        if q.sub_question_number is None:
            top_level_order.append(q.question_number)
            top_level_counts[q.question_number] = top_level_counts.get(q.question_number, 0) + 1

    if duplicate_keys:
        sorted_dupes = sorted(duplicate_keys, key=lambda k: (k[0], -1 if k[1] is None else k[1]))
        errors.append(f"duplicate_question_keys:{sorted_dupes}")

    repeated_top_levels = [q for q, count in top_level_counts.items() if count > 1]
    if repeated_top_levels:
        errors.append(f"repeated_top_level_questions:{sorted(repeated_top_levels)}")

    if top_level_order:
        prev = top_level_order[0]
        backward_jumps = 0
        for curr in top_level_order[1:]:
            if curr < prev:
                backward_jumps += 1
            prev = curr
        if backward_jumps > 0:
            errors.append(f"non_monotonic_top_level_sequence:{backward_jumps}")

        uniq_sorted = sorted(set(top_level_order))
        if len(uniq_sorted) >= 3:
            expected = set(range(uniq_sorted[0], uniq_sorted[-1] + 1))
            missing = sorted(expected - set(uniq_sorted))
            # Hard fail when sequence has significant gaps.
            if missing and (len(missing) >= 5 or (len(missing) / max(len(expected), 1)) > 0.25):
                errors.append(f"large_question_number_gaps:{missing}")
            elif missing:
                warnings.append(f"question_number_gaps:{missing}")

    return {
        "errors": errors,
        "warnings": warnings,
        "question_count": len(questions),
        "top_level_count": len([q for q in questions if q.question_number is not None and q.sub_question_number is None]),
    }


def _strip_nul(value: Optional[str]) -> Optional[str]:
    """Remove NUL (\\x00) bytes that PostgreSQL rejects in string literals."""
    if value is None:
        return None
    return value.replace("\x00", "")


def _sanitize_questions_for_write(questions: List[QuestionOutputModel]) -> Tuple[List[QuestionOutputModel], List[Dict[str, Any]]]:
    """
    Best-effort salvage so a run can continue:
    - strip NUL bytes from all text fields (PostgreSQL rejects \\x00)
    - drop rows with missing question_number
    - drop duplicate (question_number, sub_question_number)
    """
    seen: set[Tuple[int, Optional[int]]] = set()
    kept: List[QuestionOutputModel] = []
    dropped: List[Dict[str, Any]] = []

    for q in questions:
        # Strip NUL bytes from every string field before DB write
        q.question_text  = _strip_nul(q.question_text) or ""
        q.category       = _strip_nul(q.category)
        q.subcategory    = _strip_nul(q.subcategory)
        q.difficulty_level = _strip_nul(q.difficulty_level)
        q.evidence_start = _strip_nul(q.evidence_start)
        q.evidence_end   = _strip_nul(q.evidence_end)
        q.tags           = [_strip_nul(t) or "" for t in (q.tags or [])]

        if q.question_number is None:
            dropped.append({"reason": "missing_question_number", "question_text": q.question_text[:120]})
            continue
        key = (q.question_number, q.sub_question_number)
        if key in seen:
            dropped.append({"reason": "duplicate_question_key", "key": list(key), "question_text": q.question_text[:120]})
            continue
        seen.add(key)
        kept.append(q)
    return kept, dropped


class LLMClient:
    def __init__(self, provider: str, model: str, api_key: str):
        self.provider = provider.lower().strip()
        self.model = model.strip()
        self.api_key = api_key.strip()
        if self.provider == "openai":
            self._openai_client = openai.OpenAI(api_key=self.api_key, timeout=300.0)

    def extract_exam(self, file_name: str, first_page_text: str) -> ExamOutputModel:
        prompt = """Extract metadata from a UK exam paper filename and first-page text.
Return ONLY JSON with exactly these keys (use null for unknowns):
  exam_board          : "AQA" | "Edexcel" | "OCR" | "WJEC" | "CCEA" | "Cambridge" | null
  subject             : e.g. "Physics", "Chemistry", "Mathematics", "Biology" | null
  qualification_level : "GCSE" | "AS-Level" | "A-Level" | "BTEC" | "Cambridge Pre-U" | null
  tier                : "Foundation" | "Higher" | null  (GCSE only, else null)
  paper_number        : "1" | "2" | "3" | null  (string, not int)
  spec_code           : alphanumeric spec code e.g. "7408", "9PH0" | null
  board_code          : full paper code e.g. "7408/1", "9PH0/01" | null
  exam_month          : "January" | "June" | "November" | "October" | null
  exam_year           : integer year | null

Hints:
- AQA spec codes are 4-digit numbers (7408 = A-Level Physics).
- Edexcel spec codes start with a digit + letters (9PH0, 9MA0).
- OCR spec codes start with H (H557, H557/01).
- WJEC codes often contain "A420", "C100" etc.
- Tier appears as "Foundation Tier" or "Higher Tier" on the first page.
- Paper number follows a "/" in the board_code: "7408/1" -> paper_number "1".
"""
        payload = {"file_name": file_name, "first_page_text": first_page_text[:2000]}
        raw = self._ask_json(prompt, payload)
        return ExamOutputModel.model_validate(raw)

    def classify_question(
        self,
        question_text: str,
        subject: str,
        taxonomy: Dict[str, List[str]],
    ) -> Dict[str, Optional[str]]:
        """
        Fallback classifier: called ONLY when keyword confidence < threshold.
        Returns {"category": str|null, "subcategory": str|null, "difficulty_level": str|null}.
        """
        taxonomy_str = "\n".join(
            f'  Category: "{cat}"\n' + "\n".join(f'    Subcategory: "{sub}"' for sub in subs)
            for cat, subs in taxonomy.items()
        )
        prompt = f"""You are a UK exam question classifier for {subject}.
Given the question text, return ONLY JSON with keys:
  "category"         : exact category name from the list below, or null
  "subcategory"      : exact subcategory name from the list below, or null
  "difficulty_level" : one of "foundation", "standard", "higher", or null

ALLOWED CATEGORIES AND SUBCATEGORIES (use exact spelling):
{taxonomy_str}

Rules:
- Choose the most specific subcategory whose keywords appear in the question.
- difficulty_level: 1-mark recall -> "foundation"; multi-step derive/calculate -> "higher";
  explain/describe 2-3 marks -> "standard".
- Return null for any field you cannot determine confidently.
- Return ONLY JSON, no explanation.
"""
        payload = {"question_text": question_text[:1200]}
        return self._ask_json(prompt, payload)

    def extract_chunk(
        self,
        chunk_payload: Dict[str, Any],
        extra_rules: str = "",
        model_override: Optional[str] = None,
    ) -> LLMChunkDraft:
        return self.extract_chunk_raw(chunk_payload, extra_rules=extra_rules, model_override=model_override)

    def extract_chunk_raw(
        self,
        chunk_payload: Dict[str, Any],
        extra_rules: str = "",
        model_override: Optional[str] = None,
        mcq_mode: bool = False,
        question_text_format: str = "plain",
    ) -> LLMChunkDraft:
        fmt = (question_text_format or "plain").strip().lower()
        if fmt not in {"plain", "latex"}:
            fmt = "plain"
        prompt = BASE_EXTRACTION_PROMPT
        prompt += (
            "\n## Exam context\n"
            f"exam_board: {chunk_payload.get('exam_board', 'unknown')}\n"
            f"subject: {chunk_payload.get('subject', 'unknown')}\n"
            f"paper_number: {chunk_payload.get('paper_number', 'unknown')}\n"
        )
        prompt += "\n" + (LATEX_RENDERING_APPENDIX if fmt == "latex" else PLAIN_RENDERING_APPENDIX)
        if mcq_mode:
            prompt += (
                "\n## This window is MCQ-heavy. "
                "Every question in this window should have marks=1 and sub_question_number=null."
            )
        if extra_rules:
            prompt += f"\n## Additional strict rules (applied this call only)\n{extra_rules}"
        raw_output = self._ask_json(prompt, chunk_payload, model_override=model_override)
        validated_draft = LLMChunkDraft.model_validate(raw_output)
        return validated_draft

    def _ask_json(self, prompt: str, payload: Dict[str, Any], model_override: Optional[str] = None) -> Dict[str, Any]:
        if self.provider == "openai":
            return self._ask_openai(prompt, payload, model_override=model_override)
        if self.provider == "gemini":
            return self._ask_gemini(prompt, payload, model_override=model_override)
        raise ValueError(f"Unsupported provider: {self.provider}")

    def _ask_openai(self, prompt: str, payload: Dict[str, Any], model_override: Optional[str] = None) -> Dict[str, Any]:
        response = self._openai_client.chat.completions.create(
            model=model_override or self.model,
            temperature=0.1,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=True)},
            ],
        )
        raw = response.choices[0].message.content
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            # The LLM occasionally emits invalid \uXXXX escapes (e.g. from
            # physics equations).  Strip lone backslashes that are not part of
            # a valid JSON escape sequence and retry.
            repaired = re.sub(r'\\(?!["\\/bfnrtux]|u[0-9a-fA-F]{4})', r"\\\\", raw)
            return json.loads(repaired)

    def _ask_gemini(self, prompt: str, payload: Dict[str, Any], model_override: Optional[str] = None) -> Dict[str, Any]:
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{model_override or self.model}:generateContent"
            f"?key={self.api_key}"
        )
        req = {
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
            "contents": [
                {
                    "parts": [
                        {"text": prompt},
                        {"text": json.dumps(payload, ensure_ascii=True)},
                    ]
                }
            ],
        }
        resp = requests.post(endpoint, json=req, timeout=300)
        resp.raise_for_status()
        data = resp.json()
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # Gemini may occasionally emit invalid escapes inside LaTeX-like content.
            repaired = re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", text)
            return json.loads(repaired)


def _load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _build_page_bundle(
    questions_pagewise: Dict[str, Any],
    images_relevant: Dict[str, Any],
    tables_relevant: Dict[str, Any],
) -> List[Dict[str, Any]]:
    pages: Dict[int, Dict[str, Any]] = {}
    for p in questions_pagewise.get("pages", []):
        page_num = int(p["page_number"])
        pages[page_num] = {
            "page_number": page_num,
            "text": (p.get("text", "") or "").replace("\x00", ""),
            "images": [],
            "tables": [],
        }

    for img in images_relevant.get("images", []):
        page_num = int(img["page_number"])
        if page_num not in pages:
            continue
        pages[page_num]["images"].append(
            {
                "image_index": int(img["image_index"]),
                "bbox": img.get("bbox"),
                "image_path": img.get("image_path"),
            }
        )

    for tbl in tables_relevant.get("tables", []):
        page_num = int(tbl["page_number"])
        if page_num not in pages:
            continue
        pages[page_num]["tables"].append(
            {
                "table_index": int(tbl["table_index"]),
                "bbox": tbl.get("bbox"),
                "table_rows": tbl.get("table_rows", []),
            }
        )

    return [pages[k] for k in sorted(pages.keys())]


def _chunk_pages(pages: List[Dict[str, Any]], chunk_size: int) -> Iterable[List[Dict[str, Any]]]:
    for i in range(0, len(pages), chunk_size):
        yield pages[i : i + chunk_size]


def _extract_question_anchors_from_text(text: str) -> List[Tuple[int, Optional[int]]]:
    """
    Returns list of (question_number, sub_question_number_or_None) for every
    line that looks like a question start.
    Handles: AQA spaced (0 1, 0 1 . 2), plain numeric (1., 12.), Q-prefix (Q1.).
    """
    results: List[Tuple[int, Optional[int]]] = []
    for line in text.splitlines():
        m_mcq = _RE_AQA_MCQ.match(line)
        if m_mcq:
            qn = int(m_mcq.group(1) + m_mcq.group(2))
            if 7 <= qn <= 40:
                results.append((qn, None))
                continue

        m = _RE_AQA.match(line)
        if m:
            qn = int(m.group(1))
            sqn = int(m.group(2)) if m.group(2) else None
            if 1 <= qn <= 40:
                results.append((qn, sqn))
            continue

        m = _RE_ALPHA_SUB.match(line)
        if m:
            qn = int(m.group(1))
            sqn = ord(m.group(2).lower()) - ord("a") + 1
            if 1 <= qn <= 40:
                results.append((qn, sqn))
            continue

        m = _RE_Q_PREFIX.match(line)
        if m:
            qn = int(m.group(1) or m.group(2))
            if 1 <= qn <= 40:
                results.append((qn, None))
            continue

        m = _RE_PLAIN.match(line)
        if m:
            qn = int(m.group(1))
            if 1 <= qn <= 40:
                results.append((qn, None))
    return results


def _is_mcq_page(text: str) -> bool:
    option_lines = 0
    for line in text.splitlines():
        if re.match(r"^\s*[A-D][.)]\s+\S+", line):
            option_lines += 1
    # Heuristic: 3+ options strongly indicates MCQ area.
    return option_lines >= 3


def _estimate_total_marks_from_pages(pages: List[Dict[str, Any]]) -> Optional[int]:
    joined = "\n".join(p.get("text", "") for p in pages)
    patterns = [
        r"TOTAL\s+FOR\s+THIS\s+PAPER\s+IS\s+(\d{1,3})",
        r"TOTAL\s+MARKS?\s*[:=]?\s*(\d{1,3})",
        r"MAXIMUM\s+MARK\s*[:=]?\s*(\d{1,3})",
    ]
    for pat in patterns:
        m = re.search(pat, joined, flags=re.IGNORECASE)
        if m:
            return int(m.group(1))
    return None


def _build_anchor_windows(pages: List[Dict[str, Any]], chunk_size: int) -> List[Dict[str, Any]]:
    page_by_num = {int(p["page_number"]): p for p in pages}
    page_nums = sorted(page_by_num.keys())
    if not page_nums:
        return []

    first_seen_page: Dict[int, int] = {}
    for p in pages:
        page_num = int(p["page_number"])
        for qn, sqn in _extract_question_anchors_from_text(p.get("text", "")):
            if sqn is None and qn not in first_seen_page:
                first_seen_page[qn] = page_num

    # Only use top-level question starts for window segmentation
    top_level_starts = {qn: pnum for qn, pnum in first_seen_page.items()}
    ordered_question_starts = sorted(top_level_starts.items(), key=lambda x: x[0])
    if not ordered_question_starts:
        return [
            {
                "pages": chunk,
                "window_question_numbers": [],
                "window_start_page": int(chunk[0]["page_number"]),
                "window_end_page": int(chunk[-1]["page_number"]),
                "mcq_hint": any(_is_mcq_page(c.get("text", "")) for c in chunk),
            }
            for chunk in _chunk_pages(pages, chunk_size)
        ]

    ranges: List[Tuple[int, int, int]] = []
    for idx, (q_num, start_page) in enumerate(ordered_question_starts):
        if idx + 1 < len(ordered_question_starts):
            next_start = ordered_question_starts[idx + 1][1]
            # one-page overlap: extend end by 1 to catch questions that
            # start on the last line of a page
            end_page = max(start_page, next_start)  # was next_start - 1
        else:
            end_page = page_nums[-1]
        ranges.append((q_num, start_page, end_page))

    windows: List[Dict[str, Any]] = []
    i = 0
    while i < len(ranges):
        group = ranges[i : i + max(chunk_size, 1)]
        start_page = min(x[1] for x in group)
        end_page = max(x[2] for x in group)
        window_pages = [page_by_num[pn] for pn in page_nums if start_page <= pn <= end_page]
        if window_pages:
            windows.append(
                {
                    "pages": window_pages,
                    "window_question_numbers": [x[0] for x in group],
                    "window_start_page": start_page,
                    "window_end_page": end_page,
                    "mcq_hint": any(_is_mcq_page(c.get("text", "")) for c in window_pages),
                }
            )
        i += max(chunk_size, 1)
    return windows


def _expected_question_numbers_from_pages(pages: List[Dict[str, Any]]) -> List[int]:
    seen: set[int] = set()
    for p in pages:
        for qn, _sqn in _extract_question_anchors_from_text(p.get("text", "")):
            seen.add(qn)
    return sorted(seen)


def _build_coverage_metrics(
    questions: List[QuestionOutputModel],
    expected_question_numbers: List[int],
    expected_total_marks: Optional[int],
) -> Dict[str, Any]:
    top_level = sorted({q.question_number for q in questions if q.question_number is not None and q.sub_question_number is None})
    expected_set = set(expected_question_numbers)
    extracted_set = set(top_level)
    missing = sorted(expected_set - extracted_set) if expected_set else []
    coverage = (len(extracted_set) / len(expected_set)) if expected_set else 1.0

    extracted_total_marks_candidates = [q.total_marks for q in questions if q.total_marks is not None and q.total_marks > 0]
    extracted_total_marks = max(extracted_total_marks_candidates) if extracted_total_marks_candidates else None
    total_marks_match_ratio: Optional[float] = None
    if expected_total_marks and extracted_total_marks:
        total_marks_match_ratio = round(min(extracted_total_marks, expected_total_marks) / max(extracted_total_marks, expected_total_marks), 4)

    return {
        "expected_questions_count": len(expected_set),
        "extracted_top_level_count": len(extracted_set),
        "question_coverage_ratio": round(coverage, 4),
        "missing_expected_questions": missing[:30],
        "expected_total_marks": expected_total_marks,
        "extracted_total_marks": extracted_total_marks,
        "total_marks_match_ratio": total_marks_match_ratio,
    }


def _merge_exam_metadata(
    llm_meta: ExamOutputModel,
    filename_meta: ExamMetadata,
) -> ExamMetadata:
    return ExamMetadata(
        exam_board=llm_meta.exam_board or filename_meta.exam_board,
        subject=llm_meta.subject or filename_meta.subject,
        level=llm_meta.qualification_level or filename_meta.qualification_level,
        qualification_level=llm_meta.qualification_level or filename_meta.qualification_level,
        tier=llm_meta.tier or filename_meta.tier,
        paper_number=llm_meta.paper_number or filename_meta.paper_number,
        spec_code=llm_meta.spec_code or filename_meta.spec_code,
        board_code=llm_meta.board_code or filename_meta.board_code,
        exam_month=llm_meta.exam_month or filename_meta.exam_month,
        exam_year=llm_meta.exam_year or filename_meta.exam_year,
    )


def _normalize_question_number(idx: int, q: QuestionOutputModel) -> int:
    if q.question_number is not None and q.question_number > 0:
        return q.question_number
    return idx + 1


def _create_hitl_review(
    session,
    exam_id: Optional[int],
    question_id: Optional[int],
    source_pdf: str,
    page_from: Optional[int],
    page_to: Optional[int],
    review_type: str,
    reason: str,
    payload: Dict[str, Any],
) -> None:
    session.add(
        HITLReview(
            examid=exam_id,
            questionid=question_id,
            sourcepdf=source_pdf,
            pagefrom=page_from,
            pageto=page_to,
            reviewtype=review_type,
            status="pending",
            reason=reason,
            proposeddata=payload,
        )
    )


def ingest_run(
    run: Dict[str, Any],
    llm: LLMClient,
    chunk_size: int,
    dry_run: bool,
    ff_client: Optional[FeedbackFrameworkClient] = None,
    ff_agent_id: str = "",
    ff_run_id: str = "",
    max_precheck_retries: int = 1,
    fallback_model: str = "",
    question_text_format: str = "auto",
) -> Dict[str, Any]:
    question_json_path = Path(run["question_json"])
    images_json_path = Path(run["images_json"])
    tables_json_path = Path(run["tables_json"])

    q_json = _load_json(question_json_path)
    i_json = _load_json(images_json_path)
    t_json = _load_json(tables_json_path)

    pages = _build_page_bundle(q_json, i_json, t_json)
    _BOILERPLATE = re.compile(
        r"do not write on this page|answer in the spaces provided|"
        r"turn over|there are no questions printed",
        re.IGNORECASE,
    )

    def _is_blank_page(page: Dict[str, Any]) -> bool:
        text = _BOILERPLATE.sub("", page.get("text", "") or "")
        return len(text.strip()) < 40

    skipped_pages = [p["page_number"] for p in pages if _is_blank_page(p)]
    pages = [p for p in pages if not _is_blank_page(p)]
    logger.info("Skipped blank/boilerplate pages", extra={"skipped": skipped_pages})

    if not pages:
        raise ValueError(f"No page data found for run: {run}")
    windows = _build_anchor_windows(pages, chunk_size=chunk_size)
    expected_question_numbers = _expected_question_numbers_from_pages(pages)
    expected_total_marks = _estimate_total_marks_from_pages(pages)

    pdf_path = run["pdf"]
    file_name = Path(pdf_path).name
    first_page_text = pages[0]["text"] if pages else ""

    meta_extractor = ExamMetadataExtractor()
    filename_meta = meta_extractor.extract_metadata(pdf_path, first_page_text)
    llm_exam_meta = llm.extract_exam(file_name=file_name, first_page_text=first_page_text)
    exam_meta = _merge_exam_metadata(llm_exam_meta, filename_meta)
    effective_question_text_format = _resolve_question_text_format(question_text_format, exam_meta.subject)

    def _extract_once(extra_rules: str = "", model_override: Optional[str] = None) -> Tuple[List[QuestionOutputModel], List[ReviewItemModel]]:
        extracted_chunks: List[LLMChunkDraft] = []
        parse_state: Dict[str, Any] = {
            "last_confirmed_question_number": None,
            "seen_top_level_question_numbers": [],
            "last_stem": None,
        }
        for window in windows:
            page_chunk = window["pages"]
            payload = {
                "pages": page_chunk,
                "window_question_numbers": window.get("window_question_numbers", []),
                "expected_question_numbers_global": expected_question_numbers,
                "expected_total_marks_global": expected_total_marks,
                "parse_state": parse_state,
            }
            payload["exam_board"] = exam_meta.exam_board or "unknown"
            payload["subject"] = (exam_meta.subject or "unknown").lower()
            payload["paper_number"] = exam_meta.paper_number or "unknown"
            raw_output: Dict[str, Any] = {}
            import sys

            _ = sys.version_info
            payload_tokens = len(json.dumps(payload, ensure_ascii=True)) // 4
            if payload_tokens > 7000:
                logger.warning(
                    "Chunk payload too large, splitting",
                    extra={"payload_tokens": payload_tokens, "pages": [p["page_number"] for p in page_chunk]},
                )
                mid = len(page_chunk) // 2
                if mid <= 0:
                    mid = 1
                sub_chunks = [page_chunk[:mid], page_chunk[mid:]]
                for sub_chunk in sub_chunks:
                    if not sub_chunk:
                        continue
                    sub_payload = {**payload, "pages": sub_chunk}
                    try:
                        sub_validated = llm.extract_chunk_raw(
                            sub_payload,
                            extra_rules=extra_rules,
                            model_override=model_override,
                            mcq_mode=bool(window.get("mcq_hint")),
                            question_text_format=effective_question_text_format,
                        )
                        extracted_chunks.append(sub_validated)
                    except Exception as exc:
                        logger.error("Sub-chunk extraction failed", extra={"error": str(exc)})
                continue
            try:
                validated_draft = llm.extract_chunk_raw(
                    payload,
                    extra_rules=extra_rules,
                    model_override=model_override,
                    mcq_mode=bool(window.get("mcq_hint")),
                    question_text_format=effective_question_text_format,
                )
                raw_output = validated_draft.model_dump()
                fidelity_issues = _collect_text_fidelity_issues(
                    validated_draft,
                    page_chunk,
                    question_text_format=effective_question_text_format,
                )
                if fidelity_issues:
                    fidelity_rules = (
                        "Your previous evidence_start or evidence_end was not found in the source pages. "
                        "Re-emit those fields as exact verbatim plain-text copied from the source, keeping "
                        "question_text in LaTeX. Do not change any other fields."
                    )
                    retry_rules = f"{extra_rules}\n{fidelity_rules}" if extra_rules else fidelity_rules
                    retry_validated_draft = llm.extract_chunk_raw(
                        payload,
                        extra_rules=retry_rules,
                        model_override=model_override,
                        mcq_mode=bool(window.get("mcq_hint")),
                        question_text_format=effective_question_text_format,
                    )
                    retry_issues = _collect_text_fidelity_issues(
                        retry_validated_draft,
                        page_chunk,
                        question_text_format=effective_question_text_format,
                    )
                    if len(retry_issues) <= len(fidelity_issues):
                        validated_draft = retry_validated_draft
                        raw_output = retry_validated_draft.model_dump()
                        fidelity_issues = retry_issues

                if fidelity_issues:
                    for issue in fidelity_issues[:20]:
                        validated_draft.review_items.append(
                            ReviewItemModel(
                                review_type=issue["type"],
                                reason=issue["reason"],
                                page_from=page_chunk[0]["page_number"],
                                page_to=page_chunk[-1]["page_number"],
                                payload=issue,
                            )
                        )

                extracted_chunks.append(validated_draft)
                top_level_qnums = sorted(
                    {
                        q.question_number
                        for q in validated_draft.questions
                        if q.question_number is not None and q.sub_question_number is None
                    }
                )
                if top_level_qnums:
                    parse_state["last_confirmed_question_number"] = max(top_level_qnums)
                    parse_state["seen_top_level_question_numbers"] = sorted(
                        set(parse_state["seen_top_level_question_numbers"]) | set(top_level_qnums)
                    )
                stem_rows = [
                    q
                    for q in validated_draft.questions
                    if q.sub_question_number is None and q.question_number is not None
                ]
                if stem_rows:
                    last_stem_q = max(stem_rows, key=lambda q: q.question_number or 0)
                    parse_state["last_stem"] = last_stem_q.evidence_start
                if ff_client:
                    ff_client.create_feedback(
                        agent_id=ff_agent_id,
                        run_id=ff_run_id,
                        feedback_type="auto_eval",
                        input_snapshot={
                            "doc_type": "question_paper",
                            "pages": page_chunk,
                            "window_meta": {
                                "window_question_numbers": window.get("window_question_numbers", []),
                                "mcq_hint": bool(window.get("mcq_hint")),
                            },
                            "parse_state": parse_state,
                        },
                        output_snapshot=raw_output,
                        eval_scores={
                            "questions_count": float(len(validated_draft.questions)),
                            "review_items_count": float(len(validated_draft.review_items)),
                        },
                        resolved=False,
                    )
            except ValidationError as exc:
                fallback_review = LLMChunkDraft(
                    questions=[],
                    review_items=[
                        ReviewItemModel(
                            review_type="validation_error",
                            reason="Chunk output failed schema validation",
                            page_from=page_chunk[0]["page_number"],
                            page_to=page_chunk[-1]["page_number"],
                            payload={"error": str(exc)},
                        )
                    ],
                )
                extracted_chunks.append(fallback_review)
                if ff_client:
                    ff_client.create_feedback(
                        agent_id=ff_agent_id,
                        run_id=ff_run_id,
                        feedback_type="schema_fail",
                        rating=-1,
                        comment="Chunk output failed schema validation",
                        input_snapshot={"doc_type": "question_paper", "pages": page_chunk},
                        output_snapshot=raw_output or {"validation_error": str(exc)},
                        expected_output={"schema": "LLMChunkDraft"},
                        resolved=False,
                    )

        _questions: List[QuestionOutputModel] = []
        _reviews: List[ReviewItemModel] = []
        for c in extracted_chunks:
            for q in c.questions:
                _questions.append(
                    QuestionOutputModel(
                        question_number=q.question_number,
                        sub_question_number=q.sub_question_number,
                        question_text=q.question_text,
                        marks=q.marks,
                        total_marks=q.total_marks,
                        page_numbers=q.page_numbers,
                        category=None,
                        subcategory=None,
                        difficulty_level=None,
                        tags=[],
                        image_refs=[],
                        table_refs=[],
                        evidence_start=q.evidence_start,
                        evidence_end=q.evidence_end,
                    )
                )
            _reviews.extend(c.review_items)
        return _questions, _reviews

    all_questions, all_reviews = _extract_once()
    all_questions, mcq_reviews = _backfill_missing_mcq_questions(all_questions, expected_question_numbers, pages)
    all_reviews.extend(mcq_reviews)
    from src.utils.media_linker import link_media, ImageRef, TableRef
    from src.utils.question_classifier import classify, SUBJECT_RULES, CONFIDENCE_THRESHOLD

    media_results = link_media(all_questions, pages)
    media_link_reviews_count = sum(len(mr.review_items) for mr in media_results.values())

    for i, q in enumerate(all_questions):
        mr = media_results.get(i)
        if not mr:
            continue
        q.image_refs = [
            ImageRefModel(page_number=r.page_number, image_index=r.image_index)
            for r in mr.image_refs
        ]
        q.table_refs = [
            TableRefModel(page_number=r.page_number, table_index=r.table_index)
            for r in mr.table_refs
        ]
        for rv in mr.review_items:
            all_reviews.append(
                ReviewItemModel(
                    review_type=rv["review_type"],
                    reason=rv["reason"],
                    page_from=min(q.page_numbers) if q.page_numbers else None,
                    page_to=max(q.page_numbers) if q.page_numbers else None,
                    payload=rv.get("payload", {}),
                )
            )
    subject = (exam_meta.subject or "physics").lower()
    rules = SUBJECT_RULES.get(subject, SUBJECT_RULES["physics"])
    taxonomy: Dict[str, List[str]] = {}
    for cat, subcat, _kws, _w in rules:
        taxonomy.setdefault(cat, [])
        if subcat not in taxonomy[cat]:
            taxonomy[cat].append(subcat)

    llm_classify_count = 0
    for q in all_questions:
        result = classify(q.question_text or "", q.marks, subject=subject)
        if result.needs_llm:
            try:
                llm_out = llm.classify_question(q.question_text or "", subject, taxonomy)
                q.category = llm_out.get("category")
                q.subcategory = llm_out.get("subcategory")
                q.difficulty_level = llm_out.get("difficulty_level") or result.difficulty_level
                llm_classify_count += 1
            except Exception as exc:
                logger.warning("LLM classify fallback failed", extra={"error": str(exc)})
                q.category = None
                q.subcategory = None
                q.difficulty_level = result.difficulty_level
                all_reviews.append(
                    ReviewItemModel(
                        review_type="classification_failed",
                        reason=f"Keyword confidence {result.confidence:.2f} and LLM fallback errored: {exc}",
                        page_from=min(q.page_numbers) if q.page_numbers else None,
                        page_to=max(q.page_numbers) if q.page_numbers else None,
                        payload={"question_number": q.question_number},
                    )
                )
        else:
            q.category = result.category
            q.subcategory = result.subcategory
            q.difficulty_level = result.difficulty_level
            if result.confidence < 0.65:
                all_reviews.append(
                    ReviewItemModel(
                        review_type="low_confidence_classification",
                        reason=f"Keyword confidence {result.confidence:.2f} — review category assignment",
                        page_from=min(q.page_numbers) if q.page_numbers else None,
                        page_to=max(q.page_numbers) if q.page_numbers else None,
                        payload={
                            "question_number": q.question_number,
                            "category": q.category,
                            "subcategory": q.subcategory,
                            "confidence": result.confidence,
                        },
                    )
                )
    logger.info(
        "Classification complete",
        extra={
            "keyword_classified": len(all_questions) - llm_classify_count,
            "llm_fallback_count": llm_classify_count,
            "confidence_threshold": CONFIDENCE_THRESHOLD,
        },
    )
    precheck = _validate_extracted_questions(all_questions)
    coverage_metrics = _build_coverage_metrics(all_questions, expected_question_numbers, expected_total_marks)
    if coverage_metrics["question_coverage_ratio"] < 0.75:
        precheck["errors"].append(
            f"low_question_coverage:{coverage_metrics['question_coverage_ratio']} expected={coverage_metrics['expected_questions_count']} extracted={coverage_metrics['extracted_top_level_count']}"
        )
    if (
        coverage_metrics.get("total_marks_match_ratio") is not None
        and float(coverage_metrics["total_marks_match_ratio"]) < 0.7
    ):
        precheck["errors"].append(
            f"total_marks_mismatch:{coverage_metrics['total_marks_match_ratio']} expected={coverage_metrics['expected_total_marks']} extracted={coverage_metrics['extracted_total_marks']}"
        )
    attempt = 0
    while precheck["errors"] and attempt < max_precheck_retries:
        attempt += 1
        if ff_client:
            ff_client.create_feedback(
                agent_id=ff_agent_id,
                run_id=ff_run_id,
                feedback_type="schema_fail",
                rating=-1,
                comment=f"Pre-write question validation failed (attempt {attempt})",
                input_snapshot={"doc_type": "question_paper", "pdf": pdf_path},
                output_snapshot={"precheck": precheck, "coverage_metrics": coverage_metrics},
                expected_output={"rule": "unique/sequential question numbering"},
                resolved=False,
            )
        extra_rules = (
            f"Previous output failed validation with errors: {precheck['errors']}. "
            f"Coverage metrics: {coverage_metrics}. "
            "Return corrected question list with strict unique numbering, no duplicates, and better recall for missing expected questions."
        )
        model_override = fallback_model.strip() or None
        all_questions, all_reviews = _extract_once(extra_rules=extra_rules, model_override=model_override)
        all_questions, mcq_reviews = _backfill_missing_mcq_questions(all_questions, expected_question_numbers, pages)
        all_reviews.extend(mcq_reviews)
        media_results = link_media(all_questions, pages)
        media_link_reviews_count = sum(len(mr.review_items) for mr in media_results.values())
        for i, q in enumerate(all_questions):
            mr = media_results.get(i)
            if not mr:
                continue
            q.image_refs = [
                ImageRefModel(page_number=r.page_number, image_index=r.image_index)
                for r in mr.image_refs
            ]
            q.table_refs = [
                TableRefModel(page_number=r.page_number, table_index=r.table_index)
                for r in mr.table_refs
            ]
            for rv in mr.review_items:
                all_reviews.append(
                    ReviewItemModel(
                        review_type=rv["review_type"],
                        reason=rv["reason"],
                        page_from=min(q.page_numbers) if q.page_numbers else None,
                        page_to=max(q.page_numbers) if q.page_numbers else None,
                        payload=rv.get("payload", {}),
                    )
                )
        llm_classify_count = 0
        for q in all_questions:
            result = classify(q.question_text or "", q.marks, subject=subject)
            if result.needs_llm:
                try:
                    llm_out = llm.classify_question(q.question_text or "", subject, taxonomy)
                    q.category = llm_out.get("category")
                    q.subcategory = llm_out.get("subcategory")
                    q.difficulty_level = llm_out.get("difficulty_level") or result.difficulty_level
                    llm_classify_count += 1
                except Exception as exc:
                    logger.warning("LLM classify fallback failed", extra={"error": str(exc)})
                    q.category = None
                    q.subcategory = None
                    q.difficulty_level = result.difficulty_level
                    all_reviews.append(
                        ReviewItemModel(
                            review_type="classification_failed",
                            reason=f"Keyword confidence {result.confidence:.2f} and LLM fallback errored: {exc}",
                            page_from=min(q.page_numbers) if q.page_numbers else None,
                            page_to=max(q.page_numbers) if q.page_numbers else None,
                            payload={"question_number": q.question_number},
                        )
                    )
            else:
                q.category = result.category
                q.subcategory = result.subcategory
                q.difficulty_level = result.difficulty_level
                if result.confidence < 0.65:
                    all_reviews.append(
                        ReviewItemModel(
                            review_type="low_confidence_classification",
                            reason=f"Keyword confidence {result.confidence:.2f} — review category assignment",
                            page_from=min(q.page_numbers) if q.page_numbers else None,
                            page_to=max(q.page_numbers) if q.page_numbers else None,
                            payload={
                                "question_number": q.question_number,
                                "category": q.category,
                                "subcategory": q.subcategory,
                                "confidence": result.confidence,
                            },
                        )
                    )
        logger.info(
            "Classification complete",
            extra={
                "keyword_classified": len(all_questions) - llm_classify_count,
                "llm_fallback_count": llm_classify_count,
                "confidence_threshold": CONFIDENCE_THRESHOLD,
            },
        )
        precheck = _validate_extracted_questions(all_questions)
        coverage_metrics = _build_coverage_metrics(all_questions, expected_question_numbers, expected_total_marks)
        if coverage_metrics["question_coverage_ratio"] < 0.75:
            precheck["errors"].append(
                f"low_question_coverage:{coverage_metrics['question_coverage_ratio']} expected={coverage_metrics['expected_questions_count']} extracted={coverage_metrics['extracted_top_level_count']}"
            )
        if (
            coverage_metrics.get("total_marks_match_ratio") is not None
            and float(coverage_metrics["total_marks_match_ratio"]) < 0.7
        ):
            precheck["errors"].append(
                f"total_marks_mismatch:{coverage_metrics['total_marks_match_ratio']} expected={coverage_metrics['expected_total_marks']} extracted={coverage_metrics['extracted_total_marks']}"
            )

    if precheck["errors"]:
        # Do not stop the run: salvage by dropping invalid duplicates and missing numbers.
        if ff_client:
            ff_client.create_feedback(
                agent_id=ff_agent_id,
                run_id=ff_run_id,
                feedback_type="schema_fail",
                rating=-1,
                comment="Pre-write question validation still failing after retries; applying salvage mode",
                input_snapshot={"doc_type": "question_paper", "pdf": pdf_path},
                output_snapshot={"precheck": precheck, "coverage_metrics": coverage_metrics},
                expected_output={"rule": "unique/sequential question numbering"},
                resolved=False,
            )
        all_questions, dropped = _sanitize_questions_for_write(all_questions)
        all_reviews.append(
            ReviewItemModel(
                review_type="precheck_salvage_applied",
                reason="Validation failed after retries; duplicate/missing-number rows removed",
                payload={
                    "precheck": precheck,
                    "coverage_metrics": coverage_metrics,
                    "dropped_count": len(dropped),
                    "dropped_samples": dropped[:20],
                },
            )
        )
        precheck = _validate_extracted_questions(all_questions)
        coverage_metrics = _build_coverage_metrics(all_questions, expected_question_numbers, expected_total_marks)

    if coverage_metrics["question_coverage_ratio"] < 0.95:
        all_reviews.append(
            ReviewItemModel(
                review_type="coverage_below_threshold",
                reason="Extracted top-level question coverage below expected threshold",
                payload={
                    "coverage_ratio": coverage_metrics["question_coverage_ratio"],
                    "expected_questions_count": coverage_metrics["expected_questions_count"],
                    "extracted_top_level_count": coverage_metrics["extracted_top_level_count"],
                    "missing_expected_questions": coverage_metrics["missing_expected_questions"],
                },
            )
        )
    if (
        coverage_metrics.get("total_marks_match_ratio") is not None
        and float(coverage_metrics["total_marks_match_ratio"]) < 0.9
    ):
        all_reviews.append(
            ReviewItemModel(
                review_type="total_marks_mismatch",
                reason="Total marks mismatch between expected paper total and extracted output",
                payload={
                    "expected_total_marks": coverage_metrics["expected_total_marks"],
                    "extracted_total_marks": coverage_metrics["extracted_total_marks"],
                    "total_marks_match_ratio": coverage_metrics["total_marks_match_ratio"],
                },
            )
        )

    # Conservative deterministic MCQ mark assignment:
    # apply only for likely AQA-style MCQ ranges with explicit option lines.
    mcq_range_start = 7
    is_aqa = (exam_meta.exam_board or "").strip().lower() == "aqa"
    for q in all_questions:
        if (
            q.marks is None
            and q.question_number is not None
            and q.question_number >= mcq_range_start
            and q.sub_question_number is None
            and is_aqa
        ):
            if re.search(r"^\s*[A-D]\s+\S", q.question_text or "", re.MULTILINE):
                q.marks = 1

    image_map: Dict[Tuple[int, int], str] = {}
    for img in i_json.get("images", []):
        key = (int(img["page_number"]), int(img["image_index"]))
        image_map[key] = img.get("image_path", "")

    table_map: Dict[Tuple[int, int], List[List[str]]] = {}
    for tbl in t_json.get("tables", []):
        key = (int(tbl["page_number"]), int(tbl["table_index"]))
        table_map[key] = tbl.get("table_rows", [])

    if dry_run:
        return {
            "pdf": pdf_path,
            "exam_metadata": asdict(exam_meta),
            "question_text_format_used": effective_question_text_format,
            "questions_extracted": len(all_questions),
            "reviews_created": len(all_reviews),
            "precheck": precheck,
            "coverage_metrics": coverage_metrics,
            "expected_question_numbers": expected_question_numbers,
            "expected_total_marks": expected_total_marks,
            "llm_classify_fallback_count": llm_classify_count,
            "skipped_blank_pages": skipped_pages,
            "media_link_reviews": media_link_reviews_count,
            "dry_run": True,
        }

    with get_session() as session:
        db = DatabaseManager(session)
        with atomic_transaction(session):
            exam = db.get_or_create_exam(exam_meta)

            for idx, q in enumerate(all_questions):
                page_numbers = sorted(set(q.page_numbers))
                _raw_for_mcq = (
                    q.question_text.strip()
                    if effective_question_text_format == "plain"
                    else _strip_latex_to_plain(q.question_text.strip())
                )
                _mcq_lines = [ln.strip() for ln in _raw_for_mcq.splitlines() if ln.strip()]
                _is_mcq = sum(
                    1 for ln in _mcq_lines
                    if len(ln) > 2 and ln[0] in "ABCD" and ln[1] in ".)"
                ) >= 2
                extracted_q = ExtractedQuestion(
                    question_number=_normalize_question_number(idx, q),
                    sub_question_number=q.sub_question_number,
                    question_text=q.question_text.strip(),
                    marks=q.marks,
                    total_marks=q.total_marks,
                    page_numbers=page_numbers,
                    question_text_raw=(
                        q.question_text.strip()
                        if effective_question_text_format == "plain"
                        else _strip_latex_to_plain(q.question_text.strip())
                    ),
                    question_text_latex=(
                        q.question_text.strip()
                        if effective_question_text_format == "latex"
                        else None
                    ),
                    category=q.category,
                    subcategory=q.subcategory,
                    difficulty_level=q.difficulty_level,
                    tags=q.tags,
                    is_mcq=_is_mcq,
                )
                saved_q = db.save_question(exam.examid, extracted_q)

                linked_images = set()
                for ref in q.image_refs:
                    key = (ref.page_number, ref.image_index)
                    path = image_map.get(key)
                    if not path or key in linked_images:
                        continue
                    db.save_question_image(saved_q.questionid, ref.page_number, path)
                    linked_images.add(key)

                linked_tables = set()
                for ref in q.table_refs:
                    key = (ref.page_number, ref.table_index)
                    rows = table_map.get(key)
                    if rows is None or key in linked_tables:
                        continue
                    row_objects = [{"cells": row} for row in rows]
                    db.save_question_table(saved_q.questionid, ref.page_number, ref.table_index, row_objects)
                    linked_tables.add(key)

                if q.question_number is None:
                    _create_hitl_review(
                        session=session,
                        exam_id=exam.examid,
                        question_id=saved_q.questionid,
                        source_pdf=pdf_path,
                        page_from=min(page_numbers) if page_numbers else None,
                        page_to=max(page_numbers) if page_numbers else None,
                        review_type="missing_question_number",
                        reason="LLM could not confidently identify question number",
                        payload=q.model_dump(),
                    )

                if len(q.question_text.strip()) < 20:
                    _create_hitl_review(
                        session=session,
                        exam_id=exam.examid,
                        question_id=saved_q.questionid,
                        source_pdf=pdf_path,
                        page_from=min(page_numbers) if page_numbers else None,
                        page_to=max(page_numbers) if page_numbers else None,
                        review_type="short_question_text",
                        reason="Extracted question text is very short and should be reviewed",
                        payload=q.model_dump(),
                    )

            for rv in all_reviews:
                _create_hitl_review(
                    session=session,
                    exam_id=exam.examid,
                    question_id=None,
                    source_pdf=pdf_path,
                    page_from=rv.page_from,
                    page_to=rv.page_to,
                    review_type=rv.review_type,
                    reason=rv.reason,
                    payload=rv.payload,
                )

            result = {
                "pdf": pdf_path,
                "exam_id": exam.examid,
                "question_text_format_used": effective_question_text_format,
                "questions_extracted": len(all_questions),
                "reviews_created": len(all_reviews),
                "precheck": precheck,
                "coverage_metrics": coverage_metrics,
                "expected_question_numbers": expected_question_numbers,
                "expected_total_marks": expected_total_marks,
                "llm_classify_fallback_count": llm_classify_count,
                "skipped_blank_pages": skipped_pages,
                "media_link_reviews": media_link_reviews_count,
                "dry_run": False,
            }
            if ff_client:
                ff_client.create_feedback(
                    agent_id=ff_agent_id,
                    run_id=ff_run_id,
                    feedback_type="eval_result",
                    input_snapshot={"doc_type": "question_paper", "pdf": pdf_path},
                    output_snapshot=result,
                    eval_scores={
                        "questions_extracted": float(result["questions_extracted"]),
                        "reviews_created": float(result["reviews_created"]),
                        "question_coverage_ratio": float(coverage_metrics.get("question_coverage_ratio", 0.0)),
                        "expected_questions_count": float(coverage_metrics.get("expected_questions_count", 0)),
                        "extracted_top_level_count": float(coverage_metrics.get("extracted_top_level_count", 0)),
                    },
                    resolved=True,
                )
            return result


def _pick_api_key(provider: str) -> str:
    if provider == "openai":
        key = os.getenv("OPENAI_API_KEY", "").strip()
    elif provider == "gemini":
        key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
    else:
        raise ValueError(f"Unsupported provider: {provider}")

    if not key:
        raise RuntimeError(f"Missing API key for provider '{provider}'")
    return key


def main() -> None:
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="LLM-based ingestion agent: run_summary.json -> Pydantic validated output -> DB."
    )
    parser.add_argument(
        "--run-summary",
        default="outputs/pdf_question_extraction/run_summary.json",
        help="Path to run_summary.json generated by pdf_question_extraction_agent",
    )
    parser.add_argument("--provider", choices=["openai", "gemini"], default="openai")
    parser.add_argument("--model", default="")
    parser.add_argument("--chunk-size", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--fallback-model", default="", help="Optional stronger model for retry after precheck failure")
    parser.add_argument("--max-precheck-retries", type=int, default=1, help="Retries when pre-write validation fails")
    parser.add_argument(
        "--question-text-format",
        choices=["plain", "latex", "auto"],
        default="auto",
        help="How question_text should be stored in DB (auto=LaTeX for equation-heavy subjects)",
    )
    parser.add_argument(
        "--classify-confidence-threshold",
        type=float,
        default=0.40,
        help="Keyword confidence below which LLM fallback is used for category/subcategory "
        "(0.0 = always use LLM, 1.0 = always use keywords only)",
    )
    args = parser.parse_args()

    model = args.model.strip()
    if not model:
        model = "gpt-4o-mini" if args.provider == "openai" else "gemini-2.5-flash-lite"

    api_key = _pick_api_key(args.provider)
    llm = LLMClient(args.provider, model, api_key)
    import src.utils.question_classifier as question_classifier

    question_classifier.CONFIDENCE_THRESHOLD = args.classify_confidence_threshold
    ff_client = FeedbackFrameworkClient()
    ff_agent_id = ff_client.get_agent_id("question_paper")

    run_summary_path = Path(args.run_summary)
    if not run_summary_path.exists():
        raise FileNotFoundError(f"run_summary.json not found: {run_summary_path}")

    init_db()

    summary_json = _load_json(run_summary_path)
    runs = summary_json.get("runs", [])
    if not runs:
        raise ValueError("No runs found in run_summary.json")

    results = []
    for run in runs:
        run_id = f"edtech-qp-{Path(run['pdf']).stem.lower()}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"
        if ff_client.enabled and ff_agent_id:
            ff_client.create_run(run_id=run_id, agent_id=ff_agent_id)
        try:
            result = ingest_run(
                run,
                llm=llm,
                chunk_size=max(args.chunk_size, 1),
                dry_run=args.dry_run,
                ff_client=ff_client if ff_client.enabled and ff_agent_id else None,
                ff_agent_id=ff_agent_id,
                ff_run_id=run_id,
                max_precheck_retries=max(args.max_precheck_retries, 0),
                fallback_model=args.fallback_model,
                question_text_format=args.question_text_format,
            )
            results.append(result)
            logger.info("Ingestion run complete", extra=result)
            if ff_client.enabled and ff_agent_id:
                ff_client.update_run_status(run_id=run_id, status="completed")
        except Exception as exc:
            if ff_client.enabled and ff_agent_id:
                ff_client.create_feedback(
                    agent_id=ff_agent_id,
                    run_id=run_id,
                    feedback_type="error",
                    rating=-1,
                    comment=f"Ingestion run failed: {exc}",
                    input_snapshot={"doc_type": "question_paper", "pdf": run.get("pdf")},
                    output_snapshot={"error": str(exc)},
                    resolved=False,
                )
                ff_client.update_run_status(run_id=run_id, status="failed")
            raise

    print(json.dumps({"results": results}, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
