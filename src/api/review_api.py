from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from src.database.models import (
    Answer,
    Exam,
    HITLReview,
    MarkingScheme,
    Question,
    QuestionImage,
    QuestionTable,
    TableRow,
)
from src.database.session import SessionLocal

DocType = Literal["all", "question_paper", "mark_scheme"]


def get_db() -> Session:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class ExamSummaryOut(BaseModel):
    examid: int
    examboard: Optional[str]
    subject: Optional[str]
    qualificationlevel: Optional[str]
    tier: Optional[str]
    papernumber: Optional[str]
    exammonth: Optional[str]
    examyear: Optional[int]
    question_count: int
    answer_count: int
    mark_scheme_count: int
    hitl_count: int


class ReviewItemOut(BaseModel):
    examid: int
    questionnumber: int
    question_ids: List[int]
    subquestion_count: int
    answer_count: int
    mark_scheme_count: int
    hitl_count: int
    unresolved_hitl_count: int
    pages: List[str] = Field(default_factory=list)


class LevelOut(BaseModel):
    level: int
    descriptor: Optional[str]
    marksrange: Optional[str]


class MarkingSchemeOut(BaseModel):
    markingschemeid: int
    indicativecontent: Optional[str]
    levels: List[LevelOut] = Field(default_factory=list)


class AnswerOut(BaseModel):
    answerid: int
    answertext: str
    extrainformation: Optional[str]
    mark: int
    ao: str
    specref: str


class QuestionImageOut(BaseModel):
    imageid: int
    page: Optional[int]
    imagepath: Optional[str]


class QuestionTableOut(BaseModel):
    tableid: int
    page: Optional[int]
    tableindex: Optional[int]
    rows: List[Dict[str, Any]]


class QuestionOut(BaseModel):
    questionid: int
    questionnumber: Optional[int]
    subquestionnumber: Optional[int]
    questiontext: Optional[str]
    pagenumbers: Optional[str]
    marks: Optional[int]
    totalmarks: Optional[int]
    category: Optional[str]
    subcategory: Optional[str]
    difficultylevel: Optional[str]
    answers: List[AnswerOut]
    marking_scheme: Optional[MarkingSchemeOut]
    images: List[QuestionImageOut]
    tables: List[QuestionTableOut]


class QuestionGroupOut(BaseModel):
    examid: int
    questionnumber: int
    questions: List[QuestionOut]


class QuestionPatchIn(BaseModel):
    questiontext: Optional[str] = None
    marks: Optional[int] = None
    totalmarks: Optional[int] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    difficultylevel: Optional[str] = None


class AnswerPatchIn(BaseModel):
    answertext: Optional[str] = None
    extrainformation: Optional[str] = None
    mark: Optional[int] = None
    ao: Optional[str] = None
    specref: Optional[str] = None


class HitlCreateIn(BaseModel):
    examid: Optional[int] = None
    questionid: Optional[int] = None
    sourcepdf: Optional[str] = None
    pagefrom: Optional[int] = None
    pageto: Optional[int] = None
    reviewtype: str
    reason: str
    proposeddata: Optional[Dict[str, Any]] = None


class HitlStatusPatchIn(BaseModel):
    status: Literal["pending", "resolved", "rejected"]
    resolution_note: Optional[str] = None


class HitlOut(BaseModel):
    reviewid: int
    examid: Optional[int]
    questionid: Optional[int]
    sourcepdf: Optional[str]
    pagefrom: Optional[int]
    pageto: Optional[int]
    reviewtype: str
    status: str
    reason: str
    proposeddata: Optional[Dict[str, Any]]
    resolveddata: Optional[Dict[str, Any]]


class ImageReplaceIn(BaseModel):
    imagepath: str


class TableRowsIn(BaseModel):
    rows: List[List[str]]


app = FastAPI(title="HITL Review API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _exam_doc_type(question_count: int, answer_count: int, mark_scheme_count: int) -> str:
    if answer_count > 0 or mark_scheme_count > 0:
        return "mark_scheme"
    if question_count > 0:
        return "question_paper"
    return "all"


@app.get("/api/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/api/exams", response_model=List[ExamSummaryOut])
def list_exams(
    doc_type: DocType = "all",
    db: Session = Depends(get_db),
) -> List[ExamSummaryOut]:
    exams = db.query(Exam).order_by(Exam.examid.desc()).all()
    out: List[ExamSummaryOut] = []

    for e in exams:
        q_count = db.query(func.count(Question.questionid)).filter(Question.examid == e.examid).scalar() or 0
        a_count = (
            db.query(func.count(Answer.answerid))
            .join(Question, Answer.questionid == Question.questionid)
            .filter(Question.examid == e.examid)
            .scalar()
            or 0
        )
        ms_count = (
            db.query(func.count(MarkingScheme.markingschemeid))
            .join(Question, MarkingScheme.questionid == Question.questionid)
            .filter(Question.examid == e.examid)
            .scalar()
            or 0
        )
        h_count = db.query(func.count(HITLReview.reviewid)).filter(HITLReview.examid == e.examid).scalar() or 0

        inferred = _exam_doc_type(q_count, a_count, ms_count)
        if doc_type != "all" and inferred != doc_type:
            continue

        out.append(
            ExamSummaryOut(
                examid=e.examid,
                examboard=e.examboard,
                subject=e.subject,
                qualificationlevel=e.qualificationlevel,
                tier=e.tier,
                papernumber=e.papernumber,
                exammonth=e.exammonth,
                examyear=e.examyear,
                question_count=q_count,
                answer_count=a_count,
                mark_scheme_count=ms_count,
                hitl_count=h_count,
            )
        )
    return out


@app.get("/api/review-items", response_model=List[ReviewItemOut])
def review_items(
    exam_id: Optional[int] = Query(default=None),
    doc_type: DocType = "all",
    only_with_hitl: bool = False,
    only_without_hitl: bool = False,
    hitl_status: Optional[Literal["pending", "resolved", "rejected"]] = None,
    db: Session = Depends(get_db),
) -> List[ReviewItemOut]:
    exams = db.query(Exam)
    if exam_id is not None:
        exams = exams.filter(Exam.examid == exam_id)
    exams = exams.all()

    rows: List[ReviewItemOut] = []
    for e in exams:
        q_count = db.query(func.count(Question.questionid)).filter(Question.examid == e.examid).scalar() or 0
        a_count = (
            db.query(func.count(Answer.answerid))
            .join(Question, Answer.questionid == Question.questionid)
            .filter(Question.examid == e.examid)
            .scalar()
            or 0
        )
        ms_count = (
            db.query(func.count(MarkingScheme.markingschemeid))
            .join(Question, MarkingScheme.questionid == Question.questionid)
            .filter(Question.examid == e.examid)
            .scalar()
            or 0
        )
        inferred = _exam_doc_type(q_count, a_count, ms_count)
        if doc_type != "all" and inferred != doc_type:
            continue

        groups = (
            db.query(Question.questionnumber)
            .filter(Question.examid == e.examid, Question.questionnumber.isnot(None))
            .group_by(Question.questionnumber)
            .order_by(Question.questionnumber.asc())
            .all()
        )
        for (qnum,) in groups:
            qs = (
                db.query(Question)
                .options(joinedload(Question.answers))
                .filter(Question.examid == e.examid, Question.questionnumber == qnum)
                .all()
            )
            qids = [q.questionid for q in qs]
            a_cnt = sum(len(q.answers) for q in qs)
            ms_cnt = (
                db.query(func.count(MarkingScheme.markingschemeid))
                .join(Question, MarkingScheme.questionid == Question.questionid)
                .filter(Question.examid == e.examid, Question.questionnumber == qnum)
                .scalar()
                or 0
            )
            pages = sorted({q.pagenumbers for q in qs if q.pagenumbers})

            h_query = db.query(HITLReview).filter(HITLReview.examid == e.examid, HITLReview.questionid.in_(qids))
            if hitl_status:
                h_query = h_query.filter(HITLReview.status == hitl_status)
            h_rows = h_query.all()
            h_cnt = len(h_rows)
            unresolved = sum(1 for h in h_rows if h.status == "pending")

            if only_with_hitl and h_cnt == 0:
                continue
            if only_without_hitl and h_cnt > 0:
                continue

            rows.append(
                ReviewItemOut(
                    examid=e.examid,
                    questionnumber=qnum,
                    question_ids=qids,
                    subquestion_count=len(qs),
                    answer_count=a_cnt,
                    mark_scheme_count=ms_cnt,
                    hitl_count=h_cnt,
                    unresolved_hitl_count=unresolved,
                    pages=pages,
                )
            )

    return rows


@app.get("/api/question-groups/{exam_id}/{question_number}", response_model=QuestionGroupOut)
def question_group(exam_id: int, question_number: int, db: Session = Depends(get_db)) -> QuestionGroupOut:
    rows = (
        db.query(Question)
        .options(
            joinedload(Question.answers),
            joinedload(Question.images),
            joinedload(Question.tables).joinedload(QuestionTable.rows),
        )
        .filter(Question.examid == exam_id, Question.questionnumber == question_number)
        .order_by(Question.subquestionnumber.asc().nullsfirst())
        .all()
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Question group not found")

    out_questions: List[QuestionOut] = []
    for q in rows:
        ms = None
        ms_row = (
            db.query(MarkingScheme)
            .options(joinedload(MarkingScheme.levels))
            .filter(MarkingScheme.questionid == q.questionid)
            .order_by(MarkingScheme.markingschemeid.asc())
            .first()
        )
        if ms_row is not None:
            ms = MarkingSchemeOut(
                markingschemeid=ms_row.markingschemeid,
                indicativecontent=ms_row.indicativecontent,
                levels=[
                    LevelOut(level=l.level, descriptor=l.descriptor, marksrange=l.marksrange)
                    for l in sorted(ms_row.levels, key=lambda x: x.level)
                ],
            )

        out_questions.append(
            QuestionOut(
                questionid=q.questionid,
                questionnumber=q.questionnumber,
                subquestionnumber=q.subquestionnumber,
                questiontext=q.questiontext,
                pagenumbers=q.pagenumbers,
                marks=q.marks,
                totalmarks=q.totalmarks,
                category=q.category,
                subcategory=q.subcategory,
                difficultylevel=q.difficultylevel,
                answers=[
                    AnswerOut(
                        answerid=a.answerid,
                        answertext=a.answertext,
                        extrainformation=a.extrainformation,
                        mark=a.mark,
                        ao=a.ao,
                        specref=a.specref,
                    )
                    for a in q.answers
                ],
                marking_scheme=ms,
                images=[QuestionImageOut(imageid=i.imageid, page=i.page, imagepath=i.imagepath) for i in q.images],
                tables=[
                    QuestionTableOut(
                        tableid=t.tableid,
                        page=t.page,
                        tableindex=t.tableindex,
                        rows=[r.rowdata if isinstance(r.rowdata, dict) else {"value": r.rowdata} for r in t.rows],
                    )
                    for t in q.tables
                ],
            )
        )

    return QuestionGroupOut(examid=exam_id, questionnumber=question_number, questions=out_questions)


@app.patch("/api/questions/{question_id}")
def patch_question(question_id: int, body: QuestionPatchIn, db: Session = Depends(get_db)) -> Dict[str, Any]:
    q = db.query(Question).filter(Question.questionid == question_id).one_or_none()
    if q is None:
        raise HTTPException(status_code=404, detail="Question not found")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(q, field, value)
    db.add(q)
    db.commit()
    return {"ok": True, "questionid": question_id}


@app.patch("/api/answers/{answer_id}")
def patch_answer(answer_id: int, body: AnswerPatchIn, db: Session = Depends(get_db)) -> Dict[str, Any]:
    a = db.query(Answer).filter(Answer.answerid == answer_id).one_or_none()
    if a is None:
        raise HTTPException(status_code=404, detail="Answer not found")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(a, field, value)
    db.add(a)
    db.commit()
    return {"ok": True, "answerid": answer_id}


@app.post("/api/images/{image_id}/keep")
def keep_image(image_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    img = db.query(QuestionImage).filter(QuestionImage.imageid == image_id).one_or_none()
    if img is None:
        raise HTTPException(status_code=404, detail="Image not found")
    return {"ok": True, "imageid": image_id}


@app.post("/api/images/{image_id}/remove")
def remove_image(image_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    img = db.query(QuestionImage).filter(QuestionImage.imageid == image_id).one_or_none()
    if img is None:
        raise HTTPException(status_code=404, detail="Image not found")
    db.delete(img)
    db.commit()
    return {"ok": True, "imageid": image_id, "removed": True}


@app.post("/api/images/{image_id}/replace")
def replace_image(image_id: int, body: ImageReplaceIn, db: Session = Depends(get_db)) -> Dict[str, Any]:
    img = db.query(QuestionImage).filter(QuestionImage.imageid == image_id).one_or_none()
    if img is None:
        raise HTTPException(status_code=404, detail="Image not found")
    if not Path(body.imagepath).exists():
        raise HTTPException(status_code=400, detail="Replacement image path not found on disk")
    img.imagepath = body.imagepath
    db.add(img)
    db.commit()
    return {"ok": True, "imageid": image_id, "imagepath": body.imagepath}


@app.post("/api/tables/{table_id}/rows")
def replace_table_rows(table_id: int, body: TableRowsIn, db: Session = Depends(get_db)) -> Dict[str, Any]:
    table = db.query(QuestionTable).filter(QuestionTable.tableid == table_id).one_or_none()
    if table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    existing = db.query(TableRow).filter(TableRow.tableid == table_id).all()
    for r in existing:
        db.delete(r)
    for row in body.rows:
        db.add(TableRow(tableid=table_id, rowdata={"cells": row}))
    db.commit()
    return {"ok": True, "tableid": table_id, "row_count": len(body.rows)}


@app.delete("/api/tables/{table_id}")
def delete_table(table_id: int, db: Session = Depends(get_db)) -> Dict[str, Any]:
    table = db.query(QuestionTable).filter(QuestionTable.tableid == table_id).one_or_none()
    if table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    rows = db.query(TableRow).filter(TableRow.tableid == table_id).all()
    for r in rows:
        db.delete(r)
    db.delete(table)
    db.commit()
    return {"ok": True, "tableid": table_id, "removed": True}


@app.get("/api/hitl", response_model=List[HitlOut])
def list_hitl(
    exam_id: Optional[int] = None,
    question_id: Optional[int] = None,
    status: Optional[Literal["pending", "resolved", "rejected"]] = None,
    db: Session = Depends(get_db),
) -> List[HitlOut]:
    q = db.query(HITLReview)
    if exam_id is not None:
        q = q.filter(HITLReview.examid == exam_id)
    if question_id is not None:
        q = q.filter(HITLReview.questionid == question_id)
    if status is not None:
        q = q.filter(HITLReview.status == status)
    rows = q.order_by(HITLReview.reviewid.desc()).all()
    return [
        HitlOut(
            reviewid=r.reviewid,
            examid=r.examid,
            questionid=r.questionid,
            sourcepdf=r.sourcepdf,
            pagefrom=r.pagefrom,
            pageto=r.pageto,
            reviewtype=r.reviewtype,
            status=r.status,
            reason=r.reason,
            proposeddata=r.proposeddata,
            resolveddata=r.resolveddata,
        )
        for r in rows
    ]


@app.post("/api/hitl", response_model=HitlOut)
def create_hitl(body: HitlCreateIn, db: Session = Depends(get_db)) -> HitlOut:
    row = HITLReview(
        examid=body.examid,
        questionid=body.questionid,
        sourcepdf=body.sourcepdf,
        pagefrom=body.pagefrom,
        pageto=body.pageto,
        reviewtype=body.reviewtype,
        status="pending",
        reason=body.reason,
        proposeddata=body.proposeddata,
        resolveddata=None,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return HitlOut(
        reviewid=row.reviewid,
        examid=row.examid,
        questionid=row.questionid,
        sourcepdf=row.sourcepdf,
        pagefrom=row.pagefrom,
        pageto=row.pageto,
        reviewtype=row.reviewtype,
        status=row.status,
        reason=row.reason,
        proposeddata=row.proposeddata,
        resolveddata=row.resolveddata,
    )


@app.patch("/api/hitl/{review_id}/status", response_model=HitlOut)
def update_hitl_status(review_id: int, body: HitlStatusPatchIn, db: Session = Depends(get_db)) -> HitlOut:
    row = db.query(HITLReview).filter(HITLReview.reviewid == review_id).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="HITL row not found")
    row.status = body.status
    row.resolveddata = {
        "note": body.resolution_note,
        "updated_utc": datetime.utcnow().isoformat(),
    }
    db.add(row)
    db.commit()
    db.refresh(row)
    return HitlOut(
        reviewid=row.reviewid,
        examid=row.examid,
        questionid=row.questionid,
        sourcepdf=row.sourcepdf,
        pagefrom=row.pagefrom,
        pageto=row.pageto,
        reviewtype=row.reviewtype,
        status=row.status,
        reason=row.reason,
        proposeddata=row.proposeddata,
        resolveddata=row.resolveddata,
    )
