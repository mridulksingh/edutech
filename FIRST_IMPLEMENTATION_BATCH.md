# First Implementation Batch

_Last updated: 2026-03-25_

## Objective

Deliver the smallest coherent Sprint 2 slice that materially improves trust in the platform.

## Target outcomes

- reruns stop duplicating core canonical records in the covered paths
- fixture harness exists for real-paper regression
- placeholders are explicitly modeled and contained
- downstream placeholder leakage is reduced

---

## Batch items

## 1. Add placeholder flag support
### Files
- `src/database/models.py`
- `src/database/session.py`

### Tasks
- add `Question.is_placeholder`
- add additive migration path for the new field

---

## 2. Implement canonical exam + question persistence helpers
### Files
- `src/database/manager.py`

### Tasks
- normalize exam identity in one place
- make exam lookup/get-or-create consistent
- add logical-key question lookup
- convert question save to logical upsert
- make image/table child writes rerun-safe

---

## 3. Enforce placeholder policy in mark-scheme ingestion
### Files
- `src/utils/pdf_markscheme_llm_ingestion_agent.py`

### Tasks
- placeholder only when exam exists
- no placeholder when exam missing
- reuse placeholder for same logical key
- create review concern instead when exam context is missing

---

## 4. Upgrade placeholders in place during question ingestion
### Files
- `src/utils/pdf_llm_ingestion_agent.py`

### Tasks
- detect matching placeholder by logical key
- upgrade same row in place
- preserve same `questionid`
- preserve linked answer/mark-scheme relations

---

## 5. Create the fixture manifest layer
### Files/directories
- `tests/fixtures/regression/manifest.yaml`
- 3 fixture directories
- `tests/helpers/fixture_loader.py`

### Tasks
- wire baseline fixture metadata
- verify all source/artifact paths resolve cleanly

---

## 6. Add initial regression tests
### Files
- `tests/integration/test_regression_fixture_manifest.py`
- `tests/integration/test_regression_db_idempotency.py`
- one extraction contract test

### Tasks
- manifest validation
- path validation
- DB rerun/idempotency smoke
- narrow extraction contract validation

---

## 7. Add downstream placeholder exclusion in key content-facing paths
### Files
- `src/ui/print_app.py`
- `src/utils/question_taxonomy_enrichment_agent.py`

### Tasks
- exclude placeholders by default
- keep behavior explicit and safe

---

## Definition of done

This batch is done when:
- `Question.is_placeholder` exists
- covered exam/question/media writes are rerun-safe
- placeholder creation obeys exam-exists-only rule
- real question ingestion upgrades placeholders in place
- manifested 3-fixture regression harness exists
- smoke idempotency regression test runs locally
- placeholders are excluded by default from print/taxonomy paths

---

## Out of scope

- full historical duplicate cleanup
- exhaustive child-table uniqueness rollout
- full UI/API semantics refactor
- full taxonomy regression suite
- React migration work

---

## Bottom line

This batch is the first real bridge from planning to enforceable platform safety.
