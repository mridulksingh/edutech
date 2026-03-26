from pathlib import Path


def test_print_app_filters_placeholders_in_query_and_full_load():
    source = Path("src/ui/print_app.py").read_text(encoding="utf-8")
    assert "Question.is_placeholder" in source
    assert source.count("Question.is_placeholder") >= 2


def test_taxonomy_enrichment_filters_placeholders_in_exam_query():
    source = Path("src/utils/question_taxonomy_enrichment_agent.py").read_text(encoding="utf-8")
    assert "Question.is_placeholder" in source
