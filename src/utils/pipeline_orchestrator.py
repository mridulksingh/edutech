from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List

from src.utils.context_manager import ContextStore, QuestionContext
from src.utils.exam_meta_data_extractor import ExamMetadataExtractor
from src.utils.feedback_framework_client import FeedbackFrameworkClient
from src.utils.logger import get_logger
from src.utils.mcq_detector import detect_mcq_block
from src.utils.media_linker import link_media
from src.utils.pdf_question_extraction_agent import process_pdf
from src.utils.prompt_builder import LLMPromptBuilder
from src.utils.question_classifier import classify

logger = get_logger(__name__)


def _call_llm(system_prompt: str, user_prompt: str) -> str:
    raise NotImplementedError("LLM integration is intentionally left as a placeholder.")


def _load_json(path: str) -> Dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _infer_nesting_depth(question_text: str, sub_question_number: Any) -> int:
    # Base depth from explicit sub-part marker.
    depth = 1 if sub_question_number is not None else 0
    # Heuristic for formats like (a)(i) or nested bracket chains in question text.
    chains = re.findall(r"(?:\(\s*[a-zivx0-9]+\s*\)){2,}", question_text or "", flags=re.IGNORECASE)
    for chain in chains:
        depth = max(depth, len(re.findall(r"\(\s*[a-zivx0-9]+\s*\)", chain, flags=re.IGNORECASE)))
    return depth


def orchestrate_pdf_pipeline(
    pdf_path: str,
    context_store: ContextStore,
    feedback_client: FeedbackFrameworkClient,
    output_root: str = "outputs/pdf_question_extraction",
) -> Dict[str, Any]:
    # 1) Create context
    ctx = context_store.create_context(key=pdf_path, exam_id=None)

    # 2) Run PDF extraction and hydrate metadata
    run = process_pdf(Path(pdf_path), Path(output_root))
    q_json = _load_json(run["question_json"])
    i_json = _load_json(run["images_json"])
    t_json = _load_json(run["tables_json"])

    first_page_text = ""
    if q_json.get("pages"):
        first_page_text = q_json["pages"][0].get("text", "") or ""

    meta_extractor = ExamMetadataExtractor()
    metadata = meta_extractor.extract_metadata(pdf_path, first_page_text)
    context_store.hydrate_from_metadata(pdf_path, metadata)
    ctx = context_store.get_context(pdf_path) or ctx

    prompt_builder = LLMPromptBuilder()
    extracted_questions: List[Dict[str, Any]] = []

    # Build a page bundle for downstream media linker compatibility.
    page_images: Dict[int, List[dict]] = {}
    for img in i_json.get("images", []):
        pn = int(img["page_number"])
        page_images.setdefault(pn, []).append(
            {"image_index": int(img["image_index"]), "bbox": img.get("bbox"), "image_path": img.get("image_path")}
        )
    page_tables: Dict[int, List[dict]] = {}
    for tbl in t_json.get("tables", []):
        pn = int(tbl["page_number"])
        page_tables.setdefault(pn, []).append(
            {"table_index": int(tbl["table_index"]), "bbox": tbl.get("bbox"), "table_rows": tbl.get("table_rows", [])}
        )

    pages_bundle: List[Dict[str, Any]] = []
    for page in q_json.get("pages", []):
        pn = int(page["page_number"])
        pages_bundle.append(
            {
                "page_number": pn,
                "text": page.get("text", "") or "",
                "images": page_images.get(pn, []),
                "tables": page_tables.get(pn, []),
            }
        )

    # 3) Build prompt before each LLM call. 4) Per-page MCQ detection.
    for page in pages_bundle:
        mcq_result = detect_mcq_block(page, ctx)
        logger.info(
            "MCQ detection",
            extra={
                "page": page["page_number"],
                "is_mcq_page": mcq_result.is_mcq_page,
                "refs": mcq_result.mcq_question_refs,
                "confidence": mcq_result.confidence,
            },
        )

        system_prompt = prompt_builder.build_system_prompt(ctx, task="question_extraction")
        payload = {
            "page_number": page["page_number"],
            "text": page.get("text", ""),
            "exam_board": ctx.exam_board,
            "subject": ctx.subject,
        }
        if mcq_result.has_images or mcq_result.has_tables:
            payload["mcq_image_refs"] = mcq_result.image_refs
            payload["mcq_table_refs"] = mcq_result.table_refs

        # Placeholder call. The implementation should produce JSON with "questions".
        # Kept as a strict stub by request.
        _raw = _call_llm(system_prompt=system_prompt, user_prompt=json.dumps(payload, ensure_ascii=True))
        parsed = json.loads(_raw)
        page_questions = parsed.get("questions", [])
        if isinstance(page_questions, list):
            extracted_questions.extend(page_questions)

        if feedback_client.enabled:
            feedback_client.create_feedback(
                agent_id=feedback_client.get_agent_id("question_paper"),
                run_id=f"orchestrator-{Path(pdf_path).stem}",
                feedback_type="orchestrator_page_processed",
                input_snapshot={"page_number": page["page_number"], "mcq": mcq_result.is_mcq_page},
                output_snapshot={"question_count": len(page_questions)},
                resolved=False,
            )

    # Optional additional LLM stages (placeholder only), but prompt wiring is enforced.
    _call_llm(
        system_prompt=prompt_builder.build_system_prompt(ctx, task="mark_scheme_extraction"),
        user_prompt=json.dumps({"pdf_path": pdf_path}, ensure_ascii=True),
    )
    _call_llm(
        system_prompt=prompt_builder.build_system_prompt(ctx, task="taxonomy_enrichment"),
        user_prompt=json.dumps({"question_count": len(extracted_questions)}, ensure_ascii=True),
    )

    # 5) Classify, marks tracking, nesting depth tracking.
    subject_mismatch_suspected = False
    for q in extracted_questions:
        q_text = q.get("question_text", "") or ""
        q_marks = q.get("marks")
        result = classify(q_text, q_marks, context=ctx)

        ctx.add_extracted_marks(int(q_marks or 0))
        ctx.question_nesting_depth = max(
            ctx.question_nesting_depth,
            _infer_nesting_depth(q_text, q.get("sub_question_number")),
        )

        q["category"] = result.category
        q["subcategory"] = result.subcategory
        q["difficulty_level"] = result.difficulty_level

        if result.subject_mismatch_suspected and ctx.consecutive_llm_fallbacks >= 5:
            subject_mismatch_suspected = True
            logger.warning(
                "Subject mismatch suspected from repeated classifier fallbacks",
                extra={
                    "consecutive_llm_fallbacks": ctx.consecutive_llm_fallbacks,
                    "current_subject": ctx.subject,
                    "override": ctx.subject_rule_override,
                },
            )
            if not ctx.subject_rule_override:
                ctx.subject_rule_override = "confirm_subject_with_user_or_secondary_classifier"

    # 6) Link media with shared context.
    media_results = link_media(extracted_questions, pages_bundle, context=ctx)

    # 7) Completion logging.
    remaining = ctx.marks_budget_remaining()
    logger.info(
        "Orchestrator complete",
        extra={
            "pdf_path": pdf_path,
            "total_questions": len(extracted_questions),
            "total_marks": ctx.total_marks,
            "extracted_marks_so_far": ctx.extracted_marks_so_far,
            "marks_budget_remaining": remaining,
            "mcq_page_ranges": ctx.mcq_page_ranges,
            "subject_mismatch_suspected": subject_mismatch_suspected,
            "llm_fallbacks": ctx.consecutive_llm_fallbacks,
            "total_questions_for_fallback_ratio": len(extracted_questions),
            "media_link_result_count": len(media_results),
        },
    )

    return {
        "pdf_path": pdf_path,
        "metadata": {
            "exam_board": ctx.exam_board,
            "subject": ctx.subject,
            "qualification_level": ctx.qualification_level,
        },
        "questions": extracted_questions,
        "media_results_count": len(media_results),
        "mcq_page_ranges": list(ctx.mcq_page_ranges),
        "extracted_marks_so_far": ctx.extracted_marks_so_far,
        "total_marks": ctx.total_marks,
        "marks_budget_remaining": remaining,
        "subject_mismatch_suspected": subject_mismatch_suspected,
        "consecutive_llm_fallbacks": ctx.consecutive_llm_fallbacks,
    }
