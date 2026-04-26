# database/manager.py
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterable, List, Optional, Sequence

from sqlalchemy.orm import Session

from src.database.models import (
    Exam,
    Question,
    Answer,
    MarkingScheme,
    MarkingSchemeLevel,
    QuestionImage,
    QuestionTable,
    TableRow,
    Tag,
)
from src.utils.domain_types import (
    ExamMetadata,
    ExtractedQuestion,
    ExtractedAnswer,
    MarkingSchemeData,
    MarkingSchemeLevelData,
)
from src.utils.logger import get_logger

logger = get_logger(__name__)


def _clean_bounded_text(value: Optional[str], max_len: int) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        return cleaned[:max_len].rstrip()
    return cleaned


def _normalize_tags(tags: Sequence[str]) -> List[str]:
    seen: set[str] = set()
    cleaned: List[str] = []
    for raw_tag in tags:
        tag = _clean_bounded_text(raw_tag, 100)
        if not tag:
            continue
        low = tag.lower()
        if low in seen:
            continue
        seen.add(low)
        cleaned.append(tag)
    return cleaned


@contextmanager
def atomic_transaction(session: Session):
    """
    Wrap a series of DB operations in a transaction.
    Rolls back on error and re-raises the exception.
    """
    try:
        yield
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Transaction failed, rolled back.")
        raise


class DatabaseManager:
    """
    Thin abstraction over SQLAlchemy Session with domain-specific methods.
    """

    def __init__(self, session: Session):
        self.session = session

    # -------------------------------
    # Exams
    # -------------------------------

    def save_exam(self, metadata: ExamMetadata) -> Exam:
        exam = Exam(
            examboard=_clean_bounded_text(metadata.exam_board, 50),
            subject=_clean_bounded_text(metadata.subject, 100),
            qualificationlevel=_clean_bounded_text(metadata.qualification_level or metadata.level, 20),
            tier=_clean_bounded_text(metadata.tier, 20),
            papernumber=_clean_bounded_text(metadata.paper_number, 10),
            speccode=_clean_bounded_text(metadata.spec_code, 50),
            boardcode=_clean_bounded_text(metadata.board_code, 50),
            exammonth=_clean_bounded_text(metadata.exam_month, 20),
            examyear=metadata.exam_year,
            )

        self.session.add(exam)
        self.session.flush()  # get examid
        logger.info("Saved new exam", extra={"examid": exam.examid})
        return exam

    def get_or_create_exam(self, metadata: ExamMetadata) -> Exam:
        exam = (
            self.session.query(Exam)
            .filter(
                Exam.examboard == metadata.exam_board,
                Exam.subject == metadata.subject,
                Exam.tier == metadata.tier,
                Exam.papernumber == metadata.paper_number,
                Exam.exammonth == metadata.exam_month,
                Exam.examyear == metadata.exam_year,
            )
            .one_or_none()
        )
        if exam:
            return exam
        return self.save_exam(metadata)

    # -------------------------------
    # Questions
    # -------------------------------

    def save_question(
        self,
        exam_id: int,
        extracted: ExtractedQuestion,
    ) -> Question:
        page_numbers_str = _clean_bounded_text(
            ",".join(str(p) for p in extracted.page_numbers),
            100,
        )

        question = (
            self.session.query(Question)
            .filter(
                Question.examid == exam_id,
                Question.questionnumber == extracted.question_number,
                Question.subquestionnumber == extracted.sub_question_number,
            )
            .one_or_none()
        )

        if question is None:
            question = Question(
                examid=exam_id,
                questionnumber=extracted.question_number,
                subquestionnumber=extracted.sub_question_number,
            )
            self.session.add(question)
            self.session.flush()

        if getattr(question, "is_placeholder", False):
            question.is_placeholder = False

        question.questiontext = extracted.question_text
        question.questiontextraw = extracted.question_text_raw
        question.questiontextlatex = extracted.question_text_latex
        question.pagenumbers = page_numbers_str
        question.marks = extracted.marks
        question.totalmarks = extracted.total_marks
        question.category = _clean_bounded_text(extracted.category, 100)
        question.subcategory = _clean_bounded_text(extracted.subcategory, 100)
        question.difficultylevel = _clean_bounded_text(extracted.difficulty_level, 50)
        question.ismcq = bool(getattr(extracted, "is_mcq", False))

        # Tags (many-to-many)
        if extracted.tags:
            self._attach_tags_to_question(question, _normalize_tags(extracted.tags))

        self.session.flush()
        logger.info(
            "Saved question",
            extra={"examid": exam_id, "questionid": question.questionid},
        )
        return question

    def _attach_tags_to_question(self, question: Question, tags: Sequence[str]) -> None:
        """
        Find or create Tag records and attach them to the question.
        """
        for tag_name in tags:
            tag = (
                self.session.query(Tag)
                .filter(Tag.name == tag_name)
                .one_or_none()
            )
            if not tag:
                tag = Tag(name=tag_name)
                self.session.add(tag)
                self.session.flush()
            if tag not in question.tags:
                question.tags.append(tag)

    # -------------------------------
    # Images & Tables
    # -------------------------------

    def save_question_image(
        self,
        question_id: int,
        page: int,
        image_path: str,
    ) -> QuestionImage:
        qi = (
            self.session.query(QuestionImage)
            .filter(
                QuestionImage.questionid == question_id,
                QuestionImage.page == page,
                QuestionImage.imagepath == image_path,
            )
            .one_or_none()
        )
        if qi is not None:
            return qi

        qi = QuestionImage(
            questionid=question_id,
            page=page,
            imagepath=image_path,
        )
        self.session.add(qi)
        self.session.flush()
        return qi

    def save_question_table(
        self,
        question_id: int,
        page: int,
        table_index: int,
        rows_data: Iterable[dict],
    ) -> QuestionTable:
        table = (
            self.session.query(QuestionTable)
            .filter(
                QuestionTable.questionid == question_id,
                QuestionTable.page == page,
                QuestionTable.tableindex == table_index,
            )
            .one_or_none()
        )
        if table is not None:
            return table

        table = QuestionTable(
            questionid=question_id,
            page=page,
            tableindex=table_index,
        )
        self.session.add(table)
        self.session.flush()

        for row in rows_data:
            tr = TableRow(
                tableid=table.tableid,
                rowdata=row,
            )
            self.session.add(tr)

        self.session.flush()
        return table

    # -------------------------------
    # Answers
    # -------------------------------

    def save_answer(
        self,
        question_id: int,
        extracted: ExtractedAnswer,
    ) -> Answer:
        existing = (
            self.session.query(Answer)
            .filter(
                Answer.questionid == question_id,
                Answer.answertext == extracted.answer_text,
                Answer.extrainformation == extracted.extra_information,
                Answer.mark == (extracted.mark if extracted.mark is not None else 0),
                Answer.ao == (extracted.ao or ""),
                Answer.specref == (extracted.spec_ref or ""),
            )
            .one_or_none()
        )
        if existing:
            return existing

        answer = Answer(
            questionid=question_id,
            answertext=extracted.answer_text,
            extrainformation=extracted.extra_information,
            mark=extracted.mark if extracted.mark is not None else 0,
            ao=extracted.ao or "",
            specref=extracted.spec_ref or "",
        )
        self.session.add(answer)
        self.session.flush()
        logger.info(
            "Saved answer",
            extra={"questionid": question_id, "answerid": answer.answerid},
        )
        return answer

    # -------------------------------
    # Marking Schemes
    # -------------------------------

    def save_marking_scheme(
        self,
        question_id: int,
        scheme_data: MarkingSchemeData,
    ) -> MarkingScheme:
        ms = (
            self.session.query(MarkingScheme)
            .filter(MarkingScheme.questionid == question_id)
            .one_or_none()
        )
        if ms is None:
            ms = MarkingScheme(
                questionid=question_id,
                indicativecontent=scheme_data.indicative_content,
            )
            self.session.add(ms)
            self.session.flush()
        else:
            ms.indicativecontent = scheme_data.indicative_content
            (
                self.session.query(MarkingSchemeLevel)
                .filter(MarkingSchemeLevel.markingschemeid == ms.markingschemeid)
                .delete(synchronize_session=False)
            )
            self.session.flush()

        for level_data in scheme_data.levels:
            self._save_marking_scheme_level(ms.markingschemeid, level_data)

        self.session.flush()
        return ms

    def _save_marking_scheme_level(
        self,
        markingscheme_id: int,
        level_data: MarkingSchemeLevelData,
    ) -> MarkingSchemeLevel:
        msl = MarkingSchemeLevel(
            markingschemeid=markingscheme_id,
            level=level_data.level,
            descriptor=level_data.descriptor,
            marksrange=level_data.marks_range,
        )
        self.session.add(msl)
        return msl

    # -------------------------------
    # Convenience bulk operations
    # -------------------------------

    def bulk_save_questions(
        self,
        exam_id: int,
        questions: List[ExtractedQuestion],
    ) -> List[Question]:
        saved: List[Question] = []
        for q in questions:
            saved.append(self.save_question(exam_id, q))
        return saved
