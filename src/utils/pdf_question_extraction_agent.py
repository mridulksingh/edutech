from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import pdfplumber


def _clean_text(text: str) -> str:
    lines = [line.strip() for line in text.splitlines()]
    compact = [line for line in lines if line]
    return "\n".join(compact)


def _is_aqa_pdf(doc: fitz.Document, pdf_path: Path) -> bool:
    if "aqa" in pdf_path.name.lower():
        return True
    try:
        first_page = doc.load_page(0).get_text("text")
    except Exception:
        return False
    marker_text = first_page.lower()
    return "aqa" in marker_text or "ib/m/" in marker_text


def _normalize_aqa_split_numbers(text: str) -> str:
    """
    AQA-specific normalization for split double-digit top-level question numbers
    commonly seen in section B OCR text (e.g., "1 0", "2 9", "3 1").
    """
    out_lines: list[str] = []
    for line in text.splitlines():
        # Pure split number line: "1 0" -> "10"
        m = re.match(r"^\s*([1-3])\s+([0-9])\s*$", line)
        if m:
            out_lines.append(f"{m.group(1)}{m.group(2)}")
            continue

        # Number + trailing text in same line: "2 0 Light of ..."
        m = re.match(r"^\s*([1-3])\s+([0-9])\s+(.+)$", line)
        if m:
            out_lines.append(f"{m.group(1)}{m.group(2)} {m.group(3)}")
            continue

        out_lines.append(line)

    return "\n".join(out_lines)


def _extract_page_text(doc: fitz.Document, pdf_path: Path) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    apply_aqa_profile = _is_aqa_pdf(doc, pdf_path)

    for idx in range(doc.page_count):
        page = doc.load_page(idx)
        page_number = idx + 1
        raw_text = page.get_text("text")
        text = _clean_text(raw_text)
        if apply_aqa_profile:
            text = _normalize_aqa_split_numbers(text)

        pages.append(
            {
                "page_number": page_number,
                "text": text,
            }
        )

    return pages


def _extract_relevant_images(
    doc: fitz.Document,
    output_dir: Path,
    min_area: float = 4500,
    top_margin_ignore: float = 70,
) -> list[dict[str, Any]]:
    images: list[dict[str, Any]] = []
    images_dir = output_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    for idx in range(doc.page_count):
        page = doc.load_page(idx)
        page_number = idx + 1

        page_images = page.get_images(full=True)
        for image_index, img in enumerate(page_images, start=1):
            xref = img[0]
            rects = page.get_image_rects(xref)
            if not rects:
                continue

            extracted = doc.extract_image(xref)
            ext = extracted.get("ext", "png")
            img_bytes = extracted["image"]

            for rect_index, rect in enumerate(rects, start=1):
                area = rect.width * rect.height
                if area < min_area:
                    continue
                if rect.y0 < top_margin_ignore:
                    continue

                file_name = f"page_{page_number:03d}_img_{image_index:03d}_{rect_index:02d}.{ext}"
                file_path = images_dir / file_name
                file_path.write_bytes(img_bytes)

                images.append(
                    {
                        "page_number": page_number,
                        "image_index": image_index,
                        "bbox": [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)],
                        "image_path": str(file_path),
                    }
                )

    return images


def _extract_relevant_tables(
    pdf_path: Path,
    min_area: float = 2500,
    top_margin_ignore: float = 70,
) -> list[dict[str, Any]]:
    tables_out: list[dict[str, Any]] = []

    with pdfplumber.open(str(pdf_path)) as pdf:
        for idx, page in enumerate(pdf.pages, start=1):
            found_tables = page.find_tables()

            for table_index, table in enumerate(found_tables, start=1):
                x0, top, x1, bottom = table.bbox
                area = (x1 - x0) * (bottom - top)
                if area < min_area:
                    continue
                if top < top_margin_ignore:
                    continue

                raw_rows = table.extract() or []
                rows = []
                for row in raw_rows:
                    normalized = [(cell or "").strip() for cell in row]
                    if any(normalized):
                        rows.append(normalized)

                if not rows:
                    continue

                tables_out.append(
                    {
                        "page_number": idx,
                        "table_index": table_index,
                        "bbox": [round(x0, 2), round(top, 2), round(x1, 2), round(bottom, 2)],
                        "table_rows": rows,
                    }
                )

    return tables_out


def process_pdf(pdf_path: Path, output_root: Path) -> dict[str, Any]:
    pdf_stem = pdf_path.stem
    output_dir = output_root / pdf_stem
    output_dir.mkdir(parents=True, exist_ok=True)

    with fitz.open(str(pdf_path)) as doc:
        page_text_data = _extract_page_text(doc, pdf_path)
        relevant_images = _extract_relevant_images(doc, output_dir)

    relevant_tables = _extract_relevant_tables(pdf_path)

    question_json = {
        "pdf": str(pdf_path),
        "pages": page_text_data,
    }
    images_json = {
        "pdf": str(pdf_path),
        "images": relevant_images,
    }
    tables_json = {
        "pdf": str(pdf_path),
        "tables": relevant_tables,
    }

    question_path = output_dir / "questions_pagewise.json"
    images_path = output_dir / "images_relevant.json"
    tables_path = output_dir / "tables_relevant.json"

    question_path.write_text(json.dumps(question_json, indent=2, ensure_ascii=True), encoding="utf-8")
    images_path.write_text(json.dumps(images_json, indent=2, ensure_ascii=True), encoding="utf-8")
    tables_path.write_text(json.dumps(tables_json, indent=2, ensure_ascii=True), encoding="utf-8")

    return {
        "pdf": str(pdf_path),
        "question_json": str(question_path),
        "images_json": str(images_path),
        "tables_json": str(tables_path),
        "image_count": len(relevant_images),
        "table_count": len(relevant_tables),
        "page_count": len(page_text_data),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract question text, relevant images, and relevant tables from exam PDFs."
    )
    parser.add_argument("pdfs", nargs="+", help="One or more PDF paths")
    parser.add_argument(
        "--output-root",
        default="outputs/pdf_question_extraction",
        help="Directory where per-PDF outputs will be written",
    )
    args = parser.parse_args()

    output_root = Path(args.output_root)
    output_root.mkdir(parents=True, exist_ok=True)

    summary: list[dict[str, Any]] = []
    for pdf in args.pdfs:
        pdf_path = Path(pdf)
        if not pdf_path.exists():
            raise FileNotFoundError(f"PDF not found: {pdf_path}")
        summary.append(process_pdf(pdf_path, output_root))

    summary_path = output_root / "run_summary.json"
    summary_path.write_text(json.dumps({"runs": summary}, indent=2, ensure_ascii=True), encoding="utf-8")

    print(json.dumps({"runs": summary, "summary_path": str(summary_path)}, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
