"""
pipeline_state.py
Thread-safe persistent state for the download/extract/ingest pipeline.

State is stored in a JSON file (default: pipeline_state.json).
A threading.Lock protects all reads/writes so multiple worker threads
within the same process can safely update state concurrently.

Structure of pipeline_state.json
---------------------------------
{
  "version": "2",
  "papers": {
    "<qp_url>": {
      "board": "AQA",
      "subject": "Physics",
      "level": "A-Level",
      "year": 2022,
      "month": "june",
      "paper": "1",
      "tier": null,
      "spec_code": "7408/1",
      "doc_type": "QP",
      "stages": {
        "qp_download":   {"status": "done",   "ts": "…ISO…", "local_path": "…", "hash": "…"},
        "qp_extraction": {"status": "done",   "ts": "…ISO…"},
        "qp_ingestion":  {"status": "done",   "ts": "…ISO…"},
        "ms_download":   {"status": "done",   "ts": "…ISO…", "local_path": "…", "hash": "…"},
        "ms_extraction": {"status": "done",   "ts": "…ISO…"},
        "ms_ingestion":  {"status": "done",   "ts": "…ISO…"},
        "taxonomy":      {"status": "done",   "ts": "…ISO…"}
      }
    }
  }
}

Possible stage status values
------------------------------
  pending    — not yet attempted
  done       — completed successfully
  failed     — last attempt raised an error (stored in "error" key)
  not_found  — HTTP 404 / file not available (skip silently on re-runs)
  skipped    — already done in a prior run (same as done for pipeline logic)
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

_VERSION = "2"

STAGES = [
    "qp_download",
    "qp_extraction",
    "qp_ingestion",
    "ms_download",
    "ms_extraction",
    "ms_ingestion",
    "taxonomy",
]

# Statuses that mean "do not re-run this stage"
DONE_STATUSES = {"done", "skipped", "not_found"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class PipelineState:
    """
    Thread-safe wrapper around pipeline_state.json.

    All public methods acquire the internal lock, re-read from disk if
    stale, update the in-memory dict, then flush to disk.
    """

    def __init__(self, path: str = "pipeline_state.json"):
        self._path  = Path(path)
        self._lock  = threading.Lock()
        self._data  = self._load()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _load(self) -> Dict[str, Any]:
        if self._path.exists():
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                # Migrate from version 1
                if data.get("version") != _VERSION:
                    data = self._migrate(data)
                return data
            except (json.JSONDecodeError, KeyError):
                pass
        return {"version": _VERSION, "papers": {}}

    def _migrate(self, old: Dict) -> Dict:
        """Upgrade older state files to current format."""
        new: Dict[str, Any] = {"version": _VERSION, "papers": {}}
        for url, entry in old.get("papers", {}).items():
            stages = entry.get("stages", {})
            # v1 used "download"/"extraction"/"ingestion" — remap
            new_stages: Dict[str, Any] = {}
            for old_key, new_key in [
                ("download",   "qp_download"),
                ("extraction", "qp_extraction"),
                ("ingestion",  "qp_ingestion"),
            ]:
                if old_key in stages:
                    new_stages[new_key] = stages[old_key]
            entry["stages"] = new_stages
            new["papers"][url] = entry
        return new

    def _save(self) -> None:
        self._path.write_text(
            json.dumps(self._data, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _reload_from_disk(self) -> None:
        """Re-read from disk to pick up changes from other processes."""
        if self._path.exists():
            try:
                fresh = json.loads(self._path.read_text(encoding="utf-8"))
                if fresh.get("version") == _VERSION:
                    self._data = fresh
            except (json.JSONDecodeError, KeyError):
                pass

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def register_spec(self, url: str, spec_meta: Dict[str, Any]) -> None:
        """
        Record the spec metadata for a paper URL (idempotent).
        spec_meta should contain: board, subject, level, year, month,
                                  paper, tier, spec_code, doc_type.
        """
        with self._lock:
            self._reload_from_disk()
            if url not in self._data["papers"]:
                self._data["papers"][url] = {
                    **spec_meta,
                    "stages": {},
                }
            self._save()

    def get_stage(self, url: str, stage: str) -> Optional[Dict[str, Any]]:
        """Return the stage dict for a paper, or None if not recorded."""
        with self._lock:
            self._reload_from_disk()
            return (
                self._data["papers"]
                .get(url, {})
                .get("stages", {})
                .get(stage)
            )

    def is_done(self, url: str, stage: str) -> bool:
        """Return True if the stage has a done-equivalent status."""
        entry = self.get_stage(url, stage)
        if not entry:
            return False
        return entry.get("status") in DONE_STATUSES

    def set_stage(self, url: str, stage: str, **kwargs: Any) -> None:
        """
        Record the outcome of a stage.
        kwargs: status (required), plus any extra fields (local_path, hash, error, …)
        """
        with self._lock:
            self._reload_from_disk()
            paper = self._data["papers"].setdefault(url, {"stages": {}})
            paper.setdefault("stages", {})[stage] = {
                "ts": _now(),
                **kwargs,
            }
            self._save()

    def mark_done(self, url: str, stage: str, **extras: Any) -> None:
        self.set_stage(url, stage, status="done", **extras)

    def mark_failed(self, url: str, stage: str, error: str) -> None:
        self.set_stage(url, stage, status="failed", error=error)

    def mark_not_found(self, url: str, stage: str) -> None:
        self.set_stage(url, stage, status="not_found")

    def get_local_path(self, url: str, stage: str) -> Optional[str]:
        """Return the local_path stored in a download stage, or None."""
        entry = self.get_stage(url, stage)
        if entry:
            return entry.get("local_path")
        return None

    def all_paper_urls(self) -> List[str]:
        with self._lock:
            return list(self._data["papers"].keys())

    def reset_not_found(self, stages: Optional[List[str]] = None) -> int:
        """
        Clear all `not_found` stage entries so they are retried on the next run.
        If `stages` is provided, only clear those stage names.
        Returns the number of entries cleared.
        """
        cleared = 0
        target_stages = set(stages) if stages else set(STAGES)
        with self._lock:
            self._reload_from_disk()
            for _url, entry in self._data["papers"].items():
                for stage, data in list(entry.get("stages", {}).items()):
                    if stage in target_stages and data.get("status") == "not_found":
                        del entry["stages"][stage]
                        cleared += 1
            if cleared:
                self._save()
        return cleared

    def reset_years(self, years: List[int], stages: Optional[List[str]] = None) -> int:
        """
        Clear all stage entries for papers matching the given years.
        Useful for retrying a whole year after fixing URL patterns.
        Returns the number of stage entries cleared.
        """
        cleared = 0
        target_stages = set(stages) if stages else set(STAGES)
        with self._lock:
            self._reload_from_disk()
            for _url, entry in self._data["papers"].items():
                if entry.get("year") in years:
                    for stage in list(entry.get("stages", {}).keys()):
                        if stage in target_stages:
                            del entry["stages"][stage]
                            cleared += 1
            if cleared:
                self._save()
        return cleared

    def summary(self) -> Dict[str, int]:
        """Return counts of papers at each stage."""
        counts: Dict[str, int] = {s: 0 for s in STAGES}
        with self._lock:
            for _url, entry in self._data["papers"].items():
                stages = entry.get("stages", {})
                for stage in STAGES:
                    if stages.get(stage, {}).get("status") in DONE_STATUSES:
                        counts[stage] += 1
        return counts

    def print_summary(self) -> None:
        s = self.summary()
        total = len(self._data["papers"])
        sep = "-" * 50
        print(f"\n{sep}")
        print(f"  Pipeline state -- {total} papers tracked")
        print(sep)
        for stage in STAGES:
            print(f"  {stage:<20} {s[stage]:>4} done")
        print(f"{sep}\n")
