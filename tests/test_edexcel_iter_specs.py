from pathlib import Path
from unittest.mock import patch

from src.pipeline.url_resolver import URLResolver, _extract_pdf_links_from_html


FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "edexcel_resolver"
PAGE_URL = "https://revisionmaths.com/level-maths/level-maths-past-papers/edexcel-level-maths-past-papers"


def seeded_resolver() -> URLResolver:
    resolver = URLResolver(catalog_path=str(FIXTURE_ROOT / "catalog_with_as_level.json"))
    html = (FIXTURE_ROOT / "maths_with_as_level.html").read_text(encoding="utf-8")
    resolver._scrape_cache["Edexcel:Mathematics:A-Level"] = _extract_pdf_links_from_html(html, PAGE_URL)
    return resolver


def collect_specs(doc_types: list[str]):
    resolver = seeded_resolver()
    with patch("src.pipeline.url_resolver._scrape_pdf_links") as scrape:
        scrape.side_effect = AssertionError("iter_specs test must use seeded fixture links")
        specs = list(
            resolver.iter_specs(
                boards=["Edexcel"],
                subjects=["Mathematics"],
                levels=["A-Level"],
                years=[2024],
                doc_types=doc_types,
            )
        )
    return specs


def test_iter_specs_yields_edexcel_alevel_maths_2024_paper_1_qp_and_ms():
    specs = collect_specs(["QP", "MS"])

    assert {(spec.paper, spec.doc_type) for spec in specs} == {("1", "QP"), ("1", "MS")}
    by_doc_type = {spec.doc_type: spec for spec in specs}
    assert by_doc_type["QP"].url.endswith("9MA0-01-question-paper-june-2024.pdf")
    assert by_doc_type["MS"].url.endswith("9MA0-01-mark-scheme-june-2024.pdf")
    assert all(spec.spec_code == "9MA0/01" for spec in specs)
    assert all(spec.level == "A-Level" for spec in specs)
    assert all(spec.year == 2024 for spec in specs)
    assert all(spec.month == "june" for spec in specs)


def test_iter_specs_ignores_as_level_links_when_filtering_for_alevel():
    specs = collect_specs(["QP", "MS"])

    assert specs
    assert all("8MA0" not in spec.url for spec in specs)
    assert all(spec.spec_code != "8MA0/01" for spec in specs)
    assert {spec.level for spec in specs} == {"A-Level"}


def test_iter_specs_doc_type_filter_qp_only():
    specs = collect_specs(["QP"])

    assert [spec.doc_type for spec in specs] == ["QP"]
    assert specs[0].url.endswith("9MA0-01-question-paper-june-2024.pdf")


def test_iter_specs_doc_type_filter_ms_only():
    specs = collect_specs(["MS"])

    assert [spec.doc_type for spec in specs] == ["MS"]
    assert specs[0].url.endswith("9MA0-01-mark-scheme-june-2024.pdf")


def test_iter_specs_doc_type_filter_qp_and_ms():
    specs = collect_specs(["QP", "MS"])

    assert [spec.doc_type for spec in specs] == ["QP", "MS"]
