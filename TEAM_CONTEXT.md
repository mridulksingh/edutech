# Team Context

_Last updated: 2026-04-26_

## Purpose

Provide stable shared context for specialist agents and future sessions.

This file exists so execution does not depend on chat memory.

## Current mission

Ingest all in-scope AQA and Edexcel questions and mark schemes into a trustworthy canonical database, then generate sample papers for every supported subject.

Current focus:
- execute MVP first: A-Level Maths, Physics, and Economics for AQA and Edexcel, 2017-2024
- complete AQA and Edexcel catalog/resolver support for the MVP subjects
- run ingestion safely at scale with audit and quality gates
- review and reconcile canonical content before it becomes generation-reference eligible
- generate new sample papers and mark schemes for website and social distribution

## Current sprint

### Next sprint goal
Turn the MVP into an executable ingestion and generation cycle by completing:
- AQA/Edexcel A-Level Maths/Physics/Economics coverage manifest for 2017-2024
- board coverage manifest
- Edexcel MVP catalog/resolver plan
- MVP batch ingestion runbook
- sample-paper template requirements
- public distribution and originality gates

## Product rules already decided

### No React migration yet
Stabilise the current Streamlit MVP first.

### Workflow ownership
- `src/ui/hitl_review_ui.py` = reviewer surface
- `src/ui/operations_dashboard.py` = ops/admin
- `src/ui/print_app.py` = builder/print
- `src/api/review_api.py` = service/integration layer
- `src/ui/review_app.py` = legacy/frozen

### Placeholder rule
- placeholder allowed only if exam already exists / exam id is found
- placeholder must be explicitly flagged
- placeholder must be upgraded in place
- placeholder excluded by default from downstream content-facing flows

### Review semantics rule
Separate:
- action
- lifecycle state
- resolution outcome

`resolved` is closure state, not shorthand for approved.

### Public sample-paper rule
- public-facing sample papers should use newly generated questions
- ingested past-paper content is reference material for grounding, style, coverage, and QA
- past-paper text should not be copied into public outputs unless a separate usage policy explicitly permits it

## Current code progress already landed

### Commits
- `d47698a` — planning/specs/sprint prep
- `3a60f81` — real-data regression fixture harness baseline
- `6e606a4` — question persistence idempotency + DB regression tests
- `302c64c` — image and table persistence idempotency
- `1ebb2ab` — placeholder flag + exam-context guard
- `aac875e` — placeholder upgrade in place during saves

### Covered behavior now in code
- question persistence is idempotent by logical key
- image persistence is idempotent
- table persistence is idempotent
- placeholders have explicit `is_placeholder`
- mark-scheme placeholder creation is blocked when exam context is missing
- placeholder rows upgrade in place during save behavior
- generated-question pipeline exists with QA/HITL routing and approved generated content tables
- PM dashboard exists with control room, sprint, backlog, paper pipeline, tests, and docs tabs

## Current unresolved implementation areas
- exact AQA/Edexcel coverage scope
- Edexcel catalog and resolver coverage
- board/subject/level/year coverage manifest
- downstream placeholder exclusion in print/taxonomy/query paths
- review semantics write-path enforcement in active UI/API paths
- stronger answer/mark-scheme idempotency
- DB integrity audit operational gating
- pipeline quality metrics
- MVP AQA ingestion batch
- MVP Edexcel ingestion batch
- generated sample-paper requirements, generation, mark scheme export, and review workflow

## Role model
- Ed = planning, supervision, integration, final decisions
- Senior Developer = implementation slices
- Testing Agent = regression coverage, verification, failure reproduction
- Senior UX = workflow impact and operator-facing consistency
