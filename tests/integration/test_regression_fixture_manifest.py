from tests.helpers.fixture_loader import load_manifest, list_fixture_ids, load_fixture, resolve_repo_path


def test_manifest_loads_and_has_expected_fixtures():
    manifest = load_manifest()
    assert manifest["version"] == 1
    fixture_ids = list_fixture_ids()
    assert "aqa_phy_74081_jun22" in fixture_ids
    assert "aqa_phy_74081_nov21" in fixture_ids
    assert "edexcel_maths_1ma1_1f_2022" in fixture_ids


def test_all_fixture_paths_exist():
    for fixture_id in list_fixture_ids():
        fixture = load_fixture(fixture_id)
        source = fixture["source"]
        assert resolve_repo_path(source["question_pdf"]).exists()
        markscheme_pdf = source.get("markscheme_pdf")
        if markscheme_pdf:
            assert resolve_repo_path(markscheme_pdf).exists()
        for _, artifact_path in fixture["artifacts"].items():
            assert resolve_repo_path(artifact_path).exists()
