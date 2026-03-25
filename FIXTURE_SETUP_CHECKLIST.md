# Fixture Setup Checklist

_Last updated: 2026-03-25_

## Purpose

Provide an implementation-ready checklist for creating the regression fixture harness in Sprint 2.

## Exact directories and files to add

```text
tests/
  fixtures/
    regression/
      README.md
      manifest.yaml
      fixture_schema.md
      aqa_phy_74081_jun22/
        fixture.yaml
        expected_metrics.json
        expected_links.json
        expected_reviews.json
        expected_db_invariants.json
      aqa_phy_74081_nov21/
        fixture.yaml
        expected_metrics.json
        expected_reviews.json
      edexcel_maths_1ma1_1f_2022/
        fixture.yaml
        expected_metrics.json
        expected_links.json
        expected_reviews.json
        expected_db_invariants.json

  helpers/
    fixture_loader.py
    fixture_assertions.py
    db_assertions.py

  integration/
    test_regression_fixture_manifest.py
    test_regression_extraction_contracts.py
    test_regression_media_and_reviews.py
    test_regression_db_idempotency.py
```

Optional later additions:
- `aqa_phy_74082_jun22/`
- `aqa_phy_74081_jun23/`

---

## File format recommendations

### Use YAML for manifests
- easier to edit fixture metadata by hand

### Use JSON for expected outputs
- deterministic and easy to assert against

---

## Starter fixture pack

### First 3 fixtures to wire
1. `aqa_phy_74081_jun22`
2. `aqa_phy_74081_nov21`
3. `edexcel_maths_1ma1_1f_2022`

### Why this pack
- baseline AQA QP+MS
- hard AQA regression case
- cross-board Edexcel case

---

## Manifest structure

### `manifest.yaml`
Should define:
- version
- fixture ids
- file paths
- pack membership (`smoke`, `core`, `idempotency`)

### `fixture.yaml`
Should define:
- fixture id and label
- board/subject/level/year/paper metadata
- source PDF paths
- artifact paths
- coverage flags
- expected-file references

---

## Expected files

### `expected_metrics.json`
Use stable envelope-style expectations:
- page count
- question count range
- image/table count range
- must-include top-level refs

### `expected_links.json`
Use must-link anchors only:
- must-have question refs
- must-link mark-scheme refs
- selected image/table expectations where stable

### `expected_reviews.json`
Assert review types or bounds, not brittle text.

### `expected_db_invariants.json`
Assert row deltas and rerun invariants for fixtures used in DB tests.

---

## Implementation order

1. create `tests/fixtures/regression/manifest.yaml`
2. add 3 fixture directories with metadata files
3. add `tests/helpers/fixture_loader.py`
4. add `test_regression_fixture_manifest.py`
5. add `test_regression_extraction_contracts.py`
6. add `test_regression_media_and_reviews.py`
7. add `test_regression_db_idempotency.py`

---

## Minimal viable Sprint 2 harness

### Must-have
- fixture manifest resolution
- source/artifact path validation
- extraction contract validation
- review/media regression checks
- DB rerun/idempotency smoke for selected fixtures

### Explicitly out of scope
- full raw output snapshots
- live LLM calls as required regression gate
- browser/UI automation
- exhaustive taxonomy goldens
- full-paper/whole-repo regression matrix

---

## Recommended run tiers

### Smoke
- `aqa_phy_74081_jun22`

### Core
- `aqa_phy_74081_jun22`
- `aqa_phy_74081_nov21`
- `edexcel_maths_1ma1_1f_2022`

### Idempotency
- `aqa_phy_74081_jun22`
- `edexcel_maths_1ma1_1f_2022`

---

## Bottom line

Sprint 2 should create a **manifested 3-fixture regression harness** with four narrow integration tests. That is enough to start protecting the platform without overbuilding the test layer.
