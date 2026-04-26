from src.pipeline import pipeline_runner


def test_default_ms_run_entry_uses_text_json_contract():
    run_entry = pipeline_runner._default_ms_run_entry(
        "downloads/AQA/Physics/A-Level/2022/AQA-74081-MS-JUN22.PDF",
        "outputs/pdf_markscheme_extraction",
    )

    assert run_entry["pdf"].endswith("AQA-74081-MS-JUN22.PDF")
    assert run_entry["text_json"].endswith("AQA-74081-MS-JUN22\\markscheme_pagewise.json")
    assert "markscheme_json" not in run_entry
