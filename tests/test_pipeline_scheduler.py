from datetime import datetime, timezone

from src.pipeline.scheduler import build_pipeline_command, compute_next_run_at_utc


def test_build_pipeline_command_includes_ms_and_filters():
    schedule = {
        "boards": ["AQA", "Edexcel"],
        "subjects": ["Physics"],
        "levels": ["A-Level"],
        "years": [2022, 2023],
        "provider": "openai",
        "model": "gpt-4o-mini",
        "workers": 2,
        "chunk_size": 4,
        "rate_delay": 1.5,
        "ingestion_timeout": 2400,
        "catalog_path": "catalog.json",
        "downloads_dir": "downloads",
        "qp_output_root": "outputs/pdf_question_extraction",
        "ms_output_root": "outputs/pdf_markscheme_extraction",
        "state_file": "pipeline_state.json",
        "skip_ms": False,
        "download_only": False,
    }

    cmd = build_pipeline_command(schedule, python_executable="python")

    assert cmd[:3] == ["python", "-m", "src.pipeline.pipeline_runner"]
    assert "--boards" in cmd and "AQA" in cmd and "Edexcel" in cmd
    assert "--subjects" in cmd and "Physics" in cmd
    assert "--levels" in cmd and "A-Level" in cmd
    assert "--years" in cmd and "2022" in cmd and "2023" in cmd
    assert "--skip-ms" not in cmd
    assert "--download-only" not in cmd


def test_compute_next_run_once_and_weekly():
    now = datetime(2026, 3, 23, 9, 0, tzinfo=timezone.utc)

    once_schedule = {
        "enabled": True,
        "frequency": "once",
        "start_date": "2026-03-24",
        "local_time": "07:30",
        "timezone": "Europe/London",
    }
    weekly_schedule = {
        "enabled": True,
        "frequency": "weekly",
        "day_of_week": "wednesday",
        "local_time": "06:00",
        "timezone": "Europe/London",
    }

    once_next = compute_next_run_at_utc(once_schedule, now)
    weekly_next = compute_next_run_at_utc(weekly_schedule, now)

    assert once_next is not None and once_next.startswith("2026-03-24")
    assert weekly_next is not None and weekly_next.startswith("2026-03-25")
