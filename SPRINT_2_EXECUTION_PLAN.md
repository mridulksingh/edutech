# Sprint 2 Execution Plan

_Last updated: 2026-03-25_

## Sprint 2 goal

Turn Sprint 1 design decisions into the first enforceable trust-and-safety layer by implementing:
- idempotent canonical persistence
- a manifested 3-fixture regression harness
- minimum viable placeholder and review-semantics controls

## Sprint 2 success criteria

1. manager-layer idempotent upsert exists for exam/question/media
2. manifested 3-fixture harness exists and runs
3. placeholder flag + exam-exists-only rule + in-place upgrade works
4. basic downstream placeholder exclusion is in place

---

## Ordered workstreams

## Workstream 1 — DB idempotency foundations
### Scope
- `src/database/session.py`
- `src/database/models.py`
- `src/database/manager.py`
- minimal duplicate audit/cleanup path as needed

### Deliverable
Rerun-safe canonical persistence for:
- exams
- questions
- images
- tables
- first pass of answer/mark-scheme persistence

---

## Workstream 2 — Regression fixture harness
### Scope
- `tests/fixtures/regression/manifest.yaml`
- 3 fixture directories
- helper loaders/assertions
- 4 narrow integration tests

### Deliverable
A repeatable manifested regression pack with:
- smoke
- core
- idempotency tiers

---

## Workstream 3 — Placeholder policy MVP enforcement
### Scope
- explicit placeholder flag
- mark-scheme ingestion exam-exists-only rule
- placeholder reuse by logical key
- question-paper upgrade-in-place
- downstream placeholder exclusion in key content-facing flows

### Deliverable
Placeholders stop behaving like silent duplicate canonical rows.

---

## Workstream 4 — Review semantics MVP
### Scope
- keep `HITLReview.status` as lifecycle
- write action/outcome meaning into `resolveddata`
- patch active review paths
- contain legacy semantic drift

### Deliverable
Updated paths stop using raw lifecycle status as if it were the full business meaning.

---

## First implementation batch

### Batch objective
Create the smallest coherent slice that proves:
- reruns stop duplicating core records
- fixtures can validate that behavior
- placeholders are explicitly modeled and no longer multiply silently

### Batch contents

#### A. Schema + persistence slice
- `src/database/session.py`
  - additive migration for `questions.is_placeholder`
  - minimum migration support for idempotency-backed uniqueness work
- `src/database/models.py`
  - add `Question.is_placeholder`
- `src/database/manager.py`
  - canonical exam matching/get-or-create
  - logical-key question lookup/upsert
  - rerun-safe image/table writes

#### B. Ingestion slice
- `src/utils/pdf_markscheme_llm_ingestion_agent.py`
  - placeholder only if exam exists
  - reuse placeholder by logical key
  - raise review if exam context missing
- `src/utils/pdf_llm_ingestion_agent.py`
  - upgrade matching placeholder in place on real question ingestion

#### C. Test harness slice
- create manifest and 3 fixture directories
- add `tests/helpers/fixture_loader.py`
- implement:
  - `test_regression_fixture_manifest.py`
  - `test_regression_db_idempotency.py`
  - one narrow extraction contract test

#### D. Downstream containment slice
- exclude placeholders by default in:
  - `src/ui/print_app.py`
  - `src/utils/question_taxonomy_enrichment_agent.py`

---

## Dependencies

### Hard dependencies
- logical question identity definition
- consistent exam identity across QP and MS flows
- awareness of existing duplicates before hard uniqueness enforcement
- stable fixture paths for manifest-based tests

### Sequence dependencies
- `session.py` / `models.py` before placeholder flag support
- `manager.py` before ingestion-agent enforcement
- fixture manifest before integration tests
- question upsert before placeholder upgrade-in-place

---

## Acceptance criteria

### Idempotency foundations
- same exam ingestion resolves to the same exam row
- same logical question is reused/updated, not duplicated
- image/table reruns create no duplicate child rows
- covered answer/mark-scheme reruns create no duplicate canonical rows

### Fixture harness
- manifest exists and validates
- first 3 fixture directories exist
- smoke/core/idempotency packs are defined
- narrow regression suite runs locally

### Placeholder policy MVP
- `Question.is_placeholder` exists and is used
- placeholder created only if exam context already exists
- missing exam context raises review instead of inventing placeholder-backed content
- real QP ingestion upgrades placeholder in place
- same `questionid` survives upgrade
- placeholders excluded by default from print/taxonomy content-facing flows

### Review semantics MVP
- newly resolved review actions write `action`, `resolution_outcome`, and `updated_utc` into `resolveddata`
- updated paths no longer treat raw lifecycle status as the sole business meaning

---

## What not to include in the first batch

- full historical cleanup tooling
- exhaustive uniqueness rollout across every child table
- browser/UI automation
- full review API/UI refactor
- giant raw golden snapshots

---

## Bottom line

Sprint 2 should deliver the smallest enforceable hardening layer:
- idempotent persistence foundations
- fixture-based regression protection
- placeholder control
- semantic cleanup in active review paths
