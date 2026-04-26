from __future__ import annotations

import json
import re
import shlex
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List

import pandas as pd
import streamlit as st

from src.pipeline.coverage_manifest import build_manifest


ROOT = Path(__file__).resolve().parents[2]
OUTPUTS_DIR = ROOT / "outputs"

PIPELINE_STATE = ROOT / "pipeline_state.json"
PIPELINE_SCHEDULER_STATE = ROOT / "pipeline_scheduler_state.json"
COVERAGE_MANIFEST = ROOT / "coverage_manifest.json"
MANUAL_QUEUE = OUTPUTS_DIR / "manual_queue.json"
BACKLOG_MD = ROOT / "BACKLOG_TICKETS.md"
BACKLOG_STATE = OUTPUTS_DIR / "backlog_state.json"
SPRINT_STATE = OUTPUTS_DIR / "pm_sprint_state.json"
TEST_STATUS = OUTPUTS_DIR / "test_status.json"

DEFAULT_STATUSES = ["Not started", "In progress", "Blocked", "Needs review", "Completed", "Validated"]
ACTIVE_STATUSES = {"In progress", "Blocked", "Needs review"}
DONE_STATUSES = {"Completed", "Validated"}
PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "P4": 4}
STAGE_ORDER = [
    "qp_download",
    "qp_extraction",
    "qp_ingestion",
    "ms_download",
    "ms_extraction",
    "ms_ingestion",
    "taxonomy",
]


@dataclass
class Ticket:
    ticket_id: str
    title: str
    priority: str = "P2"
    owners: str = ""
    status: str = "Not started"
    objective: str = ""
    acceptance_criteria: List[str] = field(default_factory=list)
    scope: List[str] = field(default_factory=list)
    tasks: List[str] = field(default_factory=list)
    notes: str = ""
    validated: bool = False
    source: str = "BACKLOG_TICKETS.md"


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def safe_rerun() -> None:
    rerun = getattr(st, "rerun", None) or getattr(st, "experimental_rerun", None)
    if rerun:
        rerun()


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def load_pipeline_state() -> Dict[str, Any]:
    return read_json(PIPELINE_STATE, {"papers": {}})


def load_coverage_manifest() -> Dict[str, Any]:
    manifest = read_json(COVERAGE_MANIFEST, {})
    if manifest.get("entries"):
        return manifest
    try:
        return build_manifest(
            catalog_path=ROOT / "catalog.json",
            pipeline_state_path=PIPELINE_STATE,
            scheduler_state_path=PIPELINE_SCHEDULER_STATE,
        )
    except Exception as exc:
        return {"entries": [], "summary": {}, "error": repr(exc)}


def read_manual_queue() -> List[Dict[str, Any]]:
    return read_json(MANUAL_QUEUE, [])


def write_manual_queue(queue: List[Dict[str, Any]]) -> None:
    write_json(MANUAL_QUEUE, queue)


def load_sprint_state() -> Dict[str, Any]:
    return read_json(
        SPRINT_STATE,
        {
            "goal": "Consolidate MVP operations and make quality visible.",
            "sprint": "Sprint 3",
            "session_objective": "",
            "success_criteria": [
                "Active trust-and-safety tickets have clear validation gates",
                "Pipeline and test status are visible from one dashboard",
                "Next session has a concrete starting point",
            ],
            "focus_ticket_ids": ["6", "7", "8", "9", "10"],
            "decisions": [],
            "risks": [],
            "updated_utc": now_utc(),
        },
    )


def save_sprint_state(state: Dict[str, Any]) -> None:
    state["updated_utc"] = now_utc()
    write_json(SPRINT_STATE, state)


def normalize_status(status: str | None) -> str:
    raw = (status or "").strip()
    lower = raw.lower()
    if not raw:
        return "Not started"
    if "validated" in lower:
        return "Validated"
    if lower.startswith("complete") or "landed" in lower:
        return "Completed"
    if "progress" in lower or "underway" in lower:
        return "In progress"
    if "blocked" in lower:
        return "Blocked"
    if "review" in lower:
        return "Needs review"
    if "not started" in lower:
        return "Not started"
    return raw


def parse_ticket_heading(line: str) -> tuple[str, str] | None:
    match = re.match(r"^##\s+Ticket\s+(\d+)\s+[\u2014-]\s+(.+?)\s*$", line)
    if not match:
        return None
    return match.group(1), match.group(2).strip()


def parse_metadata(line: str, label: str) -> str | None:
    match = re.match(rf"^\*\*{re.escape(label)}:\*\*\s*(.*?)\s*$", line)
    if not match:
        return None
    return match.group(1).replace("  ", " ").strip()


def parse_backlog_markdown(path: Path) -> List[Ticket]:
    if not path.exists():
        return []

    tickets: List[Ticket] = []
    current: Ticket | None = None
    section: str | None = None

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        heading = parse_ticket_heading(line)
        if heading:
            if current:
                tickets.append(current)
            current = Ticket(ticket_id=heading[0], title=heading[1])
            section = None
            continue

        if not current or not line:
            continue

        priority = parse_metadata(line, "Priority")
        owner = parse_metadata(line, "Owner") or parse_metadata(line, "Owners")
        status = parse_metadata(line, "Status")
        if priority is not None:
            current.priority = priority or current.priority
            continue
        if owner is not None:
            current.owners = owner
            continue
        if status is not None:
            current.status = normalize_status(status)
            current.validated = current.status == "Validated"
            continue

        if line.startswith("### "):
            section = line[4:].strip().lower()
            continue

        if section == "objective" and not line.startswith("- "):
            current.objective = f"{current.objective} {line}".strip()
        elif section == "scope" and line.startswith("- "):
            current.scope.append(line[2:].strip())
        elif section == "tasks" and line.startswith("- "):
            current.tasks.append(line[2:].strip())
        elif section == "acceptance criteria" and line.startswith("- "):
            current.acceptance_criteria.append(line[2:].strip())

    if current:
        tickets.append(current)
    return tickets


def load_ticket_state() -> List[Ticket]:
    parsed = parse_backlog_markdown(BACKLOG_MD)
    saved = read_json(BACKLOG_STATE, [])
    saved_by_id = {str(item.get("ticket_id")): item for item in saved if item.get("ticket_id")}

    merged: List[Ticket] = []
    seen_ids: set[str] = set()
    for ticket in parsed:
        saved_ticket = saved_by_id.get(ticket.ticket_id, {})
        ticket.status = normalize_status(saved_ticket.get("status", ticket.status))
        ticket.notes = saved_ticket.get("notes", ticket.notes)
        ticket.validated = bool(saved_ticket.get("validated", ticket.status == "Validated"))
        if ticket.validated and ticket.status == "Completed":
            ticket.status = "Validated"
        merged.append(ticket)
        seen_ids.add(ticket.ticket_id)

    for item in saved:
        ticket_id = str(item.get("ticket_id", "")).strip()
        if not ticket_id or ticket_id in seen_ids:
            continue
        merged.append(
            Ticket(
                ticket_id=ticket_id,
                title=item.get("title", "Untitled ticket"),
                priority=item.get("priority", "P2"),
                owners=item.get("owners", ""),
                status=normalize_status(item.get("status")),
                objective=item.get("objective", ""),
                acceptance_criteria=item.get("acceptance_criteria", []),
                scope=item.get("scope", []),
                tasks=item.get("tasks", []),
                notes=item.get("notes", ""),
                validated=bool(item.get("validated", False)),
                source=item.get("source", "dashboard"),
            )
        )

    return sorted(merged, key=lambda t: (PRIORITY_ORDER.get(t.priority, 99), int(t.ticket_id) if t.ticket_id.isdigit() else 9999))


def save_ticket_state(tickets: Iterable[Ticket]) -> None:
    payload = [
        {
            "ticket_id": ticket.ticket_id,
            "title": ticket.title,
            "priority": ticket.priority,
            "owners": ticket.owners,
            "status": ticket.status,
            "notes": ticket.notes,
            "validated": ticket.validated,
            "objective": ticket.objective,
            "acceptance_criteria": ticket.acceptance_criteria,
            "scope": ticket.scope,
            "tasks": ticket.tasks,
            "source": ticket.source,
        }
        for ticket in tickets
    ]
    write_json(BACKLOG_STATE, payload)


def ticket_dataframe(tickets: List[Ticket]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "id": t.ticket_id,
                "priority": t.priority,
                "status": t.status,
                "owners": t.owners,
                "title": t.title,
                "validated": t.validated,
                "notes": t.notes,
            }
            for t in tickets
        ]
    )


def pipeline_row_from_entry(url: str, entry: Dict[str, Any]) -> Dict[str, Any]:
    stages = entry.get("stages", {}) or {}
    stage_statuses = {stage: stages.get(stage, {}).get("status", "not_started") for stage in STAGE_ORDER}
    done_count = sum(1 for status in stage_statuses.values() if status == "done")
    failed_count = sum(1 for status in stage_statuses.values() if status in {"failed", "error"})
    not_found_count = sum(1 for status in stage_statuses.values() if status == "not_found")
    active_count = sum(1 for status in stage_statuses.values() if status not in {"done", "not_started", "not_found", None})

    if failed_count:
        overall = "failed"
    elif done_count == len(STAGE_ORDER):
        overall = "done"
    elif active_count or done_count:
        overall = "in_progress"
    elif not_found_count:
        overall = "not_found"
    else:
        overall = "not_started"

    row = {
        "url": url,
        "board": entry.get("board"),
        "subject": entry.get("subject"),
        "level": entry.get("level"),
        "year": entry.get("year"),
        "paper": entry.get("paper"),
        "spec_code": entry.get("spec_code"),
        "doc_type": entry.get("doc_type"),
        "overall": overall,
        "done_stages": done_count,
        "not_found_stages": not_found_count,
        "last_stage_utc": latest_stage_ts(stages.values()),
    }
    row.update(stage_statuses)
    return row


def latest_stage_ts(stages: Iterable[Dict[str, Any]]) -> str:
    timestamps = [stage.get("ts", "") for stage in stages if isinstance(stage, dict) and stage.get("ts")]
    return max(timestamps) if timestamps else ""


def pipeline_dataframe() -> pd.DataFrame:
    papers = load_pipeline_state().get("papers", {})
    rows = [pipeline_row_from_entry(url, entry) for url, entry in papers.items()]
    return pd.DataFrame(rows)


def coverage_dataframe(manifest: Dict[str, Any]) -> pd.DataFrame:
    rows: List[Dict[str, Any]] = []
    for entry in manifest.get("entries", []):
        docs = entry.get("documents", {})
        row = {
            "board": entry.get("board"),
            "subject": entry.get("subject"),
            "level": entry.get("level"),
            "year": entry.get("year"),
            "month": entry.get("month"),
            "paper": entry.get("paper"),
            "tier": entry.get("tier"),
            "spec_code": entry.get("spec_code"),
            "source": entry.get("source"),
        }
        for doc_type in ("qp", "ms"):
            doc = docs.get(doc_type, {})
            row[f"{doc_type}_expected"] = doc.get("expected")
            row[f"{doc_type}_discovered"] = doc.get("discovered")
            row[f"{doc_type}_downloaded"] = doc.get("downloaded")
            row[f"{doc_type}_ingested"] = doc.get("ingested")
            row[f"{doc_type}_reviewed"] = doc.get("reviewed")
            row[f"{doc_type}_approved"] = doc.get("approved")
        rows.append(row)
    return pd.DataFrame(rows)


def status_badge(status: str) -> str:
    labels = {
        "Not started": "Queued",
        "In progress": "Active",
        "Blocked": "Blocked",
        "Needs review": "Review",
        "Completed": "Complete",
        "Validated": "Validated",
    }
    return labels.get(status, status)


def render_metric_row(
    tickets: List[Ticket],
    papers_df: pd.DataFrame,
    manual_queue: List[Dict[str, Any]],
    coverage_manifest: Dict[str, Any],
) -> None:
    active_tickets = sum(1 for ticket in tickets if ticket.status in ACTIVE_STATUSES)
    validated = sum(1 for ticket in tickets if ticket.status == "Validated" or ticket.validated)
    p0_open = sum(1 for ticket in tickets if ticket.priority == "P0" and ticket.status not in DONE_STATUSES)
    papers_done = int((papers_df["overall"] == "done").sum()) if not papers_df.empty else 0
    papers_total = len(papers_df)
    coverage_totals = coverage_manifest.get("summary", {}).get("totals", {})
    qp_ingested = coverage_totals.get("qp_ingested", 0)
    qp_expected = coverage_totals.get("qp_expected", 0)

    cols = st.columns(6)
    cols[0].metric("Active Tickets", active_tickets)
    cols[1].metric("P0 Open", p0_open)
    cols[2].metric("Validated", validated)
    cols[3].metric("Papers Done", f"{papers_done}/{papers_total}")
    cols[4].metric("Manual Queue", len(manual_queue))
    cols[5].metric("Coverage QP Ingested", f"{qp_ingested}/{qp_expected}")


def render_control_room(
    tickets: List[Ticket],
    papers_df: pd.DataFrame,
    sprint: Dict[str, Any],
    coverage_manifest: Dict[str, Any],
) -> None:
    manual_queue = read_manual_queue()
    render_metric_row(tickets, papers_df, manual_queue, coverage_manifest)

    left, right = st.columns([1.2, 1])
    with left:
        st.subheader("Sprint Focus")
        st.markdown(f"**{sprint.get('sprint', 'Current sprint')}**")
        st.write(sprint.get("goal", ""))
        focus_ids = {str(ticket_id) for ticket_id in sprint.get("focus_ticket_ids", [])}
        focus = [ticket for ticket in tickets if ticket.ticket_id in focus_ids]
        if focus:
            st.dataframe(
                ticket_dataframe(focus)[["id", "priority", "status", "owners", "title"]],
                hide_index=True,
                use_container_width=True,
            )
        else:
            st.info("No sprint focus tickets selected.")

    with right:
        st.subheader("Quality Gates")
        test_status = read_json(TEST_STATUS, {})
        if test_status:
            status_label = "Passing" if test_status.get("exit_code") == 0 else "Needs attention"
            st.metric("Last Test Run", status_label)
            st.caption(f"{test_status.get('ts', '')} | exit {test_status.get('exit_code')}")
        else:
            st.metric("Last Test Run", "No record")

        if not papers_df.empty:
            status_counts = papers_df["overall"].value_counts().rename_axis("status").reset_index(name="count")
            st.dataframe(status_counts, hide_index=True, use_container_width=True)

    st.subheader("Risks And Decisions")
    risk_col, decision_col = st.columns(2)
    with risk_col:
        risks = sprint.get("risks", [])
        if risks:
            for risk in risks[-5:]:
                st.write(f"- {risk}")
        else:
            st.info("No active risks recorded.")
    with decision_col:
        decisions = sprint.get("decisions", [])
        if decisions:
            for decision in decisions[-5:]:
                st.write(f"- {decision}")
        else:
            st.info("No decisions recorded.")


def render_sprint_editor(tickets: List[Ticket], sprint: Dict[str, Any]) -> Dict[str, Any]:
    st.subheader("Sprint")
    edited = dict(sprint)

    col_a, col_b = st.columns([1, 2])
    with col_a:
        edited["sprint"] = st.text_input("Sprint", value=edited.get("sprint", "Sprint 3"))
    with col_b:
        edited["goal"] = st.text_input("Goal", value=edited.get("goal", ""))

    edited["session_objective"] = st.text_area(
        "Session Objective",
        value=edited.get("session_objective", ""),
        height=90,
    )

    options = [f"{ticket.ticket_id}: {ticket.title}" for ticket in tickets]
    selected = [
        option for option in options if option.split(":", 1)[0] in {str(item) for item in edited.get("focus_ticket_ids", [])}
    ]
    focus_options = st.multiselect("Focus Tickets", options=options, default=selected)
    edited["focus_ticket_ids"] = [option.split(":", 1)[0] for option in focus_options]

    criteria_text = st.text_area("Success Criteria", value="\n".join(edited.get("success_criteria", [])), height=120)
    edited["success_criteria"] = [line.strip("- ").strip() for line in criteria_text.splitlines() if line.strip()]

    col_risk, col_decision = st.columns(2)
    with col_risk:
        new_risk = st.text_input("Add Risk")
        if st.button("Add Risk", use_container_width=True) and new_risk.strip():
            edited.setdefault("risks", []).append(f"{now_utc()} - {new_risk.strip()}")
            save_sprint_state(edited)
            safe_rerun()
    with col_decision:
        new_decision = st.text_input("Add Decision")
        if st.button("Add Decision", use_container_width=True) and new_decision.strip():
            edited.setdefault("decisions", []).append(f"{now_utc()} - {new_decision.strip()}")
            save_sprint_state(edited)
            safe_rerun()

    if st.button("Save Sprint", type="primary"):
        save_sprint_state(edited)
        st.success("Sprint saved.")
        safe_rerun()

    return edited


def render_ticket_card(ticket: Ticket, tickets: List[Ticket]) -> None:
    with st.container(border=True):
        top = st.columns([0.75, 2.5, 1, 1])
        top[0].markdown(f"**#{ticket.ticket_id}**")
        top[1].markdown(f"**{ticket.title}**")
        top[2].write(ticket.priority)
        top[3].write(status_badge(ticket.status))

        if ticket.objective:
            st.caption(ticket.objective)
        if ticket.owners:
            st.caption(f"Owners: {ticket.owners}")

        action_cols = st.columns([1, 1, 1, 1])
        new_status = action_cols[0].selectbox(
            "Status",
            DEFAULT_STATUSES,
            index=DEFAULT_STATUSES.index(ticket.status) if ticket.status in DEFAULT_STATUSES else 0,
            key=f"status:{ticket.ticket_id}",
            label_visibility="collapsed",
        )
        notes = action_cols[1].text_input(
            "Notes",
            value=ticket.notes,
            key=f"notes:{ticket.ticket_id}",
            label_visibility="collapsed",
        )
        validated = action_cols[2].checkbox(
            "Validated",
            value=ticket.validated or ticket.status == "Validated",
            key=f"validated:{ticket.ticket_id}",
        )
        if action_cols[3].button("Save", key=f"save:{ticket.ticket_id}", use_container_width=True):
            ticket.status = "Validated" if validated else new_status
            ticket.notes = notes
            ticket.validated = validated
            save_ticket_state(tickets)
            safe_rerun()

        if ticket.acceptance_criteria:
            with st.expander("Acceptance Criteria"):
                for item in ticket.acceptance_criteria:
                    st.write(f"- {item}")


def render_backlog(tickets: List[Ticket]) -> None:
    st.subheader("Backlog")

    filter_cols = st.columns([1, 1, 2])
    priority_filter = filter_cols[0].multiselect("Priority", ["P0", "P1", "P2", "P3", "P4"], default=["P0", "P1", "P2"])
    status_filter = filter_cols[1].multiselect("Status", DEFAULT_STATUSES, default=DEFAULT_STATUSES)
    text_filter = filter_cols[2].text_input("Search")

    filtered = [
        ticket
        for ticket in tickets
        if ticket.priority in priority_filter
        and ticket.status in status_filter
        and (not text_filter or text_filter.lower() in f"{ticket.title} {ticket.objective} {ticket.owners}".lower())
    ]

    if not filtered:
        st.info("No tickets match the current filters.")
        return

    counts = Counter(ticket.status for ticket in filtered)
    count_cols = st.columns(len(DEFAULT_STATUSES))
    for col, status in zip(count_cols, DEFAULT_STATUSES):
        col.metric(status, counts.get(status, 0))

    for status in DEFAULT_STATUSES:
        group = [ticket for ticket in filtered if ticket.status == status]
        if not group:
            continue
        st.markdown(f"**{status}**")
        for ticket in group:
            render_ticket_card(ticket, tickets)


def render_papers(papers_df: pd.DataFrame) -> None:
    st.subheader("Paper Pipeline")
    if papers_df.empty:
        st.info("No papers found in pipeline_state.json.")
        return

    cols = st.columns([1, 1, 1, 2])
    board = cols[0].multiselect("Board", sorted(papers_df["board"].dropna().unique().tolist()))
    overall = cols[1].multiselect("Status", sorted(papers_df["overall"].dropna().unique().tolist()))
    only_attention = cols[2].checkbox("Attention", value=False)
    search = cols[3].text_input("Filter")

    filtered = papers_df.copy()
    if board:
        filtered = filtered[filtered["board"].isin(board)]
    if overall:
        filtered = filtered[filtered["overall"].isin(overall)]
    if only_attention:
        filtered = filtered[filtered["overall"].isin(["failed", "not_found", "in_progress"])]
    if search:
        haystack = filtered[["spec_code", "subject", "paper", "url"]].fillna("").astype(str).agg(" ".join, axis=1)
        filtered = filtered[haystack.str.contains(search, case=False, regex=False)]

    summary = filtered["overall"].value_counts().rename_axis("status").reset_index(name="count")
    st.dataframe(summary, hide_index=True, use_container_width=True)

    display_cols = [
        "spec_code",
        "paper",
        "year",
        "board",
        "subject",
        "doc_type",
        "overall",
        "done_stages",
        "not_found_stages",
        "last_stage_utc",
        "url",
    ]
    st.dataframe(
        filtered[display_cols].sort_values(["overall", "spec_code", "year"], na_position="last"),
        hide_index=True,
        use_container_width=True,
    )

    st.subheader("Manual Queue")
    queue = read_manual_queue()
    if filtered.empty:
        st.info("No papers are available to enqueue with the current filters.")
        if queue:
            st.dataframe(pd.DataFrame(queue).sort_values("ts", ascending=False), hide_index=True, use_container_width=True)
        return

    queue_cols = st.columns([2, 1, 1])
    selected_url = queue_cols[0].selectbox(
        "Paper",
        options=filtered["url"].tolist(),
        format_func=lambda url: format_paper_option(filtered, url),
    )
    queue_reason = queue_cols[1].selectbox("Reason", ["resume", "retry", "manual review", "download only"])
    if queue_cols[2].button("Enqueue", type="primary", use_container_width=True):
        row = filtered[filtered["url"] == selected_url].iloc[0].to_dict()
        queue.append(
            {
                "ts": now_utc(),
                "url": selected_url,
                "spec_code": row.get("spec_code"),
                "paper": row.get("paper"),
                "year": row.get("year"),
                "reason": queue_reason,
            }
        )
        write_manual_queue(queue)
        safe_rerun()

    if queue:
        st.dataframe(pd.DataFrame(queue).sort_values("ts", ascending=False), hide_index=True, use_container_width=True)
        if st.button("Clear Queue"):
            write_manual_queue([])
            safe_rerun()
    else:
        st.info("Manual queue is empty.")


def render_coverage(manifest: Dict[str, Any]) -> None:
    st.subheader("Coverage Manifest")
    if manifest.get("error"):
        st.error(f"Coverage manifest unavailable: {manifest['error']}")
        return

    summary = manifest.get("summary", {})
    totals = summary.get("totals", {})
    generated_at = manifest.get("generated_at_utc", "")
    if generated_at:
        st.caption(f"Generated {generated_at}")

    cols = st.columns(6)
    cols[0].metric("Paper Rows", totals.get("paper_rows", 0))
    cols[1].metric("QP Expected", totals.get("qp_expected", 0))
    cols[2].metric("QP Ingested", totals.get("qp_ingested", 0))
    cols[3].metric("MS Expected", totals.get("ms_expected", 0))
    cols[4].metric("MS Ingested", totals.get("ms_ingested", 0))
    cols[5].metric("Scope Gaps", summary.get("coverage_gap_count", 0))

    by_scope = pd.DataFrame(summary.get("by_board_subject_level", []))
    if not by_scope.empty:
        st.dataframe(by_scope, hide_index=True, use_container_width=True)

    df = coverage_dataframe(manifest)
    if df.empty:
        st.info("No coverage manifest entries are available.")
        return

    filters = st.columns([1, 1, 1, 1])
    board = filters[0].multiselect("Board", sorted(df["board"].dropna().unique().tolist()))
    subject = filters[1].multiselect("Subject", sorted(df["subject"].dropna().unique().tolist()))
    only_missing = filters[2].checkbox("Missing or failed", value=False)
    search = filters[3].text_input("Search coverage")

    filtered = df.copy()
    if board:
        filtered = filtered[filtered["board"].isin(board)]
    if subject:
        filtered = filtered[filtered["subject"].isin(subject)]
    if only_missing:
        filtered = filtered[
            (filtered["qp_discovered"] != True)
            | (filtered["ms_discovered"] != True)
            | (filtered["qp_downloaded"].isin(["failed", "not_found"]))
            | (filtered["ms_downloaded"].isin(["failed", "not_found"]))
            | (filtered["qp_ingested"].isin(["failed", "not_started"]))
            | (filtered["ms_ingested"].isin(["failed", "not_started"]))
        ]
    if search:
        haystack = filtered.fillna("").astype(str).agg(" ".join, axis=1)
        filtered = filtered[haystack.str.contains(search, case=False, regex=False)]

    display_cols = [
        "board",
        "subject",
        "level",
        "year",
        "paper",
        "source",
        "qp_expected",
        "qp_discovered",
        "qp_downloaded",
        "qp_ingested",
        "qp_reviewed",
        "qp_approved",
        "ms_expected",
        "ms_discovered",
        "ms_downloaded",
        "ms_ingested",
        "ms_reviewed",
        "ms_approved",
    ]
    st.dataframe(
        filtered[display_cols].sort_values(["board", "subject", "year", "paper"], na_position="last"),
        hide_index=True,
        use_container_width=True,
    )

    gaps = manifest.get("coverage_gaps", [])
    if gaps:
        with st.expander("Scope Gaps"):
            st.dataframe(pd.DataFrame(gaps), hide_index=True, use_container_width=True)


def format_paper_option(df: pd.DataFrame, url: str) -> str:
    matches = df[df["url"] == url]
    if matches.empty:
        return url
    row = matches.iloc[0]
    return f"{row.get('spec_code')} | {row.get('paper')} | {row.get('year')} | {row.get('overall')}"


def run_pytest(command: str) -> Dict[str, Any]:
    try:
        proc = subprocess.run(
            shlex.split(command),
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=900,
        )
        return {
            "ts": now_utc(),
            "command": command,
            "exit_code": proc.returncode,
            "output": f"{proc.stdout}\n{proc.stderr}".strip(),
        }
    except subprocess.TimeoutExpired:
        return {"ts": now_utc(), "command": command, "exit_code": -1, "output": "Timed out after 900 seconds."}
    except Exception as exc:
        return {"ts": now_utc(), "command": command, "exit_code": -2, "output": repr(exc)}


def render_tests() -> None:
    st.subheader("Tests")
    status = read_json(TEST_STATUS, {})
    if status:
        cols = st.columns([1, 1, 3])
        cols[0].metric("Exit Code", status.get("exit_code"))
        cols[1].metric("Result", "Pass" if status.get("exit_code") == 0 else "Fail")
        cols[2].write(status.get("command", ""))
        st.caption(status.get("ts", ""))
        st.text_area("Output", value=status.get("output", ""), height=320)
    else:
        st.info("No prior test run recorded.")

    presets = {
        "Quick": "python -m pytest -q",
        "Regression": "python -m pytest tests/integration -q",
        "Review Semantics": "python -m pytest tests/test_review_semantics.py -q",
        "Scheduler": "python -m pytest tests/test_pipeline_scheduler.py tests/test_scheduler_presets.py -q",
    }
    col_a, col_b = st.columns([1, 3])
    preset = col_a.selectbox("Preset", list(presets))
    command = col_b.text_input("Command", value=presets[preset])
    if st.button("Run Tests", type="primary"):
        with st.spinner("Running tests"):
            result = run_pytest(command)
        write_json(TEST_STATUS, result)
        safe_rerun()


def render_docs() -> None:
    st.subheader("Project Sources")
    docs = [
        ("Roadmap", ROOT / "ROADMAP.md"),
        ("Project Plan", ROOT / "PROJECT_PLAN.md"),
        ("MVP Release Plan", ROOT / "MVP_RELEASE_PLAN.md"),
        ("Coverage Manifest", COVERAGE_MANIFEST),
        ("Backlog Tickets", BACKLOG_MD),
        ("In-Progress Triage", ROOT / "docs" / "in_progress_ticket_triage.md"),
        ("Sprint 2 Plan", ROOT / "SPRINT_2_EXECUTION_PLAN.md"),
        ("Team Context", ROOT / "TEAM_CONTEXT.md"),
        ("Test Strategy", ROOT / "TEST_STRATEGY.md"),
        ("Workflow Boundaries", ROOT / "WORKFLOW_BOUNDARIES.md"),
    ]
    for label, path in docs:
        exists = path.exists()
        cols = st.columns([1, 3])
        cols[0].write(label)
        cols[1].code(str(path.relative_to(ROOT)) if exists else "missing")


def main() -> None:
    st.set_page_config(page_title="EdTech PM Dashboard", layout="wide")
    st.title("EdTech PM Dashboard")

    tickets = load_ticket_state()
    sprint = load_sprint_state()
    papers_df = pipeline_dataframe()
    coverage_manifest = load_coverage_manifest()

    tab_control, tab_sprint, tab_backlog, tab_papers, tab_coverage, tab_tests, tab_docs = st.tabs(
        ["Control Room", "Sprint", "Backlog", "Papers", "Coverage", "Tests", "Docs"]
    )

    with tab_control:
        render_control_room(tickets, papers_df, sprint, coverage_manifest)
    with tab_sprint:
        render_sprint_editor(tickets, sprint)
    with tab_backlog:
        render_backlog(tickets)
    with tab_papers:
        render_papers(papers_df)
    with tab_coverage:
        render_coverage(coverage_manifest)
    with tab_tests:
        render_tests()
    with tab_docs:
        render_docs()


if __name__ == "__main__":
    main()
