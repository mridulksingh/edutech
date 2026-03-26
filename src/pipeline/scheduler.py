from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_PATH = ROOT / "pipeline_scheduler_state.json"
DEFAULT_TIMEZONE = "Europe/London"
STATE_VERSION = "1"
WEEKDAYS = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]
SUPPORTED_BOARDS = ["AQA", "Edexcel", "OCR", "WJEC"]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _isoformat_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _parse_iso_utc(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def _coerce_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo((name or "").strip() or DEFAULT_TIMEZONE)
    except Exception:
        return ZoneInfo(DEFAULT_TIMEZONE)


def _parse_local_time(value: str) -> dt_time:
    hour, minute = [int(part) for part in (value or "00:00").split(":", 1)]
    return dt_time(hour=hour, minute=minute)


def _combine_local(day: date, value: dt_time, tz_name: str) -> datetime:
    return datetime.combine(day, value, tzinfo=_coerce_timezone(tz_name))


def _load_catalog(catalog_path: str) -> Dict[str, Any]:
    path = ROOT / str(catalog_path or "catalog.json")
    return json.loads(path.read_text(encoding="utf-8"))


def get_supported_boards_for_subject_level(subject: str, level: str, catalog_path: str = "catalog.json") -> List[str]:
    catalog = _load_catalog(catalog_path)
    boards_payload = catalog.get("boards", {})
    supported: List[str] = []
    for board in SUPPORTED_BOARDS:
        payload = boards_payload.get(board, {})
        subjects_payload = payload.get("subjects", {})
        if subject in subjects_payload and level in subjects_payload.get(subject, {}):
            supported.append(board)
            continue
        aggregators = payload.get("aggregator_urls", {})
        if subject in aggregators and level in aggregators.get(subject, {}):
            supported.append(board)
    return supported


def build_periodic_subject_schedule_preset(
    *,
    name: str,
    subject: str,
    level: str = "A-Level",
    boards: Optional[List[str]] = None,
    years: Optional[List[int]] = None,
    catalog_path: str = "catalog.json",
    frequency: str = "weekly",
    day_of_week: str = "saturday",
    local_time: str = "05:30",
    timezone: str = DEFAULT_TIMEZONE,
    provider: str = "openai",
    model: str = "",
    include_markschemes: bool = True,
    workers: int = 1,
    rate_delay: float = 3.0,
    chunk_size: int = 5,
    ingestion_timeout: int = 1800,
) -> Dict[str, Any]:
    selected_boards = boards or get_supported_boards_for_subject_level(subject, level, catalog_path)
    return {
        "name": name,
        "boards": selected_boards,
        "subjects": [subject],
        "levels": [level],
        "years": list(years or []),
        "provider": provider,
        "model": model,
        "skip_ms": not include_markschemes,
        "download_only": False,
        "frequency": frequency,
        "start_date": _utcnow().date().isoformat(),
        "local_time": local_time,
        "day_of_week": day_of_week,
        "timezone": timezone,
        "workers": workers,
        "chunk_size": chunk_size,
        "rate_delay": rate_delay,
        "ingestion_timeout": ingestion_timeout,
        "catalog_path": catalog_path,
    }


def build_pipeline_command(schedule: Dict[str, Any], python_executable: str = sys.executable) -> List[str]:
    boards = list(schedule.get("boards") or [])
    if not boards:
        raise ValueError("Schedule must include at least one board")

    cmd: List[str] = [python_executable, "-m", "src.pipeline.pipeline_runner", "--boards", *boards]

    subjects = [str(x).strip() for x in (schedule.get("subjects") or []) if str(x).strip()]
    if subjects:
        cmd += ["--subjects", *subjects]

    levels = [str(x).strip() for x in (schedule.get("levels") or []) if str(x).strip()]
    if levels:
        cmd += ["--levels", *levels]

    years = [int(x) for x in (schedule.get("years") or [])]
    if years:
        cmd += ["--years", *[str(year) for year in years]]

    provider = str(schedule.get("provider") or "openai").strip()
    cmd += ["--provider", provider]

    model = str(schedule.get("model") or "").strip()
    if model:
        cmd += ["--model", model]

    cmd += ["--workers", str(int(schedule.get("workers") or 1))]
    cmd += ["--chunk-size", str(int(schedule.get("chunk_size") or 5))]
    cmd += ["--rate-delay", str(float(schedule.get("rate_delay") or 1.2))]
    cmd += ["--ingestion-timeout", str(int(schedule.get("ingestion_timeout") or 1800))]

    catalog_path = str(schedule.get("catalog_path") or "catalog.json").strip()
    downloads_dir = str(schedule.get("downloads_dir") or "downloads").strip()
    qp_output_root = str(schedule.get("qp_output_root") or "outputs/pdf_question_extraction").strip()
    ms_output_root = str(schedule.get("ms_output_root") or "outputs/pdf_markscheme_extraction").strip()
    state_file = str(schedule.get("state_file") or "pipeline_state.json").strip()

    cmd += ["--catalog", catalog_path]
    cmd += ["--downloads-dir", downloads_dir]
    cmd += ["--qp-output-root", qp_output_root]
    cmd += ["--ms-output-root", ms_output_root]
    cmd += ["--state-file", state_file]

    if bool(schedule.get("skip_ms")):
        cmd.append("--skip-ms")
    if bool(schedule.get("download_only")):
        cmd.append("--download-only")

    return cmd


def compute_next_run_at_utc(schedule: Dict[str, Any], now_utc: Optional[datetime] = None) -> Optional[str]:
    if not bool(schedule.get("enabled", True)):
        return None

    frequency = str(schedule.get("frequency") or "once").strip().lower()
    tz_name = str(schedule.get("timezone") or DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
    local_time = _parse_local_time(str(schedule.get("local_time") or "00:00"))
    now_utc = now_utc or _utcnow()
    now_local = now_utc.astimezone(_coerce_timezone(tz_name))

    if frequency == "once":
        start_date_raw = str(schedule.get("start_date") or "")
        if not start_date_raw:
            return None
        candidate_local = _combine_local(date.fromisoformat(start_date_raw), local_time, tz_name)
        if candidate_local <= now_local:
            return None
        return _isoformat_utc(candidate_local)

    if frequency == "daily":
        candidate_local = now_local.replace(hour=local_time.hour, minute=local_time.minute, second=0, microsecond=0)
        if candidate_local <= now_local:
            candidate_local += timedelta(days=1)
        return _isoformat_utc(candidate_local)

    if frequency == "weekly":
        weekday = str(schedule.get("day_of_week") or "monday").strip().lower()
        target = WEEKDAYS.index(weekday if weekday in WEEKDAYS else "monday")
        candidate_local = now_local.replace(hour=local_time.hour, minute=local_time.minute, second=0, microsecond=0)
        delta_days = (target - candidate_local.weekday()) % 7
        candidate_local += timedelta(days=delta_days)
        if candidate_local <= now_local:
            candidate_local += timedelta(days=7)
        return _isoformat_utc(candidate_local)

    raise ValueError(f"Unsupported frequency: {frequency}")


class PipelineSchedulerService:
    def __init__(self, state_path: Path = DEFAULT_STATE_PATH):
        self._state_path = state_path
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._active_run_id: Optional[str] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._loop_thread = threading.Thread(target=self._run_loop, name="pipeline-scheduler", daemon=True)
        self._loop_thread.start()

    def _load_state(self) -> Dict[str, Any]:
        if self._state_path.exists():
            try:
                payload = json.loads(self._state_path.read_text(encoding="utf-8"))
                if payload.get("version") == STATE_VERSION:
                    payload.setdefault("schedules", [])
                    payload.setdefault("runs", [])
                    return payload
            except Exception:
                pass
        return {"version": STATE_VERSION, "schedules": [], "runs": []}

    def _save_state(self, state: Dict[str, Any]) -> None:
        self._state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")

    def _append_run(self, state: Dict[str, Any], run: Dict[str, Any]) -> None:
        state["runs"].append(run)
        state["runs"] = sorted(state["runs"], key=lambda item: item.get("started_at_utc", ""), reverse=True)[:50]

    def list_schedules(self) -> List[Dict[str, Any]]:
        with self._lock:
            state = self._load_state()
            return list(state["schedules"])

    def list_runs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock:
            state = self._load_state()
            return list(state["runs"])[: max(limit, 1)]

    def get_active_run(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            active_id = self._active_run_id
            if not active_id:
                return None
            state = self._load_state()
            return next((run for run in state["runs"] if run.get("id") == active_id), None)

    def upsert_schedule(self, schedule: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            state = self._load_state()
            now = _utcnow()
            record = dict(schedule)
            record["id"] = str(record.get("id") or uuid4().hex[:12])
            record["name"] = str(record.get("name") or "Pipeline Run").strip()
            record["boards"] = [str(x).strip() for x in (record.get("boards") or []) if str(x).strip()]
            record["subjects"] = [str(x).strip() for x in (record.get("subjects") or []) if str(x).strip()]
            record["levels"] = [str(x).strip() for x in (record.get("levels") or []) if str(x).strip()]
            record["years"] = [int(x) for x in (record.get("years") or [])]
            record["provider"] = str(record.get("provider") or "openai").strip()
            record["model"] = str(record.get("model") or "").strip()
            record["frequency"] = str(record.get("frequency") or "once").strip().lower()
            record["local_time"] = str(record.get("local_time") or "00:00").strip()
            record["day_of_week"] = str(record.get("day_of_week") or "monday").strip().lower()
            record["timezone"] = str(record.get("timezone") or DEFAULT_TIMEZONE).strip() or DEFAULT_TIMEZONE
            record["enabled"] = bool(record.get("enabled", True))
            record["skip_ms"] = bool(record.get("skip_ms", False))
            record["download_only"] = bool(record.get("download_only", False))
            record["workers"] = int(record.get("workers") or 1)
            record["chunk_size"] = int(record.get("chunk_size") or 5)
            record["ingestion_timeout"] = int(record.get("ingestion_timeout") or 1800)
            record["rate_delay"] = float(record.get("rate_delay") or 1.2)
            record["catalog_path"] = str(record.get("catalog_path") or "catalog.json")
            record["downloads_dir"] = str(record.get("downloads_dir") or "downloads")
            record["qp_output_root"] = str(record.get("qp_output_root") or "outputs/pdf_question_extraction")
            record["ms_output_root"] = str(record.get("ms_output_root") or "outputs/pdf_markscheme_extraction")
            record["state_file"] = str(record.get("state_file") or "pipeline_state.json")
            record["start_date"] = str(record.get("start_date") or now.date().isoformat())

            existing = next((item for item in state["schedules"] if item.get("id") == record["id"]), None)
            record["created_at_utc"] = existing.get("created_at_utc") if existing else _isoformat_utc(now)
            record["updated_at_utc"] = _isoformat_utc(now)
            record["last_run_at_utc"] = existing.get("last_run_at_utc") if existing else None
            record["last_result"] = existing.get("last_result") if existing else None
            record["last_error"] = existing.get("last_error") if existing else None
            record["next_run_at_utc"] = compute_next_run_at_utc(record, now)

            state["schedules"] = [item for item in state["schedules"] if item.get("id") != record["id"]]
            state["schedules"].append(record)
            state["schedules"] = sorted(state["schedules"], key=lambda item: (item.get("enabled") is False, item.get("name", "")))
            self._save_state(state)
            return record

    def delete_schedule(self, schedule_id: str) -> None:
        with self._lock:
            state = self._load_state()
            state["schedules"] = [item for item in state["schedules"] if item.get("id") != schedule_id]
            self._save_state(state)

    def set_schedule_enabled(self, schedule_id: str, enabled: bool) -> Optional[Dict[str, Any]]:
        with self._lock:
            state = self._load_state()
            target = next((item for item in state["schedules"] if item.get("id") == schedule_id), None)
            if target is None:
                return None
            target["enabled"] = bool(enabled)
            target["updated_at_utc"] = _isoformat_utc(_utcnow())
            target["next_run_at_utc"] = compute_next_run_at_utc(target)
            self._save_state(state)
            return dict(target)

    def trigger_run_now(self, schedule_id: str) -> Dict[str, Any]:
        with self._lock:
            if self._active_run_id:
                raise RuntimeError("A pipeline run is already active")

            state = self._load_state()
            schedule = next((item for item in state["schedules"] if item.get("id") == schedule_id), None)
            if schedule is None:
                raise ValueError(f"Schedule not found: {schedule_id}")

            run = self._create_run_record(schedule=schedule, trigger="manual")
            self._append_run(state, run)
            self._active_run_id = run["id"]
            self._save_state(state)
            self._start_worker(run["id"])
            return run

    def _create_run_record(self, schedule: Dict[str, Any], trigger: str) -> Dict[str, Any]:
        return {
            "id": uuid4().hex[:12],
            "schedule_id": schedule["id"],
            "schedule_name": schedule["name"],
            "trigger": trigger,
            "status": "running",
            "started_at_utc": _isoformat_utc(_utcnow()),
            "finished_at_utc": None,
            "command": build_pipeline_command(schedule),
            "stdout_tail": "",
            "stderr_tail": "",
            "error": None,
        }

    def _start_worker(self, run_id: str) -> None:
        self._worker_thread = threading.Thread(
            target=self._execute_run,
            args=(run_id,),
            name=f"pipeline-run-{run_id}",
            daemon=True,
        )
        self._worker_thread.start()

    def _execute_run(self, run_id: str) -> None:
        with self._lock:
            state = self._load_state()
            run = next((item for item in state["runs"] if item.get("id") == run_id), None)
            if run is None:
                self._active_run_id = None
                return
            schedule = next((item for item in state["schedules"] if item.get("id") == run.get("schedule_id")), None)
            if schedule is None:
                run["status"] = "failed"
                run["error"] = "Schedule not found"
                run["finished_at_utc"] = _isoformat_utc(_utcnow())
                self._active_run_id = None
                self._save_state(state)
                return
            command = list(run["command"])
            timeout = max(int(schedule.get("ingestion_timeout") or 1800), 60) + 900

        try:
            completed = subprocess.run(
                command,
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            stdout_tail = (completed.stdout or "")[-8000:]
            stderr_tail = (completed.stderr or "")[-8000:]
            success = completed.returncode == 0
            error = None if success else (stderr_tail or stdout_tail or f"Exit code {completed.returncode}")
        except Exception as exc:
            stdout_tail = ""
            stderr_tail = ""
            success = False
            error = str(exc)

        with self._lock:
            state = self._load_state()
            run = next((item for item in state["runs"] if item.get("id") == run_id), None)
            schedule = next((item for item in state["schedules"] if item.get("id") == run.get("schedule_id")), None) if run else None
            now = _utcnow()

            if run is not None:
                run["status"] = "completed" if success else "failed"
                run["stdout_tail"] = stdout_tail
                run["stderr_tail"] = stderr_tail
                run["error"] = error
                run["finished_at_utc"] = _isoformat_utc(now)

            if schedule is not None:
                schedule["last_run_at_utc"] = _isoformat_utc(now)
                schedule["last_result"] = "completed" if success else "failed"
                schedule["last_error"] = error
                if run is not None and run.get("trigger") == "scheduled":
                    if schedule.get("frequency") == "once":
                        schedule["enabled"] = False
                    schedule["next_run_at_utc"] = compute_next_run_at_utc(schedule, now)
                else:
                    if schedule.get("enabled"):
                        schedule["next_run_at_utc"] = compute_next_run_at_utc(schedule, now)
                schedule["updated_at_utc"] = _isoformat_utc(now)

            self._active_run_id = None
            self._save_state(state)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                with self._lock:
                    if self._active_run_id:
                        pass
                    else:
                        state = self._load_state()
                        now = _utcnow()
                        due = [
                            schedule
                            for schedule in state["schedules"]
                            if schedule.get("enabled")
                            and schedule.get("next_run_at_utc")
                            and _parse_iso_utc(schedule["next_run_at_utc"]) <= now
                        ]
                        due.sort(key=lambda item: item.get("next_run_at_utc", ""))
                        if due:
                            schedule = due[0]
                            run = self._create_run_record(schedule=schedule, trigger="scheduled")
                            self._append_run(state, run)
                            self._active_run_id = run["id"]
                            self._save_state(state)
                            self._start_worker(run["id"])
            except Exception:
                pass
            self._stop_event.wait(15)


_service: Optional[PipelineSchedulerService] = None
_service_lock = threading.Lock()


def get_scheduler_service() -> PipelineSchedulerService:
    global _service
    with _service_lock:
        if _service is None:
            _service = PipelineSchedulerService()
        return _service
