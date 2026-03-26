from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

from sqlalchemy import case, func

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.database.models import Answer, Exam, MarkingScheme, Question
from src.database.session import get_session


def build_report(session) -> Dict[str, Any]:
    duplicate_exams = [
        {
            "examboard": row.examboard,
            "subject": row.subject,
            "qualificationlevel": row.qualificationlevel,
            "tier": row.tier,
            "papernumber": row.papernumber,
            "exammonth": row.exammonth,
            "examyear": row.examyear,
            "count": row.count,
        }
        for row in (
            session.query(
                Exam.examboard,
                Exam.subject,
                Exam.qualificationlevel,
                Exam.tier,
                Exam.papernumber,
                Exam.exammonth,
                Exam.examyear,
                func.count(Exam.examid).label("count"),
            )
            .group_by(
                Exam.examboard,
                Exam.subject,
                Exam.qualificationlevel,
                Exam.tier,
                Exam.papernumber,
                Exam.exammonth,
                Exam.examyear,
            )
            .having(func.count(Exam.examid) > 1)
            .all()
        )
    ]

    duplicate_questions = [
        {
            "examid": row.examid,
            "questionnumber": row.questionnumber,
            "subquestionnumber": row.subquestionnumber,
            "count": row.count,
        }
        for row in (
            session.query(
                Question.examid,
                Question.questionnumber,
                Question.subquestionnumber,
                func.count(Question.questionid).label("count"),
            )
            .group_by(Question.examid, Question.questionnumber, Question.subquestionnumber)
            .having(func.count(Question.questionid) > 1)
            .all()
        )
    ]

    placeholder_collisions = [
        {
            "examid": row.examid,
            "questionnumber": row.questionnumber,
            "subquestionnumber": row.subquestionnumber,
            "placeholder_count": row.placeholder_count,
            "real_count": row.real_count,
        }
        for row in (
            session.query(
                Question.examid,
                Question.questionnumber,
                Question.subquestionnumber,
                func.sum(case((Question.is_placeholder == True, 1), else_=0)).label("placeholder_count"),  # noqa: E712
                func.sum(case((Question.is_placeholder == False, 1), else_=0)).label("real_count"),  # noqa: E712
            )
            .group_by(Question.examid, Question.questionnumber, Question.subquestionnumber)
            .having(func.sum(case((Question.is_placeholder == True, 1), else_=0)) > 0)  # noqa: E712
            .having(func.sum(case((Question.is_placeholder == False, 1), else_=0)) > 0)  # noqa: E712
            .all()
        )
    ]

    orphan_answers = (
        session.query(func.count(Answer.answerid))
        .outerjoin(Question, Answer.questionid == Question.questionid)
        .filter(Question.questionid.is_(None))
        .scalar()
        or 0
    )

    orphan_markschemes = (
        session.query(func.count(MarkingScheme.markingschemeid))
        .outerjoin(Question, MarkingScheme.questionid == Question.questionid)
        .filter(Question.questionid.is_(None))
        .scalar()
        or 0
    )

    unresolved_placeholders = (
        session.query(func.count(Question.questionid))
        .filter(Question.is_placeholder == True)  # noqa: E712
        .scalar()
        or 0
    )

    return {
        "summary": {
            "duplicate_exam_groups": len(duplicate_exams),
            "duplicate_question_groups": len(duplicate_questions),
            "placeholder_collisions": len(placeholder_collisions),
            "orphan_answers": int(orphan_answers),
            "orphan_markschemes": int(orphan_markschemes),
            "unresolved_placeholders": int(unresolved_placeholders),
        },
        "details": {
            "duplicate_exams": duplicate_exams,
            "duplicate_questions": duplicate_questions,
            "placeholder_collisions": placeholder_collisions,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit edtech database integrity.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    args = parser.parse_args()

    with get_session() as session:
        report = build_report(session)

    if args.json:
        print(json.dumps(report, indent=2))
        return

    summary = report["summary"]
    print("EdTech DB Integrity Audit")
    print(f"- duplicate_exam_groups: {summary['duplicate_exam_groups']}")
    print(f"- duplicate_question_groups: {summary['duplicate_question_groups']}")
    print(f"- placeholder_collisions: {summary['placeholder_collisions']}")
    print(f"- orphan_answers: {summary['orphan_answers']}")
    print(f"- orphan_markschemes: {summary['orphan_markschemes']}")
    print(f"- unresolved_placeholders: {summary['unresolved_placeholders']}")


if __name__ == "__main__":
    main()
