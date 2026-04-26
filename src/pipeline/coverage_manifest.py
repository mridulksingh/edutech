from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from src.pipeline.url_resolver import URLResolver


MVP_BOARDS = ["AQA", "Edexcel"]
MVP_SUBJECTS = ["Mathematics", "Physics", "Economics"]
MVP_LEVELS = ["A-Level"]
MVP_YEARS = list(range(2017, 2025))
DEFAULT_SESSION_BY_YEAR = {
    2021: "november",
}
DEFAULT_SESSION = "june"
DOC_TYPES = ["qp", "ms"]


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def normalize_key(*parts: Any) -> Tuple[str, ...]:
    return tuple("" if part is None else str(part).strip().lower() for part in parts)


def stage_status(stages: Dict[str, Any], name: str) -> str:
    value = stages.get(name, {})
    if isinstance(value, dict):
        return value.get("status", "not_started")
    return "not_started"


def document_status_from_stages(stages: Dict[str, Any], doc_type: str) -> Dict[str, Any]:
    download = stage_status(stages, f"{doc_type}_download")
    extraction = stage_status(stages, f"{doc_type}_extraction")
    ingestion = stage_status(stages, f"{doc_type}_ingestion")
    return {
        "expected": True,
        "discovered": "unknown",
        "downloaded": download,
        "ingested": ingestion,
        "extracted": extraction,
        "reviewed": "unknown",
        "approved": "unknown",
    }


def readiness_for_documents(documents: Dict[str, Dict[str, Any]], blockers: List[str]) -> str:
    if blockers:
        return "blocked"
    if any(doc.get("ingested") == "failed" for doc in documents.values()):
        return "failed"
    if all(doc.get("ingested") == "done" for doc in documents.values()):
        if all(doc.get("approved") is True for doc in documents.values()):
            return "approved"
        return "ingested"
    if any(doc.get("downloaded") == "done" or doc.get("ingested") == "done" for doc in documents.values()):
        return "in_progress"
    if any(doc.get("downloaded") == "not_found" for doc in documents.values()):
        return "not_found"
    return "not_started"


def index_pipeline_state(state: Dict[str, Any]) -> Dict[Tuple[str, ...], Dict[str, Any]]:
    indexed: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    for url, entry in state.get("papers", {}).items():
        key = normalize_key(
            entry.get("board"),
            entry.get("subject"),
            entry.get("level"),
            entry.get("year"),
            entry.get("paper"),
            entry.get("spec_code"),
        )
        merged = dict(entry)
        merged["url"] = url
        indexed[key] = merged
    return indexed


def aqa_catalog_entries(
    catalog_path: Path,
    subjects: Iterable[str],
    levels: Iterable[str],
    years: Iterable[int],
) -> List[Dict[str, Any]]:
    resolver = URLResolver(catalog_path=str(catalog_path))
    specs_by_key: Dict[Tuple[str, ...], Dict[str, Any]] = {}
    for spec in resolver.iter_specs(
        boards=["AQA"],
        subjects=list(subjects),
        levels=list(levels),
        years=list(years),
        doc_types=["QP", "MS"],
    ):
        key = normalize_key(spec.board, spec.subject, spec.level, spec.year, spec.paper, spec.spec_code)
        row = specs_by_key.setdefault(
            key,
            {
                "board": spec.board,
                "subject": spec.subject,
                "level": spec.level,
                "year": spec.year,
                "session": spec.month,
                "paper": spec.paper,
                "tier": spec.tier,
                "spec_code": spec.spec_code,
                "catalog_status": "ready",
                "catalog_source": "catalog.json:AQA.subjects",
                "urls": {"QP": None, "MS": None},
            },
        )
        row["urls"][spec.doc_type] = spec.url
    return list(specs_by_key.values())


def edexcel_catalog_entries(catalog: Dict[str, Any], subjects: Iterable[str], years: Iterable[int]) -> List[Dict[str, Any]]:
    edexcel = catalog.get("boards", {}).get("Edexcel", {})
    aggregators = edexcel.get("aggregator_urls", {})
    entries: List[Dict[str, Any]] = []
    for subject in subjects:
        subject_cfg = aggregators.get(subject, {})
        has_alevel = bool(subject_cfg.get("A-Level"))
        for year in years:
            blockers = []
            if not has_alevel:
                blockers.append("missing_edexcel_alevel_catalog")
            entries.append(
                {
                    "board": "Edexcel",
                    "subject": subject,
                    "level": "A-Level",
                    "year": year,
                    "session": DEFAULT_SESSION_BY_YEAR.get(year, DEFAULT_SESSION),
                    "paper": "TBD",
                    "tier": None,
                    "spec_code": "",
                    "catalog_status": "partial" if has_alevel else "missing",
                    "catalog_source": "catalog.json:Edexcel.aggregator_urls",
                    "urls": {"QP": subject_cfg.get("A-Level"), "MS": None},
                    "blockers": blockers,
                }
            )
    return entries


def build_manifest(
    catalog_path: Path = Path("catalog.json"),
    pipeline_state_path: Path = Path("pipeline_state.json"),
    scheduler_state_path: Path | None = None,
    subjects: Iterable[str] = MVP_SUBJECTS,
    levels: Iterable[str] = MVP_LEVELS,
    years: Iterable[int] = MVP_YEARS,
) -> Dict[str, Any]:
    del scheduler_state_path
    catalog = read_json(catalog_path, {"boards": {}})
    pipeline_state = read_json(pipeline_state_path, {"papers": {}})
    pipeline_index = index_pipeline_state(pipeline_state)

    rows = aqa_catalog_entries(catalog_path, subjects, levels, years)
    rows.extend(edexcel_catalog_entries(catalog, subjects, years))

    entries: List[Dict[str, Any]] = []
    for row in rows:
        key = normalize_key(
            row["board"],
            row["subject"],
            row["level"],
            row["year"],
            row["paper"],
            row["spec_code"],
        )
        state_entry = pipeline_index.get(key, {})
        stages = state_entry.get("stages", {})
        blockers = list(row.get("blockers", []))
        documents = {doc_type: document_status_from_stages(stages, doc_type) for doc_type in DOC_TYPES}
        for doc_type in DOC_TYPES:
            documents[doc_type]["discovered"] = bool(row.get("urls", {}).get(doc_type.upper()))
            if row.get("catalog_status") in {"missing", "partial"} and row["board"] == "Edexcel":
                documents[doc_type]["ingested"] = "blocked"
                documents[doc_type]["downloaded"] = "blocked"
                documents[doc_type]["extracted"] = "blocked"
        if row["board"] == "Edexcel" and row.get("catalog_status") == "partial":
            blockers.append("edexcel_paper_codes_missing")
            blockers.append("edexcel_mark_scheme_mapping_missing")

        entry_id = "|".join(
            [
                row["board"],
                row["subject"],
                row["level"],
                str(row["year"]),
                row["paper"],
                row["spec_code"] or "unspecified",
            ]
        )
        entries.append(
            {
                "id": entry_id,
                "board": row["board"],
                "subject": row["subject"],
                "level": row["level"],
                "year": row["year"],
                "session": row["session"],
                "month": row["session"],
                "paper": row["paper"],
                "tier": row["tier"],
                "spec_code": row["spec_code"],
                "catalog_status": row["catalog_status"],
                "catalog_source": row["catalog_source"],
                "source": row["catalog_source"],
                "documents": documents,
                "readiness": readiness_for_documents(documents, blockers),
                "blockers": sorted(set(blockers)),
                "pipeline_url": state_entry.get("url", ""),
            }
        )

    summary = summarize_entries(entries)
    return {
        "version": "1",
        "generated_at_utc": now_utc(),
        "scope": {
            "boards": MVP_BOARDS,
            "subjects": list(subjects),
            "levels": list(levels),
            "years": list(years),
            "doc_types": [doc_type.upper() for doc_type in DOC_TYPES],
        },
        "sources": {
            "catalog": str(catalog_path),
            "pipeline_state": str(pipeline_state_path),
            "review_status": "not_connected",
            "approval_status": "not_connected",
        },
        "summary": summary,
        "coverage_gaps": coverage_gaps(entries),
        "entries": sorted(entries, key=lambda item: (item["board"], item["subject"], item["year"], item["paper"])),
    }


def summarize_entries(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    readiness = Counter(entry["readiness"] for entry in entries)
    catalog = Counter(entry["catalog_status"] for entry in entries)
    by_board: Dict[str, Counter] = defaultdict(Counter)
    by_scope: Dict[Tuple[str, str, str], Counter] = defaultdict(Counter)
    doc_counts: Dict[str, Counter] = {doc_type: Counter() for doc_type in DOC_TYPES}
    totals = {"paper_rows": len(entries)}
    for entry in entries:
        by_board[entry["board"]][entry["readiness"]] += 1
        by_scope[(entry["board"], entry["subject"], entry["level"])][entry["readiness"]] += 1
        for doc_type in DOC_TYPES:
            doc = entry["documents"][doc_type]
            doc_counts[doc_type]["expected"] += 1 if doc.get("expected") else 0
            doc_counts[doc_type]["discovered"] += 1 if doc.get("discovered") is True else 0
            doc_counts[doc_type][f"downloaded_{doc.get('downloaded')}"] += 1
            doc_counts[doc_type][f"ingested_{doc.get('ingested')}"] += 1
            totals[f"{doc_type}_expected"] = totals.get(f"{doc_type}_expected", 0) + (1 if doc.get("expected") else 0)
            totals[f"{doc_type}_discovered"] = totals.get(f"{doc_type}_discovered", 0) + (
                1 if doc.get("discovered") is True else 0
            )
            totals[f"{doc_type}_ingested"] = totals.get(f"{doc_type}_ingested", 0) + (
                1 if doc.get("ingested") == "done" else 0
            )
    gaps = coverage_gaps(entries)
    return {
        "entries": len(entries),
        "totals": totals,
        "readiness": dict(readiness),
        "catalog_status": dict(catalog),
        "by_board": {board: dict(counts) for board, counts in by_board.items()},
        "by_board_subject_level": [
            {
                "board": board,
                "subject": subject,
                "level": level,
                **dict(counts),
            }
            for (board, subject, level), counts in sorted(by_scope.items())
        ],
        "documents": {doc_type: dict(counts) for doc_type, counts in doc_counts.items()},
        "coverage_gap_count": len(gaps),
    }


def coverage_gaps(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    gaps: List[Dict[str, Any]] = []
    for entry in entries:
        for doc_type in DOC_TYPES:
            doc = entry["documents"][doc_type]
            issue = ""
            if entry.get("blockers"):
                issue = ",".join(entry["blockers"])
            elif doc.get("discovered") is not True:
                issue = "not_discovered"
            elif doc.get("downloaded") in {"failed", "not_found", "blocked"}:
                issue = f"download_{doc.get('downloaded')}"
            elif doc.get("ingested") in {"failed", "blocked"}:
                issue = f"ingestion_{doc.get('ingested')}"
            if not issue:
                continue
            gaps.append(
                {
                    "board": entry["board"],
                    "subject": entry["subject"],
                    "level": entry["level"],
                    "year": entry["year"],
                    "paper": entry["paper"],
                    "doc_type": doc_type.upper(),
                    "issue": issue,
                }
            )
    return gaps


def write_manifest(manifest: Dict[str, Any], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the board coverage manifest.")
    parser.add_argument("--catalog", default="catalog.json")
    parser.add_argument("--pipeline-state", default="pipeline_state.json")
    parser.add_argument("--output", default="coverage_manifest.json")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    manifest = build_manifest(
        catalog_path=Path(args.catalog),
        pipeline_state_path=Path(args.pipeline_state),
    )
    write_manifest(manifest, Path(args.output))
    print(json.dumps(manifest["summary"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
