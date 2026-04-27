import json
import shutil
import uuid
from pathlib import Path

import pytest

from src.pipeline.coverage_manifest import build_manifest, normalize_key
from src.pipeline.url_resolver import (
    _extract_pdf_links_from_html,
    URLResolver,
    resolve_scraped_document_matches,
)


FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "edexcel_resolver"
PAGE_URL = "https://revisionmaths.com/level-maths/level-maths-past-papers/edexcel-level-maths-past-papers"


def read_links(name: str) -> list[dict[str, str]]:
    html = (FIXTURE_ROOT / name).read_text(encoding="utf-8")
    return _extract_pdf_links_from_html(html, PAGE_URL)


def discovery_for(subject: str, targets: list[dict[str, str]], fixture_name: str) -> dict[tuple[str, ...], dict]:
    matches = resolve_scraped_document_matches(read_links(fixture_name), targets)
    discovery = {}
    for target in targets:
        for doc_type in ("QP", "MS"):
            discovery[
                normalize_key(
                    "Edexcel",
                    subject,
                    "A-Level",
                    target["year"],
                    target["paper"],
                    target["spec_code"],
                    doc_type.lower(),
                )
            ] = matches[(str(target["year"]), target["paper"], doc_type)]
    return discovery


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def resolver_catalog() -> dict:
    return {
        "boards": {
            "AQA": {
                "base_url": "https://filestore.aqa.org.uk/sample-papers-and-mark-schemes",
                "alt_base_url": "https://www.aqa.org.uk/files/sample-papers-and-mark-schemes",
                "subjects": {},
                "sessions": [],
            },
            "Edexcel": {
                "aggregator_urls": {"Mathematics": {"A-Level": PAGE_URL}},
                "subjects": {
                    "Mathematics": {
                        "A-Level": [
                            {
                                "spec_code": "9MA0/01",
                                "paper": "1",
                                "component_code": "01",
                                "title": "Pure Mathematics 1",
                                "first_assessment_year": 2018,
                            },
                            {
                                "spec_code": "9MA0/02",
                                "paper": "2",
                                "component_code": "02",
                                "title": "Pure Mathematics 2",
                                "first_assessment_year": 2018,
                            },
                            {
                                "spec_code": "9MA0/03",
                                "paper": "3",
                                "component_code": "03",
                                "title": "Statistics and Mechanics",
                                "first_assessment_year": 2018,
                            },
                        ]
                    }
                },
            },
            "OCR": {
                "aggregator_urls": {"Mathematics": {"A-Level": PAGE_URL}},
            },
        }
    }


def build_manifest_with_files(catalog: dict, discovery: dict[tuple[str, ...], dict]) -> dict:
    root = Path("outputs") / "test_edexcel_resolver_manifest_tmp" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    try:
        catalog_path = root / "catalog.json"
        state_path = root / "pipeline_state.json"
        write_json(catalog_path, catalog)
        write_json(state_path, {"version": "2", "papers": {}})
        return build_manifest(
            catalog_path=catalog_path,
            pipeline_state_path=state_path,
            subjects=["Mathematics"],
            years=[2024],
            edexcel_discovery=discovery,
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)


def resolver_with_catalog(catalog: dict) -> URLResolver:
    root = Path("outputs") / "test_edexcel_resolver_tmp" / uuid.uuid4().hex
    root.mkdir(parents=True, exist_ok=False)
    catalog_path = root / "catalog.json"
    write_json(catalog_path, catalog)
    resolver = URLResolver(catalog_path=str(catalog_path))
    shutil.rmtree(root, ignore_errors=True)
    return resolver


def test_iter_specs_uses_edexcel_catalog_targets_for_qp_and_ms(monkeypatch):
    monkeypatch.setattr("src.pipeline.url_resolver._scrape_pdf_links", lambda _url: read_links("maths.html"))

    resolver = resolver_with_catalog(resolver_catalog())
    specs = list(
        resolver.iter_specs(
            ["Edexcel"],
            subjects=["Mathematics"],
            levels=["A-Level"],
            years=[2024],
            doc_types=["QP", "MS"],
        )
    )

    assert {(spec.paper, spec.doc_type) for spec in specs} == {
        ("1", "QP"),
        ("1", "MS"),
        ("2", "MS"),
        ("3", "QP"),
    }
    assert all(spec.spec_code.startswith("9MA0/") for spec in specs)
    assert all(spec.level == "A-Level" for spec in specs)
    assert all(spec.year == 2024 for spec in specs)
    assert not any(spec.paper == "2" and spec.doc_type == "QP" for spec in specs)
    assert not any(spec.paper == "3" and spec.doc_type == "MS" for spec in specs)


def test_iter_specs_respects_doc_type_filter_and_rejects_as_level_leakage(monkeypatch):
    links = read_links("maths.html") + [
        {
            "label": "June 2024 8MA0/01 Paper 1 Question Paper",
            "url": "https://qualifications.pearson.com/content/dam/pdf/AS-Level/Mathematics/2024/8MA0-01-question-paper-june-2024.pdf",
        },
        {
            "label": "June 2024 8MA0/01 Paper 1 Mark Scheme",
            "url": "https://qualifications.pearson.com/content/dam/pdf/AS-Level/Mathematics/2024/8MA0-01-mark-scheme-june-2024.pdf",
        },
    ]
    monkeypatch.setattr("src.pipeline.url_resolver._scrape_pdf_links", lambda _url: links)

    resolver = resolver_with_catalog(resolver_catalog())
    specs = list(
        resolver.iter_specs(
            ["Edexcel"],
            subjects=["Mathematics"],
            levels=["A-Level"],
            years=[2024],
            doc_types=["QP"],
        )
    )

    assert {spec.doc_type for spec in specs} == {"QP"}
    assert {spec.paper for spec in specs} == {"1", "3"}
    assert all("8MA0" not in spec.url for spec in specs)


def test_iter_specs_keeps_generic_scraped_behavior_for_non_catalog_boards(monkeypatch):
    monkeypatch.setattr("src.pipeline.url_resolver._scrape_pdf_links", lambda _url: read_links("maths.html"))

    resolver = resolver_with_catalog(resolver_catalog())
    specs = list(
        resolver.iter_specs(
            ["OCR"],
            subjects=["Mathematics"],
            levels=["A-Level"],
            years=[2024],
            doc_types=["QP", "MS"],
        )
    )

    assert [spec.doc_type for spec in specs] == ["QP", "QP", "QP", "QP"]


@pytest.mark.parametrize(
    ("subject", "fixture_name", "target", "expected_stem"),
    [
        (
            "Mathematics",
            "maths.html",
            {"year": "2024", "paper": "1", "spec_code": "9MA0/01", "component_code": "01"},
            "9MA0-01",
        ),
        (
            "Physics",
            "physics.html",
            {"year": "2023", "paper": "1", "spec_code": "9PH0/01", "component_code": "01"},
            "9PH0-01",
        ),
        (
            "Economics",
            "economics.html",
            {"year": "2022", "paper": "1", "spec_code": "9EC0/01", "component_code": "01"},
            "9EC0-01",
        ),
    ],
)
def test_resolver_discovers_edexcel_qp_and_ms_links(subject, fixture_name, target, expected_stem):
    links = read_links(fixture_name)
    matches = resolve_scraped_document_matches(links, [target])

    assert matches[(target["year"], "1", "QP")]["status"] == "discovered"
    assert expected_stem in matches[(target["year"], "1", "QP")]["url"]
    assert "question-paper" in matches[(target["year"], "1", "QP")]["url"]
    assert matches[(target["year"], "1", "MS")]["status"] == "discovered"
    assert expected_stem in matches[(target["year"], "1", "MS")]["url"]
    assert "mark-scheme" in matches[(target["year"], "1", "MS")]["url"]
    assert all("insert" not in item["label"].lower() for item in links)


def test_resolver_marks_ambiguous_and_missing_edexcel_labels():
    targets = [
        {"year": "2024", "paper": "2", "spec_code": "9MA0/02", "component_code": "02"},
        {"year": "2024", "paper": "3", "spec_code": "9MA0/03", "component_code": "03"},
    ]
    matches = resolve_scraped_document_matches(read_links("maths.html"), targets)

    paper_2_qp = matches[("2024", "2", "QP")]
    assert paper_2_qp["status"] == "ambiguous"
    assert len(paper_2_qp["candidates"]) == 2

    paper_3_ms = matches[("2024", "3", "MS")]
    assert paper_3_ms["status"] == "not_found"
    assert paper_3_ms["reason"] == "no_matching_pdf_link"
    assert paper_3_ms["candidates"] == []


@pytest.mark.parametrize("year", ["2024", "2023", "2022"])
@pytest.mark.parametrize("component", ["31", "32"])
def test_resolver_discovers_live_maths_31_32_variants_when_catalog_targets_are_exact(year, component):
    target = {
        "year": year,
        "paper": component,
        "spec_code": f"9MA0/{component}",
        "component_code": component,
    }
    matches = resolve_scraped_document_matches(read_links("live_variants.html"), [target])

    match = matches[(year, component, "QP")]
    assert match["status"] == "discovered"
    assert f"9MA0-{component}-question-paper-june-{year}.pdf" in match["url"]

    assert matches[(year, component, "MS")]["status"] == "not_found"


@pytest.mark.parametrize("year", ["2024", "2023", "2022"])
def test_live_maths_31_32_variants_do_not_silently_map_to_paper_3(year):
    target = {
        "year": year,
        "paper": "3",
        "spec_code": "9MA0/03",
        "component_code": "03",
    }
    matches = resolve_scraped_document_matches(read_links("live_variants.html"), [target])

    paper_3_qp = matches[(year, "3", "QP")]
    assert paper_3_qp["status"] == "not_found"
    assert paper_3_qp["reason"] == "no_matching_pdf_link"
    assert paper_3_qp["candidates"] == []


@pytest.mark.parametrize("paper", ["1", "2", "3"])
def test_resolver_discovers_live_physics_generic_questionpaper_urls(paper):
    target = {
        "year": "2018",
        "paper": paper,
        "spec_code": f"9PH0/0{paper}",
        "component_code": f"0{paper}",
    }
    matches = resolve_scraped_document_matches(read_links("live_variants.html"), [target])

    qp_match = matches[("2018", paper, "QP")]
    assert qp_match["status"] == "discovered"
    assert qp_match["url"].endswith(f"Questionpaper-ALevelPaper{paper}-June2018.pdf")

    ms_match = matches[("2018", paper, "MS")]
    assert ms_match["status"] == "not_found"
    assert ms_match["reason"] == "no_matching_pdf_link"


def test_resolver_rejects_as_physics_variant_when_target_is_alevel():
    links = read_links("live_variants.html") + [
        {
            "label": "Download Paper",
            "url": "https://qualifications.pearson.com/content/dam/pdf/AS-Level/Physics/2018/Questionpaper-ASPaper1-June2018.pdf",
        }
    ]
    target = {
        "year": "2018",
        "paper": "1",
        "spec_code": "9PH0/01",
        "component_code": "01",
    }

    matches = resolve_scraped_document_matches(links, [target])

    qp_match = matches[("2018", "1", "QP")]
    assert qp_match["status"] == "discovered"
    assert qp_match["url"].endswith("Questionpaper-ALevelPaper1-June2018.pdf")


def test_resolver_parses_pearson_filename_year_and_underscore_que_tokens():
    links = [
        {
            "label": "Download Paper",
            "url": "https://revisionmaths.com/sites/mathsrevision.net/files/imce/9MA0_01_que_20211007.pdf",
        },
        {
            "label": "Download Mark Scheme",
            "url": "https://revisionmaths.com/sites/mathsrevision.net/files/imce/9MA0_01_rms_20211216.pdf",
        },
        {
            "label": "Download Past Paper",
            "url": "https://qualifications.pearson.com/content/dam/pdf/A-Level/Economics/2015/Exam-materials/9ec0-01-que-20240516.pdf",
        },
    ]

    maths_matches = resolve_scraped_document_matches(
        links,
        [{"year": "2021", "paper": "1", "spec_code": "9MA0/01", "component_code": "01"}],
    )
    economics_matches = resolve_scraped_document_matches(
        links,
        [{"year": "2024", "paper": "1", "spec_code": "9EC0/01", "component_code": "01"}],
    )

    assert maths_matches[("2021", "1", "QP")]["status"] == "discovered"
    assert maths_matches[("2021", "1", "MS")]["status"] == "discovered"
    assert economics_matches[("2024", "1", "QP")]["status"] == "discovered"


def test_manifest_exposes_edexcel_discovery_states_in_rows_and_summary():
    targets = [
        {"year": "2024", "paper": "1", "spec_code": "9MA0/01", "component_code": "01"},
        {"year": "2024", "paper": "2", "spec_code": "9MA0/02", "component_code": "02"},
        {"year": "2024", "paper": "3", "spec_code": "9MA0/03", "component_code": "03"},
    ]
    catalog = {
        "boards": {
            "AQA": {
                "base_url": "https://filestore.aqa.org.uk/sample-papers-and-mark-schemes",
                "alt_base_url": "https://www.aqa.org.uk/files/sample-papers-and-mark-schemes",
                "subjects": {},
                "sessions": [],
            },
            "Edexcel": {
                "aggregator_urls": {"Mathematics": {"A-Level": PAGE_URL}},
                "subjects": {
                    "Mathematics": {
                        "A-Level": [
                            {
                                "spec_code": target["spec_code"],
                                "paper": target["paper"],
                                "component_code": target["component_code"],
                                "title": f"Paper {target['paper']}",
                                "first_assessment_year": 2018,
                            }
                            for target in targets
                        ]
                    }
                },
            },
        }
    }

    manifest = build_manifest_with_files(catalog, discovery_for("Mathematics", targets, "maths.html"))
    by_paper = {entry["paper"]: entry for entry in manifest["entries"]}

    assert by_paper["1"]["documents"]["qp"]["discovery_status"] == "discovered"
    assert by_paper["1"]["documents"]["ms"]["discovery_status"] == "discovered"
    assert by_paper["1"]["documents"]["ms"]["discovered"] is True

    assert by_paper["2"]["documents"]["qp"]["discovery_status"] == "ambiguous"
    assert by_paper["2"]["documents"]["qp"]["discovered"] is False
    assert by_paper["2"]["documents"]["qp"]["blockers"] == ["edexcel_qp_ambiguous_mapping"]
    assert len(by_paper["2"]["documents"]["qp"]["discovery_candidates"]) == 2

    assert by_paper["3"]["documents"]["ms"]["discovery_status"] == "not_found"
    assert by_paper["3"]["documents"]["ms"]["discovered"] is False
    assert by_paper["3"]["readiness"] == "not_found"

    assert manifest["summary"]["documents"]["qp"]["discovery_discovered"] == 2
    assert manifest["summary"]["documents"]["qp"]["discovery_ambiguous"] == 1
    assert manifest["summary"]["documents"]["ms"]["discovery_discovered"] == 2
    assert manifest["summary"]["documents"]["ms"]["discovery_not_found"] == 1
