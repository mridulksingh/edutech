"""
media_linker.py
Deterministic Pass 2: link images and tables to questions using:
  1. Figure/Table label references in question text  ("see Figure 3")
  2. Vertical proximity of bbox to question text position on page
  3. Page-membership fallback (only when question explicitly names a figure)
No LLM is used.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from src.utils.context_manager import QuestionContext

_FIG_REF = re.compile(r"\b(?:Figure|Fig\.?|Diagram)\s*(\d+[a-zA-Z]?)\b", re.I)
_TBL_REF = re.compile(r"\bTable\s*(\d+[a-zA-Z]?)\b", re.I)

_BOILERPLATE = re.compile(
    r"do not write|outside the box|turn over|ib/m/|^\d+$|^\*\d+\*$",
    re.I,
)


@dataclass
class ImageRef:
    page_number: int
    image_index: int


@dataclass
class TableRef:
    page_number: int
    table_index: int


@dataclass
class MediaLinkResult:
    image_refs: List[ImageRef] = field(default_factory=list)
    table_refs: List[TableRef] = field(default_factory=list)
    review_items: List[Dict[str, Any]] = field(default_factory=list)


def _build_label_maps(
    pages_bundle: List[Dict[str, Any]],
    context: Optional[QuestionContext] = None,
) -> Tuple[Dict[str, Tuple[int, int]], Dict[str, Tuple[int, int]]]:
    """
    Scan all page texts and build:
      figure_map : { "Figure 3" -> (page_number, image_index) }
      table_map  : { "Table 1"  -> (page_number, table_index) }
    """
    page_images: Dict[int, List[Tuple[float, int]]] = {}
    page_tables: Dict[int, List[Tuple[float, int]]] = {}

    for page in pages_bundle:
        pn = int(page["page_number"])
        for img in page.get("images", []):
            bbox = img.get("bbox") or [0, 0, 0, 0]
            page_images.setdefault(pn, []).append((float(bbox[1]), int(img["image_index"])))
        for tbl in page.get("tables", []):
            bbox = tbl.get("bbox") or [0, 0, 0, 0]
            page_tables.setdefault(pn, []).append((float(bbox[1]), int(tbl["table_index"])))
    for pn in page_images:
        page_images[pn].sort()
    for pn in page_tables:
        page_tables[pn].sort()

    figure_map: Dict[str, Tuple[int, int]] = {}
    table_map: Dict[str, Tuple[int, int]] = {}

    for page in pages_bundle:
        pn = int(page["page_number"])
        lines = (page.get("text", "") or "").splitlines()
        line_h = 792.0 / max(len(lines), 1)

        for line_idx, line in enumerate(lines):
            line_y = line_idx * line_h
            if _BOILERPLATE.search(line.strip()):
                continue

            for m in _FIG_REF.finditer(line):
                label = f"Figure {m.group(1)}"
                if label in figure_map:
                    continue
                candidates = page_images.get(pn, [])
                best = _closest_below(candidates, line_y)
                if best is not None:
                    figure_map[label] = (pn, best)

            for m in _TBL_REF.finditer(line):
                label = f"Table {m.group(1)}"
                if label in table_map:
                    continue
                candidates = page_tables.get(pn, [])
                best = _closest_below(candidates, line_y)
                if best is not None:
                    table_map[label] = (pn, best)

    if context is not None:
        # Persist newly discovered labels into global registries.
        for label, (pn, idx) in figure_map.items():
            if label not in context.global_figure_registry:
                context.register_figure(label, pn, idx)
        for label, (pn, idx) in table_map.items():
            if label not in context.global_table_registry:
                context.register_table(label, pn, idx)

        # Context takes precedence for known labels.
        figure_map.update(context.global_figure_registry)
        table_map.update(context.global_table_registry)

    return figure_map, table_map


def _closest_below(
    candidates: List[Tuple[float, int]],
    reference_y: float,
    tolerance: float = 200.0,
) -> Optional[int]:
    if not candidates:
        return None
    best_idx = None
    best_dist = float("inf")
    for y_top, idx in candidates:
        dist = abs(y_top - reference_y)
        if dist < best_dist and dist <= tolerance:
            best_dist = dist
            best_idx = idx
    return best_idx if best_idx is not None else candidates[0][1]


def _named_figures_in_text(text: str) -> List[str]:
    return list(dict.fromkeys(f"Figure {m.group(1)}" for m in _FIG_REF.finditer(text)))


def _named_tables_in_text(text: str) -> List[str]:
    return list(dict.fromkeys(f"Table {m.group(1)}" for m in _TBL_REF.finditer(text)))


def link_media(
    questions: List[Any],
    pages_bundle: List[Dict[str, Any]],
    context: Optional[QuestionContext] = None,
    skip_proximity_check: bool = False,
) -> Dict[int, MediaLinkResult]:
    """
    Pass 2: For each question, deterministically resolve image_refs and table_refs.
    Returns a dict keyed by question list index -> MediaLinkResult.
    """
    figure_map, table_map = _build_label_maps(pages_bundle, context=context)
    results: Dict[int, MediaLinkResult] = {}
    page_images: Dict[int, List[dict]] = {
        int(p["page_number"]): list(p.get("images", []) or []) for p in pages_bundle
    }
    page_tables: Dict[int, List[dict]] = {
        int(p["page_number"]): list(p.get("tables", []) or []) for p in pages_bundle
    }

    for i, q in enumerate(questions):
        result = MediaLinkResult()
        text = f"{q.question_text or ''} {q.evidence_start or ''} {q.evidence_end or ''}"
        seen_img_keys: set[Tuple[int, int]] = set()
        seen_tbl_keys: set[Tuple[int, int]] = set()
        page_numbers = [int(p) for p in (q.page_numbers or [])]
        primary_page = page_numbers[0] if page_numbers else None
        in_mcq = bool(
            context is not None and primary_page is not None and context.is_page_in_mcq_block(primary_page)
        )

        for fig_label in _named_figures_in_text(text):
            if fig_label in figure_map:
                pn, idx = figure_map[fig_label]
                key = (pn, idx)
                if key not in seen_img_keys:
                    result.image_refs.append(ImageRef(page_number=pn, image_index=idx))
                    seen_img_keys.add(key)
            else:
                result.review_items.append(
                    {
                        "review_type": "missing_figure_ref",
                        "reason": f"{fig_label} referenced in question but no matching image found",
                        "payload": {
                            "question_number": q.question_number,
                            "sub_question_number": q.sub_question_number,
                            "figure_label": fig_label,
                            "page_numbers": q.page_numbers,
                            "in_mcq_block": in_mcq,
                        },
                    }
                )

        for tbl_label in _named_tables_in_text(text):
            if tbl_label in table_map:
                pn, idx = table_map[tbl_label]
                key = (pn, idx)
                if key not in seen_tbl_keys:
                    result.table_refs.append(TableRef(page_number=pn, table_index=idx))
                    seen_tbl_keys.add(key)
            else:
                result.review_items.append(
                    {
                        "review_type": "missing_table_ref",
                        "reason": f"{tbl_label} referenced in question but no matching table found",
                        "payload": {
                            "question_number": q.question_number,
                            "sub_question_number": q.sub_question_number,
                            "table_label": tbl_label,
                            "page_numbers": q.page_numbers,
                        },
                    }
                )

        # MCQ/stimulus mode: include all same-page media when proximity filtering is disabled by caller.
        if skip_proximity_check and in_mcq:
            for pn in page_numbers:
                for img in page_images.get(pn, []):
                    key = (pn, int(img.get("image_index", -1)))
                    if key in seen_img_keys or key[1] < 0:
                        continue
                    result.image_refs.append(ImageRef(page_number=pn, image_index=key[1]))
                    seen_img_keys.add(key)
                for tbl in page_tables.get(pn, []):
                    key = (pn, int(tbl.get("table_index", -1)))
                    if key in seen_tbl_keys or key[1] < 0:
                        continue
                    result.table_refs.append(TableRef(page_number=pn, table_index=key[1]))
                    seen_tbl_keys.add(key)

        results[i] = result

    return results
