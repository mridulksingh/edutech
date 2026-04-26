from __future__ import annotations

import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.database.models import Base, MarkingScheme, Question, QuestionImage, QuestionTable
from src.database.manager import DatabaseManager
from src.utils.domain_types import ExamMetadata, ExtractedAnswer, ExtractedQuestion, MarkingSchemeData


def make_manager() -> DatabaseManager:
    test_db_url = f"sqlite:///./tests/.tmp_idempotency_{uuid.uuid4().hex}.db"
    engine = create_engine(test_db_url)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)
    session = TestingSessionLocal()
    return DatabaseManager(session)


def test_get_or_create_exam_is_idempotent_for_same_identity():
    db = make_manager()
    exam_meta = ExamMetadata(
        exam_board="AQA",
        subject="Physics",
        qualification_level="A-Level",
        tier=None,
        paper_number="1",
        exam_month="june",
        exam_year=2022,
        spec_code="7408",
        board_code="74081",
    )

    first = db.get_or_create_exam(exam_meta)
    second = db.get_or_create_exam(exam_meta)

    assert first.examid == second.examid
    db.session.close()


def test_save_question_is_idempotent_for_same_logical_question():
    db = make_manager()
    exam = db.get_or_create_exam(
        ExamMetadata(
            exam_board="AQA",
            subject="Physics",
            qualification_level="A-Level",
            tier=None,
            paper_number="1",
            exam_month="june",
            exam_year=2022,
            spec_code="7408",
            board_code="74081",
        )
    )

    payload = ExtractedQuestion(
        question_number=1,
        sub_question_number=None,
        question_text="What is the speed of light?",
        marks=1,
        page_numbers=[1],
        total_marks=1,
        tags=["physics"],
        is_mcq=False,
    )

    first = db.save_question(exam.examid, payload)
    second = db.save_question(exam.examid, payload)

    questions = db.session.query(type(first)).filter(type(first).examid == exam.examid).all()

    assert first.questionid == second.questionid
    assert len(questions) == 1
    db.session.close()


def test_save_question_image_is_idempotent_for_same_key():
    db = make_manager()
    image1 = db.save_question_image(question_id=1, page=2, image_path="img.png")
    image2 = db.save_question_image(question_id=1, page=2, image_path="img.png")

    rows = db.session.query(QuestionImage).filter(QuestionImage.questionid == 1).all()
    assert image1.imageid == image2.imageid
    assert len(rows) == 1
    db.session.close()


def test_save_question_table_is_idempotent_for_same_key():
    db = make_manager()
    table1 = db.save_question_table(question_id=1, page=3, table_index=1, rows_data=[{"cells": ["a", "b"]}])
    table2 = db.save_question_table(question_id=1, page=3, table_index=1, rows_data=[{"cells": ["a", "b"]}])

    rows = db.session.query(QuestionTable).filter(QuestionTable.questionid == 1).all()
    assert table1.tableid == table2.tableid
    assert len(rows) == 1
    db.session.close()


def test_save_question_upgrades_placeholder_in_place():
    db = make_manager()
    exam = db.get_or_create_exam(
        ExamMetadata(
            exam_board="AQA",
            subject="Physics",
            qualification_level="A-Level",
            tier=None,
            paper_number="1",
            exam_month="june",
            exam_year=2022,
            spec_code="7408",
            board_code="74081",
        )
    )

    placeholder = Question(
        examid=exam.examid,
        questionnumber=2,
        subquestionnumber=1,
        questiontext="[HITL] Placeholder question created from mark scheme ingestion.",
        is_placeholder=True,
    )
    db.session.add(placeholder)
    db.session.flush()
    placeholder_id = placeholder.questionid

    payload = ExtractedQuestion(
        question_number=2,
        sub_question_number=1,
        question_text="Real question text",
        marks=2,
        page_numbers=[4],
        total_marks=2,
        tags=["physics"],
        is_mcq=False,
    )

    saved = db.save_question(exam.examid, payload)
    rows = db.session.query(Question).filter(Question.examid == exam.examid, Question.questionnumber == 2, Question.subquestionnumber == 1).all()

    assert saved.questionid == placeholder_id
    assert saved.is_placeholder is False
    assert saved.questiontext == "Real question text"
    assert len(rows) == 1
    db.session.close()


def test_save_answer_is_idempotent_for_same_normalized_payload():
    db = make_manager()
    exam = db.get_or_create_exam(
        ExamMetadata(
            exam_board="AQA",
            subject="Physics",
            qualification_level="A-Level",
            tier=None,
            paper_number="1",
            exam_month="june",
            exam_year=2022,
            spec_code="7408",
            board_code="74081",
        )
    )
    question = db.save_question(
        exam.examid,
        ExtractedQuestion(
            question_number=3,
            sub_question_number=None,
            question_text="State Newton's second law.",
            marks=1,
            page_numbers=[5],
            total_marks=1,
            tags=["physics"],
            is_mcq=False,
        ),
    )

    ans = ExtractedAnswer(
        question_reference="3",
        answer_text="Force equals mass times acceleration",
        mark=1,
        ao=None,
        spec_ref=None,
        extra_information=None,
        page_numbers=[5],
    )
    a1 = db.save_answer(question.questionid, ans)
    a2 = db.save_answer(question.questionid, ans)

    rows = db.session.query(type(a1)).filter(type(a1).questionid == question.questionid).all()
    assert a1.answerid == a2.answerid
    assert len(rows) == 1
    db.session.close()


def test_save_marking_scheme_updates_existing_parent_row():
    db = make_manager()
    exam = db.get_or_create_exam(
        ExamMetadata(
            exam_board="AQA",
            subject="Physics",
            qualification_level="A-Level",
            tier=None,
            paper_number="1",
            exam_month="june",
            exam_year=2022,
            spec_code="7408",
            board_code="74081",
        )
    )
    question = db.save_question(
        exam.examid,
        ExtractedQuestion(
            question_number=4,
            sub_question_number=None,
            question_text="Explain momentum conservation.",
            marks=4,
            page_numbers=[6],
            total_marks=4,
            tags=["physics"],
            is_mcq=False,
        ),
    )

    ms1 = MarkingSchemeData(indicative_content="Initial content", levels=[])
    ms2 = MarkingSchemeData(indicative_content="Updated content", levels=[])

    first = db.save_marking_scheme(question.questionid, ms1)
    second = db.save_marking_scheme(question.questionid, ms2)

    rows = db.session.query(MarkingScheme).filter(MarkingScheme.questionid == question.questionid).all()
    assert first.markingschemeid == second.markingschemeid
    assert len(rows) == 1
    assert rows[0].indicativecontent == "Updated content"
    db.session.close()


def test_save_question_truncates_bounded_fields_before_flush():
    db = make_manager()
    exam = db.get_or_create_exam(
        ExamMetadata(
            exam_board="AQA",
            subject="Physics",
            qualification_level="A-Level",
            tier=None,
            paper_number="2",
            exam_month="june",
            exam_year=2019,
            spec_code="7408",
            board_code="74082",
        )
    )

    payload = ExtractedQuestion(
        question_number=6,
        sub_question_number=None,
        question_text="Explain the observation.",
        marks=6,
        page_numbers=list(range(1, 60)),
        category="C" * 140,
        subcategory="S" * 140,
        difficulty_level="D" * 80,
        tags=["T" * 140, "T" * 140, "  "],
        total_marks=6,
        is_mcq=False,
    )

    saved = db.save_question(exam.examid, payload)
    tag_names = sorted(tag.name for tag in saved.tags)

    assert len(saved.pagenumbers) <= 100
    assert len(saved.category) == 100
    assert len(saved.subcategory) == 100
    assert len(saved.difficultylevel) == 50
    assert len(tag_names) == 1
    assert len(tag_names[0]) == 100
    db.session.close()
