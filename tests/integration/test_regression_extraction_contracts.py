from __future__ import annotations

import json

from tests.helpers.fixture_loader import list_fixture_ids, load_fixture, load_expected_json, resolve_repo_path


EXPECTED_QP_KEYS = {"pages"}


def test_question_artifacts_have_expected_shape_and_bounds():
    for fixture_id in list_fixture_ids(pack="core"):
        fixture = load_fixture(fixture_id)
        metrics = load_expected_json(fixture, "metrics")

        question_json = json.loads(resolve_repo_path(fixture["artifacts"]["question_json"]).read_text(encoding="utf-8"))
        assert EXPECTED_QP_KEYS.issubset(set(question_json.keys()))

        pages = question_json["pages"]
        assert isinstance(pages, list)
        assert len(pages) == metrics["page_count"]
        assert all("page_number" in p for p in pages)
        assert all("text" in p for p in pages)

        image_count = 0
        if "images_json" in fixture["artifacts"]:
            images_json = json.loads(resolve_repo_path(fixture["artifacts"]["images_json"]).read_text(encoding="utf-8"))
            image_count = len(images_json.get("images", [])) if isinstance(images_json, dict) else 0
        table_count = 0
        if "tables_json" in fixture["artifacts"]:
            tables_json = json.loads(resolve_repo_path(fixture["artifacts"]["tables_json"]).read_text(encoding="utf-8"))
            table_count = len(tables_json.get("tables", [])) if isinstance(tables_json, dict) else 0

        img_min, img_max = metrics["image_page_count_range"]
        tbl_min, tbl_max = metrics["table_page_count_range"]
        assert img_min <= image_count <= img_max
        assert tbl_min <= table_count <= tbl_max
