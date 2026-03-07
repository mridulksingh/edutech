from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import joinedload

# Ensure project root is importable when running as a script.
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.database.models import Exam, HITLReview, Question, Tag
from src.database.session import get_session, init_db
from src.utils.feedback_framework_client import FeedbackFrameworkClient
from src.utils.logger import get_logger
import mlflow

mlflow.set_tracking_uri("http://localhost:5000")
mlflow.set_experiment("Edtech")
mlflow.autolog()

logger = get_logger(__name__)


TAXONOMY_BY_SUBJECT: Dict[str, Dict[str, List[str]]] = {
    "physics": {
        "Mechanics": ["Kinematics", "Dynamics", "Moments", "Circular Motion", "SHM"],
        "Electricity": ["Current Electricity", "Circuits", "Resistivity", "Potential Divider"],
        "Particles and Radiation": ["Particles", "Quarks", "Photoelectric Effect", "Spectra"],
        "Waves and Optics": ["Waves", "Interference", "Diffraction", "Refraction"],
        "Nuclear Physics": ["Radioactivity", "Nuclear Decay", "Nuclear Equations"],
        "Practical Skills": ["Uncertainty", "Experimental Methods", "Data Analysis"],
    },
    "math": {
        "Number": ["Fractions", "Ratio and Proportion", "Indices", "Surds"],
        "Algebra": ["Expressions", "Equations", "Functions", "Sequences"],
        "Geometry": ["Angles", "Polygons", "Trigonometry", "Vectors"],
        "Statistics": ["Averages", "Probability", "Data Representation"],
        "Calculus": ["Differentiation", "Integration", "Rates of Change"],
    },
}


class TaxonomyOutputModel(BaseModel):
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficulty_level: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    rationale: Optional[str] = None


class LLMClient:
    def __init__(self, provider: str, model: str, api_key: str):
        self.provider = provider.lower().strip()
        self.model = model.strip()
        self.api_key = api_key.strip()

    def classify_question(
        self,
        *,
        subject: str,
        question_text: str,
        sub_questions: List[Dict[str, Any]],
        marks: Optional[int],
        category_schema: Dict[str, List[str]],
        extra_rules: str = "",
        model_override: Optional[str] = None,
    ) -> TaxonomyOutputModel:
        prompt = (
            "Classify the exam question into category, subcategory, difficulty_level, and tags. "
            "Return only JSON with keys: category, subcategory, difficulty_level, tags, confidence, rationale. "
            "Use concise tags (1-3 words each). "
            "Do not invent categories outside the provided schema. "
            "Difficulty must be one of: easy, medium, hard. "
            "Set category/subcategory null when uncertain."
        )
        if extra_rules:
            prompt = f"{prompt}\nAdditional rules:\n{extra_rules}"
        payload = {
            "subject": subject,
            "marks": marks,
            "question_text": question_text,
            "sub_questions": sub_questions,
            "allowed_schema": category_schema,
            "allowed_difficulty_levels": ["easy", "medium", "hard"],
        }
        raw = self._ask_json(prompt, payload, model_override=model_override)
        return TaxonomyOutputModel.model_validate(raw)

    def _ask_json(self, prompt: str, payload: Dict[str, Any], model_override: Optional[str] = None) -> Dict[str, Any]:
        if self.provider == "openai":
            return self._ask_openai(prompt, payload, model_override=model_override)
        if self.provider == "gemini":
            return self._ask_gemini(prompt, payload, model_override=model_override)
        raise ValueError(f"Unsupported provider: {self.provider}")

    def _ask_openai(self, prompt: str, payload: Dict[str, Any], model_override: Optional[str] = None) -> Dict[str, Any]:
        endpoint = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        req = {
            "model": model_override or self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=True)},
            ],
        }
        resp = requests.post(endpoint, headers=headers, json=req, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        return json.loads(data["choices"][0]["message"]["content"])

    def _ask_gemini(self, prompt: str, payload: Dict[str, Any], model_override: Optional[str] = None) -> Dict[str, Any]:
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{model_override or self.model}:generateContent"
            f"?key={self.api_key}"
        )
        req = {
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
            "contents": [{"parts": [{"text": prompt}, {"text": json.dumps(payload, ensure_ascii=True)}]}],
        }
        resp = requests.post(endpoint, json=req, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        return json.loads(text)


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


def _subject_key(subject: Optional[str]) -> str:
    s = (subject or "").lower()
    if "phys" in s:
        return "physics"
    if "math" in s:
        return "math"
    return "generic"


def _generic_schema() -> Dict[str, List[str]]:
    return {
        "Core Concepts": ["Fundamentals", "Definitions", "Properties"],
        "Problem Solving": ["Computation", "Reasoning", "Application"],
        "Data and Interpretation": ["Graphs", "Tables", "Analysis"],
    }


def _sanitize_tags(tags: List[str]) -> List[str]:
    seen = set()
    out: List[str] = []
    for t in tags:
        tag = t.strip()
        if not tag:
            continue
        if len(tag) > 40:
            tag = tag[:40].rstrip()
        low = tag.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(tag)
        if len(out) >= 8:
            break
    return out


def _normalize_difficulty(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    low = value.strip().lower()
    if low in {"easy", "medium", "hard"}:
        return low
    return None


def _is_valid_mapping(category: Optional[str], subcategory: Optional[str], schema: Dict[str, List[str]]) -> bool:
    if not category:
        return True
    if category not in schema:
        return False
    if subcategory and subcategory not in schema[category]:
        return False
    return True


def _group_questions(questions: List[Question]) -> List[List[Question]]:
    grouped: Dict[tuple[int, int], List[Question]] = {}
    for q in questions:
        if q.questionnumber is None:
            key = (q.questionid, -1)
        else:
            key = (q.examid, q.questionnumber)
        grouped.setdefault(key, []).append(q)
    out: List[List[Question]] = []
    for members in grouped.values():
        members.sort(key=lambda x: (x.subquestionnumber is not None, x.subquestionnumber or 0))
        out.append(members)
    out.sort(key=lambda g: (g[0].questionnumber is None, g[0].questionnumber or 10**9, g[0].questionid))
    return out


def _build_group_payload(group: List[Question]) -> tuple[str, List[Dict[str, Any]], Optional[int]]:
    lines: List[str] = []
    sub_items: List[Dict[str, Any]] = []
    marks_total = 0
    has_marks = False
    for q in group:
        label = "main" if q.subquestionnumber is None else f"sub_{q.subquestionnumber}"
        text = (q.questiontext or "").strip()
        lines.append(f"[{label}] {text}")
        sub_items.append(
            {
                "questionid": q.questionid,
                "subquestionnumber": q.subquestionnumber,
                "marks": q.marks,
                "text": text,
            }
        )
        if q.marks is not None:
            has_marks = True
            marks_total += int(q.marks)
    return "\n".join(lines).strip(), sub_items, (marks_total if has_marks else None)


def _attach_tags(session, question: Question, tags: List[str]) -> None:
    mapped: List[Tag] = []
    for name in tags:
        row = session.query(Tag).filter(Tag.name == name).one_or_none()
        if row is None:
            row = Tag(name=name)
            session.add(row)
            session.flush()
        mapped.append(row)
    question.tags = mapped
    session.add(question)


def _create_hitl(session, exam_id: int, question_id: int, reason: str, payload: Dict[str, Any]) -> None:
    session.add(
        HITLReview(
            examid=exam_id,
            questionid=question_id,
            sourcepdf=None,
            pagefrom=None,
            pageto=None,
            reviewtype="taxonomy_review",
            status="pending",
            reason=reason,
            proposeddata=payload,
            resolveddata=None,
        )
    )


def run_enrichment(
    *,
    llm: LLMClient,
    exam_id: Optional[int],
    only_empty: bool,
    confidence_threshold: float,
    dry_run: bool,
    limit: int,
    ff_client: Optional[FeedbackFrameworkClient],
    ff_agent_id: str,
    ff_run_id: str,
) -> Dict[str, Any]:
    with get_session() as session:
        exams_q = session.query(Exam)
        if exam_id is not None:
            exams_q = exams_q.filter(Exam.examid == exam_id)
        exams = exams_q.order_by(Exam.examid.asc()).all()
        if not exams:
            raise ValueError("No exams found for given filters")

        processed = 0
        processed_groups = 0
        updated = 0
        hitl_created = 0
        errors = 0

        for exam in exams:
            schema = TAXONOMY_BY_SUBJECT.get(_subject_key(exam.subject), _generic_schema())
            q = (
                session.query(Question)
                .options(joinedload(Question.tags))
                .filter(Question.examid == exam.examid)
                .order_by(Question.questionnumber.asc(), Question.subquestionnumber.asc().nullsfirst())
            )
            all_questions = q.all()
            groups = _group_questions(all_questions)
            if only_empty:
                groups = [
                    g
                    for g in groups
                    if all((not x.category and not x.subcategory and not x.difficultylevel and not x.tags) for x in g)
                ]
            if limit > 0:
                groups = groups[:limit]

            for group in groups:
                processed_groups += 1
                processed += len(group)
                primary = next((x for x in group if x.subquestionnumber is None), group[0])
                grouped_text, sub_questions, grouped_marks = _build_group_payload(group)
                if len(grouped_text) < 12:
                    errors += 1
                    if not dry_run:
                        _create_hitl(
                            session,
                            exam.examid,
                            primary.questionid,
                            "Question text too short for reliable taxonomy classification",
                            {
                                "questionid": primary.questionid,
                                "questionnumber": primary.questionnumber,
                                "grouped_question_text": grouped_text,
                            },
                        )
                        hitl_created += 1
                    continue

                extra_rules = ""
                if primary.questionnumber is not None:
                    extra_rules = (
                        f"Question number context: {primary.questionnumber}. "
                        "Classify using the full grouped question and its sub-questions together."
                    )

                try:
                    output = llm.classify_question(
                        subject=exam.subject or "",
                        question_text=grouped_text,
                        sub_questions=sub_questions,
                        marks=grouped_marks,
                        category_schema=schema,
                        extra_rules=extra_rules,
                    )
                except (ValidationError, requests.RequestException, ValueError) as exc:
                    errors += 1
                    if not dry_run:
                        _create_hitl(
                            session,
                            exam.examid,
                            primary.questionid,
                            "Taxonomy LLM classification failed",
                            {"error": str(exc), "questionid": primary.questionid, "questionnumber": primary.questionnumber},
                        )
                        hitl_created += 1
                    continue

                category = output.category.strip() if output.category else None
                subcategory = output.subcategory.strip() if output.subcategory else None
                difficulty_level = _normalize_difficulty(output.difficulty_level)
                tags = _sanitize_tags(output.tags)

                if not _is_valid_mapping(category, subcategory, schema):
                    category = None
                    subcategory = None
                    output.confidence = min(output.confidence, 0.4)

                if not dry_run:
                    for row in group:
                        row.category = category
                        row.subcategory = subcategory
                        row.difficultylevel = difficulty_level
                        _attach_tags(session, row, tags)
                        updated += 1

                    if output.confidence < confidence_threshold:
                        _create_hitl(
                            session,
                            exam.examid,
                            primary.questionid,
                            "Low confidence taxonomy classification",
                            {
                                "questionid": primary.questionid,
                                "questionnumber": primary.questionnumber,
                                "category": category,
                                "subcategory": subcategory,
                                "difficulty_level": difficulty_level,
                                "tags": tags,
                                "confidence": output.confidence,
                                "rationale": output.rationale,
                            },
                        )
                        hitl_created += 1

                if ff_client:
                    ff_type = "hitl" if output.confidence < confidence_threshold else "auto_eval"
                    ff_client.create_feedback(
                        agent_id=ff_agent_id,
                        run_id=ff_run_id,
                        feedback_type=ff_type,
                        comment="taxonomy_enrichment: Question taxonomy classification",
                        input_snapshot={
                            "examid": exam.examid,
                            "questionid": primary.questionid,
                            "questionnumber": primary.questionnumber,
                            "group_question_ids": [x.questionid for x in group],
                            "subject": exam.subject,
                            "questiontext": grouped_text[:1000],
                        },
                        output_snapshot={
                            "category": category,
                            "subcategory": subcategory,
                            "difficulty_level": difficulty_level,
                            "tags": tags,
                            "confidence": output.confidence,
                        },
                        eval_scores={"confidence": float(output.confidence)},
                        resolved=bool(output.confidence >= confidence_threshold),
                    )

        return {
            "exam_id_filter": exam_id,
            "processed_groups": processed_groups,
            "processed_questions": processed,
            "updated_questions": updated if not dry_run else 0,
            "hitl_created": hitl_created if not dry_run else 0,
            "errors": errors,
            "dry_run": dry_run,
            "confidence_threshold": confidence_threshold,
        }


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        description="Enrich existing exam questions in DB with category/subcategory/tags."
    )
    parser.add_argument("--exam-id", type=int, default=None, help="Optional examid to limit enrichment")
    parser.add_argument("--provider", choices=["openai", "gemini"], default="openai")
    parser.add_argument("--model", default="")
    parser.add_argument("--only-empty", action="store_true", help="Only classify questions where category/subcategory/tags are empty")
    parser.add_argument("--confidence-threshold", type=float, default=0.65)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="Optional per-exam question limit (0 = no limit)")
    parser.add_argument(
        "--feedback-agent-id-env",
        default="FEEDBACK_FRAMEWORK_AGENT_ID_TAXONOMY",
        help="Env var name from which feedback framework agent id should be read",
    )
    args = parser.parse_args()

    model = args.model.strip()
    if not model:
        model = "gpt-4o-mini" if args.provider == "openai" else "gemini-1.5-flash"

    api_key = _pick_api_key(args.provider)
    llm = LLMClient(args.provider, model, api_key)

    init_db()

    ff_client = FeedbackFrameworkClient()
    ff_agent_id = (os.getenv(args.feedback_agent_id_env, "") or "").strip()
    if not ff_agent_id:
        ff_agent_id = ff_client.get_agent_id("question_taxonomy_enrichment")
    ff_run_id = f"edtech-taxonomy-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"
    if ff_client.enabled and ff_agent_id:
        ff_client.create_run(run_id=ff_run_id, agent_id=ff_agent_id)

    try:
        result = run_enrichment(
            llm=llm,
            exam_id=args.exam_id,
            only_empty=args.only_empty,
            confidence_threshold=max(0.0, min(args.confidence_threshold, 1.0)),
            dry_run=args.dry_run,
            limit=max(0, args.limit),
            ff_client=ff_client if ff_client.enabled and ff_agent_id else None,
            ff_agent_id=ff_agent_id,
            ff_run_id=ff_run_id,
        )
        if ff_client.enabled and ff_agent_id:
            ff_client.create_feedback(
                agent_id=ff_agent_id,
                run_id=ff_run_id,
                feedback_type="eval_result",
                comment="Taxonomy enrichment summary",
                input_snapshot={"agent": "question_taxonomy_enrichment_agent"},
                output_snapshot=result,
                eval_scores={
                    "processed_questions": float(result["processed_questions"]),
                    "updated_questions": float(result["updated_questions"]),
                    "errors": float(result["errors"]),
                },
                resolved=True,
            )
            ff_client.update_run_status(run_id=ff_run_id, status="completed")
        print(json.dumps(result, indent=2, ensure_ascii=True))
    except Exception as exc:
        if ff_client.enabled and ff_agent_id:
            ff_client.create_feedback(
                agent_id=ff_agent_id,
                run_id=ff_run_id,
                feedback_type="error",
                rating=-1,
                comment=f"Taxonomy enrichment failed: {exc}",
                input_snapshot={"agent": "question_taxonomy_enrichment_agent"},
                output_snapshot={"error": str(exc)},
                resolved=False,
            )
            ff_client.update_run_status(run_id=ff_run_id, status="failed")
        raise


if __name__ == "__main__":
    main()
