from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.database.models import Base, Exam, Question
from src.utils.audit_edtech_db import build_report


def test_build_report_detects_duplicate_exams_questions_and_placeholders(tmp_path):
    db_path = tmp_path / "audit_test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    Base.metadata.create_all(bind=engine)

    session = SessionLocal()
    exam1 = Exam(examboard="AQA", subject="Physics", qualificationlevel="A-Level", tier=None, papernumber="1", exammonth="june", examyear=2022)
    exam2 = Exam(examboard="AQA", subject="Physics", qualificationlevel="A-Level", tier=None, papernumber="1", exammonth="june", examyear=2022)
    session.add_all([exam1, exam2])
    session.flush()

    q1 = Question(examid=exam1.examid, questionnumber=1, subquestionnumber=None, questiontext="Placeholder", is_placeholder=True)
    q2 = Question(examid=exam1.examid, questionnumber=1, subquestionnumber=None, questiontext="Real", is_placeholder=False)
    session.add_all([q1, q2])
    session.commit()

    report = build_report(session)
    assert report["summary"]["duplicate_exam_groups"] == 1
    assert report["summary"]["duplicate_question_groups"] == 1
    assert report["summary"]["placeholder_collisions"] == 1
    assert report["summary"]["unresolved_placeholders"] == 1

    session.close()
