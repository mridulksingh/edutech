from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

import pandas as pd
import streamlit as st
from sqlalchemy import and_
from sqlalchemy.orm import joinedload

# Ensure project root is on sys.path so `src` package imports resolve
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.database.models import Answer, Exam, HITLReview, MarkingScheme, Question, Tag
from src.database.models import QuestionImage, QuestionTable, TableRow
from src.database.session import get_session
from src.utils.feedback_framework_client import FeedbackFrameworkClient
from src.utils.review_semantics import build_resolveddata, derive_display_status

st.set_page_config(page_title="HITL Review Console", layout="wide")


@st.cache_resource
def _feedback_client() -> FeedbackFrameworkClient:
    return FeedbackFrameworkClient()


def _to_jsonable(value: Any) -> Any:
    if isinstance(value, (dict, list, str, int, float, bool)) or value is None:
        return value
    try:
        return json.loads(value)
    except Exception:
        return str(value)


def _answer_id_from_hitl(row: HITLReview) -> Optional[int]:
    payload = row.proposeddata
    if isinstance(payload, dict):
        answer_id = payload.get("answer_id")
        if isinstance(answer_id, int):
            return answer_id
    return None


def _load_exam_filter_options() -> Dict[str, List[Any]]:
    with get_session() as session:
        exams = session.query(Exam).all()

    def _vals(attr: str) -> List[Any]:
        return sorted({getattr(e, attr) for e in exams if getattr(e, attr) is not None})

    return {
        "examboard": _vals("examboard"),
        "subject": _vals("subject"),
        "qualificationlevel": _vals("qualificationlevel"),
        "tier": _vals("tier"),
        "papernumber": _vals("papernumber"),
        "exammonth": _vals("exammonth"),
        "examyear": _vals("examyear"),
    }


def _load_filtered_questions(
    examboard: Optional[str],
    subject: Optional[str],
    qualificationlevel: Optional[str],
    tier: Optional[str],
    papernumber: Optional[str],
    exammonth: Optional[str],
    examyear: Optional[int],
    text_search: str,
    doc_type: str,
) -> List[Question]:
    filters = []
    if examboard:
        filters.append(Exam.examboard == examboard)
    if subject:
        filters.append(Exam.subject == subject)
    if qualificationlevel:
        filters.append(Exam.qualificationlevel == qualificationlevel)
    if tier:
        filters.append(Exam.tier == tier)
    if papernumber:
        filters.append(Exam.papernumber == papernumber)
    if exammonth:
        filters.append(Exam.exammonth == exammonth)
    if examyear:
        filters.append(Exam.examyear == examyear)

    with get_session() as session:
        q = (
            session.query(Question)
            .join(Exam, Question.examid == Exam.examid)
            .options(
                joinedload(Question.answers),
                joinedload(Question.tags),
                joinedload(Question.images),
                joinedload(Question.tables).joinedload(QuestionTable.rows),
                joinedload(Question.markingscheme).joinedload(MarkingScheme.levels),
            )
        )
        if filters:
            q = q.filter(and_(*filters))
        if doc_type == "question_paper":
            q = q.filter(~Question.answers.any(), Question.markingscheme == None)  # noqa: E711
        elif doc_type == "mark_scheme":
            q = q.filter((Question.answers.any()) | (Question.markingscheme != None))  # noqa: E711
        if text_search.strip():
            q = q.filter(Question.questiontext.ilike(f"%{text_search.strip()}%"))
        return q.order_by(Question.examid.asc(), Question.questionnumber.asc(), Question.subquestionnumber.asc()).all()


def _load_hitl_reviews(
    exam_id: Optional[int],
    question_id: Optional[int],
    status_filter: Optional[str],
) -> List[HITLReview]:
    with get_session() as session:
        q = session.query(HITLReview)
        if exam_id is not None:
            q = q.filter(HITLReview.examid == exam_id)
        if question_id is not None:
            q = q.filter(HITLReview.questionid == question_id)
        if status_filter:
            q = q.filter(HITLReview.status == status_filter)
        return q.order_by(HITLReview.reviewid.desc()).all()


def _save_hitl_feedback(
    exam_id: int,
    question_id: int,
    feedback_type: str,
    feedback_text: str,
    answer_id: Optional[int],
) -> int:
    payload = {
        "feedback_text": feedback_text,
        "answer_id": answer_id,
        "timestamp_utc": datetime.utcnow().isoformat(),
    }
    with get_session() as session:
        row = HITLReview(
            examid=exam_id,
            questionid=question_id,
            sourcepdf=None,
            pagefrom=None,
            pageto=None,
            reviewtype=feedback_type,
            status="pending",
            reason="User feedback from HITL UI",
            proposeddata=payload,
            resolveddata=None,
        )
        session.add(row)
        session.flush()
        return row.reviewid


def _update_hitl_status(
    review_id: int,
    new_status: str,
    resolution_note: str,
    *,
    action: Optional[str] = None,
    resolution_outcome: Optional[str] = None,
) -> None:
    with get_session() as session:
        row = session.query(HITLReview).filter(HITLReview.reviewid == review_id).one_or_none()
        if row is None:
            raise ValueError(f"HITL review {review_id} not found")
        row.status = new_status
        row.resolveddata = build_resolveddata(
            action=action or ("escalate" if new_status == "pending" else "approve"),
            resolution_outcome=resolution_outcome,
            resolution_note=resolution_note,
        )
        session.add(row)


def _update_question_text(question_id: int, new_text: str) -> None:
    with get_session() as session:
        row = session.query(Question).filter(Question.questionid == question_id).one_or_none()
        if row is None:
            raise ValueError(f"Question {question_id} not found")
        row.questiontext = new_text
        session.add(row)


def _update_answer_text(answer_id: int, new_text: str, new_extra_info: str) -> None:
    with get_session() as session:
        row = session.query(Answer).filter(Answer.answerid == answer_id).one_or_none()
        if row is None:
            raise ValueError(f"Answer {answer_id} not found")
        row.answertext = new_text
        row.extrainformation = new_extra_info
        session.add(row)


def _update_question_meta(question_id: int, subquestion_value: Optional[int], marks_value: int, tags_csv: str) -> None:
    with get_session() as session:
        row = session.query(Question).filter(Question.questionid == question_id).one_or_none()
        if row is None:
            raise ValueError(f"Question {question_id} not found")

        row.subquestionnumber = subquestion_value
        row.marks = marks_value

        tag_names = [t.strip() for t in tags_csv.split(",") if t.strip()]
        tags: List[Tag] = []
        for tag_name in tag_names:
            tag = session.query(Tag).filter(Tag.name == tag_name).one_or_none()
            if tag is None:
                tag = Tag(name=tag_name)
                session.add(tag)
                session.flush()
            tags.append(tag)
        row.tags = tags
        session.add(row)


def _remove_question_image(image_id: int) -> None:
    with get_session() as session:
        row = session.query(QuestionImage).filter(QuestionImage.imageid == image_id).one_or_none()
        if row is None:
            raise ValueError(f"QuestionImage {image_id} not found")
        session.delete(row)


def _table_rows_for_display(table: QuestionTable) -> List[List[str]]:
    rows: List[List[str]] = []
    for r in sorted(table.rows, key=lambda x: x.rowid):
        payload = r.rowdata
        if isinstance(payload, dict) and isinstance(payload.get("cells"), list):
            rows.append([str(cell) for cell in payload["cells"]])
        elif isinstance(payload, list):
            rows.append([str(cell) for cell in payload])
        else:
            rows.append([str(payload)])
    return rows


def _rows_to_dataframe(rows: List[List[str]]) -> pd.DataFrame:
    width = max((len(r) for r in rows), default=1)
    columns = [f"col_{i + 1}" for i in range(width)]
    normalized: List[List[str]] = []
    for row in rows:
        padded = list(row) + [""] * max(0, width - len(row))
        normalized.append(padded[:width])
    return pd.DataFrame(normalized, columns=columns)


def _dataframe_to_rows(df: pd.DataFrame) -> List[List[str]]:
    rows: List[List[str]] = []
    for record in df.fillna("").astype(str).to_dict(orient="records"):
        values = [v for v in record.values()]
        while values and values[-1] == "":
            values.pop()
        if values:
            rows.append(values)
    return rows


def _update_question_table_rows(table_id: int, rows_payload: List[List[str]]) -> None:
    with get_session() as session:
        table = session.query(QuestionTable).filter(QuestionTable.tableid == table_id).one_or_none()
        if table is None:
            raise ValueError(f"QuestionTable {table_id} not found")
        existing = session.query(TableRow).filter(TableRow.tableid == table_id).all()
        for r in existing:
            session.delete(r)
        for row in rows_payload:
            session.add(TableRow(tableid=table_id, rowdata={"cells": row}))


def _remove_question_table(table_id: int) -> None:
    with get_session() as session:
        table = session.query(QuestionTable).filter(QuestionTable.tableid == table_id).one_or_none()
        if table is None:
            raise ValueError(f"QuestionTable {table_id} not found")
        existing = session.query(TableRow).filter(TableRow.tableid == table_id).all()
        for r in existing:
            session.delete(r)
        session.delete(table)


def _open_pdf(path_value: str) -> Tuple[bool, str]:
    if not path_value.strip():
        return False, "Path is empty."
    p = Path(path_value.strip())
    if not p.exists():
        return False, f"Path does not exist: {p}"
    try:
        if os.name == "nt":
            os.startfile(str(p))  # type: ignore[attr-defined]
        else:
            import webbrowser

            webbrowser.open(p.as_uri())
        return True, f"Opened {p}"
    except Exception as exc:
        return False, f"Failed to open PDF: {exc}"


def _subq_suffix(value: Optional[int]) -> str:
    if value is None:
        return ""
    if value <= 0:
        return ""
    return chr(96 + value)


def _group_questions(questions: List[Question]) -> Dict[Tuple[int, int], List[Question]]:
    groups: Dict[Tuple[int, int], List[Question]] = {}
    for q in questions:
        if q.questionnumber is None:
            continue
        key = (q.examid, q.questionnumber)
        groups.setdefault(key, []).append(q)
    for key, members in groups.items():
        members.sort(key=lambda item: (item.subquestionnumber is not None, item.subquestionnumber or 0))
    return groups


def _group_has_hitl(
    group_questions: List[Question],
    hitl_rows: List[HITLReview],
    target: str,
) -> bool:
    question_ids = {q.questionid for q in group_questions}
    relevant = [r for r in hitl_rows if r.questionid in question_ids]
    if not relevant:
        return False
    if target == "all":
        return True
    if target == "question":
        return any(_answer_id_from_hitl(r) is None for r in relevant)
    if target == "answer":
        return any(_answer_id_from_hitl(r) is not None for r in relevant)
    return False


def _group_doc_type(group_questions: List[Question]) -> str:
    has_mark_scheme = any(q.markingscheme is not None for q in group_questions)
    has_answers = any(bool(q.answers) for q in group_questions)
    return "mark_scheme" if has_mark_scheme or has_answers else "question_paper"


def _ensure_feedback_run(ff: FeedbackFrameworkClient, doc_type: str, exam_id: int) -> Tuple[str, str]:
    if not ff.enabled:
        return "", ""
    agent_id = ff.get_agent_id(doc_type)
    if not agent_id:
        return "", ""

    state_key = f"ff_run_{doc_type}_{exam_id}"
    run_id = st.session_state.get(state_key)
    if not run_id:
        run_id = f"edtech-ui-{doc_type}-{exam_id}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:8]}"
        ff.create_run(run_id=run_id, agent_id=agent_id)
        st.session_state[state_key] = run_id
    return agent_id, run_id


def _emit_feedback(
    ff: FeedbackFrameworkClient,
    doc_type: str,
    exam_id: int,
    action: str,
    input_snapshot: Dict[str, Any],
    output_snapshot: Dict[str, Any],
    *,
    comment: str = "",
    rating: Optional[int] = None,
    resolved: bool = False,
) -> None:
    agent_id, run_id = _ensure_feedback_run(ff, doc_type, exam_id)
    if not agent_id or not run_id:
        return
    ff.create_feedback(
        agent_id=agent_id,
        run_id=run_id,
        feedback_type=action,
        comment=comment or action,
        rating=rating,
        input_snapshot=input_snapshot,
        output_snapshot=output_snapshot,
        resolved=resolved,
    )


def main() -> None:
    st.title("Exam QA + HITL Review")
    ff_client = _feedback_client()

    options = _load_exam_filter_options()

    with st.sidebar:
        st.header("Exam Filters")
        doc_type = st.selectbox(
            "Document Type",
            ["all", "question_paper", "mark_scheme"],
            format_func=lambda x: {
                "all": "All",
                "question_paper": "Question Papers",
                "mark_scheme": "Mark Schemes",
            }[x],
        )
        examboard = st.selectbox("Exam Board", ["All"] + options["examboard"])
        subject = st.selectbox("Subject", ["All"] + options["subject"])
        qualificationlevel = st.selectbox("Qualification Level", ["All"] + options["qualificationlevel"])
        tier = st.selectbox("Tier", ["All"] + options["tier"])
        papernumber = st.selectbox("Paper Number", ["All"] + options["papernumber"])
        exammonth = st.selectbox("Exam Month", ["All"] + options["exammonth"])
        examyear = st.selectbox("Exam Year", ["All"] + options["examyear"])
        text_search = st.text_input("Question Text Contains")
        st.markdown("---")
        show_mode = st.selectbox(
            "Question/Answer Scope",
            ["show_all", "only_with_hitl", "only_without_hitl"],
            format_func=lambda x: {
                "show_all": "Show all question/answers",
                "only_with_hitl": "Only question/answers with HITL",
                "only_without_hitl": "Only question/answers without HITL",
            }[x],
        )
        hitl_target = st.selectbox(
            "HITL Type",
            ["all", "question", "answer"],
            format_func=lambda x: {
                "all": "Any HITL",
                "question": "Question-level HITL",
                "answer": "Answer-level HITL",
            }[x],
        )
        hitl_status = st.selectbox("HITL Status", ["All", "pending", "resolved", "rejected"])
        st.markdown("---")
        st.caption(
            "Feedback Framework: "
            + ("enabled" if ff_client.enabled else "disabled (set FEEDBACK_FRAMEWORK_PROJECT_ID and agent IDs)")
        )

    questions = _load_filtered_questions(
        examboard=None if examboard == "All" else examboard,
        subject=None if subject == "All" else subject,
        qualificationlevel=None if qualificationlevel == "All" else qualificationlevel,
        tier=None if tier == "All" else tier,
        papernumber=None if papernumber == "All" else papernumber,
        exammonth=None if exammonth == "All" else exammonth,
        examyear=None if examyear == "All" else examyear,
        text_search=text_search,
        doc_type=doc_type,
    )
    groups = _group_questions(questions)

    exam_ids = sorted({q.examid for q in questions})
    hitl_rows: List[HITLReview] = []
    for exam_id in exam_ids:
        hitl_rows.extend(
            _load_hitl_reviews(
                exam_id=exam_id,
                question_id=None,
                status_filter=None if hitl_status == "All" else hitl_status,
            )
        )

    filtered_group_keys: List[Tuple[int, int]] = []
    for key, members in groups.items():
        has_hitl = _group_has_hitl(members, hitl_rows, target=hitl_target)
        if show_mode == "show_all":
            filtered_group_keys.append(key)
        elif show_mode == "only_with_hitl" and has_hitl:
            filtered_group_keys.append(key)
        elif show_mode == "only_without_hitl" and not has_hitl:
            filtered_group_keys.append(key)

    st.subheader(f"Question Sets ({len(filtered_group_keys)})")
    if not filtered_group_keys:
        st.info("No question sets match current filters.")
        return

    group_options = []
    for exam_id, qnum in filtered_group_keys:
        sub_count = len(groups[(exam_id, qnum)])
        group_options.append((f"Exam {exam_id} | Q{qnum} | subquestions={sub_count}", (exam_id, qnum)))

    total_groups = len(group_options)
    groups_with_hitl = sum(1 for _, key in group_options if _group_has_hitl(groups[key], hitl_rows, target="all"))
    km1, km2, km3 = st.columns(3)
    km1.metric("Question Sets", total_groups)
    km2.metric("With HITL", groups_with_hitl)
    km3.metric("Without HITL", total_groups - groups_with_hitl)

    idx_key = "selected_group_index"
    if idx_key not in st.session_state:
        st.session_state[idx_key] = 0
    st.session_state[idx_key] = min(max(int(st.session_state[idx_key]), 0), total_groups - 1)

    nav1, nav2 = st.columns(2)
    with nav1:
        if st.button("Previous Question Set", use_container_width=True) and st.session_state[idx_key] > 0:
            st.session_state[idx_key] -= 1
    with nav2:
        if st.button("Next Question Set", use_container_width=True) and st.session_state[idx_key] < total_groups - 1:
            st.session_state[idx_key] += 1

    selected_group_label = st.selectbox(
        "Select Question Set",
        [x[0] for x in group_options],
        index=st.session_state[idx_key],
    )
    st.session_state[idx_key] = [x[0] for x in group_options].index(selected_group_label)
    selected_exam_id, selected_qnum = next(v for k, v in group_options if k == selected_group_label)
    selected_group = groups[(selected_exam_id, selected_qnum)]
    selected_qids = {q.questionid for q in selected_group}
    selected_doc_type = _group_doc_type(selected_group)

    st.markdown("### Original PDF Cross-check")
    candidate_pdfs = sorted(
        {
            r.sourcepdf
            for r in hitl_rows
            if r.examid == selected_exam_id and r.sourcepdf and r.questionid in selected_qids
        }
    )
    default_pdf = candidate_pdfs[0] if candidate_pdfs else ""
    pdf_path_value = st.text_input("Original PDF Path", value=default_pdf)
    if candidate_pdfs:
        selected_pdf = st.selectbox("Or pick from known sourcepdf values", candidate_pdfs)
        if st.button("Use Selected Source PDF"):
            pdf_path_value = selected_pdf
            st.session_state["pdf_path_value"] = selected_pdf
    if st.button("Open PDF"):
        path_to_open = st.session_state.get("pdf_path_value", pdf_path_value)
        ok, msg = _open_pdf(path_to_open)
        if ok:
            st.success(msg)
        else:
            st.error(msg)

    # Question-level metadata (not sub-question level).
    top_level_question = next((x for x in selected_group if x.subquestionnumber is None), selected_group[0])
    st.markdown("### Question-Level Metadata")
    qm1, qm2, qm3, qm4 = st.columns(4)
    with qm1:
        new_category = st.text_input("Category", value=top_level_question.category or "", key=f"cat_{top_level_question.questionid}")
    with qm2:
        new_subcategory = st.text_input(
            "Subcategory",
            value=top_level_question.subcategory or "",
            key=f"subcat_{top_level_question.questionid}",
        )
    with qm3:
        difficulty_options = ["", "easy", "medium", "hard"]
        current_difficulty = (top_level_question.difficultylevel or "").strip().lower()
        difficulty_value = current_difficulty if current_difficulty in difficulty_options else ""
        new_difficulty = st.selectbox(
            "Difficulty Level",
            difficulty_options,
            index=difficulty_options.index(difficulty_value),
            key=f"diff_{top_level_question.questionid}",
        )
    with qm4:
        new_total_marks = st.number_input(
            "Total Marks",
            min_value=0,
            value=int(top_level_question.totalmarks or 0),
            step=1,
            key=f"tmarks_{top_level_question.questionid}",
        )
    if st.button(f"Save Question-Level Metadata (Q{selected_qnum})"):
        with get_session() as session:
            row = session.query(Question).filter(Question.questionid == top_level_question.questionid).one_or_none()
            if row is None:
                st.error("Top-level question row not found.")
            else:
                row.category = new_category.strip() or None
                row.subcategory = new_subcategory.strip() or None
                row.difficultylevel = new_difficulty or None
                row.totalmarks = int(new_total_marks)
                session.add(row)
                _emit_feedback(
                    ff_client,
                    selected_doc_type,
                    top_level_question.examid,
                    action="ui_question_level_metadata_edit",
                    input_snapshot={
                        "questionid": top_level_question.questionid,
                        "before": {
                            "category": top_level_question.category,
                            "subcategory": top_level_question.subcategory,
                            "difficultylevel": top_level_question.difficultylevel,
                            "totalmarks": top_level_question.totalmarks,
                        },
                    },
                    output_snapshot={
                        "questionid": top_level_question.questionid,
                        "after": {
                            "category": row.category,
                            "subcategory": row.subcategory,
                            "difficultylevel": row.difficultylevel,
                            "totalmarks": row.totalmarks,
                        },
                    },
                    comment="User edited question-level metadata",
                    resolved=True,
                )
                st.success("Question-level metadata updated.")
                st.rerun()

    for q in selected_group:
        suffix = _subq_suffix(q.subquestionnumber)
        heading = f"Q{q.questionnumber}{suffix} | questionid={q.questionid} | pages={q.pagenumbers}"
        with st.expander(heading, expanded=True):
            meta1, meta2, meta3 = st.columns(3)
            with meta1:
                subq_text = st.text_input(
                    "Sub-question Number",
                    value="" if q.subquestionnumber is None else str(q.subquestionnumber),
                    key=f"subq_edit_{q.questionid}",
                    help="Leave empty for top-level question row.",
                )
            with meta2:
                marks_value = st.number_input(
                    "Marks",
                    min_value=0,
                    value=int(q.marks or 0),
                    step=1,
                    key=f"marks_edit_{q.questionid}",
                )
            with meta3:
                tags_value = st.text_input(
                    "Tags (comma-separated)",
                    value=", ".join(t.name for t in q.tags),
                    key=f"tags_edit_{q.questionid}",
                )
            if st.button(f"Save Meta (ID {q.questionid})"):
                parsed_subq: Optional[int] = None
                raw_subq = subq_text.strip()
                if raw_subq:
                    try:
                        parsed_subq = int(raw_subq)
                    except ValueError:
                        st.error("Sub-question number must be an integer or empty.")
                        parsed_subq = None
                        raw_subq = "__invalid__"
                if raw_subq != "__invalid__":
                    _update_question_meta(q.questionid, parsed_subq, int(marks_value), tags_value)
                    _emit_feedback(
                        ff_client,
                        selected_doc_type,
                        q.examid,
                        action="ui_question_meta_edit",
                        input_snapshot={
                            "questionid": q.questionid,
                            "before": {
                                "subquestionnumber": q.subquestionnumber,
                                "marks": q.marks,
                                "tags": [t.name for t in q.tags],
                            },
                        },
                        output_snapshot={
                            "questionid": q.questionid,
                            "after": {
                                "subquestionnumber": parsed_subq,
                                "marks": int(marks_value),
                                "tags_csv": tags_value,
                            },
                        },
                        comment="User edited sub-question number/marks/tags",
                        resolved=True,
                    )
                    st.success("Question metadata updated.")
                    st.rerun()

            q_edit_key = f"q_edit_{q.questionid}"
            edited_q_text = st.text_area(
                "Question Text (editable)",
                value=q.questiontext or "",
                height=220,
                key=q_edit_key,
            )
            st.caption("Preview (line breaks preserved):")
            st.code(edited_q_text, language="text")

            c1, c2 = st.columns(2)
            with c1:
                if st.button(f"Save Question Text (ID {q.questionid})"):
                    _update_question_text(q.questionid, edited_q_text)
                    _emit_feedback(
                        ff_client,
                        selected_doc_type,
                        q.examid,
                        action="ui_question_edit",
                        input_snapshot={"questionid": q.questionid, "before": q.questiontext},
                        output_snapshot={"questionid": q.questionid, "after": edited_q_text},
                        comment="Question text edited in Streamlit UI",
                        resolved=True,
                    )
                    st.success("Question text updated.")
                    st.rerun()
            with c2:
                if st.button(f"Log Question Feedback (ID {q.questionid})"):
                    rid = _save_hitl_feedback(
                        exam_id=q.examid,
                        question_id=q.questionid,
                        feedback_type="user_feedback_question",
                        feedback_text=edited_q_text,
                        answer_id=None,
                    )
                    _emit_feedback(
                        ff_client,
                        selected_doc_type,
                        q.examid,
                        action="ui_hitl_question_feedback",
                        input_snapshot={"questionid": q.questionid, "questionnumber": q.questionnumber},
                        output_snapshot={"reviewid": rid, "feedback_text": edited_q_text},
                        comment="User logged question-level HITL feedback",
                        resolved=False,
                    )
                    st.success(f"Question feedback logged as HITLReview #{rid}")

            st.markdown("#### Images")
            if not q.images:
                st.caption("No images linked for this question.")
            for img in sorted(q.images, key=lambda x: x.imageid):
                with st.container(border=True):
                    st.write(
                        {
                            "imageid": img.imageid,
                            "page": img.page,
                            "imagepath": img.imagepath,
                        }
                    )
                    if img.imagepath and Path(img.imagepath).exists():
                        st.image(img.imagepath, caption=f"Image {img.imageid}", use_container_width=True)
                    else:
                        st.warning("Image file not found on disk.")

                    cimg1, cimg2 = st.columns(2)
                    with cimg1:
                        if st.button(f"Keep Image (ID {img.imageid})"):
                            rid = _save_hitl_feedback(
                                exam_id=q.examid,
                                question_id=q.questionid,
                                feedback_type="user_feedback_image_keep",
                                feedback_text=f"Image {img.imageid} kept.",
                                answer_id=None,
                            )
                            _emit_feedback(
                                ff_client,
                                selected_doc_type,
                                q.examid,
                                action="ui_image_keep",
                                input_snapshot={"questionid": q.questionid, "imageid": img.imageid, "imagepath": img.imagepath},
                                output_snapshot={"reviewid": rid, "decision": "keep"},
                                comment="User marked image as keep",
                                resolved=True,
                            )
                            st.success(f"Image keep decision logged as HITLReview #{rid}")
                    with cimg2:
                        if st.button(f"Remove Image (ID {img.imageid})"):
                            _remove_question_image(img.imageid)
                            rid = _save_hitl_feedback(
                                exam_id=q.examid,
                                question_id=q.questionid,
                                feedback_type="user_feedback_image_remove",
                                feedback_text=f"Image {img.imageid} removed.",
                                answer_id=None,
                            )
                            _emit_feedback(
                                ff_client,
                                selected_doc_type,
                                q.examid,
                                action="ui_image_remove",
                                input_snapshot={"questionid": q.questionid, "imageid": img.imageid, "imagepath": img.imagepath},
                                output_snapshot={"reviewid": rid, "decision": "remove"},
                                comment="User removed image",
                                resolved=True,
                            )
                            st.success(f"Image removed and logged as HITLReview #{rid}")
                            st.rerun()

            st.markdown("#### Tables")
            if not q.tables:
                st.caption("No tables linked for this question.")
            for tbl in sorted(q.tables, key=lambda x: x.tableid):
                with st.container(border=True):
                    st.write({"tableid": tbl.tableid, "page": tbl.page, "tableindex": tbl.tableindex})
                    rows = _table_rows_for_display(tbl)
                    df = _rows_to_dataframe(rows)
                    edited_df = st.data_editor(
                        df,
                        num_rows="dynamic",
                        use_container_width=True,
                        key=f"table_editor_{tbl.tableid}",
                    )

                    ct1, ct2, ct3 = st.columns(3)
                    with ct1:
                        if st.button(f"Keep Table (ID {tbl.tableid})"):
                            rid = _save_hitl_feedback(
                                exam_id=q.examid,
                                question_id=q.questionid,
                                feedback_type="user_feedback_table_keep",
                                feedback_text=f"Table {tbl.tableid} kept.",
                                answer_id=None,
                            )
                            _emit_feedback(
                                ff_client,
                                selected_doc_type,
                                q.examid,
                                action="ui_table_keep",
                                input_snapshot={"questionid": q.questionid, "tableid": tbl.tableid},
                                output_snapshot={"reviewid": rid, "decision": "keep"},
                                comment="User marked table as keep",
                                resolved=True,
                            )
                            st.success(f"Table keep decision logged as HITLReview #{rid}")
                    with ct2:
                        if st.button(f"Save Table Edits (ID {tbl.tableid})"):
                            try:
                                normalized = _dataframe_to_rows(edited_df)
                                _update_question_table_rows(tbl.tableid, normalized)
                                rid = _save_hitl_feedback(
                                    exam_id=q.examid,
                                    question_id=q.questionid,
                                    feedback_type="user_feedback_table_edit",
                                    feedback_text=f"Table {tbl.tableid} edited.",
                                    answer_id=None,
                                )
                                _emit_feedback(
                                    ff_client,
                                    selected_doc_type,
                                    q.examid,
                                    action="ui_table_edit",
                                    input_snapshot={"questionid": q.questionid, "tableid": tbl.tableid, "input_rows": rows},
                                    output_snapshot={"reviewid": rid, "row_count": len(normalized)},
                                    comment="User edited table rows",
                                    resolved=True,
                                )
                                st.success(f"Table updated and logged as HITLReview #{rid}")
                                st.rerun()
                            except Exception as exc:
                                st.error(f"Failed to save table edits: {exc}")
                    with ct3:
                        if st.button(f"Remove Table (ID {tbl.tableid})"):
                            _remove_question_table(tbl.tableid)
                            rid = _save_hitl_feedback(
                                exam_id=q.examid,
                                question_id=q.questionid,
                                feedback_type="user_feedback_table_remove",
                                feedback_text=f"Table {tbl.tableid} removed.",
                                answer_id=None,
                            )
                            _emit_feedback(
                                ff_client,
                                selected_doc_type,
                                q.examid,
                                action="ui_table_remove",
                                input_snapshot={"questionid": q.questionid, "tableid": tbl.tableid},
                                output_snapshot={"reviewid": rid, "decision": "remove"},
                                comment="User removed table",
                                resolved=True,
                            )
                            st.success(f"Table removed and logged as HITLReview #{rid}")
                            st.rerun()

            st.markdown("#### Add HITL Feedback")
            default_payload = {
                "question_text": edited_q_text,
                "questionid": q.questionid,
                "questionnumber": q.questionnumber,
                "subquestionnumber": q.subquestionnumber,
            }
            review_type = st.selectbox(
                "Review Type",
                [
                    "user_feedback_question",
                    "user_feedback_answer",
                    "user_feedback_image",
                    "user_feedback_table",
                    "user_feedback_general",
                ],
                key=f"manual_hitl_type_{q.questionid}",
            )
            manual_feedback = st.text_area(
                "Comment",
                value="",
                height=100,
                key=f"manual_hitl_comment_{q.questionid}",
            )
            if st.button(f"Submit HITL Feedback (QID {q.questionid})"):
                rid = _save_hitl_feedback(
                    exam_id=q.examid,
                    question_id=q.questionid,
                    feedback_type=review_type,
                    feedback_text=manual_feedback.strip() or "No comment provided.",
                    answer_id=None,
                )
                _emit_feedback(
                    ff_client,
                    selected_doc_type,
                    q.examid,
                    action="ui_hitl_manual_submit",
                    input_snapshot=default_payload,
                    output_snapshot={"reviewid": rid, "reviewtype": review_type, "comment": manual_feedback},
                    comment="User submitted manual HITL review",
                    resolved=False,
                )
                st.success(f"Manual HITL feedback logged as #{rid}")
                st.rerun()

            st.markdown("#### HITL Rows for this Question")
            question_hitl_rows = [
                r
                for r in hitl_rows
                if r.questionid == q.questionid and (hitl_target == "all" or (hitl_target == "answer" and _answer_id_from_hitl(r) is not None) or (hitl_target == "question" and _answer_id_from_hitl(r) is None))
            ]
            st.write(f"Rows: {len(question_hitl_rows)}")
            for r in question_hitl_rows:
                with st.expander(f"Review #{r.reviewid} | {r.reviewtype} | {derive_display_status(r.status, r.resolveddata)}"):
                    st.write(
                        {
                            "sourcepdf": r.sourcepdf,
                            "pagefrom": r.pagefrom,
                            "pageto": r.pageto,
                            "reason": r.reason,
                            "answer_id": _answer_id_from_hitl(r),
                        }
                    )
                    st.json(_to_jsonable(r.proposeddata))
                    if r.resolveddata is not None:
                        st.json(_to_jsonable(r.resolveddata))
                    new_status = st.selectbox(
                        f"Status #{r.reviewid}",
                        ["pending", "resolved", "rejected"],
                        index=["pending", "resolved", "rejected"].index(r.status) if r.status in {"pending", "resolved", "rejected"} else 0,
                        key=f"status_{r.reviewid}",
                    )
                    action_value = st.selectbox(
                        f"Action #{r.reviewid}",
                        ["approve", "reject", "edit", "escalate", "reopen"],
                        index=0,
                        key=f"action_{r.reviewid}",
                    )
                    outcome_value = st.selectbox(
                        f"Resolution Outcome #{r.reviewid}",
                        ["", "approved", "edited", "rejected", "deleted", "auto_resolved"],
                        index=0,
                        key=f"outcome_{r.reviewid}",
                    )
                    resolution_note = st.text_area("Resolution Note", key=f"res_{r.reviewid}")
                    if st.button(f"Save HITL Status #{r.reviewid}"):
                        _update_hitl_status(
                            r.reviewid,
                            new_status,
                            resolution_note,
                            action=action_value,
                            resolution_outcome=outcome_value or None,
                        )
                        _emit_feedback(
                            ff_client,
                            selected_doc_type,
                            q.examid,
                            action="ui_hitl_status_update",
                            input_snapshot={"reviewid": r.reviewid, "previous_status": r.status},
                            output_snapshot={"reviewid": r.reviewid, "new_status": new_status, "resolution_note": resolution_note},
                            comment="User updated HITL status",
                            resolved=new_status == "resolved",
                        )
                        st.success(f"Updated review #{r.reviewid}")
                        st.rerun()


if __name__ == "__main__":
    main()
