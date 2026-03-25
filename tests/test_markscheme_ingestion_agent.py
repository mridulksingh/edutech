import importlib
from src.database.models import Question


mod = importlib.import_module("src.utils.pdf_markscheme_llm_ingestion_agent")


def test_parse_question_reference_handles_aqa_and_edexcel_formats():
    assert mod._parse_question_reference("01.1") == (1, 1)
    assert mod._parse_question_reference("17 (a)") == (17, 1)
    assert mod._parse_question_reference("Q28(c)") == (28, 3)
    assert mod._parse_question_reference("17(a)(i)") == (17, 1)
    assert mod._parse_question_reference("07") == (7, None)
    assert mod._parse_question_reference("nonsense") == (None, None)


def test_create_placeholder_question_marks_row_as_placeholder():
    class DummyDB:
        def __init__(self):
            self.saved = None

        def save_question(self, exam_id, extracted_q):
            self.saved = (exam_id, extracted_q)
            q = Question()
            q.questionid = 123
            q.is_placeholder = False
            return q

    db = DummyDB()
    q = mod._create_placeholder_question(db, exam_id=7, question_number=2, sub_question_number=1, page_numbers=[4])

    assert q.is_placeholder is True
    assert db.saved[0] == 7
    assert db.saved[1].question_text.startswith("[HITL] Placeholder")
    assert "hitl_placeholder" in (db.saved[1].tags or [])


def test_validate_against_known_questions_filters_unknowns_and_merges_duplicate_schemes():
    answers = [
        mod.AnswerOutputModel(
            question_reference="01.1",
            answer_text="valid answer",
            extra_information=None,
            mark=1,
            ao="AO1",
            spec_ref=None,
            page_numbers=[6],
        ),
        mod.AnswerOutputModel(
            question_reference="99",
            answer_text="unknown answer",
            extra_information=None,
            mark=1,
            ao="AO1",
            spec_ref=None,
            page_numbers=[6],
        ),
        mod.AnswerOutputModel(
            question_reference="bad ref",
            answer_text="broken answer",
            extra_information=None,
            mark=1,
            ao="AO1",
            spec_ref=None,
            page_numbers=[6],
        ),
    ]
    schemes = [
        mod.MarkSchemeOutputModel(
            question_reference="01.1",
            indicative_content="First chunk",
            levels=[mod.MarkSchemeLevelModel(level=1, descriptor="basic", marks_range="1-2")],
            page_numbers=[6],
        ),
        mod.MarkSchemeOutputModel(
            question_reference="1(a)",
            indicative_content="Second chunk",
            levels=[mod.MarkSchemeLevelModel(level=2, descriptor="better", marks_range="3-4")],
            page_numbers=[7],
        ),
        mod.MarkSchemeOutputModel(
            question_reference="oops",
            indicative_content="Broken",
            levels=[],
            page_numbers=[7],
        ),
    ]

    valid_answers, valid_schemes, reviews = mod._validate_against_known_questions(
        answers,
        schemes,
        {"1a": object()},
    )

    assert [a.question_reference for a in valid_answers] == ["1a"]
    assert len(valid_schemes) == 1
    assert valid_schemes[0].question_reference == "1a"
    assert valid_schemes[0].page_numbers == [6, 7]
    assert [level.level for level in valid_schemes[0].levels] == [1, 2]

    review_types = [review.review_type for review in reviews]
    assert "unknown_question_reference" in review_types
    assert "unparseable_question_reference" in review_types
    assert "duplicate_mark_scheme_reference" in review_types
