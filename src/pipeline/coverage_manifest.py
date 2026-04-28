from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from src.pipeline.url_resolver import URLResolver, _scrape_pdf_links, resolve_scraped_document_matches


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


def document_status_from_stages(stages: Dict[str, Any], doc_type: str, expected: bool = True) -> Dict[str, Any]:
    download = stage_status(stages, f"{doc_type}_download")
    extraction = stage_status(stages, f"{doc_type}_extraction")
    ingestion = stage_status(stages, f"{doc_type}_ingestion")
    return {
        "expected": expected,
        "discovered": "unknown",
        "discovery_status": "unknown",
        "discovery_url": "",
        "discovery_candidates": [],
        "downloaded": download,
        "ingested": ingestion,
        "extracted": extraction,
        "reviewed": "unknown",
        "approved": "unknown",
    }


def readiness_for_documents(documents: Dict[str, Dict[str, Any]], blockers: List[str]) -> str:
    if blockers:
        return "blocked"
    if any(doc.get("discovery_status") == "ambiguous" for doc in documents.values()):
        return "blocked"
    if any(doc.get("ingested") == "failed" for doc in documents.values()):
        return "failed"
    if all(doc.get("ingested") == "done" for doc in documents.values()):
        if all(doc.get("approved") is True for doc in documents.values()):
            return "approved"
        return "ingested"
    if any(doc.get("downloaded") == "done" or doc.get("ingested") == "done" for doc in documents.values()):
        return "in_progress"
    if any(
        doc.get("downloaded") == "not_found" or doc.get("discovery_status") == "not_found"
        for doc in documents.values()
    ):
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
        if key in indexed:
            indexed[key].setdefault("stages", {}).update(entry.get("stages", {}))
            if entry.get("doc_type") == "QP":
                indexed[key]["url"] = url
            continue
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


def _edexcel_discovery_targets(
    year: int,
    subject_papers: List[Dict[str, Any]],
) -> List[Dict[str, str]]:
    targets = []
    for paper_info in subject_papers:
        targets.append(
            {
                "year": str(year),
                "paper": str(paper_info.get("paper", "")),
                "spec_code": str(paper_info.get("spec_code", "")),
                "component_code": str(paper_info.get("component_code", "")),
            }
        )
    return targets


def _edexcel_discovery_for_subject(
    aggregator_url: str | None,
    subject_papers: List[Dict[str, Any]],
    years: Iterable[int],
) -> Dict[Tuple[str, str, str], Dict[str, Any]]:
    if not aggregator_url or not subject_papers:
        return {}
    targets: List[Dict[str, str]] = []
    for year in years:
        targets.extend(_edexcel_discovery_targets(int(year), subject_papers))
    try:
        links = _scrape_pdf_links(aggregator_url)
    except Exception as exc:
        return {
            (str(target["year"]), str(target["paper"]), doc_type): {
                "status": "not_found",
                "url": "",
                "candidates": [],
                "reason": f"scrape_failed:{exc.__class__.__name__}",
            }
            for target in targets
            for doc_type in ("QP", "MS")
        }
    return resolve_scraped_document_matches(links, targets)


def edexcel_catalog_entries(
    catalog: Dict[str, Any],
    subjects: Iterable[str],
    years: Iterable[int],
    scrape: bool = True,
) -> List[Dict[str, Any]]:
    edexcel = catalog.get("boards", {}).get("Edexcel", {})
    aggregators = edexcel.get("aggregator_urls", {})
    catalog_subjects = edexcel.get("subjects", {})
    entries: List[Dict[str, Any]] = []
    for subject in subjects:
        subject_aggregators = aggregators.get(subject, {})
        subject_papers = catalog_subjects.get(subject, {}).get("A-Level", [])
        aggregator_url = subject_aggregators.get("A-Level")
        if subject_papers:
            subject_discovery = (
                _edexcel_discovery_for_subject(aggregator_url, subject_papers, years)
                if scrape
                else {}
            )
            for year in years:
                for paper_info in subject_papers:
                    first_assessment_year = paper_info.get("first_assessment_year")
                    expected = not first_assessment_year or year >= int(first_assessment_year)
                    blockers = []
                    document_blockers = {"qp": [], "ms": ["edexcel_mark_scheme_resolver_missing"]}
                    if not aggregator_url:
                        document_blockers["qp"].append("edexcel_qp_aggregator_missing")
                    if not expected:
                        blockers.append("edexcel_before_first_assessment")
                    gap_years = paper_info.get("known_public_code_gap_years")
                    if paper_info.get("known_public_code_gap") and (
                        not gap_years or year in {int(item) for item in gap_years}
                    ):
                        blockers.append("edexcel_public_code_variant_needs_verification")
                    entries.append(
                        {
                            "board": "Edexcel",
                            "subject": subject,
                            "level": "A-Level",
                            "year": year,
                            "session": DEFAULT_SESSION_BY_YEAR.get(year, DEFAULT_SESSION),
                            "paper": paper_info.get("paper", "TBD"),
                            "tier": paper_info.get("tier"),
                            "spec_code": paper_info.get("spec_code", ""),
                            "component_code": paper_info.get("component_code", ""),
                            "paper_title": paper_info.get("title", ""),
                            "catalog_status": "partial" if expected else "known_unavailable",
                            "catalog_source": "catalog.json:Edexcel.subjects",
                            "urls": {"QP": None, "MS": None},
                            "document_expected": {"qp": expected, "ms": expected},
                            "document_blockers": document_blockers,
                            "document_discovery": {
                                doc_type.lower(): subject_discovery.get(
                                    (
                                        str(year),
                                        str(paper_info.get("paper", "")),
                                        doc_type,
                                    )
                                )
                                for doc_type in ("QP", "MS")
                            },
                            "blockers": blockers,
                            "catalog_metadata": {
                                key: value
                                for key, value in paper_info.items()
                                if key
                                not in {
                                    "paper",
                                    "spec_code",
                                    "component_code",
                                    "title",
                                    "tier",
                                }
                            },
                        }
                    )
            continue

        has_alevel = bool(aggregator_url)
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
                    "component_code": "",
                    "paper_title": "",
                    "catalog_status": "partial" if has_alevel else "missing",
                    "catalog_source": "catalog.json:Edexcel.aggregator_urls",
                    "urls": {"QP": None, "MS": None},
                    "document_expected": {"qp": True, "ms": True},
                    "document_blockers": {
                        "qp": (
                            ["edexcel_paper_codes_missing", "edexcel_qp_ambiguous_mapping"]
                            if has_alevel
                            else ["missing_edexcel_alevel_catalog"]
                        ),
                        "ms": (
                            ["edexcel_ms_ambiguous_mapping", "edexcel_paper_codes_missing"]
                            if has_alevel
                            else ["missing_edexcel_alevel_catalog"]
                        ),
                    },
                    "document_discovery": {
                        doc_type: {
                            "status": "ambiguous" if has_alevel else "not_found",
                            "url": "",
                            "reason": (
                                "paper_metadata_missing"
                                if has_alevel
                                else "missing_edexcel_alevel_catalog"
                            ),
                            "candidates": [],
                            "rejected_candidates": [],
                        }
                        for doc_type in DOC_TYPES
                    },
                    "blockers": blockers,
                }
            )
    return entries


def discovery_key(row: Dict[str, Any], doc_type: str) -> Tuple[str, ...]:
    return normalize_key(
        row.get("board"),
        row.get("subject"),
        row.get("level"),
        row.get("year"),
        row.get("paper"),
        row.get("spec_code"),
        doc_type,
    )


def apply_document_discovery(
    document: Dict[str, Any],
    discovery: Optional[Dict[str, Any]],
) -> None:
    if not discovery:
        document["discovery_status"] = "discovered" if document.get("discovered") is True else "not_found"
        return

    status = str(discovery.get("status", "not_found"))
    candidates = discovery.get("candidates", [])
    url = str(discovery.get("url", ""))
    document["discovery_status"] = status
    document["discovered"] = status == "discovered"
    document["discovery_url"] = url
    document["discovery_reason"] = str(discovery.get("reason", ""))
    document["discovery_candidates"] = candidates if isinstance(candidates, list) else []
    rejected = discovery.get("rejected_candidates", [])
    document["rejected_candidates"] = rejected if isinstance(rejected, list) else []


def build_manifest(
    catalog_path: Path = Path("catalog.json"),
    pipeline_state_path: Path = Path("pipeline_state.json"),
    scheduler_state_path: Path | None = None,
    subjects: Iterable[str] = MVP_SUBJECTS,
    levels: Iterable[str] = MVP_LEVELS,
    years: Iterable[int] = MVP_YEARS,
    edexcel_discovery: Optional[Dict[Tuple[str, ...], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    del scheduler_state_path
    catalog = read_json(catalog_path, {"boards": {}})
    pipeline_state = read_json(pipeline_state_path, {"papers": {}})
    pipeline_index = index_pipeline_state(pipeline_state)

    rows = aqa_catalog_entries(catalog_path, subjects, levels, years)
    rows.extend(edexcel_catalog_entries(catalog, subjects, years, scrape=edexcel_discovery is None))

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
        row_blockers = list(row.get("blockers", []))
        readiness_blockers = list(row_blockers)
        document_expected = row.get("document_expected", {})
        document_blockers = row.get("document_blockers", {})
        row_discovery = row.get("document_discovery", {})
        documents = {
            doc_type: document_status_from_stages(
                stages,
                doc_type,
                expected=bool(document_expected.get(doc_type, True)),
            )
            for doc_type in DOC_TYPES
        }
        for doc_type in DOC_TYPES:
            documents[doc_type]["discovered"] = bool(row.get("urls", {}).get(doc_type.upper()))
            discovery = row_discovery.get(doc_type)
            if row["board"] == "Edexcel" and edexcel_discovery is not None:
                discovery = edexcel_discovery.get(
                    discovery_key(row, doc_type),
                    {
                        "status": "not_found",
                        "url": "",
                        "reason": "no_matching_pdf_link",
                        "candidates": [],
                        "rejected_candidates": [],
                    },
                )
            apply_document_discovery(documents[doc_type], discovery)
            doc_blockers = list(document_blockers.get(doc_type, []))
            if row["board"] == "Edexcel" and discovery is not None:
                doc_blockers = [
                    blocker
                    for blocker in doc_blockers
                    if blocker
                    not in {
                        "edexcel_mark_scheme_resolver_missing",
                        "edexcel_qp_aggregator_missing",
                        "edexcel_ms_aggregator_missing",
                    }
                ]
                if documents[doc_type]["discovery_status"] == "ambiguous":
                    doc_blockers.append(f"edexcel_{doc_type}_ambiguous_mapping")
            documents[doc_type]["blockers"] = sorted(set(doc_blockers))
            if (row.get("catalog_status") == "missing" or doc_blockers) and row["board"] == "Edexcel":
                documents[doc_type]["ingested"] = "blocked"
                documents[doc_type]["downloaded"] = "blocked"
                documents[doc_type]["extracted"] = "blocked"
        if row["board"] == "Edexcel":
            for doc_type in DOC_TYPES:
                readiness_blockers.extend(documents[doc_type].get("blockers", []))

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
                "component_code": row.get("component_code", ""),
                "paper_title": row.get("paper_title", ""),
                "catalog_status": row["catalog_status"],
                "catalog_source": row["catalog_source"],
                "catalog_metadata": row.get("catalog_metadata", {}),
                "source": row["catalog_source"],
                "documents": documents,
                "readiness": readiness_for_documents(documents, readiness_blockers),
                "blockers": sorted(set(row_blockers)),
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
            discovery_status = doc.get("discovery_status", "unknown")
            doc_counts[doc_type]["expected"] += 1 if doc.get("expected") else 0
            doc_counts[doc_type]["discovered"] += 1 if doc.get("discovered") is True else 0
            doc_counts[doc_type][f"discovery_{discovery_status}"] += 1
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
            if doc.get("blockers"):
                issue = ",".join(doc["blockers"])
            elif entry.get("blockers"):
                issue = ",".join(entry["blockers"])
            elif doc.get("discovery_status") == "ambiguous":
                issue = "ambiguous"
            elif doc.get("discovery_status") == "not_found":
                issue = "not_found"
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
