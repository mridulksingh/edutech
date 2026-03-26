from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, time as dt_time, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st
from sqlalchemy import func

from src.database.models import Answer, Exam, HITLReview, MarkingScheme, Question
from src.database.session import get_session
from src.pipeline.pipeline_state import STAGES
from src.pipeline.scheduler import (
    DEFAULT_TIMEZONE,
    WEEKDAYS,
    build_periodic_subject_schedule_preset,
    get_scheduler_service,
    get_supported_boards_for_subject_level,
)

BOARD_OPTIONS = ["AQA", "Edexcel", "OCR", "WJEC"]
LEVEL_OPTIONS = ["A-Level", "AS-Level", "GCSE"]
STATE_FILE = Path("pipeline_state.json")


def _parse_csv_tokens(value: str) -> List[str]:
    return [token.strip() for token in (value or "").split(",") if token.strip()]


def _parse_years(value: str) -> List[int]:
    years: List[int] = []
    for token in _parse_csv_tokens(value):
        if token.isdigit():
            years.append(int(token))
    return years


def _read_pipeline_state_rows(state_file: Path = STATE_FILE) -> List[Dict[str, Any]]:
    if not state_file.exists():
        return []
    try:
        payload = json.loads(state_file.read_text(encoding="utf-8"))
    except Exception:
        return []

    rows: List[Dict[str, Any]] = []
    papers = payload.get("papers", {})
    for url, entry in papers.items():
        stages = entry.get("stages", {})
        row: Dict[str, Any] = {
            "url": url,
            "board": entry.get("board"),
            "subject": entry.get("subject"),
            "level": entry.get("level"),
            "year": entry.get("year"),
            "month": entry.get("month"),
            "paper": entry.get("paper"),
            "tier": entry.get("tier"),
            "spec_code": entry.get("spec_code"),
        }
        latest_ts: Optional[str] = None
        last_error: Optional[str] = None
        for stage in STAGES:
            stage_row = stages.get(stage, {})
            row[stage] = stage_row.get("status", "pending")
            if stage == "qp_download":
                row["qp_local_path"] = stage_row.get("local_path")
            if stage == "ms_download":
                row["ms_local_path"] = stage_row.get("local_path")
            ts = stage_row.get("ts")
            if ts and (latest_ts is None or ts > latest_ts):
                latest_ts = ts
            if stage_row.get("status") == "failed" and stage_row.get("error"):
                last_error = stage_row.get("error")
        row["last_updated_utc"] = latest_ts
        row["last_error"] = last_error
        row["question_pipeline_status"] = (
            "done" if row["qp_ingestion"] == "done" else "failed" if row["qp_ingestion"] == "failed" else row["qp_ingestion"]
        )
        row["markscheme_pipeline_status"] = (
            "done" if row["ms_ingestion"] == "done" else "failed" if row["ms_ingestion"] == "failed" else row["ms_ingestion"]
        )
        rows.append(row)
    rows.sort(key=lambda item: (item.get("year") or 0, item.get("board") or "", item.get("subject") or "", item.get("paper") or ""), reverse=True)
    return rows


def _load_exam_rows() -> List[Dict[str, Any]]:
    with get_session() as session:
        exams = session.query(Exam).order_by(Exam.examid.desc()).all()
        rows: List[Dict[str, Any]] = []
        for exam in exams:
            question_count = session.query(func.count(Question.questionid)).filter(Question.examid == exam.examid).scalar() or 0
            answer_count = (
                session.query(func.count(Answer.answerid))
                .join(Question, Answer.questionid == Question.questionid)
                .filter(Question.examid == exam.examid)
                .scalar()
                or 0
            )
            mark_scheme_count = (
                session.query(func.count(MarkingScheme.markingschemeid))
                .join(Question, MarkingScheme.questionid == Question.questionid)
                .filter(Question.examid == exam.examid)
                .scalar()
                or 0
            )
            hitl_total = session.query(func.count(HITLReview.reviewid)).filter(HITLReview.examid == exam.examid).scalar() or 0
            hitl_pending = (
                session.query(func.count(HITLReview.reviewid))
                .filter(HITLReview.examid == exam.examid, HITLReview.status == "pending")
                .scalar()
                or 0
            )
            rows.append(
                {
                    "examid": exam.examid,
                    "examboard": exam.examboard,
                    "subject": exam.subject,
                    "qualificationlevel": exam.qualificationlevel,
                    "tier": exam.tier,
                    "papernumber": exam.papernumber,
                    "exammonth": exam.exammonth,
                    "examyear": exam.examyear,
                    "question_count": int(question_count),
                    "answer_count": int(answer_count),
                    "mark_scheme_count": int(mark_scheme_count),
                    "hitl_total": int(hitl_total),
                    "hitl_pending": int(hitl_pending),
                    "markscheme_ingested": bool(answer_count or mark_scheme_count),
                }
            )
        return rows


def _load_hitl_rows(limit: int = 200) -> List[Dict[str, Any]]:
    with get_session() as session:
        rows = (
            session.query(HITLReview)
            .filter(HITLReview.status == "pending")
            .order_by(HITLReview.reviewid.desc())
            .limit(limit)
            .all()
        )
        return [
            {
                "reviewid": row.reviewid,
                "examid": row.examid,
                "questionid": row.questionid,
                "reviewtype": row.reviewtype,
                "status": row.status,
                "reason": row.reason,
                "sourcepdf": row.sourcepdf,
                "pagefrom": row.pagefrom,
                "pageto": row.pageto,
            }
            for row in rows
        ]


def _format_timestamp(value: Optional[str]) -> str:
    if not value:
        return "—"
    try:
        dt = datetime.fromisoformat(value)
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except Exception:
        return value


def _render_overview(exam_rows: List[Dict[str, Any]], pipeline_rows: List[Dict[str, Any]], hitl_rows: List[Dict[str, Any]]) -> None:
    total_exams = len(exam_rows)
    question_ready = sum(1 for row in exam_rows if row["question_count"] > 0)
    markscheme_ready = sum(1 for row in exam_rows if row["markscheme_ingested"])
    total_pipeline = len(pipeline_rows)
    qp_done = sum(1 for row in pipeline_rows if row["qp_ingestion"] == "done")
    ms_done = sum(1 for row in pipeline_rows if row["ms_ingestion"] == "done")
    failed_papers = sum(1 for row in pipeline_rows if any(row[stage] == "failed" for stage in STAGES))
    pending_hitl = len(hitl_rows)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Tracked Papers", total_pipeline)
    c2.metric("Question Papers Ingested", qp_done)
    c3.metric("Mark Schemes Ingested", ms_done)
    c4.metric("Pending HITL Concerns", pending_hitl)

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Ingested Exams", total_exams)
    c6.metric("Exams With Questions", question_ready)
    c7.metric("Exams With Mark Schemes", markscheme_ready)
    c8.metric("Papers With Failures", failed_papers)

    if pipeline_rows:
        stage_rows = []
        for stage in STAGES:
            counts = Counter(row.get(stage, "pending") for row in pipeline_rows)
            stage_rows.append(
                {
                    "stage": stage,
                    "done": counts.get("done", 0),
                    "failed": counts.get("failed", 0),
                    "not_found": counts.get("not_found", 0),
                    "pending": counts.get("pending", 0),
                }
            )
        st.markdown("#### Stage Summary")
        st.dataframe(pd.DataFrame(stage_rows), use_container_width=True, hide_index=True)


def _render_papers(exam_rows: List[Dict[str, Any]], pipeline_rows: List[Dict[str, Any]]) -> None:
    st.markdown("#### Ingested Exams")
    if exam_rows:
        st.dataframe(pd.DataFrame(exam_rows), use_container_width=True, hide_index=True)
    else:
        st.info("No ingested exams found in the database yet.")

    st.markdown("#### Pipeline State")
    if pipeline_rows:
        board_filter = st.selectbox(
            "Board Filter",
            ["All"] + sorted({str(row["board"]) for row in pipeline_rows if row.get("board")}),
            key="ops_board_filter",
        )
        subject_filter = st.selectbox(
            "Subject Filter",
            ["All"] + sorted({str(row["subject"]) for row in pipeline_rows if row.get("subject")}),
            key="ops_subject_filter",
        )
        filtered = [
            row
            for row in pipeline_rows
            if (board_filter == "All" or row.get("board") == board_filter)
            and (subject_filter == "All" or row.get("subject") == subject_filter)
        ]
        display_rows = [
            {
                "board": row.get("board"),
                "subject": row.get("subject"),
                "level": row.get("level"),
                "year": row.get("year"),
                "paper": row.get("paper"),
                "qp_download": row.get("qp_download"),
                "qp_ingestion": row.get("qp_ingestion"),
                "ms_download": row.get("ms_download"),
                "ms_ingestion": row.get("ms_ingestion"),
                "taxonomy": row.get("taxonomy"),
                "last_updated_utc": _format_timestamp(row.get("last_updated_utc")),
                "last_error": row.get("last_error") or "",
            }
            for row in filtered
        ]
        st.dataframe(pd.DataFrame(display_rows), use_container_width=True, hide_index=True)
    else:
        st.info("No pipeline state file found yet.")


def _render_hitl(hitl_rows: List[Dict[str, Any]]) -> None:
    if not hitl_rows:
        st.success("No pending HITL concerns.")
        return

    st.markdown("#### Pending HITL Review Items")
    counts = Counter(row["reviewtype"] for row in hitl_rows)
    top_counts = pd.DataFrame(
        [{"reviewtype": reviewtype, "count": count} for reviewtype, count in counts.most_common()],
    )
    c1, c2 = st.columns([1, 2])
    with c1:
        st.dataframe(top_counts, use_container_width=True, hide_index=True)
    with c2:
        st.dataframe(pd.DataFrame(hitl_rows), use_container_width=True, hide_index=True)


def _render_schedule_presets() -> None:
    scheduler = get_scheduler_service()
    st.markdown("#### Quick Presets")

    physics_boards = [
        board
        for board in get_supported_boards_for_subject_level("Physics", "A-Level")
        if board in {"AQA", "Edexcel"}
    ]
    economics_boards = [
        board
        for board in get_supported_boards_for_subject_level("Economics", "A-Level")
        if board in {"AQA", "Edexcel"}
    ]

    c1, c2 = st.columns(2)
    if c1.button("Create A-Level Physics Periodic Schedule", use_container_width=True):
        preset = build_periodic_subject_schedule_preset(
            name="A-Level Physics Periodic",
            subject="Physics",
            level="A-Level",
            boards=physics_boards,
            day_of_week="saturday",
            local_time="05:30",
            rate_delay=3.0,
            workers=1,
            include_markschemes=True,
        )
        saved = scheduler.upsert_schedule(preset)
        st.success(f"Saved schedule '{saved['name']}' for boards: {', '.join(saved['boards'])}")
        st.rerun()

    if c2.button("Create A-Level Economics Periodic Schedule", use_container_width=True):
        preset = build_periodic_subject_schedule_preset(
            name="A-Level Economics Periodic",
            subject="Economics",
            level="A-Level",
            boards=economics_boards,
            day_of_week="sunday",
            local_time="05:30",
            rate_delay=3.0,
            workers=1,
            include_markschemes=True,
        )
        saved = scheduler.upsert_schedule(preset)
        st.success(f"Saved schedule '{saved['name']}' for boards: {', '.join(saved['boards'])}")
        st.rerun()

    st.caption(
        "Presets reuse the existing pipeline scheduler with conservative defaults: periodic weekly runs, workers=1, and rate_delay=3.0s to reduce download pressure."
    )


def _render_schedule_form() -> None:
    scheduler = get_scheduler_service()
    _render_schedule_presets()
    st.markdown("#### Create Schedule")
    with st.form("pipeline_schedule_form"):
        name = st.text_input("Schedule Name", value="AQA Physics Daily")
        boards = st.multiselect("Boards", BOARD_OPTIONS, default=["AQA"])
        subjects_text = st.text_input("Subjects (comma-separated)", value="Physics")
        levels = st.multiselect("Levels", LEVEL_OPTIONS, default=["A-Level"])
        years_text = st.text_input("Years (comma-separated)", value=str(datetime.now().year - 1))
        include_markschemes = st.checkbox("Include Mark Schemes", value=True)
        download_only = st.checkbox("Download Only", value=False)

        frequency = st.selectbox("Frequency", ["once", "daily", "weekly"])
        start_date = st.date_input("Start Date", value=date.today())
        local_time = st.time_input("Run Time", value=dt_time(hour=7, minute=0), step=300)
        day_of_week = st.selectbox("Day Of Week", WEEKDAYS, index=0 if datetime.now().weekday() == 0 else datetime.now().weekday())

        provider = st.selectbox("Provider", ["openai", "gemini"], index=0)
        model = st.text_input("Model Override", value="")
        workers = st.number_input("Workers", min_value=1, max_value=8, value=1, step=1)
        chunk_size = st.number_input("Chunk Size", min_value=1, max_value=20, value=5, step=1)
        rate_delay = st.number_input("Rate Delay (seconds)", min_value=0.0, max_value=30.0, value=1.2, step=0.1)
        ingestion_timeout = st.number_input("Ingestion Timeout (seconds)", min_value=60, max_value=14400, value=1800, step=60)
        submitted = st.form_submit_button("Save Schedule", type="primary")

    if submitted:
        schedule = {
            "name": name,
            "boards": boards,
            "subjects": _parse_csv_tokens(subjects_text),
            "levels": levels,
            "years": _parse_years(years_text),
            "provider": provider,
            "model": model,
            "skip_ms": not include_markschemes,
            "download_only": download_only,
            "frequency": frequency,
            "start_date": start_date.isoformat(),
            "local_time": local_time.strftime("%H:%M"),
            "day_of_week": day_of_week,
            "timezone": DEFAULT_TIMEZONE,
            "workers": int(workers),
            "chunk_size": int(chunk_size),
            "rate_delay": float(rate_delay),
            "ingestion_timeout": int(ingestion_timeout),
        }
        saved = scheduler.upsert_schedule(schedule)
        if frequency == "once" and not saved.get("next_run_at_utc"):
            st.error("The one-time schedule is already in the past. Pick a future date/time.")
        else:
            st.success(f"Saved schedule '{saved['name']}' for {_format_timestamp(saved.get('next_run_at_utc'))}.")
            st.rerun()


def _render_scheduler() -> None:
    scheduler = get_scheduler_service()
    active_run = scheduler.get_active_run()
    if active_run:
        st.info(
            f"Active run: {active_run['schedule_name']} · started {_format_timestamp(active_run.get('started_at_utc'))}"
        )

    schedules = scheduler.list_schedules()
    if schedules:
        st.markdown("#### Saved Schedules")
        for schedule in schedules:
            title = f"{schedule['name']} · {schedule['frequency']} · next {_format_timestamp(schedule.get('next_run_at_utc'))}"
            with st.expander(title, expanded=False):
                cols = st.columns([1, 1, 1, 1])
                if cols[0].button("Run Now", key=f"run_now_{schedule['id']}", use_container_width=True):
                    try:
                        scheduler.trigger_run_now(schedule["id"])
                        st.success("Pipeline run started.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
                if cols[1].button(
                    "Disable" if schedule.get("enabled") else "Enable",
                    key=f"toggle_schedule_{schedule['id']}",
                    use_container_width=True,
                ):
                    scheduler.set_schedule_enabled(schedule["id"], not bool(schedule.get("enabled")))
                    st.rerun()
                if cols[2].button("Delete", key=f"delete_schedule_{schedule['id']}", use_container_width=True):
                    scheduler.delete_schedule(schedule["id"])
                    st.rerun()
                cols[3].write("Enabled" if schedule.get("enabled") else "Paused")
                st.json(
                    {
                        "boards": schedule.get("boards"),
                        "subjects": schedule.get("subjects"),
                        "levels": schedule.get("levels"),
                        "years": schedule.get("years"),
                        "provider": schedule.get("provider"),
                        "skip_ms": schedule.get("skip_ms"),
                        "download_only": schedule.get("download_only"),
                        "last_result": schedule.get("last_result"),
                        "last_error": schedule.get("last_error"),
                    }
                )
    else:
        st.info("No schedules saved yet.")

    _render_schedule_form()

    recent_runs = scheduler.list_runs(limit=10)
    st.markdown("#### Recent Runs")
    if recent_runs:
        for run in recent_runs:
            with st.expander(
                f"{run['schedule_name']} · {run['status']} · {_format_timestamp(run.get('started_at_utc'))}",
                expanded=False,
            ):
                st.write(
                    {
                        "trigger": run.get("trigger"),
                        "started_at_utc": _format_timestamp(run.get("started_at_utc")),
                        "finished_at_utc": _format_timestamp(run.get("finished_at_utc")),
                        "error": run.get("error"),
                    }
                )
                if run.get("stdout_tail"):
                    st.code(run["stdout_tail"], language="text")
                if run.get("stderr_tail"):
                    st.code(run["stderr_tail"], language="text")
    else:
        st.caption("No recent runs yet.")


def render_operations_dashboard() -> None:
    exam_rows = _load_exam_rows()
    pipeline_rows = _read_pipeline_state_rows()
    hitl_rows = _load_hitl_rows()

    st.markdown("## Operations Dashboard")
    if st.button("Refresh Dashboard", key="ops_refresh_dashboard"):
        st.rerun()

    tabs = st.tabs(["Overview", "Papers", "HITL Concerns", "Scheduler"])
    with tabs[0]:
        _render_overview(exam_rows, pipeline_rows, hitl_rows)
    with tabs[1]:
        _render_papers(exam_rows, pipeline_rows)
    with tabs[2]:
        _render_hitl(hitl_rows)
    with tabs[3]:
        _render_scheduler()
