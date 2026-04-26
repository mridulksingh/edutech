from __future__ import annotations

import copy
import difflib
import html
import re
import random
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from sqlalchemy.orm import joinedload

# Ensure project root is on sys.path when running via `streamlit run src/ui/review_app.py`
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ui.operations_dashboard import render_operations_dashboard

st.set_page_config(
    page_title="Exam QA Review",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
<style>
.block-container { padding-top: 2.75rem; }
.stTabs [data-baseweb="tab"] { font-size: 13px; }
.katex, .katex * {
  color: #0b0f19 !important;
  font-weight: 500 !important;
}
.status-badge {
  display: inline-block;
  border-radius: 999px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 600;
}
.badge-pending { background: #f1f3f5; color: #495057; }
.badge-approved { background: #d3f9d8; color: #1b5e20; }
.badge-rejected { background: #ffe3e3; color: #b71c1c; }
.badge-escalated { background: #fff3bf; color: #8f4b00; }
.badge-edited { background: #dbe4ff; color: #1e3a8a; }
.confirm-panel {
  background: #fff9db;
  border: 1px solid #ffe066;
  border-radius: 8px;
  padding: 10px;
}
</style>
""",
    unsafe_allow_html=True,
)


REASON_CODES = [
    "extraction_error",
    "duplicate_question",
    "wrong_subject",
    "incomplete_text",
    "missing_media",
    "formatting_error",
    "out_of_spec",
    "other",
]


try:
    from src.review.contracts import ReviewQuestion, ReviewQueue  # type: ignore
except Exception:

    @dataclass
    class ReviewQuestion:
        id: int
        exam_id: int
        exam_board: str
        subject: str
        qualification: str
        question_number: str
        sub_question_number: str
        question_text_raw: str
        question_text_latex: Optional[str]
        marks: int
        page_numbers: List[int]
        source_pdf: str
        status: str
        image_refs: List[dict]
        table_refs: List[dict]
        answer_text_raw: Optional[str]
        answer_text_latex: Optional[str]
        is_mcq: bool
        mcq_options: Optional[List[str]]
        created_at: str
        review_history: List[dict] = field(default_factory=list)
        root_question_text_raw: Optional[str] = None
        root_question_text_latex: Optional[str] = None

    @dataclass
    class ReviewQueue:
        total: int
        pending: int
        approved: int
        rejected: int
        escalated: int
        needs_followup: int
        questions: List[ReviewQuestion]


try:
    from src.database.models import Answer, Exam, HITLReview, Question, QuestionImage, QuestionTable, TableRow, Tag
    from src.database.session import get_session, init_db

    DB_AVAILABLE = True
    DB_IMPORT_ERROR = ""
    try:
        init_db()
    except Exception as _migration_exc:
        # Migration may fail if the DB user lacks ALTER TABLE privilege.
        # The app can still run; run the SQL migration manually as the DB owner.
        import warnings
        warnings.warn(f"DB migration skipped (insufficient privileges): {_migration_exc}")
except Exception as exc:
    DB_AVAILABLE = False
    DB_IMPORT_ERROR = str(exc)


def init_state() -> None:
    defaults = {
        "reviewer_name": "",
        "current_index": 0,
        "queue": None,
        "selected_exam_id": "all",
        "exam_id_options": ["all"],
        "last_loaded_exam_id": None,
        "active_tab": "question",
        "edit_mode": False,
        "edited_question": "",
        "edited_answer": "",
        "pending_action": None,
        "last_action_result": None,
        "filter_status": "all",
        "undo_stack": [],
        "reason_code": REASON_CODES[0],
        "_confirm_comment_input": "",
        "pending_delete_target": None,
        "use_mock_data": False,
        "edited_latex": "",
        "latex_suggestion": None,
        "print_subject": "All",
        "print_qualification": "All",
        "print_category": "All",
        "print_difficulty": "All",
        "print_year_min": 2017,
        "print_year_max": 2024,
        "print_marks_min": 1,
        "print_marks_max": 25,
        "print_tags": "",
        "print_include_ms": False,
        "print_group_by_category": False,
        "print_randomise": False,
        "print_blank_lines": 0,
        "print_matched_ids": [],
        "workspace_view": "Operations Dashboard",
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def generate_mock_queue(n: int = 20) -> ReviewQueue:
    rnd = random.Random(42)
    boards = ["AQA", "OCR", "CIE", "Edexcel"]
    subjects = ["Physics", "Chemistry", "Maths", "Biology"]
    qualifications = ["A-Level", "GCSE"]
    status_pool = (["pending"] * 70) + (["approved"] * 10) + (["rejected"] * 8) + (["escalated"] * 7) + (["edited"] * 5)

    physics_q = "Calculate the force when $F = ma$ where $m = 5\\,\\text{kg}$ and $a = 3\\,\\text{m s}^{-2}$."
    chemistry_q = "Write the ionic equation for the reaction and explain why $\\Delta H < 0$."
    maths_q = "Solve $x^2 - 5x + 6 = 0$ and state the roots in ascending order."
    biology_q = "Describe the role of enzymes in DNA replication and explain fidelity checks."
    by_subject = {
        "Physics": physics_q,
        "Chemistry": chemistry_q,
        "Maths": maths_q,
        "Biology": biology_q,
    }

    questions: List[ReviewQuestion] = []
    for i in range(1, n + 1):
        subject = rnd.choice(subjects)
        board = rnd.choice(boards)
        qualification = rnd.choice(qualifications)
        is_mcq = rnd.random() < 0.30
        status = rnd.choice(status_pool)
        has_latex = rnd.random() < 0.55
        q_num = str(rnd.randint(1, 16))
        sub = rnd.choice(["", "a", "b", "b(i)", "c"])
        pages = sorted({rnd.randint(1, 30), rnd.randint(1, 30)})
        base_text = by_subject[subject]
        raw_text = base_text.replace("$", "")
        latex_text = base_text if has_latex else None
        answer_raw = "Mark scheme: award 1 mark for method and 1 mark for final value." if rnd.random() < 0.70 else None
        answer_latex = "Mark scheme: $F=15\\,\\text{N}$ with correct unit." if has_latex and answer_raw else None
        images = []
        if rnd.random() < 0.40:
            images = [
                {
                    "page_number": pages[0],
                    "image_index": 0,
                    "image_path": f"outputs/mock_images/{subject.lower()}_{i}.png",
                }
            ]
        tables = []
        if rnd.random() < 0.35:
            tables = [
                {
                    "page_number": pages[-1],
                    "table_index": 0,
                    "table_rows": [["time", "value"], ["0", "2.1"], ["1", "2.8"], ["2", "3.4"]],
                }
            ]

        history: List[dict] = []
        if rnd.random() < 0.45:
            for h in range(rnd.randint(2, 3)):
                history.append(
                    {
                        "reviewer": rnd.choice(["Alex", "Priya", "Sam"]),
                        "action": rnd.choice(["approve", "reject", "escalate", "edit"]),
                        "reason_code": rnd.choice(REASON_CODES),
                        "comment": rnd.choice(
                            [
                                "Looks correct.",
                                "Equation text needs cleanup.",
                                "Likely duplicate with previous entry.",
                                "Needs follow-up on missing diagram.",
                            ]
                        ),
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "diff": None,
                    }
                )

        mcq_options = (
            [
                "A. 12 N",
                "B. 15 N",
                "C. 18 N",
                "D. 20 N",
            ]
            if is_mcq
            else None
        )

        questions.append(
            ReviewQuestion(
                id=i,
                exam_id=1000 + rnd.randint(1, 30),
                exam_board=board,
                subject=subject,
                qualification=qualification,
                question_number=q_num,
                sub_question_number=sub,
                question_text_raw=raw_text,
                question_text_latex=latex_text,
                marks=rnd.randint(1, 8),
                page_numbers=pages,
                source_pdf=f"{board}_{subject}_{qualification}_{rnd.randint(2019, 2025)}.pdf",
                status=status,
                image_refs=images,
                table_refs=tables,
                answer_text_raw=answer_raw,
                answer_text_latex=answer_latex,
                is_mcq=is_mcq,
                mcq_options=mcq_options,
                created_at=datetime.now(timezone.utc).isoformat(),
                review_history=history,
            )
        )

    counts = {"pending": 0, "approved": 0, "rejected": 0, "escalated": 0}
    for q in questions:
        if q.status in counts:
            counts[q.status] += 1
    needs_followup = counts["escalated"] + sum(1 for q in questions if q.status == "edited")

    return ReviewQueue(
        total=len(questions),
        pending=counts["pending"],
        approved=counts["approved"],
        rejected=counts["rejected"],
        escalated=counts["escalated"],
        needs_followup=needs_followup,
        questions=questions,
    )


def _parse_page_numbers(value: Optional[str]) -> List[int]:
    if not value:
        return []
    out: List[int] = []
    for chunk in str(value).split(","):
        token = chunk.strip()
        if token.isdigit():
            out.append(int(token))
    return sorted(set(out))


def _subq_to_label(subq: Optional[int]) -> str:
    if subq is None or subq <= 0:
        return ""
    if 1 <= subq <= 26:
        return chr(96 + subq)
    return str(subq)


def _autoformat_latex(text: str) -> str:
    import os
    import openai
    client = openai.OpenAI(api_key=os.environ.get("OPENAI_API_KEY", ""), timeout=60.0)
    resp = client.chat.completions.create(
        model="gpt-4o-mini",
        temperature=0.1,
        messages=[
            {"role": "system", "content": (
                "You are a LaTeX formatter for exam questions and answers.\n"
                "Wrap ONLY mathematical symbols, variables, equations, and units in LaTeX delimiters. "
                "Regular English text must stay as plain text — never wrap sentences or words in $ signs.\n\n"
                "Rules:\n"
                "- $...$ for inline math: variables, symbols, equations within a sentence.\n"
                "- $$...$$ (on its own line) only for standalone display equations.\n"
                "- Never wrap a full sentence or paragraph in $ signs.\n"
                "- Preserve all line breaks and question structure exactly.\n"
                "- Return ONLY the formatted text, nothing else.\n\n"
                "Example input:  The equation pV = 1/3 Nm c_rms^2 applies.\n"
                "Example output: The equation $pV = \\frac{1}{3} Nm\\, c_{\\text{rms}}^{2}$ applies."
            )},
            {"role": "user", "content": text},
        ],
    )
    return resp.choices[0].message.content.strip()


def _save_metadata_to_db(question_id: int, **fields: Any) -> None:
    """Lightweight direct DB write for metadata fields (ismcq etc.) without creating a review entry."""
    if not DB_AVAILABLE:
        return
    with get_session() as session:
        q_row = session.query(Question).filter(Question.questionid == question_id).one_or_none()
        if q_row:
            for col, val in fields.items():
                setattr(q_row, col, val)
            session.add(q_row)



def _split_at_question_mark(text: str):
    """Split 'stem? A opt B opt C opt D opt' into (stem, options_text).
    Returns (text, '') if no '?' found."""
    idx = text.rfind("?")
    if idx == -1:
        return text, ""
    return text[: idx + 1].strip(), text[idx + 1 :].strip()


def _parse_options_from_fragment(fragment: str) -> Optional[List[str]]:
    """Parse 'A opt B opt C opt D opt' (any delimiter) from a text fragment."""
    if not fragment:
        return None
    # Line-based (nicely formatted)
    lines = [ln.strip() for ln in fragment.splitlines() if ln.strip()]
    if len(lines) >= 2 and lines[0][0] in "ABCD":
        return [ln for ln in lines if ln and ln[0] in "ABCD"]
    # Inline: split on word boundary before A/B/C/D followed by space
    parts = re.split(r"\s+(?=[A-D]\s)", fragment.strip())
    opts = [p.strip() for p in parts if p.strip() and p.strip()[0] in "ABCD"]
    return opts if len(opts) >= 2 else None


def _extract_mcq_options(text: str) -> Optional[List[str]]:
    """Extract A/B/C/D options from question text."""
    if not text:
        return None
    # Primary: split at last '?' — options always follow the question
    _, after_q = _split_at_question_mark(text)
    if after_q:
        opts = _parse_options_from_fragment(after_q)
        if opts:
            return opts
    # Fallback: line-based scan (options on their own lines, no '?')
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    opts = [ln for ln in lines if len(ln) > 2 and ln[0] in {"A", "B", "C", "D"} and ln[1] in {".", ")"}]
    return opts if len(opts) >= 2 else None


def _split_mcq_stem(text: str) -> str:
    """Return only the stem text, stripping A/B/C/D option lines."""
    if not text:
        return ""
    # Primary: split at last '?'
    stem_part, after_q = _split_at_question_mark(text)
    if after_q and _parse_options_from_fragment(after_q):
        return stem_part
    # Fallback: strip option lines (well-formatted, each on own line)
    lines = text.splitlines()
    stem = [
        ln for ln in lines
        if not (len(ln.strip()) > 2 and ln.strip()[0] in "ABCD" and ln.strip()[1] in ".)")]
    return "\n".join(stem).strip()


def _derive_status_from_history(hitl_rows: List[Any]) -> str:
    if not hitl_rows:
        return "pending"
    latest = hitl_rows[0]
    payload = latest.proposeddata if isinstance(latest.proposeddata, dict) else {}
    action = str(payload.get("action", "")).lower()
    if action == "approve":
        return "approved"
    if action == "reject":
        return "rejected"
    if action == "escalate":
        return "escalated"
    if action == "edit":
        return "edited"
    if str(latest.status).lower() == "rejected":
        return "rejected"
    if str(latest.status).lower() == "resolved":
        return "approved"
    return "pending"


def _load_queue_from_postgres(limit: int = 500) -> ReviewQueue:
    if not DB_AVAILABLE:
        raise RuntimeError(f"Database modules unavailable: {DB_IMPORT_ERROR}")

    selected_exam = st.session_state.get("selected_exam_id", "all")
    selected_exam_int: Optional[int] = None
    if selected_exam != "all":
        selected_exam_int = int(selected_exam)

    with get_session() as session:
        questions = (
            session.query(Question)
            .join(Exam, Question.examid == Exam.examid)
            .options(
                joinedload(Question.exam),
                joinedload(Question.answers),
                joinedload(Question.images),
                joinedload(Question.tables).joinedload(QuestionTable.rows),
            )
        )
        if selected_exam_int is not None:
            questions = questions.filter(Question.examid == selected_exam_int)
        questions = (
            questions
            .order_by(
                Question.examid.asc(),
                Question.questionnumber.asc(),
                Question.subquestionnumber.asc().nullsfirst(),
                Question.questionid.asc(),
            )
            .limit(limit)
            .all()
        )

        question_ids = [q.questionid for q in questions]
        hitl_rows = (
            session.query(HITLReview)
            .filter(HITLReview.questionid.in_(question_ids) if question_ids else False)
            .order_by(HITLReview.reviewid.desc())
            .all()
        )

    by_qid: Dict[int, List[Any]] = {}
    for row in hitl_rows:
        if row.questionid is None:
            continue
        by_qid.setdefault(row.questionid, []).append(row)

    ui_questions: List[ReviewQuestion] = []
    for q in questions:
        exam = q.exam
        q_rows = by_qid.get(q.questionid, [])
        status = _derive_status_from_history(q_rows)
        source_pdf = ""
        for rr in q_rows:
            if rr.sourcepdf:
                source_pdf = rr.sourcepdf
                break
        if not source_pdf:
            source_pdf = f"exam_{q.examid}.pdf"

        answer_raw: Optional[str] = None
        answer_latex: Optional[str] = None
        if q.answers:
            first_answer = sorted(q.answers, key=lambda a: a.answerid)[0]
            answer_raw = first_answer.answertext
            answer_latex = first_answer.extrainformation

        image_refs = [
            {
                "page_number": int(img.page) if img.page is not None else None,
                "image_index": idx,
                "image_path": img.imagepath or "",
                "image_id": img.imageid,
            }
            for idx, img in enumerate(sorted(q.images, key=lambda x: x.imageid))
        ]

        table_refs: List[dict] = []
        for tbl in sorted(q.tables, key=lambda t: t.tableid):
            rows: List[List[str]] = []
            for row in sorted(tbl.rows, key=lambda r: r.rowid):
                rowdata = row.rowdata
                if isinstance(rowdata, dict) and isinstance(rowdata.get("cells"), list):
                    rows.append([str(c) for c in rowdata["cells"]])
                elif isinstance(rowdata, list):
                    rows.append([str(c) for c in rowdata])
                elif rowdata is not None:
                    rows.append([str(rowdata)])
            table_refs.append(
                {
                    "page_number": int(tbl.page) if tbl.page is not None else None,
                    "table_index": int(tbl.tableindex) if tbl.tableindex is not None else 0,
                    "table_rows": rows,
                    "table_id": tbl.tableid,
                }
            )

        text_raw = q.questiontextraw or q.questiontext or ""
        text_latex = q.questiontextlatex
        mcq_options = _extract_mcq_options(text_raw)
        is_mcq_db = bool(q.ismcq) if getattr(q, "ismcq", None) is not None else None

        history_rows = []
        for rr in sorted(q_rows, key=lambda x: x.reviewid, reverse=True):
            pdata = rr.proposeddata if isinstance(rr.proposeddata, dict) else {}
            history_rows.append(
                {
                    "reviewer": pdata.get("reviewer", "unknown"),
                    "action": pdata.get("action", rr.reviewtype),
                    "reason_code": pdata.get("reason_code", rr.reviewtype),
                    "comment": pdata.get("comment", rr.reason),
                    "timestamp": pdata.get("timestamp", ""),
                    "diff": pdata.get("diff"),
                }
            )

        ui_questions.append(
            ReviewQuestion(
                id=q.questionid,
                exam_id=q.examid,
                exam_board=exam.examboard if exam else "",
                subject=exam.subject if exam else "",
                qualification=exam.qualificationlevel if exam else "",
                question_number=str(q.questionnumber) if q.questionnumber is not None else "",
                sub_question_number=_subq_to_label(q.subquestionnumber),
                question_text_raw=text_raw,
                question_text_latex=text_latex,
                marks=int(q.marks or 0),
                page_numbers=_parse_page_numbers(q.pagenumbers),
                source_pdf=source_pdf,
                status=status,
                image_refs=image_refs,
                table_refs=table_refs,
                answer_text_raw=answer_raw,
                answer_text_latex=answer_latex,
                is_mcq=is_mcq_db if is_mcq_db is not None else bool(mcq_options),
                mcq_options=mcq_options,
                created_at="",
                review_history=history_rows,
            )
        )

    # Attach root (parent) question text to sub-questions
    root_text_lookup: Dict[tuple, tuple] = {}
    for item in ui_questions:
        if not item.sub_question_number:
            root_text_lookup[(item.exam_id, item.question_number)] = (
                item.question_text_raw,
                item.question_text_latex,
            )
    for item in ui_questions:
        if item.sub_question_number:
            key = (item.exam_id, item.question_number)
            if key in root_text_lookup:
                root_raw, root_latex = root_text_lookup[key]
                if root_raw != item.question_text_raw:
                    item.root_question_text_raw = root_raw
                    item.root_question_text_latex = root_latex

    counts = {"pending": 0, "approved": 0, "rejected": 0, "escalated": 0}
    for item in ui_questions:
        if item.status in counts:
            counts[item.status] += 1
    needs_followup = counts["escalated"] + sum(1 for it in ui_questions if it.status == "edited")
    return ReviewQueue(
        total=len(ui_questions),
        pending=counts["pending"],
        approved=counts["approved"],
        rejected=counts["rejected"],
        escalated=counts["escalated"],
        needs_followup=needs_followup,
        questions=ui_questions,
    )


def _load_exam_ids_from_postgres() -> List[int]:
    if not DB_AVAILABLE:
        raise RuntimeError(f"Database modules unavailable: {DB_IMPORT_ERROR}")
    with get_session() as session:
        rows = (
            session.query(Question.examid)
            .distinct()
            .order_by(Question.examid.asc())
            .all()
        )
    return [int(r[0]) for r in rows if r and r[0] is not None]


def _persist_action_to_db(
    action: str,
    question: ReviewQuestion,
    entry: Dict[str, Any],
    edited_text: Optional[str],
    latex_text: Optional[str] = None,
    is_mcq: Optional[bool] = None,
) -> None:
    if not DB_AVAILABLE:
        return

    with get_session() as session:
        q_row = (
            session.query(Question)
            .options(joinedload(Question.answers))
            .filter(Question.questionid == question.id)
            .one_or_none()
        )
        if q_row is None:
            raise ValueError(f"Question {question.id} not found in DB")

        if action == "edit" and edited_text is not None:
            if st.session_state.active_tab == "answer":
                answer_row = sorted(q_row.answers, key=lambda a: a.answerid)[0] if q_row.answers else None
                if answer_row is None:
                    raise ValueError("No answer row found to edit")
                answer_row.answertext = edited_text
                session.add(answer_row)
            else:
                q_row.questiontextraw = edited_text
                q_row.questiontext = edited_text
                q_row.questiontextlatex = latex_text  # None clears it; a string sets it
                if is_mcq is not None:
                    q_row.ismcq = is_mcq
                session.add(q_row)

        target = st.session_state.get("pending_delete_target")
        if action == "delete":
            if target:
                t_type = target.get("type")
                t_index = int(target.get("index", -1))
                if t_type == "image":
                    img = (
                        session.query(QuestionImage)
                        .filter(QuestionImage.questionid == question.id)
                        .order_by(QuestionImage.imageid.asc())
                        .offset(t_index)
                        .limit(1)
                        .one_or_none()
                    )
                    if img is None:
                        raise ValueError("Image row not found for unlink")
                    session.delete(img)
                if t_type == "table":
                    tbl = (
                        session.query(QuestionTable)
                        .filter(QuestionTable.questionid == question.id)
                        .order_by(QuestionTable.tableid.asc())
                        .offset(t_index)
                        .limit(1)
                        .one_or_none()
                    )
                    if tbl is None:
                        raise ValueError("Table row not found for unlink")
                    rows = session.query(TableRow).filter(TableRow.tableid == tbl.tableid).all()
                    for row in rows:
                        session.delete(row)
                    session.delete(tbl)
            else:
                # Remove HITLReview rows first (FK constraint prevents deleting question while reviews reference it)
                session.query(HITLReview).filter(HITLReview.questionid == question.id).delete(synchronize_session=False)
                # Hard delete the question (cascades to answers, images, tables via ORM relationships)
                session.delete(q_row)
                return

        status_map = {
            "approve": "resolved",
            "reject": "rejected",
            "escalate": "pending",
            "edit": "resolved",
            "delete": "resolved",
        }
        review = HITLReview(
            examid=question.exam_id,
            questionid=question.id,
            sourcepdf=question.source_pdf,
            pagefrom=min(question.page_numbers) if question.page_numbers else None,
            pageto=max(question.page_numbers) if question.page_numbers else None,
            reviewtype="ui_review_action",
            status=status_map.get(action, "pending"),
            reason=str(entry.get("comment", "") or "UI review action"),
            proposeddata=entry,
            resolveddata={
                "ui_status": {
                    "approve": "approved",
                    "reject": "rejected",
                    "escalate": "escalated",
                    "edit": "edited",
                    "delete": "rejected",
                }.get(action, "pending")
            },
        )
        session.add(review)


def _restore_snapshot_to_db(snapshot: Dict[str, Any]) -> None:
    if not DB_AVAILABLE:
        return
    qid = int(snapshot["id"])
    with get_session() as session:
        q_row = (
            session.query(Question)
            .options(joinedload(Question.answers), joinedload(Question.images), joinedload(Question.tables).joinedload(QuestionTable.rows))
            .filter(Question.questionid == qid)
            .one_or_none()
        )
        if q_row is None:
            raise ValueError(f"Question {qid} not found for undo")

        q_row.questiontextraw = snapshot.get("question_text_raw")
        q_row.questiontext = snapshot.get("question_text_raw")
        q_row.questiontextlatex = snapshot.get("question_text_latex")
        session.add(q_row)

        answer_raw = snapshot.get("answer_text_raw")
        if q_row.answers and answer_raw is not None:
            q_row.answers[0].answertext = answer_raw
            session.add(q_row.answers[0])


_BARE_MATH_RE = re.compile(
    r"[A-Za-z0-9_]*"
    r"(?:\s*[-=+*/≈≤≥<>]?\s*)?"
    r"(?:\\[a-zA-Z,;! ]+(?:\{[^}]*\})*(?:\^(?:\{[^}]*\}|[A-Za-z0-9]))?(?:_(?:\{[^}]*\}|[A-Za-z0-9]))?[\s]*)+"
    r"[A-Za-z0-9_]*"
)


def _ensure_math_delimiters(text: str) -> str:
    """Wrap bare LaTeX math commands (no $ present) in $...$ delimiters."""
    if "$" in text:
        return text
    return _BARE_MATH_RE.sub(lambda m: f"${m.group(0).strip()}$", text)


def render_latex(text: str, force_latex: bool = False) -> None:
    if not text:
        st.caption("No content.")
        return

    has_dollar_math = "$" in text
    has_latex_commands = any(token in text for token in [r"\frac", r"\sqrt", r"\text", r"\alpha", r"\beta", r"\Delta", r"\circ", r"\times", r"\cdot", r"\int", r"\sum"])
    if not has_dollar_math and not has_latex_commands:
        st.markdown(text)
        return

    if has_latex_commands and not has_dollar_math:
        if force_latex:
            # This is intended LaTeX (from questiontextlatex) — try to add delimiters
            text = _ensure_math_delimiters(text)
        else:
            st.caption("⚠️ Raw LaTeX detected — use **Edit → Auto-format LaTeX** to render equations properly.")
            st.code(text, language="text")
            return

    normalized = text

    line_count = max(1, len(text.splitlines()))
    height = max(220, min(900, 120 + (line_count * 28) + (len(text) // 5)))
    safe_text = html.escape(normalized).replace("\n", "<br/>")
    components.html(
        f"""
<link rel="stylesheet"
  href="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css">
<script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.js"></script>
<script defer
  src="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/contrib/auto-render.min.js"
  onload="renderMathInElement(document.getElementById('latex-root'), {{
    throwOnError: false,
    delimiters: [
      {{left:'$$', right:'$$', display:true}},
      {{left:'$', right:'$', display:false}}
    ]
  }});"></script>
<style>
  html, body {{
    margin: 0;
    padding: 0;
    background: #ffffff;
    color: #0b0f19;
  }}
  #latex-root {{
    font-size: 16px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    padding: 12px;
    line-height: 1.75;
    color: #0b0f19 !important;
    font-weight: 600;
    background: #ffffff;
  }}
  .katex, .katex * {{
    color: #0b0f19 !important;
    font-weight: 600 !important;
  }}
</style>
<div id="latex-root">
  {safe_text}
</div>
""",
        height=height,
        scrolling=True,
    )


def render_diff(original: str, edited: str) -> None:
    if original == edited:
        st.caption("No changes detected.")
        return
    st.markdown(compute_diff(original, edited), unsafe_allow_html=True)


def compute_diff(original: str, edited: str) -> str:
    diff = difflib.unified_diff(
        (original or "").splitlines(),
        (edited or "").splitlines(),
        fromfile="original",
        tofile="edited",
        lineterm="",
    )
    lines = []
    for line in diff:
        esc = html.escape(line)
        if line.startswith("+++ ") or line.startswith("--- "):
            lines.append(f'<div style="color:#6c757d;">{esc}</div>')
        elif line.startswith("@@"):
            lines.append(f'<div style="color:#868e96;font-size:12px;">{esc}</div>')
        elif line.startswith("+"):
            lines.append(
                f'<div style="background:#e6ffe6;padding:1px 4px;font-weight:700;">{esc}</div>'
            )
        elif line.startswith("-"):
            lines.append(
                f'<div style="background:#ffe6e6;padding:1px 4px;text-decoration:line-through;">{esc}</div>'
            )
        else:
            lines.append(f'<div style="padding:1px 4px;">{esc}</div>')
    if not lines:
        return "<div>No textual diff output.</div>"
    return '<div style="font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px;">' + "".join(lines) + "</div>"


def execute_action(
    action: str,
    question: ReviewQuestion,
    reviewer: str,
    reason_code: str,
    comment: str,
    edited_text: Optional[str] = None,
    latex_text: Optional[str] = None,
    is_mcq: Optional[bool] = None,
) -> None:
    entry = {
        "reviewer": reviewer,
        "action": action,
        "reason_code": reason_code,
        "comment": comment,
        "timestamp": datetime.utcnow().isoformat(),
        "diff": compute_diff(question.question_text_raw, edited_text) if edited_text else None,
    }

    snapshot = asdict(question)
    undo_payload = {"question_id": question.id, "snapshot": snapshot, "entry": entry}
    st.session_state.undo_stack.append(undo_payload)
    if len(st.session_state.undo_stack) > 5:
        st.session_state.undo_stack.pop(0)

    candidate = copy.deepcopy(snapshot)
    action_to_status = {
        "approve": "approved",
        "reject": "rejected",
        "escalate": "escalated",
        "edit": "edited",
        "delete": "rejected",
    }
    candidate["status"] = action_to_status.get(action, "pending")
    candidate.setdefault("review_history", [])
    candidate["review_history"].append(entry)

    if edited_text is not None:
        if st.session_state.active_tab == "answer":
            candidate["answer_text_raw"] = edited_text
            candidate["answer_text_latex"] = None
        else:
            candidate["question_text_raw"] = edited_text
            candidate["question_text_latex"] = latex_text
            candidate["mcq_options"] = _extract_mcq_options(edited_text)
        if is_mcq is not None:
            candidate["is_mcq"] = is_mcq

    target = st.session_state.get("pending_delete_target")
    if action == "delete" and target:
        t_type = target.get("type")
        t_index = int(target.get("index", -1))
        if t_type == "image" and 0 <= t_index < len(candidate["image_refs"]):
            candidate["image_refs"].pop(t_index)
        if t_type == "table" and 0 <= t_index < len(candidate["table_refs"]):
            candidate["table_refs"].pop(t_index)

    try:
        _persist_action_to_db(
            action=action,
            question=question,
            entry=entry,
            edited_text=edited_text,
            latex_text=latex_text,
            is_mcq=is_mcq,
        )

        for k, v in candidate.items():
            setattr(question, k, v)

        q = st.session_state.queue
        q.pending = sum(1 for it in q.questions if it.status == "pending")
        q.approved = sum(1 for it in q.questions if it.status == "approved")
        q.rejected = sum(1 for it in q.questions if it.status == "rejected")
        q.escalated = sum(1 for it in q.questions if it.status == "escalated")
        q.needs_followup = q.escalated + sum(1 for it in q.questions if it.status == "edited")

        st.session_state.last_action_result = {
            "success": True,
            "message": f"{action.title()} saved.",
            "retry_payload": None,
        }
        if action in {"approve", "reject", "escalate"}:
            next_idx = st.session_state.current_index
            for idx, row in enumerate(st.session_state.queue.questions):
                if idx > st.session_state.current_index and row.status == "pending":
                    next_idx = idx
                    break
            st.session_state.current_index = min(next_idx, max(0, len(st.session_state.queue.questions) - 1))
        st.session_state.pending_action = None
        st.session_state.pending_delete_target = None
        st.session_state.edit_mode = False
        st.session_state.pop("edited_question", None)
        st.session_state.pop("edited_answer", None)
        st.session_state.pop("_confirm_comment_input", None)
    except Exception as e:
        st.session_state.last_action_result = {
            "success": False,
            "message": f"Save failed: {str(e)}. Your input is preserved.",
            "retry_payload": {
                "action": action,
                "question_id": question.id,
                "reviewer": reviewer,
                "reason_code": reason_code,
                "comment": comment,
                "edited_text": edited_text,
            },
        }


def render_login_screen() -> None:
    left, center, right = st.columns([2, 3, 2])
    with center:
        st.markdown("## Exam QA Review")
        name = st.text_input("Your name", key="login_name")
        if st.button("Start Reviewing", type="primary", use_container_width=True):
            if name.strip():
                st.session_state.reviewer_name = name.strip()
                st.rerun()
            else:
                st.warning("Please enter your name.")


def render_top_bar(question: ReviewQuestion) -> None:
    cols = st.columns([3, 1, 1, 1, 1, 1])
    pill = (
        f"{question.exam_board} · {question.subject} · {question.qualification} · "
        f"Q{question.question_number}{question.sub_question_number} · "
        f"Marks: {question.marks} · Pages: {question.page_numbers} · {Path(question.source_pdf).name}"
    )
    cols[0].caption(pill)

    status_cls = {
        "pending": "badge-pending",
        "approved": "badge-approved",
        "rejected": "badge-rejected",
        "escalated": "badge-escalated",
        "edited": "badge-edited",
    }.get(question.status, "badge-pending")
    cols[1].markdown(
        f'<span class="status-badge {status_cls}">{question.status.upper()}</span>',
        unsafe_allow_html=True,
    )
    cols[2].metric("Progress", f"{st.session_state.current_index + 1} / {st.session_state.queue.total}")
    cols[3].caption(
        f"⏳ {st.session_state.queue.pending}  ✓ {st.session_state.queue.approved}  ✗ {st.session_state.queue.rejected}"
    )
    cols[4].selectbox(
        label="Exam filter",
        options=st.session_state.exam_id_options,
        format_func=lambda x: "All Exams" if x == "all" else f"Exam {x}",
        key="selected_exam_id",
        label_visibility="collapsed",
    )
    cols[5].selectbox(
        label="Status filter",
        options=["all", "pending", "needs_followup"],
        format_func=lambda x: {"all": "All", "pending": "Pending", "needs_followup": "Needs followup"}[x],
        key="filter_status",
        label_visibility="collapsed",
    )
    st.caption(f"👤 {st.session_state.reviewer_name}")
    if st.session_state.undo_stack:
        if st.button("↩ Undo last action", use_container_width=False):
            undo_item = st.session_state.undo_stack.pop()
            qid = undo_item["question_id"]
            snapshot = undo_item["snapshot"]
            target = next((q for q in st.session_state.queue.questions if q.id == qid), None)
            if target is None:
                st.session_state.last_action_result = {"success": False, "message": "Undo failed: question not found.", "retry_payload": None}
                return
            try:
                _restore_snapshot_to_db(snapshot)
                for k, v in snapshot.items():
                    setattr(target, k, v)
                st.session_state.last_action_result = {"success": True, "message": "Last action undone.", "retry_payload": None}
            except Exception as e:
                st.session_state.undo_stack.append(undo_item)
                st.session_state.last_action_result = {"success": False, "message": f"Undo failed: {e}", "retry_payload": None}
    st.divider()


def render_navigation() -> None:
    nav_cols = st.columns([1, 6, 1])
    if nav_cols[0].button("← Prev", use_container_width=True):
        st.session_state.current_index = max(0, st.session_state.current_index - 1)
        st.session_state.pending_action = None
        st.session_state.last_action_result = None
        st.session_state.pending_delete_target = None
        st.rerun()
    if nav_cols[2].button("Next →", use_container_width=True):
        total = max(1, len(st.session_state.queue.questions))
        st.session_state.current_index = min(total - 1, st.session_state.current_index + 1)
        st.session_state.pending_action = None
        st.session_state.last_action_result = None
        st.session_state.pending_delete_target = None
        st.rerun()

    feedback_placeholder = st.empty()
    result = st.session_state.last_action_result
    if result:
        if result.get("success"):
            feedback_placeholder.success(f"{result.get('message')} (will clear on next navigation/action)")
        else:
            feedback_placeholder.error(result.get("message"))
            retry = result.get("retry_payload")
            if retry and st.button("Retry", key="retry_last_action"):
                q = next((row for row in st.session_state.queue.questions if row.id == retry["question_id"]), None)
                if q is not None:
                    execute_action(
                        action=retry["action"],
                        question=q,
                        reviewer=retry["reviewer"],
                        reason_code=retry["reason_code"],
                        comment=retry["comment"],
                        edited_text=retry.get("edited_text"),
                    )


def render_question_tab(question: ReviewQuestion) -> None:
    st.session_state.active_tab = "question"
    q_label = f"Q{question.question_number}{question.sub_question_number}"
    st.markdown(f"### {q_label}")
    if question.root_question_text_raw or question.root_question_text_latex:
        st.caption(f"Q{question.question_number} stem:")
        render_latex(question.root_question_text_latex or question.root_question_text_raw, force_latex=bool(question.root_question_text_latex))
        st.divider()
    if not st.session_state.edit_mode:
        if question.is_mcq and question.mcq_options:
            stem_raw = _split_mcq_stem(question.question_text_raw)
            if question.question_text_latex:
                stem_latex = _split_mcq_stem(question.question_text_latex)
                render_latex(stem_latex or question.question_text_latex, force_latex=True)
            elif stem_raw:
                render_latex(stem_raw)
            else:
                st.warning("No question text available.")
            st.markdown("**Options:**")
            for opt in question.mcq_options:
                st.markdown(f"- {opt}")
        elif question.question_text_latex:
            render_latex(question.question_text_latex, force_latex=True)
        elif question.question_text_raw:
            render_latex(question.question_text_raw)
        else:
            st.warning("No question text available.")

        b1, b2 = st.columns([3, 1])
        if b1.button("✏️ Edit Question", type="secondary"):
            st.session_state.edit_mode = True
            st.session_state.edited_question = question.question_text_raw
            st.session_state.edited_latex = question.question_text_latex or ""
            st.session_state.latex_suggestion = None
        is_mcq_current = question.is_mcq
        new_mcq = b2.checkbox("MCQ", value=is_mcq_current, key=f"mcq_toggle_{question.id}")
        if new_mcq != is_mcq_current:
            try:
                _save_metadata_to_db(question.id, ismcq=new_mcq)
                question.is_mcq = new_mcq
                st.rerun()
            except Exception as e:
                st.error(f"Could not save: {e}")
    else:
        st.info("Editing — modify text and/or LaTeX, then save.")
        c1, c2 = st.columns([1, 1])
        c1.text_area(
            "Raw text", value=st.session_state.edited_question,
            height=200, key="edited_question",
        )
        # Seed LaTeX field from auto-format suggestion if present
        latex_init = st.session_state.latex_suggestion or st.session_state.edited_latex
        c2.text_area(
            "LaTeX override", value=latex_init,
            height=200, key="edited_latex",
            placeholder="Leave blank to clear LaTeX. Use $...$ for inline math.",
        )
        if c2.button("🤖 Auto-format LaTeX", type="secondary"):
            with st.spinner("Formatting with AI..."):
                try:
                    st.session_state.latex_suggestion = _autoformat_latex(
                        st.session_state.edited_question or question.question_text_raw
                    )
                    st.rerun()
                except Exception as e:
                    st.error(f"Auto-format failed: {e}")

        latex_preview = st.session_state.get("edited_latex") or st.session_state.get("latex_suggestion")
        if latex_preview:
            with st.expander("LaTeX preview", expanded=True):
                preview_text = _split_mcq_stem(latex_preview) if st.session_state.get(f"edit_mcq_{question.id}") else latex_preview
                render_latex(preview_text or latex_preview, force_latex=True)

        with st.expander("Raw text diff"):
            render_diff(question.question_text_raw, st.session_state.edited_question)

        st.divider()
        st.caption("MCQ options")
        is_mcq_edit = st.checkbox("Mark as MCQ", value=question.is_mcq, key=f"edit_mcq_{question.id}")
        if is_mcq_edit:
            existing = question.mcq_options or []
            while len(existing) < 4:
                existing.append("")
            # Strip any leading "A. " / "A) " / "A " prefix — inputs show values only
            def _strip_opt(s: str) -> str:
                s = s.strip()
                return s[2:].strip() if len(s) > 2 and s[0] in "ABCD" and s[1] in ".) " else s
            mc1, mc2 = st.columns(2)
            mc1.text_input("A", value=_strip_opt(existing[0]), key="mcq_opt_a")
            mc1.text_input("B", value=_strip_opt(existing[1]), key="mcq_opt_b")
            mc2.text_input("C", value=_strip_opt(existing[2]), key="mcq_opt_c")
            mc2.text_input("D", value=_strip_opt(existing[3]), key="mcq_opt_d")

        b1, b2 = st.columns([1, 1])
        if b1.button("Cancel", type="secondary", use_container_width=True):
            st.session_state.edit_mode = False
            st.session_state.pop("edited_question", None)
            st.session_state.pop("edited_latex", None)
            st.session_state.latex_suggestion = None
            st.rerun()
        if b2.button("Save Edit", type="primary", use_container_width=True):
            raw_edit = st.session_state.edited_question
            latex_edit = st.session_state.get("edited_latex") or None

            if is_mcq_edit:
                stem = _split_mcq_stem(raw_edit)
                opts = [
                    st.session_state.get("mcq_opt_a", ""),
                    st.session_state.get("mcq_opt_b", ""),
                    st.session_state.get("mcq_opt_c", ""),
                    st.session_state.get("mcq_opt_d", ""),
                ]
                filled = [(i, o) for i, o in enumerate(opts) if o.strip()]
                if filled:
                    labels = "ABCD"
                    options_text = "\n".join(f"{labels[i]}. {o}" for i, o in filled)
                    raw_edit = f"{stem}\n{options_text}".strip() if stem else options_text

            execute_action(
                action="edit",
                question=question,
                reviewer=st.session_state.reviewer_name,
                reason_code="formatting_error",
                comment="Question text edited.",
                edited_text=raw_edit,
                latex_text=latex_edit,
                is_mcq=is_mcq_edit,
            )
            st.session_state.pop("edited_latex", None)
            st.session_state.latex_suggestion = None


def render_answer_tab(question: ReviewQuestion) -> None:
    st.session_state.active_tab = "answer"
    if not question.answer_text_raw and not question.answer_text_latex:
        st.info("No answer / mark scheme linked to this question.")
        return

    show_both = st.checkbox("Show raw text alongside LaTeX", key=f"show_raw_{question.id}")
    if not st.session_state.edit_mode:
        if show_both:
            a1, a2 = st.columns([1, 1])
            with a1:
                if question.answer_text_latex:
                    render_latex(question.answer_text_latex, force_latex=True)
            with a2:
                if question.answer_text_raw:
                    st.code(question.answer_text_raw, language="text")
        else:
            if question.answer_text_latex:
                render_latex(question.answer_text_latex)
            elif question.answer_text_raw:
                st.code(question.answer_text_raw, language="text")

        if st.button("✏️ Edit Answer", type="secondary"):
            st.session_state.edit_mode = True
            st.session_state.edited_answer = question.answer_text_raw or ""
    else:
        st.info("Editing — changes shown as diff before save")
        c1, c2 = st.columns([1, 1])
        c1.text_area("Original (read-only)", value=question.answer_text_raw or "", height=200, disabled=True, key=f"orig_a_{question.id}")
        c2.text_area("Your edit", value=st.session_state.edited_answer, height=200, key="edited_answer")
        with st.expander("Diff preview", expanded=True):
            render_diff(question.answer_text_raw or "", st.session_state.edited_answer)
        b1, b2 = st.columns([1, 1])
        if b1.button("Cancel", type="secondary", use_container_width=True, key=f"cancel_a_{question.id}"):
            st.session_state.edit_mode = False
            st.session_state.pop("edited_answer", None)
        if b2.button("Save Edit", type="primary", use_container_width=True, key=f"save_a_{question.id}"):
            execute_action(
                action="edit",
                question=question,
                reviewer=st.session_state.reviewer_name,
                reason_code="formatting_error",
                comment="Answer text edited.",
                edited_text=st.session_state.edited_answer,
            )


def render_media_tab(question: ReviewQuestion) -> None:
    images_open = len(question.image_refs) > 0
    with st.expander(f"Images ({len(question.image_refs)})", expanded=images_open):
        if not question.image_refs:
            st.caption("No images linked")
        for i, image_ref in enumerate(question.image_refs):
            c1, c2 = st.columns([3, 1])
            with c1:
                img_path = image_ref.get("image_path", "")
                try:
                    p = Path(img_path)
                    if not p.exists():
                        raise FileNotFoundError(img_path)
                    st.image(str(p), use_container_width=True)
                except FileNotFoundError:
                    st.warning(f"Image not found: {img_path}")
            with c2:
                st.caption(f"Page {image_ref.get('page_number')} · Index {image_ref.get('image_index')}")
                if st.button("Unlink", key=f"unlink_img_{i}"):
                    st.session_state.pending_action = "delete"
                    st.session_state.pending_delete_target = {"type": "image", "index": i}
                    st.session_state["_confirm_comment_input"] = f"Unlink image ref {i}"

    tables_open = len(question.table_refs) > 0
    with st.expander(f"Tables ({len(question.table_refs)})", expanded=tables_open):
        if not question.table_refs:
            st.caption("No tables linked")
        for i, table_ref in enumerate(question.table_refs):
            st.caption(f"Page {table_ref.get('page_number')} · Table {table_ref.get('table_index')}")
            rows = table_ref.get("table_rows", [])
            if rows:
                if len(rows) > 1 and isinstance(rows[0], list):
                    df = pd.DataFrame(rows[1:], columns=rows[0])
                else:
                    df = pd.DataFrame(rows)
                st.dataframe(df, use_container_width=True, hide_index=True)
            else:
                st.caption("Empty table rows")
            if st.button("Unlink", key=f"unlink_tbl_{i}"):
                st.session_state.pending_action = "delete"
                st.session_state.pending_delete_target = {"type": "table", "index": i}
                st.session_state["_confirm_comment_input"] = f"Unlink table ref {i}"


def render_history_tab(question: ReviewQuestion) -> None:
    if not question.review_history:
        st.info("No review history yet.")
        return
    for entry in list(reversed(question.review_history)):
        st.markdown("---")
        with st.container():
            st.markdown(f"**{str(entry.get('action', '')).upper()}** by {entry.get('reviewer', 'Unknown')} at {entry.get('timestamp', '')}")
            if entry.get("reason_code"):
                st.write(f"Reason: {entry.get('reason_code')}")
            if entry.get("comment"):
                st.caption(entry.get("comment"))
            if entry.get("diff"):
                with st.expander("View changes", expanded=False):
                    st.markdown(entry.get("diff"), unsafe_allow_html=True)


def render_action_panel(question: ReviewQuestion) -> None:
    st.divider()
    if st.session_state.pending_action is None:
        cols = st.columns([1, 1, 1, 1])
        if cols[0].button("✓ Approve", type="primary", use_container_width=True):
            execute_action(
                action="approve",
                question=question,
                reviewer=st.session_state.reviewer_name,
                reason_code="",
                comment="Approved.",
            )
            st.rerun()
        if cols[1].button("✗ Reject", type="secondary", use_container_width=True):
            st.session_state.pending_action = "reject"
            st.rerun()
        if cols[2].button("↑ Escalate", type="secondary", use_container_width=True):
            st.session_state.pending_action = "escalate"
            st.rerun()
        if cols[3].button("🗑 Delete", type="secondary", use_container_width=True):
            st.session_state.pending_action = "delete"
            st.rerun()
    else:
        st.markdown('<div class="confirm-panel">', unsafe_allow_html=True)
        st.warning(f"You are about to {str(st.session_state.pending_action).upper()} this question.")
        if st.session_state.pending_action in {"reject", "escalate", "delete"}:
            st.selectbox("Reason", options=REASON_CODES, key="reason_code")
        st.text_area(
            "Comment (required)",
            key="_confirm_comment_input",
            placeholder="Describe what is wrong or what needs follow-up...",
            height=80,
        )
        comment_empty = not str(st.session_state.get("_confirm_comment_input", "")).strip()
        if comment_empty:
            st.caption("Type a comment above to enable the confirm button.")
        c1, c2 = st.columns([1, 1])
        if c1.button("Cancel", type="secondary", use_container_width=True):
            st.session_state.pending_action = None
            st.session_state.pending_delete_target = None
            st.rerun()
        if c2.button(
            f"Confirm {str(st.session_state.pending_action).title()}",
            type="primary",
            use_container_width=True,
            disabled=comment_empty,
        ):
            execute_action(
                action=st.session_state.pending_action,
                question=question,
                reviewer=st.session_state.reviewer_name,
                reason_code=st.session_state.reason_code,
                comment=st.session_state.get("_confirm_comment_input", ""),
            )
            st.rerun()
        st.markdown("</div>", unsafe_allow_html=True)


def main() -> None:
    init_state()
    st.markdown("<div style='height: 0.35rem;'></div>", unsafe_allow_html=True)

    if not st.session_state.reviewer_name:
        render_login_screen()
        return

    st.radio(
        "Workspace",
        ["Operations Dashboard", "Review Queue"],
        horizontal=True,
        key="workspace_view",
        label_visibility="collapsed",
    )

    if st.session_state.workspace_view == "Operations Dashboard":
        render_operations_dashboard()
        return

    try:
        exam_ids = _load_exam_ids_from_postgres()
        st.session_state.exam_id_options = ["all"] + exam_ids
    except Exception as e:
        st.error(f"Failed to load exam IDs from Postgres: {e}")
        st.stop()

    if st.session_state.selected_exam_id not in st.session_state.exam_id_options:
        st.session_state.selected_exam_id = "all"

    if (
        st.session_state.queue is None
        or st.session_state.last_loaded_exam_id != st.session_state.selected_exam_id
    ):
        try:
            st.session_state.queue = _load_queue_from_postgres(limit=2000)
            st.session_state.last_loaded_exam_id = st.session_state.selected_exam_id
            st.session_state.use_mock_data = False
        except Exception as e:
            st.error(f"Failed to load review queue from Postgres: {e}")
            st.stop()

    if not st.session_state.queue.questions:
        st.info("No review questions available.")
        return

    visible_indices = []
    for i, q in enumerate(st.session_state.queue.questions):
        status_ok = True
        if st.session_state.filter_status == "pending":
            status_ok = q.status == "pending"
        elif st.session_state.filter_status == "needs_followup":
            status_ok = q.status in {"escalated", "edited"}
        if status_ok:
            visible_indices.append(i)
    if not visible_indices:
        st.info("No questions match current filter.")
        return

    st.session_state.current_index = max(0, min(st.session_state.current_index, len(st.session_state.queue.questions) - 1))
    if st.session_state.current_index not in visible_indices:
        st.session_state.current_index = visible_indices[0]
    current_question = st.session_state.queue.questions[st.session_state.current_index]

    render_top_bar(current_question)
    render_navigation()

    tabs = st.tabs(["📝 Question", "✅ Answer", "🖼 Media", "🕐 History"])
    with tabs[0]:
        render_question_tab(current_question)
    with tabs[1]:
        render_answer_tab(current_question)
    with tabs[2]:
        render_media_tab(current_question)
    with tabs[3]:
        render_history_tab(current_question)

    render_action_panel(current_question)


if __name__ == "__main__":
    main()
