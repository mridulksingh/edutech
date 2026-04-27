import json
import importlib
import shutil
import sys
import types
import uuid
from pathlib import Path

from src.pipeline.coverage_manifest import build_manifest


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def build_manifest_with_files(
    catalog: dict,
    state: dict,
    subjects: list[str],
    years: list[int],
    levels: list[str] | None = None,
    edexcel_discovery: dict | None = None,
) -> dict:
    root = Path("outputs") / "test_coverage_manifest_tmp" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    try:
        catalog_path = root / "catalog.json"
        state_path = root / "pipeline_state.json"
        write_json(catalog_path, catalog)
        write_json(state_path, state)
        return build_manifest(
            catalog_path=catalog_path,
            pipeline_state_path=state_path,
            subjects=subjects,
            levels=levels or ["A-Level"],
            years=years,
            edexcel_discovery=edexcel_discovery,
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


def minimal_catalog(edexcel_aggregators: dict | None = None) -> dict:
    return {
        "boards": {
            "AQA": {
                "base_url": "https://filestore.aqa.org.uk/sample-papers-and-mark-schemes",
                "alt_base_url": "https://www.aqa.org.uk/files/sample-papers-and-mark-schemes",
                "subjects": {
                    "Physics": {
                        "A-Level": [
                            {"spec_code": "7408/1", "paper": "1", "ms_spec_code": "7408"}
                        ]
                    }
                },
                "sessions": [{"year": 2022, "month": "june"}],
            },
            "Edexcel": {"aggregator_urls": edexcel_aggregators or {}},
        }
    }


def test_build_manifest_tracks_aqa_qp_and_ms_status():
    catalog = minimal_catalog()
    state = {
        "version": "2",
        "papers": {
            "https://example.test/AQA-74081-QP-JUN22.PDF": {
                "board": "AQA",
                "subject": "Physics",
                "level": "A-Level",
                "year": 2022,
                "month": "june",
                "paper": "1",
                "tier": None,
                "spec_code": "7408/1",
                "doc_type": "QP",
                "stages": {
                    "qp_download": {"status": "done"},
                    "qp_ingestion": {"status": "done"},
                    "ms_download": {"status": "not_found"},
                },
            }
        },
    }
    manifest = build_manifest_with_files(
        catalog,
        state,
        subjects=["Physics"],
        years=[2022],
    )

    entry = next(item for item in manifest["entries"] if item["board"] == "AQA")
    assert entry["board"] == "AQA"
    assert entry["readiness"] == "in_progress"
    assert entry["documents"]["qp"]["expected"] is True
    assert entry["documents"]["qp"]["discovered"] is True
    assert entry["documents"]["qp"]["downloaded"] == "done"
    assert entry["documents"]["qp"]["extracted"] == "not_started"
    assert entry["documents"]["qp"]["ingested"] == "done"
    assert entry["documents"]["qp"]["reviewed"] == "unknown"
    assert entry["documents"]["qp"]["approved"] == "unknown"
    assert entry["documents"]["ms"]["expected"] is True
    assert entry["documents"]["ms"]["discovered"] is True
    assert entry["documents"]["ms"]["downloaded"] == "not_found"
    assert entry["documents"]["ms"]["ingested"] == "not_started"
    assert manifest["summary"]["entries"] == 2
    assert manifest["summary"]["totals"]["paper_rows"] == 2
    assert manifest["summary"]["totals"]["qp_expected"] == 2
    assert manifest["summary"]["totals"]["qp_discovered"] == 1
    assert manifest["summary"]["documents"]["qp"]["ingested_done"] == 1
    assert manifest["summary"]["documents"]["ms"]["downloaded_not_found"] == 1
    assert manifest["summary"]["totals"]["qp_ingested"] == 1
    assert manifest["summary"]["totals"]["ms_ingested"] == 0


def test_build_manifest_blocks_missing_edexcel_catalog():
    catalog = minimal_catalog()
    manifest = build_manifest_with_files(
        catalog,
        {"version": "2", "papers": {}},
        subjects=["Economics"],
        years=[2024],
    )

    entry = manifest["entries"][0]
    assert entry["board"] == "Edexcel"
    assert entry["catalog_status"] == "missing"
    assert entry["readiness"] == "blocked"
    assert "missing_edexcel_alevel_catalog" in entry["blockers"]
    assert entry["documents"]["qp"]["expected"] is True
    assert entry["documents"]["qp"]["discovered"] is False
    assert entry["documents"]["qp"]["downloaded"] == "blocked"
    assert entry["documents"]["qp"]["ingested"] == "blocked"
    assert entry["documents"]["ms"]["expected"] is True
    assert entry["documents"]["ms"]["discovered"] is False
    assert entry["documents"]["ms"]["downloaded"] == "blocked"
    assert entry["documents"]["ms"]["ingested"] == "blocked"
    assert manifest["summary"]["catalog_status"]["missing"] == 1
    assert manifest["summary"]["documents"]["qp"]["downloaded_blocked"] == 1
    assert manifest["summary"]["documents"]["ms"]["ingested_blocked"] == 1
    assert manifest["summary"]["coverage_gap_count"] == 2


def test_build_manifest_uses_edexcel_subject_paper_metadata():
    catalog = minimal_catalog(
        {
            "Economics": {
                "A-Level": "https://example.test/edexcel-economics-past-papers"
            }
        }
    )
    catalog["boards"]["Edexcel"]["subjects"] = {
        "Economics": {
            "A-Level": [
                {
                    "spec_code": "9EC0/01",
                    "paper": "1",
                    "component_code": "01",
                    "title": "Markets and Business Behaviour",
                    "first_assessment_year": 2017,
                    "url_resolution": "aggregator_discovery_required",
                    "mark_scheme_resolution": "aggregator_discovery_required",
                },
                {
                    "spec_code": "9EC0/02",
                    "paper": "2",
                    "component_code": "02",
                    "title": "The National and Global Economy",
                    "first_assessment_year": 2017,
                    "url_resolution": "aggregator_discovery_required",
                    "mark_scheme_resolution": "aggregator_discovery_required",
                },
            ]
        }
    }

    manifest = build_manifest_with_files(
        catalog,
        {"version": "2", "papers": {}},
        subjects=["Economics"],
        years=[2024],
        edexcel_discovery={
            ("edexcel", "economics", "a-level", "2024", "1", "9ec0/01", "qp"): {
                "status": "discovered",
                "url": "https://example.test/9EC0-01-QP-2024.pdf",
                "candidates": [{"url": "https://example.test/9EC0-01-QP-2024.pdf", "label": "Question Paper 1"}],
            },
            ("edexcel", "economics", "a-level", "2024", "1", "9ec0/01", "ms"): {
                "status": "discovered",
                "url": "https://example.test/9EC0-01-MS-2024.pdf",
                "candidates": [{"url": "https://example.test/9EC0-01-MS-2024.pdf", "label": "Mark Scheme 1"}],
            },
        },
    )

    entries = manifest["entries"]
    assert [entry["spec_code"] for entry in entries] == ["9EC0/01", "9EC0/02"]
    assert entries[0]["catalog_status"] == "partial"
    assert entries[0]["component_code"] == "01"
    assert entries[0]["paper_title"] == "Markets and Business Behaviour"
    assert entries[0]["documents"]["qp"]["discovered"] is True
    assert entries[0]["documents"]["qp"]["discovery_status"] == "discovered"
    assert entries[0]["documents"]["qp"]["downloaded"] == "not_started"
    assert entries[0]["documents"]["qp"]["blockers"] == []
    assert entries[0]["documents"]["ms"]["discovered"] is True
    assert entries[0]["documents"]["ms"]["downloaded"] == "not_started"
    assert entries[0]["documents"]["ms"]["blockers"] == []
    assert "missing_edexcel_alevel_catalog" not in entries[0]["blockers"]
    assert manifest["summary"]["catalog_status"]["partial"] == 2
    assert {gap["doc_type"] for gap in manifest["coverage_gaps"]} == {"QP", "MS"}


def test_build_manifest_marks_edexcel_aggregator_rows_partial_and_blocked():
    catalog = minimal_catalog(
        {
            "Mathematics": {
                "A-Level": "https://revisionmaths.com/edexcel-a-level-maths-past-papers"
            }
        }
    )
    manifest = build_manifest_with_files(
        catalog,
        {"version": "2", "papers": {}},
        subjects=["Mathematics"],
        years=[2024],
    )

    entry = manifest["entries"][0]
    assert entry["board"] == "Edexcel"
    assert entry["catalog_status"] == "partial"
    assert entry["readiness"] == "blocked"
    assert entry["paper"] == "TBD"
    assert entry["spec_code"] == ""
    assert entry["blockers"] == []
    assert entry["documents"]["qp"]["blockers"] == [
        "edexcel_paper_codes_missing",
        "edexcel_qp_ambiguous_mapping",
    ]
    assert entry["documents"]["ms"]["blockers"] == [
        "edexcel_ms_ambiguous_mapping",
        "edexcel_paper_codes_missing",
    ]
    assert entry["documents"]["qp"]["expected"] is True
    assert entry["documents"]["qp"]["discovered"] is False
    assert entry["documents"]["qp"]["discovery_status"] == "ambiguous"
    assert entry["documents"]["qp"]["discovery_reason"] == "paper_metadata_missing"
    assert entry["documents"]["qp"]["downloaded"] == "blocked"
    assert entry["documents"]["qp"]["ingested"] == "blocked"
    assert entry["documents"]["ms"]["expected"] is True
    assert entry["documents"]["ms"]["discovered"] is False
    assert entry["documents"]["ms"]["discovery_status"] == "ambiguous"
    assert entry["documents"]["ms"]["downloaded"] == "blocked"
    assert entry["documents"]["ms"]["ingested"] == "blocked"
    assert manifest["summary"]["totals"]["paper_rows"] == 1
    assert manifest["summary"]["totals"]["qp_discovered"] == 0
    assert manifest["summary"]["totals"]["ms_discovered"] == 0
    assert manifest["summary"]["coverage_gap_count"] == 2


def test_build_manifest_summary_totals_span_aqa_and_edexcel_rows():
    catalog = minimal_catalog(
        {
            "Mathematics": {
                "A-Level": "https://revisionmaths.com/edexcel-a-level-maths-past-papers"
            }
        }
    )
    state = {
        "version": "2",
        "papers": {
            "https://example.test/AQA-74081-QP-JUN22.PDF": {
                "board": "AQA",
                "subject": "Physics",
                "level": "A-Level",
                "year": 2022,
                "paper": "1",
                "spec_code": "7408/1",
                "stages": {
                    "qp_download": {"status": "done"},
                    "qp_ingestion": {"status": "done"},
                    "ms_download": {"status": "done"},
                    "ms_ingestion": {"status": "done"},
                },
            }
        },
    }
    manifest = build_manifest_with_files(
        catalog,
        state,
        subjects=["Physics", "Mathematics", "Economics"],
        years=[2022],
    )

    totals = manifest["summary"]["totals"]
    assert manifest["summary"]["entries"] == 4
    assert totals["paper_rows"] == 4
    assert totals["qp_expected"] == 4
    assert totals["ms_expected"] == 4
    assert totals["qp_discovered"] == 1
    assert totals["ms_discovered"] == 1
    assert totals["qp_ingested"] == 1
    assert totals["ms_ingested"] == 1
    assert manifest["summary"]["catalog_status"] == {
        "ready": 1,
        "partial": 1,
        "missing": 2,
    }
    assert manifest["summary"]["by_board"]["AQA"] == {"ingested": 1}
    assert manifest["summary"]["by_board"]["Edexcel"] == {"blocked": 3}


def test_coverage_dataframe_flattens_manifest_document_contract(monkeypatch):
    monkeypatch.setitem(sys.modules, "streamlit", types.SimpleNamespace())
    project_management = importlib.import_module("src.ui.project_management")

    manifest = {
        "entries": [
            {
                "board": "Edexcel",
                "subject": "Mathematics",
                "level": "A-Level",
                "year": 2024,
                "month": "june",
                "paper": "TBD",
                "tier": None,
                "spec_code": "",
                "source": "catalog.json:Edexcel.aggregator_urls",
                "documents": {
                    "qp": {
                        "expected": True,
                        "discovered": True,
                        "downloaded": "blocked",
                        "ingested": "blocked",
                        "reviewed": "unknown",
                        "approved": "unknown",
                    },
                    "ms": {
                        "expected": True,
                        "discovered": False,
                        "downloaded": "blocked",
                        "ingested": "blocked",
                        "reviewed": "unknown",
                        "approved": "unknown",
                    },
                },
            }
        ]
    }

    df = project_management.coverage_dataframe(manifest)

    assert list(df.columns) == [
        "board",
        "subject",
        "level",
        "year",
        "month",
        "paper",
        "tier",
        "spec_code",
        "source",
        "qp_expected",
        "qp_discovered",
        "qp_downloaded",
        "qp_ingested",
        "qp_reviewed",
        "qp_approved",
        "ms_expected",
        "ms_discovered",
        "ms_downloaded",
        "ms_ingested",
        "ms_reviewed",
        "ms_approved",
    ]
    row = df.iloc[0].to_dict()
    assert row["qp_expected"] is True
    assert row["qp_discovered"] is True
    assert row["qp_downloaded"] == "blocked"
    assert row["qp_ingested"] == "blocked"
    assert row["ms_expected"] is True
    assert row["ms_discovered"] is False
    assert row["ms_downloaded"] == "blocked"
    assert row["ms_ingested"] == "blocked"
