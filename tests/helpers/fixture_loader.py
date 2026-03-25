from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import yaml

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_ROOT = ROOT / "tests" / "fixtures" / "regression"
MANIFEST_PATH = FIXTURE_ROOT / "manifest.yaml"


def load_manifest() -> Dict[str, Any]:
    return yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))


def list_fixture_ids(pack: str | None = None) -> List[str]:
    manifest = load_manifest()
    items = manifest.get("fixtures", [])
    if pack is None:
        return [item["id"] for item in items]
    return [item["id"] for item in items if pack in item.get("packs", [])]


def load_fixture(fixture_id: str) -> Dict[str, Any]:
    manifest = load_manifest()
    for item in manifest.get("fixtures", []):
        if item["id"] == fixture_id:
            fixture_path = FIXTURE_ROOT / item["path"]
            fixture = yaml.safe_load(fixture_path.read_text(encoding="utf-8"))
            fixture["_manifest"] = item
            fixture["_fixture_dir"] = str(fixture_path.parent)
            return fixture
    raise KeyError(f"Unknown fixture id: {fixture_id}")


def resolve_repo_path(path_str: str) -> Path:
    return ROOT / Path(path_str)


def load_expected_json(fixture: Dict[str, Any], key: str) -> Dict[str, Any]:
    fixture_dir = Path(fixture["_fixture_dir"])
    expected_rel = fixture["expected_files"][key]
    return json.loads((fixture_dir / expected_rel).read_text(encoding="utf-8"))
