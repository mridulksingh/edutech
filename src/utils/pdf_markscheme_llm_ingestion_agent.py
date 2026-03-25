from __future__ import annotations

import argparse
import json
import os
import re
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError

from src.database.manager import DatabaseManager, atomic_transaction
from src.database.models import Exam, HITLReview, Question
from src.database.session import get_session, init_db
from src.utils.domain_types import (
    ExamMetadata,
    ExtractedAnswer,
    ExtractedQuestion,
    MarkingSchemeData,
    MarkingSchemeLevelData,
)
from src.utils.exam_meta_data_extractor import ExamMetadataExtractor
from src.utils.feedback_framework_client import FeedbackFrameworkClient
from src.utils.logger import get_logger

logger = get_logger(__name__)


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


class MarkSchemeLevelModel(BaseModel):
    level: int
    descriptor: str
    marks_range: str


class AnswerOutputModel(BaseModel):
    question_reference: str
    answer_text: str = Field(min_length=1)
    extra_information: Optional[str] = None
    mark: Optional[int] = None
    ao: Optional[str] = None
    spec_ref: Optional[str] = None
    page_numbers: List[int] = Field(default_factory=list)


class MarkSchemeOutputModel(BaseModel):
    question_reference: str
    indicative_content: Optional[str] = None
    levels: List[MarkSchemeLevelModel] = Field(default_factory=list)
    page_numbers: List[int] = Field(default_factory=list)


class ReviewItemModel(BaseModel):
    review_type: str
    reason: str
    page_from: Optional[int] = None
    page_to: Optional[int] = None
    payload: Dict[str, Any] = Field(default_factory=dict)


class ChunkOutputModel(BaseModel):
    answers: List[AnswerOutputModel] = Field(default_factory=list)
    marking_schemes: List[MarkSchemeOutputModel] = Field(default_factory=list)
    review_items: List[ReviewItemModel] = Field(default_factory=list)


class LLMClient:
    def __init__(self, provider: str, model: str, api_key: str):
        self.provider = provider.lower().strip()
        self.model = model.strip()
        self.api_key = api_key.strip()

    def extract_exam(self, file_name: str, first_page_text: str) -> ExamOutputModel:
        prompt = (
            "Extract exam metadata from mark scheme text and filename. "
            "Return only JSON with keys: exam_board, subject, qualification_level, tier, "
            "paper_number, spec_code, board_code, exam_month, exam_year. Use null for unknown."
        )
        payload = {"file_name": file_name, "first_page_text": first_page_text}
        raw = self._ask_json(prompt, payload)
        return ExamOutputModel.model_validate(raw)

    def extract_chunk(self, chunk_payload: Dict[str, Any]) -> ChunkOutputModel:
        raw = self.extract_chunk_raw(chunk_payload)
        return ChunkOutputModel.model_validate(raw)

    def extract_chunk_raw(self, chunk_payload: Dict[str, Any]) -> Dict[str, Any]:
        prompt = (
            "Extract structured mark-scheme data from page chunks. "
            "Return only JSON with keys: answers, marking_schemes, review_items. "
            "answers[] fields: question_reference, answer_text, extra_information, mark, ao, spec_ref, page_numbers. "
            "marking_schemes[] fields: question_reference, indicative_content, levels, page_numbers. "
            "levels[] fields: level, descriptor, marks_range. "
            "If chunk_payload includes known_question_references, prefer those exact references and do not invent new ones. "
            "If uncertain, add review_items entries."
        )
        return self._ask_json(prompt, chunk_payload)

    def _ask_json(self, prompt: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.provider == "openai":
            return self._ask_openai(prompt, payload)
        if self.provider == "gemini":
            return self._ask_gemini(prompt, payload)
        raise ValueError(f"Unsupported provider: {self.provider}")

    def _ask_openai(self, prompt: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        endpoint = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        req = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=True)},
            ],
        }
        resp = requests.post(endpoint, headers=headers, json=req, timeout=120)
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return json.loads(content)

    def _ask_gemini(self, prompt: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
            f"?key={self.api_key}"
        )
        req = {
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
            "contents": [{"parts": [{"text": prompt}, {"text": json.dumps(payload, ensure_ascii=True)}]}],
        }
        resp = requests.post(endpoint, json=req, timeout=120)
        resp.raise_for_status()
        parts = resp.json()["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts)
        return json.loads(text)


def _load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _build_page_bundle(
    text_json: Dict[str, Any],
    images_json: Dict[str, Any],
    tables_json: Dict[str, Any],
) -> List[Dict[str, Any]]:
    pages: Dict[int, Dict[str, Any]] = {}
    for p in text_json.get("pages", []):
        page = int(p["page_number"])
        pages[page] = {"page_number": page, "text": p.get("text", ""), "images": [], "tables": []}

    for img in images_json.get("images", []):
        page = int(img["page_number"])
        if page in pages:
            pages[page]["images"].append(
                {
                    "image_index": int(img["image_index"]),
                    "bbox": img.get("bbox"),
                    "image_path": img.get("image_path"),
                }
            )

    for tbl in tables_json.get("tables", []):
        page = int(tbl["page_number"])
        if page in pages:
            pages[page]["tables"].append(
                {
                    "table_index": int(tbl["table_index"]),
                    "bbox": tbl.get("bbox"),
                    "table_rows": tbl.get("table_rows", []),
                }
            )

    return [pages[k] for k in sorted(pages)]


def _chunk_pages(pages: List[Dict[str, Any]], chunk_size: int) -> Iterable[List[Dict[str, Any]]]:
    for i in range(0, len(pages), chunk_size):
        yield pages[i : i + chunk_size]


def _merge_exam_metadata(llm_meta: ExamOutputModel, filename_meta: ExamMetadata) -> ExamMetadata:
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


def _find_existing_exam(session, metadata: ExamMetadata) -> Optional[Exam]:
    return (
        session.query(Exam)
        .filter(
            Exam.examboard == metadata.exam_board,
            Exam.subject == metadata.subject,
            Exam.tier == metadata.tier,
            Exam.papernumber == metadata.paper_number,
            Exam.exammonth == metadata.exam_month,
            Exam.examyear == metadata.exam_year,
        )
        .one_or_none()
    )


def _format_question_reference(question_number: Optional[int], sub_question_number: Optional[int]) -> Optional[str]:
    if question_number is None:
        return None
    if sub_question_number is None:
        return str(question_number)
    if 1 <= sub_question_number <= 26:
        return f"{question_number}{chr(96 + sub_question_number)}"
    return f"{question_number}.{sub_question_number}"


def _parse_question_reference(ref: str) -> Tuple[Optional[int], Optional[int]]:
    s = (ref or "").strip().lower()
    if not s:
        return None, None

    s = re.sub(r"^(question|q)\s*", "", s)
    s = re.sub(r"\s+", "", s)
    s = s.replace(":", "").replace("-", "")

    m = re.match(r"^0*(\d{1,3})\.(\d{1,2})$", s)
    if m:
        return int(m.group(1)), int(m.group(2))

    m = re.match(r"^0*(\d{1,3})(?:[\(\[]?([a-z])[\)\]]?)?(?:[\(\[]?[ivx]+[\)\]]?)?$", s)
    if not m:
        return None, None

    qn = int(m.group(1))
    sub = ord(m.group(2)) - 96 if m.group(2) else None
    return qn, sub


def _normalize_ao(value: Optional[str]) -> str:
    if not value:
        return ""
    tokens = re.findall(r"AO\d+", value.upper())
    if tokens:
        deduped = list(dict.fromkeys(tokens))
        return ",".join(deduped)[:10]
    return value.replace("\n", " ").strip()[:10]


def _normalize_spec_ref(value: Optional[str]) -> str:
    if not value:
        return ""
    return value.replace("\n", " ").strip()[:50]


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


def _load_known_questions(session, exam_id: int) -> Dict[str, Question]:
    rows = session.query(Question).filter(Question.examid == exam_id).all()
    known: Dict[str, Question] = {}
    for row in rows:
        ref = _format_question_reference(row.questionnumber, row.subquestionnumber)
        if ref:
            known[ref] = row
    return known


def _merge_marking_schemes(
    schemes: List[MarkSchemeOutputModel],
) -> Tuple[List[MarkSchemeOutputModel], List[ReviewItemModel]]:
    merged: Dict[str, MarkSchemeOutputModel] = {}
    reviews: List[ReviewItemModel] = []

    for scheme in schemes:
        key = scheme.question_reference
        existing = merged.get(key)
        if existing is None:
            merged[key] = scheme
            continue

        merged_levels = existing.levels + [
            level for level in scheme.levels
            if (level.level, level.descriptor, level.marks_range)
            not in {(x.level, x.descriptor, x.marks_range) for x in existing.levels}
        ]
        indicative_parts = [part.strip() for part in [existing.indicative_content, scheme.indicative_content] if part and part.strip()]
        merged[key] = existing.model_copy(
            update={
                "indicative_content": "\n\n".join(dict.fromkeys(indicative_parts)) or None,
                "levels": merged_levels,
                "page_numbers": sorted(set(existing.page_numbers) | set(scheme.page_numbers)),
            }
        )
        reviews.append(
            ReviewItemModel(
                review_type="duplicate_mark_scheme_reference",
                reason=f"Multiple mark-scheme rows extracted for reference '{key}'; entries were merged.",
                page_from=min(merged[key].page_numbers) if merged[key].page_numbers else None,
                page_to=max(merged[key].page_numbers) if merged[key].page_numbers else None,
                payload={"question_reference": key},
            )
        )

    return list(merged.values()), reviews


def _validate_against_known_questions(
    answers: List[AnswerOutputModel],
    schemes: List[MarkSchemeOutputModel],
    known_questions: Dict[str, Question],
) -> Tuple[List[AnswerOutputModel], List[MarkSchemeOutputModel], List[ReviewItemModel]]:
    reviews: List[ReviewItemModel] = []
    valid_answers: List[AnswerOutputModel] = []
    valid_schemes: List[MarkSchemeOutputModel] = []
    deduped_answers: set[Tuple[str, str, str, Optional[int], str, str]] = set()
    require_known_reference = bool(known_questions)

    for answer in answers:
        qn, sqn = _parse_question_reference(answer.question_reference)
        ref_key = _format_question_reference(qn, sqn)
        if ref_key is None:
            reviews.append(
                ReviewItemModel(
                    review_type="unparseable_question_reference",
                    reason=f"Could not parse answer reference '{answer.question_reference}'.",
                    page_from=min(answer.page_numbers) if answer.page_numbers else None,
                    page_to=max(answer.page_numbers) if answer.page_numbers else None,
                    payload=answer.model_dump(),
                )
            )
            continue
        if require_known_reference and ref_key not in known_questions:
            reviews.append(
                ReviewItemModel(
                    review_type="unknown_question_reference",
                    reason=f"Answer reference '{answer.question_reference}' does not match an ingested question.",
                    page_from=min(answer.page_numbers) if answer.page_numbers else None,
                    page_to=max(answer.page_numbers) if answer.page_numbers else None,
                    payload={"normalized_reference": ref_key, **answer.model_dump()},
                )
            )
            continue
        dedupe_key = (
            ref_key,
            (answer.answer_text or "").strip(),
            (answer.extra_information or "").strip(),
            answer.mark,
            _normalize_ao(answer.ao),
            _normalize_spec_ref(answer.spec_ref),
        )
        if dedupe_key in deduped_answers:
            continue
        deduped_answers.add(dedupe_key)
        valid_answers.append(answer.model_copy(update={"question_reference": ref_key}))

    for scheme in schemes:
        qn, sqn = _parse_question_reference(scheme.question_reference)
        ref_key = _format_question_reference(qn, sqn)
        if ref_key is None:
            reviews.append(
                ReviewItemModel(
                    review_type="unparseable_question_reference",
                    reason=f"Could not parse mark-scheme reference '{scheme.question_reference}'.",
                    page_from=min(scheme.page_numbers) if scheme.page_numbers else None,
                    page_to=max(scheme.page_numbers) if scheme.page_numbers else None,
                    payload=scheme.model_dump(),
                )
            )
            continue
        if require_known_reference and ref_key not in known_questions:
            reviews.append(
                ReviewItemModel(
                    review_type="unknown_question_reference",
                    reason=f"Mark-scheme reference '{scheme.question_reference}' does not match an ingested question.",
                    page_from=min(scheme.page_numbers) if scheme.page_numbers else None,
                    page_to=max(scheme.page_numbers) if scheme.page_numbers else None,
                    payload={"normalized_reference": ref_key, **scheme.model_dump()},
                )
            )
            continue
        valid_schemes.append(scheme.model_copy(update={"question_reference": ref_key}))

    merged_schemes, merge_reviews = _merge_marking_schemes(valid_schemes)
    reviews.extend(merge_reviews)
    return valid_answers, merged_schemes, reviews


def _find_existing_question(
    session,
    exam_id: int,
    question_number: Optional[int],
    sub_question_number: Optional[int],
) -> Optional[Question]:
    if question_number is None:
        return None
    return (
        session.query(Question)
        .filter(
            Question.examid == exam_id,
            Question.questionnumber == question_number,
            Question.subquestionnumber == sub_question_number,
        )
        .one_or_none()
    )


def _create_placeholder_question(
    db: DatabaseManager,
    exam_id: int,
    question_number: Optional[int],
    sub_question_number: Optional[int],
    page_numbers: List[int],
) -> Question:
    extracted_q = ExtractedQuestion(
        question_number=question_number if question_number else 0,
        sub_question_number=sub_question_number,
        question_text="[HITL] Placeholder question created from mark scheme ingestion.",
        marks=None,
        page_numbers=page_numbers or [],
        category=None,
        subcategory=None,
        difficulty_level=None,
        tags=["hitl_placeholder"],
    )
    question = db.save_question(exam_id, extracted_q)
    question.is_placeholder = True
    return question


def ingest_run(
    run: Dict[str, Any],
    llm: LLMClient,
    chunk_size: int,
    dry_run: bool,
    ff_client: Optional[FeedbackFrameworkClient] = None,
    ff_agent_id: str = "",
    ff_run_id: str = "",
) -> Dict[str, Any]:
    text_json = _load_json(Path(run["text_json"]))
    images_json = _load_json(Path(run["images_json"]))
    tables_json = _load_json(Path(run["tables_json"]))

    pages = _build_page_bundle(text_json, images_json, tables_json)
    if not pages:
        raise ValueError("No pages found in mark scheme extraction output")

    pdf_path = run["pdf"]
    file_name = Path(pdf_path).name
    first_page_text = pages[0]["text"] if pages else ""

    meta_extractor = ExamMetadataExtractor()
    filename_meta = meta_extractor.extract_metadata(pdf_path, first_page_text)
    llm_exam_meta = llm.extract_exam(file_name=file_name, first_page_text=first_page_text)
    exam_meta = _merge_exam_metadata(llm_exam_meta, filename_meta)

    known_question_references: List[str] = []
    with get_session() as session:
        existing_exam = _find_existing_exam(session, exam_meta)
        if existing_exam is not None:
            known_question_references = sorted(_load_known_questions(session, existing_exam.examid).keys())

    chunk_outputs: List[ChunkOutputModel] = []
    for chunk in _chunk_pages(pages, max(1, chunk_size)):
        payload: Dict[str, Any] = {"pages": chunk}
        if known_question_references:
            payload["known_question_references"] = known_question_references
        raw_output: Dict[str, Any] = {}
        try:
            raw_output = llm.extract_chunk_raw(payload)
            validated = ChunkOutputModel.model_validate(raw_output)
            chunk_outputs.append(validated)
            if ff_client:
                ff_client.create_feedback(
                    agent_id=ff_agent_id,
                    run_id=ff_run_id,
                    feedback_type="auto_eval",
                    input_snapshot={"doc_type": "mark_scheme", "pages": chunk},
                    output_snapshot=raw_output,
                    eval_scores={
                        "answers_count": float(len(validated.answers)),
                        "marking_schemes_count": float(len(validated.marking_schemes)),
                        "review_items_count": float(len(validated.review_items)),
                    },
                    resolved=False,
                )
        except ValidationError as exc:
            chunk_outputs.append(
                ChunkOutputModel(
                    review_items=[
                        ReviewItemModel(
                            review_type="validation_error",
                            reason="LLM output failed schema validation",
                            page_from=chunk[0]["page_number"],
                            page_to=chunk[-1]["page_number"],
                            payload={"error": str(exc)},
                        )
                    ]
                )
            )
            if ff_client:
                ff_client.create_feedback(
                    agent_id=ff_agent_id,
                    run_id=ff_run_id,
                    feedback_type="schema_fail",
                    rating=-1,
                    comment="Mark scheme chunk output failed schema validation",
                    input_snapshot={"doc_type": "mark_scheme", "pages": chunk},
                    output_snapshot=raw_output or {"validation_error": str(exc)},
                    expected_output={"schema": "ChunkOutputModel"},
                    resolved=False,
                )

    answers: List[AnswerOutputModel] = []
    schemes: List[MarkSchemeOutputModel] = []
    reviews: List[ReviewItemModel] = []
    for co in chunk_outputs:
        answers.extend(co.answers)
        schemes.extend(co.marking_schemes)
        reviews.extend(co.review_items)

    with get_session() as session:
        db = DatabaseManager(session)
        existing_exam = _find_existing_exam(session, exam_meta)
        known_questions = _load_known_questions(session, existing_exam.examid) if existing_exam is not None else {}
        answers, schemes, reference_reviews = _validate_against_known_questions(answers, schemes, known_questions)
        reviews.extend(reference_reviews)

        if dry_run:
            return {
                "pdf": pdf_path,
                "exam_metadata": asdict(exam_meta),
                "known_question_references": sorted(known_questions.keys()),
                "answers_extracted": len(answers),
                "mark_schemes_extracted": len(schemes),
                "reviews_created": len(reviews),
                "dry_run": True,
            }

        with atomic_transaction(session):
            if existing_exam is None:
                for review in reviews:
                    _create_hitl_review(
                        session=session,
                        exam_id=None,
                        question_id=None,
                        source_pdf=pdf_path,
                        page_from=review.page_from,
                        page_to=review.page_to,
                        review_type=review.review_type,
                        reason=review.reason,
                        payload=review.payload,
                    )
                _create_hitl_review(
                    session=session,
                    exam_id=None,
                    question_id=None,
                    source_pdf=pdf_path,
                    page_from=pages[0]["page_number"] if pages else None,
                    page_to=pages[-1]["page_number"] if pages else None,
                    review_type="missing_exam_context",
                    reason="Mark scheme ingestion requires an existing exam context before placeholders may be created.",
                    payload={"exam_metadata": asdict(exam_meta), "pdf": pdf_path},
                )
                return {
                    "pdf": pdf_path,
                    "exam_metadata": asdict(exam_meta),
                    "known_question_references": [],
                    "answers_extracted": 0,
                    "mark_schemes_extracted": 0,
                    "reviews_created": len(reviews) + 1,
                    "dry_run": False,
                    "blocked_reason": "missing_exam_context",
                }

            exam = existing_exam

            question_cache: Dict[Tuple[Optional[int], Optional[int]], int] = {}
            if known_questions:
                for ref_key, question in known_questions.items():
                    qn, sqn = _parse_question_reference(ref_key)
                    question_cache[(qn, sqn)] = question.questionid
            answers_saved = 0
            schemes_saved = 0

            for a in answers:
                qn, sqn = _parse_question_reference(a.question_reference)
                cache_key = (qn, sqn)
                question_id = question_cache.get(cache_key)

                if question_id is None:
                    existing_q = _find_existing_question(session, exam.examid, qn, sqn)
                    if existing_q is None:
                        if qn is None:
                            _create_hitl_review(
                                session=session,
                                exam_id=exam.examid,
                                question_id=None,
                                source_pdf=pdf_path,
                                page_from=min(a.page_numbers) if a.page_numbers else None,
                                page_to=max(a.page_numbers) if a.page_numbers else None,
                                review_type="unparseable_question_reference",
                                reason=f"Could not parse answer reference '{a.question_reference}'.",
                                payload=a.model_dump(),
                            )
                            continue
                        placeholder = _create_placeholder_question(
                            db=db,
                            exam_id=exam.examid,
                            question_number=qn,
                            sub_question_number=sqn,
                            page_numbers=sorted(set(a.page_numbers)),
                        )
                        existing_q = placeholder
                        _create_hitl_review(
                            session=session,
                            exam_id=exam.examid,
                            question_id=existing_q.questionid,
                            source_pdf=pdf_path,
                            page_from=min(a.page_numbers) if a.page_numbers else None,
                            page_to=max(a.page_numbers) if a.page_numbers else None,
                            review_type="question_placeholder_created",
                            reason=f"No matching question found for reference '{a.question_reference}'. Placeholder created.",
                            payload=a.model_dump(),
                        )
                    question_id = existing_q.questionid
                    question_cache[cache_key] = question_id

                extracted_a = ExtractedAnswer(
                    question_reference=a.question_reference,
                    answer_text=a.answer_text,
                    extra_information=a.extra_information,
                    mark=a.mark,
                    ao=_normalize_ao(a.ao),
                    spec_ref=_normalize_spec_ref(a.spec_ref),
                    page_numbers=sorted(set(a.page_numbers)),
                )
                db.save_answer(question_id, extracted_a)
                answers_saved += 1

            for ms in schemes:
                qn, sqn = _parse_question_reference(ms.question_reference)
                cache_key = (qn, sqn)
                question_id = question_cache.get(cache_key)

                if question_id is None:
                    existing_q = _find_existing_question(session, exam.examid, qn, sqn)
                    if existing_q is None:
                        if qn is None:
                            _create_hitl_review(
                                session=session,
                                exam_id=exam.examid,
                                question_id=None,
                                source_pdf=pdf_path,
                                page_from=min(ms.page_numbers) if ms.page_numbers else None,
                                page_to=max(ms.page_numbers) if ms.page_numbers else None,
                                review_type="unparseable_question_reference",
                                reason=f"Could not parse marking scheme reference '{ms.question_reference}'.",
                                payload=ms.model_dump(),
                            )
                            continue
                        placeholder = _create_placeholder_question(
                            db=db,
                            exam_id=exam.examid,
                            question_number=qn,
                            sub_question_number=sqn,
                            page_numbers=sorted(set(ms.page_numbers)),
                        )
                        existing_q = placeholder
                        _create_hitl_review(
                            session=session,
                            exam_id=exam.examid,
                            question_id=existing_q.questionid,
                            source_pdf=pdf_path,
                            page_from=min(ms.page_numbers) if ms.page_numbers else None,
                            page_to=max(ms.page_numbers) if ms.page_numbers else None,
                            review_type="question_placeholder_created",
                            reason=f"No matching question found for marking scheme reference '{ms.question_reference}'. Placeholder created.",
                            payload=ms.model_dump(),
                        )
                    question_id = existing_q.questionid
                    question_cache[cache_key] = question_id

                ms_data = MarkingSchemeData(
                    indicative_content=ms.indicative_content,
                    levels=[
                        MarkingSchemeLevelData(
                            level=l.level,
                            descriptor=l.descriptor,
                            marks_range=l.marks_range,
                        )
                        for l in ms.levels
                    ],
                )
                db.save_marking_scheme(question_id, ms_data)
                schemes_saved += 1

            for rv in reviews:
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
                "answers_extracted": len(answers),
                "answers_saved": answers_saved,
                "mark_schemes_extracted": len(schemes),
                "mark_schemes_saved": schemes_saved,
                "reviews_created": len(reviews),
                "dry_run": False,
            }
            if ff_client:
                ff_client.create_feedback(
                    agent_id=ff_agent_id,
                    run_id=ff_run_id,
                    feedback_type="eval_result",
                    input_snapshot={"doc_type": "mark_scheme", "pdf": pdf_path},
                    output_snapshot=result,
                    eval_scores={
                        "answers_saved": float(result["answers_saved"]),
                        "mark_schemes_saved": float(result["mark_schemes_saved"]),
                        "reviews_created": float(result["reviews_created"]),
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
        description="LLM ingestion for mark schemes: extraction run_summary -> answers/levels -> database."
    )
    parser.add_argument("--run-summary", default="outputs/pdf_markscheme_extraction/run_summary.json")
    parser.add_argument("--provider", choices=["openai", "gemini"], default="openai")
    parser.add_argument("--model", default="")
    parser.add_argument("--chunk-size", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    model = args.model.strip() or ("gpt-4o-mini" if args.provider == "openai" else "gemini-1.5-flash")
    llm = LLMClient(args.provider, model, _pick_api_key(args.provider))
    ff_client = FeedbackFrameworkClient()
    ff_agent_id = ff_client.get_agent_id("mark_scheme")

    run_summary_path = Path(args.run_summary)
    if not run_summary_path.exists():
        raise FileNotFoundError(f"run_summary not found: {run_summary_path}")

    init_db()

    summary_json = _load_json(run_summary_path)
    runs = summary_json.get("runs", [])
    if not runs:
        raise ValueError("No runs in run_summary")

    results = []
    for run in runs:
        run_id = f"edtech-ms-{Path(run['pdf']).stem.lower()}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"
        if ff_client.enabled and ff_agent_id:
            ff_client.create_run(run_id=run_id, agent_id=ff_agent_id)
        try:
            result = ingest_run(
                run,
                llm=llm,
                chunk_size=args.chunk_size,
                dry_run=args.dry_run,
                ff_client=ff_client if ff_client.enabled and ff_agent_id else None,
                ff_agent_id=ff_agent_id,
                ff_run_id=run_id,
            )
            results.append(result)
            if ff_client.enabled and ff_agent_id:
                ff_client.update_run_status(run_id=run_id, status="completed")
        except Exception as exc:
            if ff_client.enabled and ff_agent_id:
                ff_client.create_feedback(
                    agent_id=ff_agent_id,
                    run_id=run_id,
                    feedback_type="error",
                    rating=-1,
                    comment=f"Mark scheme ingestion failed: {exc}",
                    input_snapshot={"doc_type": "mark_scheme", "pdf": run.get("pdf")},
                    output_snapshot={"error": str(exc)},
                    resolved=False,
                )
                ff_client.update_run_status(run_id=run_id, status="failed")
            raise
    print(json.dumps({"results": results}, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
