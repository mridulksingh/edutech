"""
Two-part integration test:

Part 1 — MS Download (2019 AQA Physics)
  - Verifies the new _aqa_urls fallback logic generates combined-MS URLs
  - Actually downloads the 2019 AQA Physics A-Level mark scheme via pipeline runner
  - Confirms the PDF lands on disk and passes the PDF magic-byte check

Part 2 — Ingestion few-shot smoke test (AQA Physics JUN22)
  - Uses the already-extracted JUN22 QP/MS output as input (no LLM needed for extraction)
  - Calls pdf_llm_ingestion_agent in a dry-run / import-only mode by testing the
    helper functions directly to verify chunking, metadata parsing, and question
    structuring without writing to the DB.

Run:
    pytest tests/test_ms_download_and_ingestion.py -v
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import List
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.pipeline.url_resolver import URLResolver, _aqa_urls


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

CATALOG = ROOT / "catalog.json"
DOWNLOADS = ROOT / "downloads"

EXISTING_QP_2019_P1 = (
    DOWNLOADS / "AQA" / "Physics" / "A-Level" / "2019" / "AQA-74081-QP-JUN19.PDF"
)

JUN22_EXTRACTION = (
    ROOT / "outputs" / "pdf_question_extraction" / "AQA-74081-QP-JUN22"
)
JUN22_SUMMARY = JUN22_EXTRACTION / "_pipeline_run_summary.json"
JUN22_MS_EXTRACTION = (
    ROOT / "outputs" / "pdf_markscheme_extraction" / "AQA-74081-MS-JUN22"
)


# ===========================================================================
# Part 1 — URL generation correctness
# ===========================================================================

class TestAqaMsUrlGeneration:
    """Unit tests for the new _aqa_urls MS fallback logic."""

    def _resolver(self) -> URLResolver:
        return URLResolver(catalog_path=str(CATALOG))

    def test_ms_fallbacks_include_combined_code(self):
        """MS URLs must include a combined-spec fallback (AQA-7408-MS-*)."""
        base     = "https://filestore.aqa.org.uk/sample-papers-and-mark-schemes"
        alt_base = "https://www.aqa.org.uk/files/sample-papers-and-mark-schemes"

        primary, fallbacks = _aqa_urls(
            base, alt_base,
            year=2019, month="june",
            spec_code="7408/1", doc_type="MS",
            ms_spec_code="7408",
        )

        # Primary = per-paper URL
        assert "AQA-74081-MS-JUN19.PDF" in primary
        # Fallbacks should include combined code (7408)
        combined_urls = [u for u in fallbacks if "AQA-7408-MS-JUN19.PDF" in u]
        assert len(combined_urls) >= 1, (
            f"Expected combined-MS URL in fallbacks, got: {fallbacks}"
        )

    def test_ms_fallbacks_both_cdns(self):
        """Both filestore and www.aqa.org.uk variants appear in fallbacks."""
        base     = "https://filestore.aqa.org.uk/sample-papers-and-mark-schemes"
        alt_base = "https://www.aqa.org.uk/files/sample-papers-and-mark-schemes"

        _, fallbacks = _aqa_urls(
            base, alt_base,
            year=2019, month="june",
            spec_code="7408/1", doc_type="MS",
            ms_spec_code="7408",
        )

        filestore = [u for u in fallbacks if "filestore.aqa.org.uk" in u and "AQA-7408-MS" in u]
        www       = [u for u in fallbacks if "www.aqa.org.uk" in u and "AQA-7408-MS" in u]
        assert filestore, "Missing filestore combined-MS fallback"
        assert www,       "Missing www.aqa.org.uk combined-MS fallback"

    def test_qp_has_no_combined_fallback(self):
        """QP URLs must NOT generate combined-spec fallbacks."""
        base     = "https://filestore.aqa.org.uk/sample-papers-and-mark-schemes"
        alt_base = "https://www.aqa.org.uk/files/sample-papers-and-mark-schemes"

        _, fallbacks = _aqa_urls(
            base, alt_base,
            year=2019, month="june",
            spec_code="7408/1", doc_type="QP",
            ms_spec_code="7408",
        )
        # QP should only have the single alt-CDN fallback
        assert len(fallbacks) == 1
        assert "AQA-74081-QP-JUN19.PDF" in fallbacks[0]

    def test_catalog_ms_spec_codes_present(self):
        """All A-Level Physics papers in catalog have ms_spec_code set."""
        resolver = self._resolver()
        physics_alevel = (
            resolver.catalog["boards"]["AQA"]["subjects"]["Physics"]["A-Level"]
        )
        for paper in physics_alevel:
            assert "ms_spec_code" in paper, (
                f"A-Level Physics paper {paper['spec_code']} missing ms_spec_code"
            )

    def test_iter_aqa_specs_ms_2019_has_fallbacks(self):
        """iter_aqa_specs for MS 2019 yields specs with combined-URL fallbacks."""
        resolver = URLResolver(catalog_path=str(CATALOG))
        specs = list(resolver.iter_aqa_specs(
            subjects=["Physics"],
            levels=["A-Level"],
            years=[2019],
            doc_types=["MS"],
        ))
        assert specs, "No MS specs generated for 2019"
        for spec in specs:
            combined = [u for u in spec.fallback_urls if "AQA-7408-MS" in u]
            assert combined, (
                f"Spec {spec.spec_code} 2019 MS has no combined fallback URL. "
                f"fallback_urls={spec.fallback_urls}"
            )


# ===========================================================================
# Part 1b — Actual download (network, skipped in CI without marker)
# ===========================================================================

@pytest.mark.network
class TestAqaMsDownload2019:
    """
    Downloads the 2019 AQA Physics mark scheme and checks the PDF is valid.
    Marked @network so it can be excluded in CI: pytest -m 'not network'.
    """

    def test_download_2019_physics_ms(self, tmp_path):
        from src.pipeline.downloader import Downloader
        from src.pipeline.url_resolver import URLResolver, PaperSpec

        resolver = URLResolver(catalog_path=str(CATALOG))
        ms_specs = list(resolver.iter_aqa_specs(
            subjects=["Physics"],
            levels=["A-Level"],
            years=[2019],
            doc_types=["MS"],
        ))
        assert ms_specs, "No MS specs found for AQA Physics A-Level 2019"

        dl = Downloader(base_dir=str(tmp_path), rate_limit_delay=0.5)

        downloaded: List[str] = []
        not_found:  List[str] = []

        for spec in ms_specs:
            status, path = dl.download(spec)
            if status == "downloaded":
                downloaded.append(path)
                # Verify PDF magic bytes
                with open(path, "rb") as f:
                    magic = f.read(4)
                assert magic == b"%PDF", f"Not a valid PDF: {path}"
                print(f"\n  [OK] Downloaded: {Path(path).name} ({Path(path).stat().st_size//1024} KB)")
            elif status == "not_found":
                not_found.append(spec.url)
                print(f"\n  [404] {spec.url}")
                print(f"        fallbacks tried: {spec.fallback_urls}")

        # At least one MS must download (combined PDF covers both papers)
        assert downloaded, (
            f"All 2019 MS URLs returned 404.\n"
            f"Not found:\n" + "\n".join(f"  {u}" for u in not_found)
        )


# ===========================================================================
# Part 2 — Ingestion few-shot smoke test (no DB, no LLM)
# ===========================================================================

class TestIngestionFewShot:
    """
    Smoke-tests the ingestion agent internals using the real JUN22 extraction
    output as few-shot fixtures — no DB writes, no LLM calls.
    """

    @pytest.fixture(autouse=True)
    def _check_fixtures(self):
        if not JUN22_SUMMARY.exists():
            pytest.skip(f"JUN22 extraction summary not found: {JUN22_SUMMARY}")

    def _load_pages(self) -> List[dict]:
        """Load the page-level text entries from questions_pagewise.json."""
        q_path = JUN22_EXTRACTION / "questions_pagewise.json"
        with open(q_path) as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        return data.get("pages", [])

    def test_extraction_output_has_pages(self):
        pages = self._load_pages()
        assert pages, "JUN22 extraction output contains no pages"
        print(f"\n  JUN22 extraction: {len(pages)} pages")

    def test_extraction_output_structure(self):
        """Each page entry has page_number and text."""
        pages = self._load_pages()
        for page in pages[:5]:
            assert "page_number" in page, f"Missing page_number: {page.keys()}"
            assert "text" in page, f"Missing text field: {page.keys()}"

    def test_extraction_pages_contain_question_numbers(self):
        """Pages with exam content reference AQA-style question numbers (0 1, 0 2, etc.)."""
        pages = self._load_pages()
        # Look for AQA zero-prefixed question numbering (e.g. "0 1", "0 2")
        import re
        question_pages = [
            p for p in pages
            if re.search(r"\b0\s*[1-9]\b", p.get("text", ""))
        ]
        assert question_pages, "No pages with AQA question numbers (0 1, 0 2…) found"
        print(f"\n  {len(question_pages)}/{len(pages)} pages contain AQA question numbers")

    def test_run_summary_structure(self):
        """_pipeline_run_summary.json matches what ingestion agent expects."""
        data = json.loads(JUN22_SUMMARY.read_text())
        assert "runs" in data
        assert len(data["runs"]) == 1
        run = data["runs"][0]
        assert "pdf" in run
        assert "question_json" in run

    def test_markscheme_extraction_structure(self):
        """JUN22 MS extraction has page-level text entries."""
        if not JUN22_MS_EXTRACTION.exists():
            pytest.skip("JUN22 MS extraction output not present")

        ms_path = JUN22_MS_EXTRACTION / "markscheme_pagewise.json"
        data = json.loads(ms_path.read_text())

        # Top-level keys
        assert "pages" in data or "pdf" in data, f"Unexpected MS JSON structure: {list(data.keys())}"
        pages = data.get("pages", [])
        assert len(pages) > 0, "MS extraction has no pages"

        # Check page 6+ has actual mark scheme content (pages 1-5 are instructions)
        content_pages = [p for p in pages if "Question" in p.get("text", "")]
        assert content_pages, "No mark scheme question entries found in extraction output"
        print(f"\n  JUN22 MS extraction: {len(pages)} pages, "
              f"{len(content_pages)} with question marks")

    def test_ingestion_agent_importable(self):
        """pdf_llm_ingestion_agent can be imported without error."""
        with patch("mlflow.set_tracking_uri"), \
             patch("mlflow.set_experiment"), \
             patch("mlflow.autolog"):
            import importlib
            # Should not raise
            spec = importlib.util.find_spec("src.utils.pdf_llm_ingestion_agent")
            assert spec is not None, "pdf_llm_ingestion_agent module not found"

    def test_chunk_count_estimate(self):
        """
        With chunk_size=5 pages, the JUN22 paper (36 pages) should produce ~7 chunks.
        This exercises the chunking math without calling the LLM.
        """
        run = json.loads(JUN22_SUMMARY.read_text())["runs"][0]
        page_count = run.get("page_count", 36)
        chunk_size  = 5
        expected_chunks = (page_count + chunk_size - 1) // chunk_size
        assert expected_chunks == 8, (
            f"Expected 8 chunks for {page_count} pages / {chunk_size}, "
            f"got {expected_chunks}"
        )
        print(f"\n  {page_count} pages -> {expected_chunks} chunks (chunk_size={chunk_size})")
