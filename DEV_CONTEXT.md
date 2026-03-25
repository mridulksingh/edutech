# Developer Context

_Last updated: 2026-03-25_

## Role

Implement bounded Sprint 2 hardening slices safely.

## Current focus

We are improving persistence and placeholder behavior without breaking the current pipeline.

## Already landed
- question save is idempotent by logical key
- question image save is idempotent
- question table save is idempotent
- `Question.is_placeholder` exists
- placeholder creation in mark-scheme ingestion is blocked when no existing exam is found
- placeholder rows upgrade in place in `save_question()`

## Most important files
- `src/database/manager.py`
- `src/database/models.py`
- `src/database/session.py`
- `src/utils/pdf_markscheme_llm_ingestion_agent.py`
- `src/utils/pdf_llm_ingestion_agent.py`

## Current likely next tasks
1. exclude placeholders by default in downstream content-facing flows
2. strengthen answer/mark-scheme idempotency
3. align review semantics writes in active review/API paths
4. add DB integrity/reconciliation helpers later

## Constraints
- do not widen scope unnecessarily
- keep changes slice-sized
- rely on existing real-data tests where possible
- add tests before or alongside behavior changes
- commit only the files touched by the slice

## Acceptance mindset
A code slice is not done until:
- relevant tests pass
- no obvious regression to real-data fixture harness
- behavior matches agreed policy/spec
