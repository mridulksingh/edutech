"""
pipeline_runner.py
Orchestrates the full exam-paper ingestion pipeline:

  1. URL resolution  — catalog.json → PaperSpec list (AQA direct / others scraped)
  2. QP download     — structured local folders, deduplication by hash
  3. MS download     — same, for mark-scheme PDFs
  4. QP extraction   — pdf_question_extraction_agent → per-paper JSON
  5. QP ingestion    — pdf_llm_ingestion_agent → PostgreSQL
  6. MS extraction   — pdf_markscheme_extraction_agent → per-paper JSON
  7. MS ingestion    — pdf_markscheme_llm_ingestion_agent → PostgreSQL
  8. Taxonomy        — question_taxonomy_enrichment_agent (once, at end)

State is tracked in pipeline_state.json so any stage can be re-run safely
after a failure without re-processing completed work.

Multiple workers
----------------
Within one process, parallel QP/MS processing uses ThreadPoolExecutor.
Each thread processes a single paper through all its stages sequentially.
Extraction agents are called per-paper (one PDF at a time), so their
run_summary.json files do not conflict.

Usage
-----
# Dry run — resolve URLs, print, no downloads
python -m src.pipeline.pipeline_runner --boards AQA --subjects Physics --dry-run

# Download only
python -m src.pipeline.pipeline_runner --boards AQA --subjects Physics --download-only

# Full pipeline
python -m src.pipeline.pipeline_runner --boards AQA --subjects Physics --levels A-Level

# Resume after interruption (already-done stages are skipped)
python -m src.pipeline.pipeline_runner --boards AQA --subjects Physics

# Show current state summary
python -m src.pipeline.pipeline_runner --status
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.pipeline.downloader import Downloader
from src.pipeline.pipeline_state import PipelineState
from src.pipeline.url_resolver import PaperSpec, URLResolver

# ── Defaults ────────────────────────────────────────────────────────────────

DEFAULT_CATALOG            = "catalog.json"
DEFAULT_DOWNLOADS_DIR      = "downloads"
DEFAULT_QP_OUTPUT          = "outputs/pdf_question_extraction"
DEFAULT_MS_OUTPUT          = "outputs/pdf_markscheme_extraction"
DEFAULT_STATE_FILE         = "pipeline_state.json"
DEFAULT_PROVIDER           = "openai"
DEFAULT_MODEL              = ""    # agents pick default when empty
DEFAULT_WORKERS            = 1     # 1 = sequential ingestion (avoids API rate-limit)
DEFAULT_RATE_DELAY         = 1.2   # seconds between HTTP downloads
DEFAULT_CHUNK_SIZE         = 5     # pages per LLM call (higher = fewer calls, more context)
DEFAULT_INGESTION_TIMEOUT  = 1800  # seconds per paper ingestion (30 min)

# ── Print lock (keeps output readable with multiple threads) ────────────────
_print_lock = threading.Lock()


def _log(msg: str) -> None:
    with _print_lock:
        print(msg, flush=True)


# ── Subprocess helpers ───────────────────────────────────────────────────────

def _run_cmd(cmd: List[str], timeout: int = 600) -> str:
    """Run a subprocess, return stdout. Raises RuntimeError on non-zero exit."""
    import subprocess
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        stderr_tail = result.stderr[-3000:] if result.stderr else "(no stderr)"
        raise RuntimeError(stderr_tail)
    return result.stdout


def _run_qp_extraction(
    pdf_path: str,
    output_root: str,
    python: str = sys.executable,
) -> Dict[str, Any]:
    """
    Run the question-paper extraction agent on ONE pdf.
    The agent overwrites run_summary.json with just this paper's entry,
    and also prints the same data to stdout — we capture stdout to avoid
    racing on the shared run_summary.json file.

    Returns the run entry dict for use by the ingestion agent.
    """
    cmd = [
        python, "-m", "src.utils.pdf_question_extraction_agent",
        pdf_path,
        "--output-root", output_root,
    ]
    stdout = _run_cmd(cmd, timeout=300)
    data   = json.loads(stdout)
    runs   = data.get("runs", [])
    if not runs:
        raise RuntimeError("Extraction agent produced no runs in stdout")
    return runs[0]


def _run_ms_extraction(
    pdf_path: str,
    output_root: str,
    python: str = sys.executable,
) -> Dict[str, Any]:
    """Run the mark-scheme extraction agent on ONE pdf."""
    cmd = [
        python, "-m", "src.utils.pdf_markscheme_extraction_agent",
        pdf_path,
        "--output-root", output_root,
    ]
    stdout = _run_cmd(cmd, timeout=300)
    data   = json.loads(stdout)
    runs   = data.get("runs", [])
    if not runs:
        raise RuntimeError("MS extraction agent produced no runs in stdout")
    return runs[0]


def _write_single_run_summary(run_entry: Dict[str, Any], dest: Path) -> str:
    """
    Write a single-entry run_summary.json so the ingestion agent
    processes exactly this paper and nothing else.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        json.dumps({"runs": [run_entry]}, indent=2, ensure_ascii=True),
        encoding="utf-8",
    )
    return str(dest)


def _default_qp_run_entry(pdf_path: str, output_root: str) -> Dict[str, str]:
    pdf_stem = Path(pdf_path).stem
    out_dir = Path(output_root) / pdf_stem
    return {
        "pdf": pdf_path,
        "question_json": str(out_dir / "questions_pagewise.json"),
        "images_json": str(out_dir / "images_relevant.json"),
        "tables_json": str(out_dir / "tables_relevant.json"),
    }


def _default_ms_run_entry(pdf_path: str, output_root: str) -> Dict[str, str]:
    pdf_stem = Path(pdf_path).stem
    out_dir = Path(output_root) / pdf_stem
    return {
        "pdf": pdf_path,
        "text_json": str(out_dir / "markscheme_pagewise.json"),
        "images_json": str(out_dir / "images_pagewise.json"),
        "tables_json": str(out_dir / "tables_pagewise.json"),
    }


def _run_qp_ingestion(
    run_entry: Dict[str, Any],
    pdf_path: str,
    output_root: str,
    provider: str,
    model: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    timeout: int = DEFAULT_INGESTION_TIMEOUT,
    python: str = sys.executable,
) -> None:
    """Write a per-paper run_summary.json and call the QP ingestion agent."""
    pdf_stem     = Path(pdf_path).stem
    summary_path = Path(output_root) / pdf_stem / "_pipeline_run_summary.json"
    _write_single_run_summary(run_entry, summary_path)

    cmd = [
        python, "-m", "src.utils.pdf_llm_ingestion_agent",
        "--run-summary", str(summary_path),
        "--provider", provider,
        "--question-text-format", "auto",
        "--chunk-size", str(chunk_size),
    ]
    if model:
        cmd += ["--model", model]

    _run_cmd(cmd, timeout=timeout)


def _run_ms_ingestion(
    run_entry: Dict[str, Any],
    pdf_path: str,
    output_root: str,
    provider: str,
    model: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    timeout: int = DEFAULT_INGESTION_TIMEOUT,
    python: str = sys.executable,
) -> None:
    """Write a per-paper run_summary.json and call the MS ingestion agent."""
    pdf_stem     = Path(pdf_path).stem
    summary_path = Path(output_root) / pdf_stem / "_pipeline_run_summary.json"
    _write_single_run_summary(run_entry, summary_path)

    cmd = [
        python, "-m", "src.utils.pdf_markscheme_llm_ingestion_agent",
        "--run-summary", str(summary_path),
        "--provider", provider,
        "--chunk-size", str(chunk_size),
    ]
    if model:
        cmd += ["--model", model]

    _run_cmd(cmd, timeout=timeout)


def _run_taxonomy_enrichment(
    provider: str,
    model: str,
    python: str = sys.executable,
) -> None:
    """Run taxonomy enrichment for all questions with empty category/tags."""
    cmd = [
        python, "-m", "src.utils.question_taxonomy_enrichment_agent",
        "--only-empty",
        "--provider", provider,
    ]
    if model:
        cmd += ["--model", model]

    _run_cmd(cmd, timeout=1800)


# ── Per-paper worker ─────────────────────────────────────────────────────────

def _process_paper(
    qp_url: str,
    ms_url: Optional[str],
    state: PipelineState,
    qp_output_root: str,
    ms_output_root: str,
    provider: str,
    model: str,
    skip_ms: bool,
    chunk_size: int,
    ingestion_timeout: int,
    python: str,
) -> None:
    """
    Drive one QP paper (and its optional MS) through all stages:
      qp_download → qp_extraction → qp_ingestion
      ms_download → ms_extraction → ms_ingestion

    Each stage checks the state first; already-done stages are skipped.
    """
    # ── QP extraction ───────────────────────────────────────────────────
    if not state.is_done(qp_url, "qp_extraction"):
        qp_path = state.get_local_path(qp_url, "qp_download")
        if not qp_path or not Path(qp_path).exists():
            _log(f"  [skip-extract] QP not on disk: {qp_url}")
            return
        _log(f"  [qp-extract] {Path(qp_path).name}")
        try:
            run_entry = _run_qp_extraction(qp_path, qp_output_root, python)
            state.mark_done(qp_url, "qp_extraction")
            _log(f"  [qp-extract] [OK] {Path(qp_path).name}")
        except Exception as exc:
            state.mark_failed(qp_url, "qp_extraction", str(exc)[:2000])
            _log(f"  [qp-extract] [FAIL] {Path(qp_path).name}: {exc}")
            return
    else:
        run_entry = None   # will reconstruct below if needed

    # ── QP ingestion ────────────────────────────────────────────────────
    if not state.is_done(qp_url, "qp_ingestion"):
        qp_path = state.get_local_path(qp_url, "qp_download")
        if not qp_path:
            return
        # Reconstruct run_entry from the per-paper summary if we skipped extraction
        if run_entry is None:
            pdf_stem    = Path(qp_path).stem
            summary_p   = Path(qp_output_root) / pdf_stem / "_pipeline_run_summary.json"
            if summary_p.exists():
                run_entry = json.loads(summary_p.read_text())["runs"][0]
            else:
                run_entry = _default_qp_run_entry(qp_path, qp_output_root)

        _log(f"  [qp-ingest]  {Path(qp_path).name}")
        try:
            _run_qp_ingestion(run_entry, qp_path, qp_output_root,
                              provider, model, chunk_size, ingestion_timeout, python)
            state.mark_done(qp_url, "qp_ingestion")
            _log(f"  [qp-ingest]  [OK] {Path(qp_path).name}")
        except Exception as exc:
            state.mark_failed(qp_url, "qp_ingestion", str(exc)[:2000])
            _log(f"  [qp-ingest]  [FAIL] {Path(qp_path).name}: {exc}")

    # ── MS stages ───────────────────────────────────────────────────────
    if skip_ms or not ms_url:
        return

    # MS extraction
    if not state.is_done(qp_url, "ms_extraction"):
        ms_path = state.get_local_path(qp_url, "ms_download")
        if not ms_path or not Path(ms_path).exists():
            return
        _log(f"  [ms-extract] {Path(ms_path).name}")
        try:
            ms_run_entry = _run_ms_extraction(ms_path, ms_output_root, python)
            state.mark_done(qp_url, "ms_extraction")
            _log(f"  [ms-extract] [OK] {Path(ms_path).name}")
        except Exception as exc:
            state.mark_failed(qp_url, "ms_extraction", str(exc)[:2000])
            _log(f"  [ms-extract] [FAIL] {Path(ms_path).name}: {exc}")
            return
    else:
        ms_run_entry = None

    # MS ingestion
    if not state.is_done(qp_url, "ms_ingestion"):
        ms_path = state.get_local_path(qp_url, "ms_download")
        if not ms_path:
            return
        if ms_run_entry is None:
            pdf_stem  = Path(ms_path).stem
            summary_p = Path(ms_output_root) / pdf_stem / "_pipeline_run_summary.json"
            if summary_p.exists():
                ms_run_entry = json.loads(summary_p.read_text())["runs"][0]
            else:
                ms_run_entry = _default_ms_run_entry(ms_path, ms_output_root)
        _log(f"  [ms-ingest]  {Path(ms_path).name}")
        try:
            _run_ms_ingestion(ms_run_entry, ms_path, ms_output_root,
                              provider, model, chunk_size, ingestion_timeout, python)
            state.mark_done(qp_url, "ms_ingestion")
            _log(f"  [ms-ingest]  [OK] {Path(ms_path).name}")
        except Exception as exc:
            state.mark_failed(qp_url, "ms_ingestion", str(exc)[:2000])
            _log(f"  [ms-ingest]  [FAIL] {Path(ms_path).name}: {exc}")


# ── Main pipeline entry point ────────────────────────────────────────────────

def run_pipeline(
    boards:             List[str]           = ("AQA",),
    subjects:           Optional[List[str]] = None,
    levels:             Optional[List[str]] = None,
    years:              Optional[List[int]] = None,
    catalog_path:       str                 = DEFAULT_CATALOG,
    downloads_dir:      str                 = DEFAULT_DOWNLOADS_DIR,
    qp_output_root:     str                 = DEFAULT_QP_OUTPUT,
    ms_output_root:     str                 = DEFAULT_MS_OUTPUT,
    state_file:         str                 = DEFAULT_STATE_FILE,
    provider:           str                 = DEFAULT_PROVIDER,
    model:              str                 = DEFAULT_MODEL,
    dry_run:            bool                = False,
    download_only:      bool                = False,
    skip_ms:            bool                = False,
    max_workers:        int                 = DEFAULT_WORKERS,
    rate_delay:         float               = DEFAULT_RATE_DELAY,
    chunk_size:         int                 = DEFAULT_CHUNK_SIZE,
    ingestion_timeout:  int                 = DEFAULT_INGESTION_TIMEOUT,
    python:             str                 = sys.executable,
) -> None:
    state    = PipelineState(state_file)
    resolver = URLResolver(catalog_path=catalog_path)

    # ── Step 1: Collect QP specs ─────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"  Resolving specs: boards={boards} subjects={subjects} "
          f"levels={levels} years={years}")
    print(f"{'='*60}")

    doc_types = ["QP"] if skip_ms else ["QP", "MS"]
    all_specs: List[PaperSpec] = list(
        resolver.iter_specs(boards, subjects=subjects, levels=levels,
                            years=years, doc_types=doc_types)
    )

    qp_specs = [s for s in all_specs if s.doc_type == "QP"]
    ms_specs = [s for s in all_specs if s.doc_type == "MS"]

    print(f"  {len(qp_specs)} QP specs,  {len(ms_specs)} MS specs")

    if dry_run:
        print("\n  [DRY RUN] URLs that would be downloaded:")
        for s in qp_specs[:30]:
            print(f"    {s.url}")
        if len(qp_specs) > 30:
            print(f"    ... and {len(qp_specs)-30} more")
        return

    # -- Step 2: Register specs in state ---------------------------------
    for spec in qp_specs:
        state.register_spec(spec.url, {
            "board": spec.board, "subject": spec.subject,
            "level": spec.level, "year": spec.year,
            "month": spec.month, "paper": spec.paper,
            "tier": spec.tier, "spec_code": spec.spec_code,
            "doc_type": spec.doc_type,
        })

    # Build QP→MS URL mapping (same spec, different doc_type)
    # Key: QP URL, Value: MS URL
    qp_to_ms: Dict[str, str] = {}
    if not skip_ms:
        ms_by_key: Dict[str, str] = {}
        for ms in ms_specs:
            key = (ms.board, ms.subject, ms.level,
                   ms.year, ms.month, ms.paper, ms.tier)
            ms_by_key[key] = ms.url
        for qp in qp_specs:
            key = (qp.board, qp.subject, qp.level,
                   qp.year, qp.month, qp.paper, qp.tier)
            if key in ms_by_key:
                qp_to_ms[qp.url] = ms_by_key[key]

    # -- Step 3: Download QPs ---------------------------------------------
    print(f"\n-- Downloading {len(qp_specs)} QP PDFs --")
    dl = Downloader(base_dir=downloads_dir, rate_limit_delay=rate_delay)

    # Seed downloader with already-known local paths from state
    for url in state.all_paper_urls():
        path = state.get_local_path(url, "qp_download")
        entry = state.get_stage(url, "qp_download")
        if path and entry:
            dl.register_existing(url, path, entry.get("hash", ""))

    qp_to_download = [s for s in qp_specs if not state.is_done(s.url, "qp_download")]
    if qp_to_download:
        for spec in qp_to_download:
            status, path = dl.download(spec)
            if status == "downloaded" and path:
                state.mark_done(spec.url, "qp_download",
                                local_path=path,
                                hash=spec.content_hash or "")
                print(f"  [OK] QP {spec.board} {spec.subject} {spec.level} "
                      f"{spec.year}/{spec.month} P{spec.paper}")
            elif status == "not_found":
                state.mark_not_found(spec.url, "qp_download")
            elif status in ("failed", "invalid_pdf"):
                state.mark_failed(spec.url, "qp_download", f"Download {status}")
                print(f"  [FAIL] QP FAILED ({status}): {spec.url}")
            elif status == "skipped":
                # File was already on disk; state was just seeded
                if path and not state.is_done(spec.url, "qp_download"):
                    state.mark_done(spec.url, "qp_download",
                                    local_path=path,
                                    hash=spec.content_hash or "")
    else:
        print("  All QP downloads already complete.")

    # -- Step 4: Download MSs ---------------------------------------------
    if not skip_ms and ms_specs:
        print(f"\n-- Downloading {len(ms_specs)} MS PDFs --")

        # Seed MS paths (stored under qp_url key)
        ms_to_download = []
        for ms_spec in ms_specs:
            qp_url = next(
                (qu for qu, mu in qp_to_ms.items() if mu == ms_spec.url), None
            )
            if qp_url and not state.is_done(qp_url, "ms_download"):
                ms_to_download.append((qp_url, ms_spec))

        for qp_url, ms_spec in ms_to_download:
            status, path = dl.download(ms_spec)
            if status == "downloaded" and path:
                state.mark_done(qp_url, "ms_download",
                                local_path=path,
                                hash=ms_spec.content_hash or "")
                print(f"  [OK] MS {ms_spec.board} {ms_spec.subject} "
                      f"{ms_spec.level} {ms_spec.year}/{ms_spec.month} P{ms_spec.paper}")
            elif status == "not_found":
                state.mark_not_found(qp_url, "ms_download")
            elif status in ("failed", "invalid_pdf"):
                state.mark_failed(qp_url, "ms_download", f"Download {status}")
            elif status == "skipped":
                if path and not state.is_done(qp_url, "ms_download"):
                    state.mark_done(qp_url, "ms_download",
                                    local_path=path,
                                    hash=ms_spec.content_hash or "")

    if download_only:
        state.print_summary()
        return

    # ── Step 5 + 6 + 7: Extract + Ingest (parallel workers) ─────────────
    # Collect papers that have at least a downloaded QP
    work_urls = [
        url for url in state.all_paper_urls()
        if state.is_done(url, "qp_download")
        and not (
            state.is_done(url, "qp_extraction")
            and state.is_done(url, "qp_ingestion")
            and (skip_ms or state.is_done(url, "ms_ingestion")
                 or not state.is_done(url, "ms_download"))
        )
    ]

    print(f"\n-- Processing {len(work_urls)} papers through agents "
          f"({max_workers} parallel workers) --")

    if not work_urls:
        print("  Nothing to process — all papers already ingested.")
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(
                    _process_paper,
                    qp_url,
                    qp_to_ms.get(qp_url),
                    state,
                    qp_output_root,
                    ms_output_root,
                    provider,
                    model,
                    skip_ms,
                    chunk_size,
                    ingestion_timeout,
                    python,
                ): qp_url
                for qp_url in work_urls
            }
            for future in as_completed(futures):
                qp_url = futures[future]
                try:
                    future.result()
                except Exception as exc:
                    _log(f"  [worker-error] {qp_url}: {exc}")

    # ── Step 8: Taxonomy enrichment ───────────────────────────────────────
    # Run once over all unenriched questions
    pending_taxonomy = [
        url for url in state.all_paper_urls()
        if state.is_done(url, "qp_ingestion")
        and not state.is_done(url, "taxonomy")
    ]

    if pending_taxonomy:
        print(f"\n-- Taxonomy enrichment ({len(pending_taxonomy)} papers pending) --")
        try:
            _run_taxonomy_enrichment(provider, model, python)
            for url in pending_taxonomy:
                state.mark_done(url, "taxonomy")
            print("  [OK] Taxonomy enrichment complete")
        except Exception as exc:
            print(f"  [FAIL] Taxonomy enrichment failed: {exc}")
            for url in pending_taxonomy:
                state.mark_failed(url, "taxonomy", str(exc)[:2000])

    state.print_summary()


# ── CLI ───────────────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Download UK exam papers and ingest them into the database.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
  # Dry run — see URLs, no downloads
  python -m src.pipeline.pipeline_runner --boards AQA --subjects Physics --dry-run

  # Download AQA Physics A-Level only (no agent processing)
  python -m src.pipeline.pipeline_runner --boards AQA --subjects Physics --levels A-Level --download-only

  # Full pipeline: AQA Physics + Chemistry, 2022-2024
  python -m src.pipeline.pipeline_runner --boards AQA --subjects Physics Chemistry --years 2022 2023 2024

  # AQA + Edexcel Mathematics (mark schemes skipped)
  python -m src.pipeline.pipeline_runner --boards AQA Edexcel --subjects Mathematics --skip-ms

  # Show current pipeline state summary
  python -m src.pipeline.pipeline_runner --status
""",
    )
    p.add_argument("--boards",    nargs="+", default=["AQA"],
                   choices=["AQA", "Edexcel", "OCR", "WJEC"])
    p.add_argument("--subjects",  nargs="+",
                   help="e.g. Physics Chemistry Mathematics Biology")
    p.add_argument("--levels",    nargs="+",
                   help="e.g. 'A-Level' 'GCSE' 'AS-Level'")
    p.add_argument("--years",     nargs="+", type=int,
                   help="e.g. 2022 2023 2024")
    p.add_argument("--catalog",          default=DEFAULT_CATALOG)
    p.add_argument("--downloads-dir",    default=DEFAULT_DOWNLOADS_DIR)
    p.add_argument("--qp-output-root",   default=DEFAULT_QP_OUTPUT)
    p.add_argument("--ms-output-root",   default=DEFAULT_MS_OUTPUT)
    p.add_argument("--state-file",       default=DEFAULT_STATE_FILE)
    p.add_argument("--provider",         default=DEFAULT_PROVIDER,
                   choices=["openai", "gemini"])
    p.add_argument("--model",            default=DEFAULT_MODEL,
                   help="LLM model name (blank = agent default)")
    p.add_argument("--workers",            type=int, default=DEFAULT_WORKERS,
                   help="Parallel agent workers (default 1). "
                        "Keep at 1 to avoid OpenAI rate-limiting on large papers.")
    p.add_argument("--rate-delay",         type=float, default=DEFAULT_RATE_DELAY,
                   help="Seconds between HTTP downloads (default 1.2)")
    p.add_argument("--chunk-size",         type=int, default=DEFAULT_CHUNK_SIZE,
                   help="Pages per LLM call during ingestion (default 5). "
                        "Higher = fewer API calls, more context per call.")
    p.add_argument("--ingestion-timeout",  type=int, default=DEFAULT_INGESTION_TIMEOUT,
                   help="Seconds before aborting a single paper ingestion (default 1800)")
    p.add_argument("--dry-run",          action="store_true",
                   help="Resolve URLs and print; no downloads or processing")
    p.add_argument("--download-only",    action="store_true",
                   help="Download PDFs but skip all agent processing")
    p.add_argument("--skip-ms",          action="store_true",
                   help="Skip mark-scheme download and ingestion")
    p.add_argument("--status",           action="store_true",
                   help="Print pipeline state summary and exit")
    p.add_argument("--reset-not-found",  action="store_true",
                   help="Clear all 'not_found' stage entries so they are retried, then run pipeline")
    p.add_argument("--reset-years",      nargs="+", type=int, metavar="YEAR",
                   help="Clear all stage entries for these years and re-process them. "
                        "e.g. --reset-years 2024")
    return p


def main() -> None:
    args = _build_parser().parse_args()

    if args.status:
        PipelineState(args.state_file).print_summary()
        return

    state = PipelineState(args.state_file)

    if args.reset_not_found:
        n = state.reset_not_found()
        print(f"  Cleared {n} 'not_found' stage entries (will be retried).")

    if args.reset_years:
        n = state.reset_years(args.reset_years)
        print(f"  Cleared {n} stage entries for years {args.reset_years} (will be re-processed).")

    run_pipeline(
        boards=         args.boards,
        subjects=       args.subjects,
        levels=         args.levels,
        years=          args.years,
        catalog_path=   args.catalog,
        downloads_dir=  args.downloads_dir,
        qp_output_root= args.qp_output_root,
        ms_output_root= args.ms_output_root,
        state_file=     args.state_file,
        provider=       args.provider,
        model=          args.model,
        dry_run=        args.dry_run,
        download_only=  args.download_only,
        skip_ms=            args.skip_ms,
        max_workers=        args.workers,
        rate_delay=         args.rate_delay,
        chunk_size=         args.chunk_size,
        ingestion_timeout=  args.ingestion_timeout,
    )


if __name__ == "__main__":
    main()
