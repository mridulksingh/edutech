"""
downloader.py
Downloads PDF files to structured local folders.

Features:
- Deduplication by content hash (detects quietly replaced PDFs)
- Retry with exponential backoff on transient errors
- Rate limiting (polite crawling)
- Resume-safe: already-downloaded files are skipped
- PDF magic-byte validation (catches HTML error pages served as 200 OK)
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from src.pipeline.url_resolver import PaperSpec

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; ExamPaperBot/1.0; "
        "educational-use; contact@edtech.local)"
    )
}

DownloadStatus = str   # "downloaded" | "skipped" | "not_found" | "failed" | "invalid_pdf"


def _make_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=2,            # waits 2 s, 4 s, 8 s
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(HEADERS)
    return session


def _local_path(spec: PaperSpec, base_dir: str) -> Path:
    """
    Builds a structured local path:
    {base_dir}/{board}/{subject}/{level}[_{tier}]/{year}/{filename}
    e.g. downloads/AQA/Physics/A-Level/2022/AQA-74081-QP-JUN22.PDF
    """
    filename  = Path(spec.url).name
    tier_part = f"_{spec.tier}" if spec.tier else ""
    folder = (
        Path(base_dir)
        / spec.board
        / spec.subject.replace(" ", "_")
        / f"{spec.level.replace(' ', '-')}{tier_part}"
        / str(spec.year)
    )
    return folder / filename


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class Downloader:
    def __init__(
        self,
        base_dir: str = "downloads",
        rate_limit_delay: float = 1.2,
        dry_run: bool = False,
    ):
        self.base_dir  = base_dir
        self.delay     = rate_limit_delay
        self.dry_run   = dry_run
        self.session   = _make_session()

        # In-memory dedup: url → {"local_path": str, "hash": str}
        # Caller (pipeline_runner) persists this via pipeline_state.json —
        # we don't write a separate file here.
        self._seen: Dict[str, Dict] = {}

    def register_existing(self, url: str, local_path: str, content_hash: str) -> None:
        """Tell the downloader that a URL is already downloaded (from state)."""
        self._seen[url] = {"local_path": local_path, "hash": content_hash}

    def _try_fetch(self, url: str) -> "requests.Response | None":
        """
        GET a URL.  Returns the response if successful (non-404), None on 404.
        Raises RequestException for other errors.
        """
        time.sleep(self.delay)
        resp = self.session.get(url, timeout=60, stream=True)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp

    def download(self, spec: PaperSpec) -> Tuple[DownloadStatus, Optional[str]]:
        """
        Download one paper, trying primary URL then fallback URLs on 404.
        Returns (status, local_path_or_None).
        """
        primary_url = spec.url
        local_path  = _local_path(spec, self.base_dir)

        # Already downloaded this URL in this session or prior run
        if primary_url in self._seen:
            return "skipped", self._seen[primary_url]["local_path"]

        # File exists on disk from a manual download
        if local_path.exists():
            h = _sha256(local_path)
            self._seen[primary_url] = {"local_path": str(local_path), "hash": h}
            spec.local_path   = str(local_path)
            spec.content_hash = h
            return "skipped", str(local_path)

        if self.dry_run:
            return "skipped", None

        # Build ordered list of candidate URLs: primary first, then fallbacks
        candidates = [primary_url] + list(getattr(spec, "fallback_urls", []))

        try:
            resp      = None
            used_url  = None
            for candidate in candidates:
                resp = self._try_fetch(candidate)
                if resp is not None:
                    used_url = candidate
                    break

            if resp is None:
                # All candidates returned 404
                return "not_found", None

            # Sanity check content type
            content_type = resp.headers.get("Content-Type", "")
            if "pdf" not in content_type.lower() and not used_url.lower().endswith(".pdf"):
                return "invalid_pdf", None

            local_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = local_path.with_suffix(".tmp")

            with open(tmp_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    f.write(chunk)

            # Validate PDF magic bytes (%PDF)
            with open(tmp_path, "rb") as f:
                if f.read(4) != b"%PDF":
                    tmp_path.unlink(missing_ok=True)
                    return "invalid_pdf", None

            tmp_path.rename(local_path)
            h = _sha256(local_path)
            # Store under the primary URL so state keys stay stable
            self._seen[primary_url] = {"local_path": str(local_path), "hash": h}
            spec.local_path   = str(local_path)
            spec.content_hash = h
            if used_url != primary_url:
                print(f"  [fallback] resolved via: {used_url}")
            return "downloaded", str(local_path)

        except requests.RequestException:
            return "failed", None

    def download_batch(
        self, specs: List[PaperSpec], label: str = ""
    ) -> Dict:
        """
        Download a list of specs and return a summary dict:
        {"downloaded": N, "skipped": N, "not_found": N,
         "failed": N, "invalid_pdf": N, "new_files": [...paths]}
        """
        counts: Dict[str, int] = {
            "downloaded": 0, "skipped": 0, "not_found": 0,
            "failed": 0, "invalid_pdf": 0,
        }
        new_files: List[str] = []

        for spec in specs:
            status, path = self.download(spec)
            counts[status] = counts.get(status, 0) + 1
            if status == "downloaded" and path:
                new_files.append(path)
                tag = f"{spec.board} {spec.subject} {spec.level} {spec.year}/{spec.month} P{spec.paper} [{spec.doc_type}]"
                print(f"  ✓ {label}{tag}")
            elif status == "failed":
                print(f"  ✗ FAILED{label}: {spec.url}")
            elif status == "invalid_pdf":
                print(f"  ✗ NOT-PDF{label}: {spec.url}")

        return {**counts, "new_files": new_files}
