import importlib
import sys
import types


if "mlflow" not in sys.modules:
    sys.modules["mlflow"] = types.SimpleNamespace(
        set_tracking_uri=lambda *args, **kwargs: None,
        set_experiment=lambda *args, **kwargs: None,
        autolog=lambda *args, **kwargs: None,
    )

mod = importlib.import_module("src.utils.pdf_llm_ingestion_agent")
_extract_question_anchors_from_text = mod._extract_question_anchors_from_text


def test_aqa_section_a():
    text = "0 1\nSome question text\n0 1 . 2\nSub question\n0 2\nNext question"
    results = _extract_question_anchors_from_text(text)
    assert (1, None) in results
    assert (1, 2) in results
    assert (2, None) in results


def test_aqa_section_b():
    text = "0 7\nWhich quantity...\n1 2\nWhat is...\n3 1\nFinal MCQ"
    results = _extract_question_anchors_from_text(text)
    assert (7, None) in results


def test_edexcel():
    text = "1(a) Describe the process\n1(b) Calculate the value\n2. State the law"
    results = _extract_question_anchors_from_text(text)
    assert (1, 1) in results
    assert (1, 2) in results
    assert (2, None) in results


def test_ocr():
    text = "1 (a) Explain why\n2 (b) Calculate"
    results = _extract_question_anchors_from_text(text)
    assert (1, 1) in results
    assert (2, 2) in results


def test_q_prefix():
    text = "Question 1\nSome text\nQ2. Another"
    results = _extract_question_anchors_from_text(text)
    assert (1, None) in results
    assert (2, None) in results


def test_no_false_positives():
    text = "Page 3\n[3 marks]\nTotal: 85\n*03*"
    results = _extract_question_anchors_from_text(text)
    assert results == []
