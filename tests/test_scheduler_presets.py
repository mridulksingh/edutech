from src.pipeline.scheduler import build_periodic_subject_schedule_preset, build_pipeline_command, get_supported_boards_for_subject_level


def test_supported_boards_for_physics_alevel_includes_catalog_backed_boards():
    boards = get_supported_boards_for_subject_level("Physics", "A-Level")
    assert "AQA" in boards
    assert "Edexcel" in boards
    assert "OCR" in boards


def test_supported_boards_for_economics_alevel_includes_aqa():
    boards = get_supported_boards_for_subject_level("Economics", "A-Level")
    assert "AQA" in boards
    assert "Edexcel" in boards


def test_dashboard_preset_scope_is_aqa_and_edexcel_only():
    physics_boards = [
        board for board in get_supported_boards_for_subject_level("Physics", "A-Level") if board in {"AQA", "Edexcel"}
    ]
    economics_boards = [
        board for board in get_supported_boards_for_subject_level("Economics", "A-Level") if board in {"AQA", "Edexcel"}
    ]
    assert physics_boards == ["AQA", "Edexcel"]
    assert economics_boards == ["AQA", "Edexcel"]


def test_periodic_subject_schedule_preset_uses_conservative_defaults():
    preset = build_periodic_subject_schedule_preset(
        name="A-Level Physics Periodic",
        subject="Physics",
        level="A-Level",
    )
    assert preset["frequency"] == "weekly"
    assert preset["workers"] == 1
    assert preset["rate_delay"] == 3.0
    assert preset["skip_ms"] is False
    assert preset["subjects"] == ["Physics"]
    assert preset["levels"] == ["A-Level"]


def test_pipeline_command_includes_rate_limit_controls_for_preset():
    preset = build_periodic_subject_schedule_preset(
        name="A-Level Economics Periodic",
        subject="Economics",
        level="A-Level",
    )
    cmd = build_pipeline_command(preset, python_executable="python")
    assert "--boards" in cmd
    assert "--subjects" in cmd
    assert "--levels" in cmd
    assert "--rate-delay" in cmd
    assert "3.0" in cmd
    assert "--workers" in cmd
    assert "1" in cmd
