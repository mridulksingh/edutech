"""
url_resolver.py
Generates or discovers PDF URLs for exam papers.

AQA  — deterministic URL generation from spec-code catalog (no scraping).
Other boards — HTML scraping of aggregator pages for URL discovery.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; ExamPaperBot/1.0; "
        "educational-use; contact@edtech.local)"
    )
}
_SCRAPE_DELAY = 1.5   # seconds between HTTP requests to aggregators

_BOARD_CDN_DOMAINS = {
    "aqa.org.uk",
    "pearson.com",
    "edexcel.com",
    "qualifications.pearson.com",
    "ocr.org.uk",
    "wjec.co.uk",
}

_AGGREGATOR_DOMAINS = {
    "revisionscience.com",
    "revisionmaths.com",
    "physicsandmathstutor.com",
}

_SKIP_LABELS = {"mark scheme", "examiner", "examiner's report", "insert",
                "answer booklet", "resource booklet"}


@dataclass
class PaperSpec:
    board:         str
    subject:       str
    level:         str            # "A-Level", "GCSE", "AS-Level"
    year:          int
    month:         str            # "june", "november"
    paper:         str            # "1", "2", "1H", "1F"
    spec_code:     str            # e.g. "7408/1"  (empty for Edexcel/OCR scraped)
    doc_type:      str            # "QP" or "MS"
    url:           str            # primary candidate URL
    fallback_urls: List[str] = field(default_factory=list)   # tried if primary 404s
    tier:          Optional[str] = None    # "Higher", "Foundation", None
    local_path:    Optional[str] = None
    content_hash:  Optional[str] = None


# ---------------------------------------------------------------------------
# AQA URL generation
# ---------------------------------------------------------------------------
# AQA uses two CDN layouts depending on vintage:
#
#   Legacy (≤2023):  filestore.aqa.org.uk/sample-papers-and-mark-schemes/
#                    {year}/{month_lower}/AQA-{code}-{doctype}-{MON}{yy}.PDF
#
#   Recent (≥2024):  www.aqa.org.uk/files/sample-papers-and-mark-schemes/
#                    {year}/{Month_cap}/AQA-{code}-{doctype}-{MON}{yy}.PDF
#
# Both patterns are generated for every spec; the downloader tries them in
# order and stops at the first successful response.
# ---------------------------------------------------------------------------

def _aqa_urls(base_url: str, alt_base_url: str,
              year: int, month: str,
              spec_code: str, doc_type: str,
              ms_spec_code: Optional[str] = None) -> Tuple[str, List[str]]:
    """
    Return (primary_url, [fallback_urls]) for an AQA paper.

    For QP docs: primary = filestore CDN, fallback = www.aqa.org.uk/files CDN.

    For MS docs: AQA sometimes publishes a single combined mark scheme for all
    papers (e.g. AQA-7408-MS-JUN22.PDF) rather than per-paper files.  We try:
      1. per-paper, filestore CDN    (e.g. AQA-74081-MS-JUN22.PDF)
      2. per-paper, alt CDN
      3. combined, filestore CDN     (e.g. AQA-7408-MS-JUN22.PDF)
      4. combined, alt CDN
    The combined spec code is taken from ``ms_spec_code`` when provided,
    otherwise derived by stripping the paper suffix from ``spec_code``.
    """
    code_nodash = spec_code.replace("/", "").replace("-", "")
    mon_upper   = month[:3].upper()          # "june" → "JUN"
    yy          = str(year)[-2:]             # 2022 → "22"
    month_lower = month.lower()
    month_cap   = month_lower.capitalize()   # "june" → "June"
    filename    = f"AQA-{code_nodash}-{doc_type}-{mon_upper}{yy}.PDF"

    primary  = f"{base_url}/{year}/{month_lower}/{filename}"
    fallbacks: List[str] = [f"{alt_base_url}/{year}/{month_cap}/{filename}"]

    if doc_type == "MS":
        # AQA uses -W-MS- instead of -MS- for some vintage years (e.g. pre-2022).
        # Try the -W-MS- variant on both CDNs before the combined-code fallbacks.
        w_filename = f"AQA-{code_nodash}-W-{doc_type}-{mon_upper}{yy}.PDF"
        fallbacks.append(f"{base_url}/{year}/{month_lower}/{w_filename}")
        fallbacks.append(f"{alt_base_url}/{year}/{month_cap}/{w_filename}")

        # Determine the combined-MS spec code
        if ms_spec_code:
            combined_code = ms_spec_code
        else:
            # Auto-derive: "7408/1" → "7408", "8463/1H" → "8463"
            combined_code = spec_code.rsplit("/", 1)[0]

        if combined_code != spec_code:
            combined_nodash  = combined_code.replace("/", "").replace("-", "")
            combined_file    = f"AQA-{combined_nodash}-{doc_type}-{mon_upper}{yy}.PDF"
            combined_w_file  = f"AQA-{combined_nodash}-W-{doc_type}-{mon_upper}{yy}.PDF"
            fallbacks.append(f"{base_url}/{year}/{month_lower}/{combined_file}")
            fallbacks.append(f"{alt_base_url}/{year}/{month_cap}/{combined_file}")
            fallbacks.append(f"{base_url}/{year}/{month_lower}/{combined_w_file}")
            fallbacks.append(f"{alt_base_url}/{year}/{month_cap}/{combined_w_file}")

    return primary, fallbacks


# ---------------------------------------------------------------------------
# Aggregator scraping (Edexcel / OCR)
# ---------------------------------------------------------------------------

def _scrape_pdf_links(page_url: str) -> List[Dict[str, str]]:
    """
    Fetch an aggregator page and return all direct PDF links that point to
    board CDN domains.  Returns [{"url": ..., "label": ...}, ...].
    """
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        raise ImportError(
            "beautifulsoup4 is required for aggregator scraping. "
            "Run: pip install beautifulsoup4 lxml"
        )

    time.sleep(_SCRAPE_DELAY)
    resp = requests.get(page_url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "lxml")

    found = []
    for a in soup.find_all("a", href=True):
        href  = a["href"].strip()
        label = a.get_text(separator=" ", strip=True)

        if not href.lower().endswith(".pdf"):
            continue

        # Skip non-question-paper documents
        label_lc = label.lower()
        if any(skip in label_lc for skip in _SKIP_LABELS):
            continue

        domain = urlparse(href).netloc.lower()
        if not domain:
            # Relative URL → resolve
            if href.startswith("/"):
                href = urljoin(page_url, href)
            else:
                continue
            domain = urlparse(href).netloc.lower()

        # Accept CDN domains and aggregator-hosted PDFs
        accepted = any(d in domain for d in _BOARD_CDN_DOMAINS | _AGGREGATOR_DOMAINS)
        if not accepted:
            continue

        found.append({"url": href, "label": label})

    return found


def _parse_scraped_label(label: str, url: str) -> Optional[Dict[str, str]]:
    """Extract year, month, paper, tier from label + URL text."""
    combined = f"{label} {url}"
    meta: Dict[str, str] = {}

    m = re.search(r"(20\d{2})", combined)
    if m:
        meta["year"] = m.group(1)

    m = re.search(r"\b(june|november|january|october|may)\b", combined.lower())
    if m:
        meta["month"] = m.group(1)

    m = re.search(r"paper[\s_-]*(\d[A-Z]?)", combined, re.I)
    if not m:
        m = re.search(r"[/_-](\d[HF]?)\b", url)
    if m:
        meta["paper"] = m.group(1)

    if re.search(r"\bhigher\b|[/_]H[._\-]", combined, re.I):
        meta["tier"] = "Higher"
    elif re.search(r"\bfoundation\b|[/_]F[._\-]", combined, re.I):
        meta["tier"] = "Foundation"

    return meta if meta.get("year") else None


# ---------------------------------------------------------------------------
# URLResolver
# ---------------------------------------------------------------------------

class URLResolver:
    def __init__(self, catalog_path: str = "catalog.json"):
        catalog_path = Path(catalog_path)
        if not catalog_path.exists():
            raise FileNotFoundError(f"Catalog not found: {catalog_path}")
        with open(catalog_path) as f:
            self.catalog = json.load(f)

        # Cache discovered URLs per (board, subject, level) so we scrape once
        self._scrape_cache: Dict[str, List[Dict]] = {}

    # ------------------------------------------------------------------
    # AQA — deterministic
    # ------------------------------------------------------------------

    def iter_aqa_specs(
        self,
        subjects:  Optional[List[str]] = None,
        levels:    Optional[List[str]] = None,
        years:     Optional[List[int]]  = None,
        doc_types: List[str] = ("QP",),
    ) -> Iterator[PaperSpec]:
        """Yield PaperSpec for every AQA paper matching the filters."""
        aqa         = self.catalog["boards"]["AQA"]
        base_url    = aqa["base_url"]
        alt_base    = aqa.get("alt_base_url", "https://www.aqa.org.uk/files/sample-papers-and-mark-schemes")
        sessions    = aqa["sessions"]

        for subject, levels_dict in aqa["subjects"].items():
            if subjects and subject not in subjects:
                continue
            for level, papers in levels_dict.items():
                if levels and level not in levels:
                    continue
                for session in sessions:
                    if years and session["year"] not in years:
                        continue
                    for paper_info in papers:
                        for doc_type in doc_types:
                            ms_spec_code = (
                                paper_info.get("ms_spec_code")
                                if doc_type == "MS" else None
                            )
                            primary, fallbacks = _aqa_urls(
                                base_url, alt_base,
                                session["year"], session["month"],
                                paper_info["spec_code"], doc_type,
                                ms_spec_code=ms_spec_code,
                            )
                            yield PaperSpec(
                                board=         "AQA",
                                subject=       subject,
                                level=         level,
                                year=          session["year"],
                                month=         session["month"],
                                paper=         paper_info["paper"],
                                tier=          paper_info.get("tier"),
                                spec_code=     paper_info["spec_code"],
                                doc_type=      doc_type,
                                url=           primary,
                                fallback_urls= fallbacks,
                            )

    # ------------------------------------------------------------------
    # Aggregator boards (Edexcel, OCR, …)
    # ------------------------------------------------------------------

    def iter_scraped_specs(
        self,
        board:    str,
        subjects: Optional[List[str]] = None,
        levels:   Optional[List[str]] = None,
        years:    Optional[List[int]]  = None,
    ) -> Iterator[PaperSpec]:
        """
        Yield PaperSpec for papers discovered via aggregator scraping.
        Only QP docs are returned (mark schemes are not reliably discoverable
        this way for Edexcel/OCR).
        """
        board_cfg = self.catalog["boards"].get(board)
        if not board_cfg or "aggregator_urls" not in board_cfg:
            return

        for subject, levels_dict in board_cfg["aggregator_urls"].items():
            if subjects and subject not in subjects:
                continue
            for level, agg_url in levels_dict.items():
                if levels and level not in levels:
                    continue

                cache_key = f"{board}:{subject}:{level}"
                if cache_key not in self._scrape_cache:
                    print(f"  [discover] {board} {subject} {level} -> {agg_url}")
                    try:
                        self._scrape_cache[cache_key] = _scrape_pdf_links(agg_url)
                    except Exception as exc:
                        print(f"  [warn] scrape failed: {exc}")
                        self._scrape_cache[cache_key] = []

                for item in self._scrape_cache[cache_key]:
                    meta = _parse_scraped_label(item["label"], item["url"])
                    if not meta:
                        continue
                    if years and int(meta.get("year", 0)) not in years:
                        continue
                    yield PaperSpec(
                        board=     board,
                        subject=   subject,
                        level=     level,
                        year=      int(meta.get("year", 0)),
                        month=     meta.get("month", "unknown"),
                        paper=     meta.get("paper", "?"),
                        tier=      meta.get("tier"),
                        spec_code= "",
                        doc_type=  "QP",
                        url=       item["url"],
                    )

    # ------------------------------------------------------------------
    # Convenience: all specs for a set of boards
    # ------------------------------------------------------------------

    def iter_specs(
        self,
        boards:    List[str],
        subjects:  Optional[List[str]] = None,
        levels:    Optional[List[str]] = None,
        years:     Optional[List[int]]  = None,
        doc_types: List[str] = ("QP",),
    ) -> Iterator[PaperSpec]:
        """Yield specs across multiple boards, routing to the right resolver."""
        for board in boards:
            if board == "AQA":
                yield from self.iter_aqa_specs(
                    subjects=subjects, levels=levels,
                    years=years, doc_types=doc_types,
                )
            else:
                yield from self.iter_scraped_specs(
                    board=board, subjects=subjects,
                    levels=levels, years=years,
                )
