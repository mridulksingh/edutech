import json
from pathlib import Path

from src.pipeline.coverage_manifest import build_manifest


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_build_manifest_tracks_aqa_qp_and_ms_status(tmp_path):
    catalog = {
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
            "Edexcel": {"aggregator_urls": {}},
        }
    }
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
    catalog_path = tmp_path / "catalog.json"
    state_path = tmp_path / "pipeline_state.json"
    write_json(catalog_path, catalog)
    write_json(state_path, state)

    manifest = build_manifest(
        catalog_path=catalog_path,
        pipeline_state_path=state_path,
        subjects=["Physics"],
        levels=["A-Level"],
        years=[2022],
    )

    entry = manifest["entries"][0]
    assert entry["board"] == "AQA"
    assert entry["documents"]["qp"]["downloaded"] == "done"
    assert entry["documents"]["qp"]["ingested"] == "done"
    assert entry["documents"]["ms"]["downloaded"] == "not_found"
    assert manifest["summary"]["documents"]["qp"]["ingested_done"] == 1
    assert manifest["summary"]["totals"]["qp_ingested"] == 1


def test_build_manifest_blocks_missing_edexcel_catalog(tmp_path):
    catalog = {
        "boards": {
            "AQA": {
                "base_url": "https://filestore.aqa.org.uk/sample-papers-and-mark-schemes",
                "subjects": {},
                "sessions": [],
            },
            "Edexcel": {"aggregator_urls": {}},
        }
    }
    catalog_path = tmp_path / "catalog.json"
    state_path = tmp_path / "pipeline_state.json"
    write_json(catalog_path, catalog)
    write_json(state_path, {"version": "2", "papers": {}})

    manifest = build_manifest(
        catalog_path=catalog_path,
        pipeline_state_path=state_path,
        subjects=["Economics"],
        levels=["A-Level"],
        years=[2024],
    )

    entry = manifest["entries"][0]
    assert entry["board"] == "Edexcel"
    assert entry["catalog_status"] == "missing"
    assert entry["readiness"] == "blocked"
    assert "missing_edexcel_alevel_catalog" in entry["blockers"]
