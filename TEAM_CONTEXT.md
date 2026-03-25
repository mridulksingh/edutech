# Team Context

_Last updated: 2026-03-25_

## Purpose

Provide stable shared context for specialist agents and future sessions.

This file exists so execution does not depend on chat memory.

## Current mission

We are hardening the EdTech MVP before any React migration or broader product expansion.

Current focus:
- make canonical ingestion safer
- build a real regression harness using existing papers
- tighten placeholder behavior
- clarify and enforce review semantics

## Current sprint

### Sprint 2 goal
Turn Sprint 1 design decisions into the first enforceable trust-and-safety layer by implementing:
- idempotent canonical persistence
- a manifested 3-fixture regression harness
- minimum viable placeholder controls
- minimum viable review-semantics controls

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

## Current unresolved implementation areas
- downstream placeholder exclusion in print/taxonomy/query paths
- review semantics write-path enforcement in active UI/API paths
- stronger answer/mark-scheme idempotency
- DB integrity audit tooling
- pipeline quality metrics

## Role model
- Ed = planning, supervision, integration, final decisions
- Senior Developer = implementation slices
- Testing Agent = regression coverage, verification, failure reproduction
- Senior UX = workflow impact and operator-facing consistency
