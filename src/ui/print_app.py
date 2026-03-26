"""Standalone question-paper builder / print app.

Run with:
    streamlit run src/ui/print_app.py

No separate API server needed — HTML is generated in-memory and offered as a
download.  The browser's built-in Print / Save-as-PDF handles the rest.
"""
from __future__ import annotations

import base64
import html
import random
import sys
from pathlib import Path
from typing import List, Optional

import streamlit as st
from sqlalchemy import distinct as _sa_distinct
from sqlalchemy.orm import joinedload

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

st.set_page_config(
    page_title="Question Paper Builder",
    layout="wide",
    initial_sidebar_state="collapsed",
)

st.markdown(
    """
<style>
.block-container { padding-top: 2rem; }
</style>
""",
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# DB bootstrap
# ---------------------------------------------------------------------------
try:
    from src.database.models import Exam, MarkingScheme, Question, QuestionTable, TableRow
    from src.database.session import get_session, init_db

    DB_AVAILABLE = True
    _DB_ERROR = ""
    try:
        init_db()
    except Exception:
        pass
except Exception as _exc:
    DB_AVAILABLE = False
    _DB_ERROR = str(_exc)


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------

@st.cache_data(ttl=300)
def _load_filter_options() -> dict:
    if not DB_AVAILABLE:
        return {
            "subjects": [], "qualifications": [], "categories": [],
            "difficulties": [], "year_min": 2017, "year_max": 2024,
        }
    with get_session() as s:
        subjects = sorted(
            r[0] for r in s.query(_sa_distinct(Exam.subject)).filter(Exam.subject.isnot(None)).all()
        )
        qualifications = sorted(
            r[0] for r in s.query(_sa_distinct(Exam.qualificationlevel))
            .filter(Exam.qualificationlevel.isnot(None)).all()
        )
        categories = sorted(
            r[0] for r in s.query(_sa_distinct(Question.category))
            .filter(Question.category.isnot(None)).all()
        )
        difficulties = sorted(
            r[0] for r in s.query(_sa_distinct(Question.difficultylevel))
            .filter(Question.difficultylevel.isnot(None)).all()
        )
        years = [r[0] for r in s.query(Exam.examyear).filter(Exam.examyear.isnot(None)).all()]
    return {
        "subjects": subjects,
        "qualifications": qualifications,
        "categories": categories,
        "difficulties": difficulties,
        "year_min": min(years) if years else 2017,
        "year_max": max(years) if years else 2024,
    }


def _query_questions(
    subjects: list,
    qualifications: list,
    categories: list,
    difficulties: list,
    year_min: int,
    year_max: int,
    marks_min: int,
    marks_max: int,
    question_type: str,  # "All" | "MCQ" | "Written"
) -> list:
    if not DB_AVAILABLE:
        return []
    with get_session() as s:
        q = (
            s.query(Question)
            .join(Exam, Question.examid == Exam.examid)
            .options(
                joinedload(Question.exam),
                joinedload(Question.images),
                joinedload(Question.tables),
            )
            .filter(Exam.examyear >= year_min, Exam.examyear <= year_max)
            .filter((Question.is_placeholder == False) | Question.is_placeholder.is_(None))  # noqa: E712
        )
        if subjects:
            q = q.filter(Exam.subject.in_(subjects))
        if qualifications:
            q = q.filter(Exam.qualificationlevel.in_(qualifications))
        if categories:
            q = q.filter(Question.category.in_(categories))
        if difficulties:
            q = q.filter(Question.difficultylevel.in_(difficulties))
        if marks_min > 1 or marks_max < 25:
            q = q.filter(Question.marks >= marks_min, Question.marks <= marks_max)
        if question_type == "MCQ":
            q = q.filter(Question.ismcq == True)  # noqa: E712
        elif question_type == "Written":
            q = q.filter((Question.ismcq == False) | Question.ismcq.is_(None))  # noqa: E712
        return q.order_by(Exam.examyear, Question.questionnumber, Question.subquestionnumber).all()


def _load_full_questions(question_ids: list) -> list:
    """Reload questions with all related data needed for HTML generation."""
    if not DB_AVAILABLE or not question_ids:
        return []
    with get_session() as s:
        rows = (
            s.query(Question)
            .options(
                joinedload(Question.exam),
                joinedload(Question.answers),
                joinedload(Question.markingscheme).joinedload(MarkingScheme.levels),
                joinedload(Question.images),
                joinedload(Question.tables).joinedload(QuestionTable.rows),
            )
            .filter(Question.questionid.in_(question_ids))
            .filter((Question.is_placeholder == False) | Question.is_placeholder.is_(None))  # noqa: E712
            .all()
        )
        order = {qid: i for i, qid in enumerate(question_ids)}
        rows.sort(key=lambda q: order.get(q.questionid, 9999))
        return rows


# ---------------------------------------------------------------------------
# MCQ option parsing (mirrors review_app logic)
# ---------------------------------------------------------------------------

def _extract_mcq_options(text: str) -> list[str]:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    opts = [
        ln for ln in lines
        if len(ln) > 2 and ln[0] in {"A", "B", "C", "D"} and ln[1] in {".", ")"}
    ]
    return opts if len(opts) >= 2 else []


def _split_mcq_stem(text: str) -> str:
    lines = (text or "").splitlines()
    return "\n".join(
        ln for ln in lines
        if not (len(ln.strip()) > 2 and ln.strip()[0] in "ABCD" and ln.strip()[1] in ".)")
    ).strip()


# ---------------------------------------------------------------------------
# HTML generation helpers
# ---------------------------------------------------------------------------

def _img_tag(image_path: str) -> str:
    """Return an <img> tag with base64-embedded data so the HTML file is self-contained."""
    try:
        p = Path(image_path)
        if not p.is_absolute():
            p = ROOT / p
        if not p.exists():
            return f"<p class='img-missing'>[Image not found: {html.escape(image_path)}]</p>"
        suffix = p.suffix.lower().lstrip(".")
        mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "gif": "gif", "webp": "webp"}.get(suffix, "png")
        b64 = base64.b64encode(p.read_bytes()).decode()
        return f'<img src="data:image/{mime};base64,{b64}" class="q-image" alt="question image">'
    except Exception as exc:
        return f"<p class='img-missing'>[Image error: {html.escape(str(exc))}]</p>"


def _table_html(tbl: QuestionTable) -> str:
    rows = sorted(tbl.rows, key=lambda r: r.rowid)
    if not rows:
        return ""
    parsed: list[list[str]] = []
    for row in rows:
        rd = row.rowdata
        if isinstance(rd, list):
            parsed.append([str(c) for c in rd])
        elif isinstance(rd, dict):
            parsed.append([str(v) for v in rd.values()])
        elif rd is not None:
            parsed.append([str(rd)])
    if not parsed:
        return ""
    header, body_rows = parsed[0], parsed[1:] if len(parsed) > 1 else []
    th = "".join(f"<th>{html.escape(c)}</th>" for c in header)
    tbody = "".join(
        "<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in row) + "</tr>"
        for row in body_rows
    )
    return f'<table class="q-table"><thead><tr>{th}</tr></thead><tbody>{tbody}</tbody></table>'


def _ms_html(q: Question) -> str:
    parts = []
    if q.markingscheme:
        if q.markingscheme.indicativecontent:
            parts.append(
                f"<p><strong>Indicative content:</strong> "
                f"{html.escape(q.markingscheme.indicativecontent)}</p>"
            )
        for lvl in sorted(q.markingscheme.levels, key=lambda l: l.level or 0):
            parts.append(
                f"<p>Level {lvl.level} ({html.escape(lvl.marksrange or '')}): "
                f"{html.escape(lvl.descriptor or '')}</p>"
            )
    elif q.answers:
        for ans in q.answers:
            parts.append(f"<p>{html.escape(ans.answertext or '')}</p>")
    return "".join(parts) or "<p><em>No mark scheme available.</em></p>"


_KATEX_CDN = "https://cdn.jsdelivr.net/npm/katex@0.16.9/dist"

_BASE_CSS = """
body {
  font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
  max-width: 820px; margin: 0 auto; padding: 2rem; color: #0b0f19;
}
h1 { font-size: 1.5rem; margin-bottom: 0.25rem; }
.meta { color: #666; font-size: 0.9rem; margin-bottom: 2rem; }
.question-block {
  margin-bottom: 2rem; padding-bottom: 1.5rem;
  border-bottom: 1px solid #dee2e6; page-break-inside: avoid;
}
.question-header {
  display: flex; justify-content: space-between;
  font-weight: 700; margin-bottom: 0.4rem;
}
.question-source { font-size: 0.78rem; color: #868e96; margin-bottom: 0.5rem; }
.marks-badge {
  background: #f1f3f5; padding: 2px 10px;
  border-radius: 4px; font-size: 0.82em;
}
.mcq-badge {
  background: #d3f9d8; color: #1b5e20;
  padding: 2px 8px; border-radius: 4px; font-size: 0.78em; margin-left: 6px;
}
.question-text { line-height: 1.75; }
.mcq-options { margin-top: 0.6rem; padding-left: 1rem; }
.mcq-options li { margin-bottom: 0.3rem; list-style: none; }
.q-image {
  max-width: 100%; height: auto;
  margin: 0.75rem 0; border: 1px solid #dee2e6; border-radius: 4px;
  page-break-inside: avoid;
}
.img-missing { color: #868e96; font-size: 0.85rem; font-style: italic; }
.q-table {
  border-collapse: collapse; width: 100%;
  margin: 0.75rem 0; font-size: 0.9rem;
}
.q-table th, .q-table td {
  border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;
}
.q-table thead { background: #f1f3f5; font-weight: 700; }
.blank-line { border-bottom: 1px solid #adb5bd; height: 1.8em; margin-top: 0.3rem; }
.mark-scheme {
  background: #f8f9fa; border-left: 3px solid #339af0;
  padding: 0.75rem 1rem; margin-top: 0.75rem; font-size: 0.9rem;
}
.category-header {
  font-size: 1.2rem; font-weight: 700; margin: 2.5rem 0 1rem;
  padding-bottom: 0.4rem; border-bottom: 2px solid #339af0; color: #1971c2;
}
.print-btn {
  position: fixed; top: 1rem; right: 1rem; padding: 0.5rem 1.25rem;
  background: #339af0; color: white; border: none; border-radius: 6px;
  cursor: pointer; font-size: 0.95rem; z-index: 999;
}
@media print {
  .print-btn { display: none; }
  body { padding: 1rem; max-width: 100%; }
}
"""


def build_html(questions: list, options: dict) -> str:
    title = html.escape(options.get("title", "Practice Questions"))
    include_ms = options.get("include_mark_scheme", False)
    group_by_cat = options.get("group_by_category", False)
    blank_lines = int(options.get("blank_answer_lines", 0))
    show_source = options.get("show_source", True)

    qs = list(questions)
    if options.get("randomise"):
        random.shuffle(qs)

    blocks: list[str] = []
    last_cat = None
    for i, q in enumerate(qs, 1):
        cat = q.category or "Uncategorised"
        if group_by_cat and cat != last_cat:
            blocks.append(f'<div class="category-header">{html.escape(cat)}</div>')
            last_cat = cat

        subq = f"({chr(96 + q.subquestionnumber)})" if q.subquestionnumber else ""
        marks_str = f"{q.marks} mark{'s' if (q.marks or 0) != 1 else ''}" if q.marks else ""
        is_mcq = bool(q.ismcq)

        # --- source line ---
        source_html = ""
        if show_source and q.exam:
            ex = q.exam
            src_parts = list(filter(None, [
                ex.examboard, ex.subject, ex.qualificationlevel,
                str(ex.examyear) if ex.examyear else None,
                f"Paper {ex.papernumber}" if ex.papernumber else None,
            ]))
            source_html = f"<div class='question-source'>{html.escape(', '.join(src_parts))}</div>"

        # --- question text + MCQ options ---
        raw_text = (q.questiontextlatex or q.questiontextraw or "").strip()
        if is_mcq:
            stem = _split_mcq_stem(raw_text) or raw_text
            opts = _extract_mcq_options(q.questiontextraw or "")
            q_text = html.escape(stem).replace("\n", "<br>")
            opts_html = (
                "<ul class='mcq-options'>"
                + "".join(f"<li>{html.escape(o)}</li>" for o in opts)
                + "</ul>"
            ) if opts else ""
        else:
            q_text = html.escape(raw_text).replace("\n", "<br>")
            opts_html = ""

        # --- images ---
        images_html = ""
        if hasattr(q, "images") and q.images:
            for img in sorted(q.images, key=lambda x: x.imageid):
                images_html += _img_tag(img.imagepath or "")

        # --- tables ---
        tables_html = ""
        if hasattr(q, "tables") and q.tables:
            for tbl in sorted(q.tables, key=lambda t: t.tableid):
                tables_html += _table_html(tbl)

        # --- blank answer lines ---
        blank_html = "".join("<div class='blank-line'></div>" * blank_lines)

        mcq_badge = "<span class='mcq-badge'>MCQ</span>" if is_mcq else ""

        blocks.append(
            f"""<div class="question-block">
  <div class="question-header">
    <span>Q{i} &nbsp; Q{q.questionnumber}{subq}{mcq_badge}</span>
    {"<span class='marks-badge'>" + marks_str + "</span>" if marks_str else ""}
  </div>
  {source_html}
  {images_html}
  {tables_html}
  <div class="question-text">{q_text}</div>
  {opts_html}
  {"<div class='blank-lines'>" + blank_html + "</div>" if blank_lines else ""}
  {"<div class='mark-scheme'><strong>Mark Scheme:</strong>" + _ms_html(q) + "</div>" if include_ms else ""}
</div>"""
        )

    total_marks = sum(q.marks or 0 for q in qs)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>{title}</title>
  <link rel="stylesheet" href="{_KATEX_CDN}/katex.min.css">
  <script defer src="{_KATEX_CDN}/katex.min.js"></script>
  <script defer src="{_KATEX_CDN}/contrib/auto-render.min.js"
    onload="renderMathInElement(document.body, {{
      throwOnError: false,
      delimiters: [
        {{left:'$$',right:'$$',display:true}},
        {{left:'$',right:'$',display:false}}
      ]
    }});"></script>
  <style>{_BASE_CSS}</style>
</head>
<body>
  <button class="print-btn" onclick="window.print()">Print / Save PDF</button>
  <h1>{title}</h1>
  <p class="meta">{len(qs)} questions &nbsp;|&nbsp; {total_marks} marks total</p>
  {"".join(blocks)}
</body>
</html>"""


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def main() -> None:
    st.title("Question Paper Builder")

    if not DB_AVAILABLE:
        st.error(f"Database not available: {_DB_ERROR}")
        return

    opts = _load_filter_options()
    yr_min, yr_max = opts["year_min"], opts["year_max"]

    # ---- Sidebar filters ---------------------------------------------------
    with st.sidebar:
        st.header("Filters")

        subjects = st.multiselect("Subject", opts["subjects"], placeholder="All subjects")
        qualifications = st.multiselect("Level", opts["qualifications"], placeholder="All levels")
        categories = st.multiselect("Category", opts["categories"], placeholder="All categories")
        difficulties = st.multiselect("Difficulty", opts["difficulties"], placeholder="All difficulties")
        question_type = st.radio("Question type", ["All", "MCQ", "Written"], horizontal=True)
        year_range = st.slider("Year range", yr_min, yr_max, (yr_min, yr_max))
        marks_range = st.slider("Marks per question", 1, 25, (1, 25))

        st.divider()
        if st.button("Search", type="primary", use_container_width=True):
            rows = _query_questions(
                subjects, qualifications, categories, difficulties,
                year_range[0], year_range[1], marks_range[0], marks_range[1],
                question_type,
            )
            st.session_state.pq_rows = rows
            st.session_state.pq_selected = [r.questionid for r in rows]

    rows: list = st.session_state.get("pq_rows", [])
    selected_ids: list = st.session_state.get("pq_selected", [])

    # ---- Main area ---------------------------------------------------------
    col_left, col_right = st.columns([3, 2], gap="large")

    with col_left:
        if not rows:
            st.info("Use the filters in the sidebar and click **Search** to find questions.")
            return

        total_marks = sum(r.marks or 0 for r in rows)
        st.success(f"**{len(rows)} questions** matched — **{total_marks} marks** total")

        # Quick select/deselect all
        ca, cb = st.columns(2)
        if ca.button("Select all", use_container_width=True):
            st.session_state.pq_selected = [r.questionid for r in rows]
            st.rerun()
        if cb.button("Deselect all", use_container_width=True):
            st.session_state.pq_selected = []
            st.rerun()

        st.subheader("Questions")
        st.caption("Uncheck any questions you want to exclude from the paper.")

        new_selected: list[int] = []
        for r in rows:
            exam = r.exam
            source = ""
            if exam:
                src_parts = list(filter(None, [
                    exam.examboard, exam.subject,
                    str(exam.examyear) if exam.examyear else None,
                    f"P{exam.papernumber}" if exam.papernumber else None,
                ]))
                source = " · ".join(src_parts)
            subq = f"({chr(96 + r.subquestionnumber)})" if r.subquestionnumber else ""
            mcq_tag = " · MCQ" if r.ismcq else ""
            has_img = " · 🖼" if (hasattr(r, "images") and r.images) else ""
            has_tbl = " · 📊" if (hasattr(r, "tables") and r.tables) else ""
            label = (
                f"**Q{r.questionnumber}{subq}**{mcq_tag}"
                f"{' · ' + (r.category or '') if r.category else ''}"
                f"{' · ' + (r.difficultylevel or '') if r.difficultylevel else ''}"
                f" · {r.marks or 0} mk"
                f"{has_img}{has_tbl}"
                f"{' · ' + source if source else ''}"
            )
            checked = st.checkbox(
                label,
                value=(r.questionid in selected_ids),
                key=f"sel_{r.questionid}",
            )
            if checked:
                new_selected.append(r.questionid)

        st.session_state.pq_selected = new_selected
        sel_marks = sum(r.marks or 0 for r in rows if r.questionid in new_selected)
        st.caption(f"{len(new_selected)} selected — {sel_marks} marks")

    with col_right:
        if not rows:
            return

        st.subheader("Paper options")
        title = st.text_input("Paper title", value="Practice Questions")
        include_ms = st.checkbox("Include mark scheme / answers")
        group_by_cat = st.checkbox("Group by category")
        show_source = st.checkbox("Show source exam reference", value=True)
        randomise = st.checkbox("Randomise question order")
        blank_lines = st.number_input(
            "Blank answer lines per question (written Qs)", min_value=0, max_value=20, value=0
        )

        st.divider()

        if not new_selected:
            st.warning("No questions selected.")
        else:
            options = {
                "title": title,
                "include_mark_scheme": include_ms,
                "group_by_category": group_by_cat,
                "show_source": show_source,
                "randomise": randomise,
                "blank_answer_lines": int(blank_lines),
            }

            if st.button("Generate paper", type="primary", use_container_width=True):
                with st.spinner("Building paper…"):
                    full_qs = _load_full_questions(new_selected)
                    html_content = build_html(full_qs, options)
                st.session_state.pq_html = html_content

            if "pq_html" in st.session_state:
                safe_title = title.replace(" ", "_").replace("/", "-")[:40]
                st.download_button(
                    label="⬇ Download HTML (open in browser to print / save PDF)",
                    data=st.session_state.pq_html,
                    file_name=f"{safe_title}.html",
                    mime="text/html",
                    use_container_width=True,
                )

                st.divider()
                st.subheader("Preview")
                st.caption(
                    "Live preview — images and tables are embedded. "
                    "Math renders fully in the downloaded file."
                )
                st.components.v1.html(
                    st.session_state.pq_html,
                    height=600,
                    scrolling=True,
                )


if __name__ == "__main__":
    main()
