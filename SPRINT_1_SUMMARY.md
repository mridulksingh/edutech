# Sprint 1 Summary

_Last updated: 2026-03-25_

## Sprint 1 goal

Stabilise the MVP foundation by removing ambiguity around:
- data integrity
- regression testing
- workflow ownership
- review semantics
- placeholder behavior

This sprint was intentionally about turning a fuzzy hardening effort into a sequenced engineering program before any React migration or broader product expansion.

---

## What Sprint 1 completed

### Core planning artifacts
- `PROJECT_PLAN.md`
- `BACKLOG_TICKETS.md`
- `TEST_STRATEGY.md`
- `GENERATION_ARCHITECTURE.md`
- `ROADMAP.md`

### Design/spec outputs
- `IDEMPOTENCY_SPEC.md`
- `FIXTURE_DATASET_PLAN.md`
- `WORKFLOW_BOUNDARIES.md`
- `REVIEW_SEMANTICS.md`
- `PLACEHOLDER_POLICY.md`

### Implementation-prep outputs
- `IDEMPOTENCY_IMPLEMENTATION_CHECKLIST.md`
- `FIXTURE_SETUP_CHECKLIST.md`
- `REVIEW_PLACEHOLDER_IMPLEMENTATION_CHECKLIST.md`

---

## Key Sprint 1 decisions

### Product / workflow direction
- Do **not** migrate to React yet.
- Stabilise current Streamlit MVP first.

### Workflow ownership
- `src/ui/hitl_review_ui.py` = canonical reviewer surface
- `src/ui/operations_dashboard.py` = ops/admin surface
- `src/ui/print_app.py` = builder/print surface
- `src/api/review_api.py` = service/integration layer
- `src/ui/review_app.py` = legacy/frozen for MVP

### Data integrity
- DB-level idempotency is the top engineering priority.
- `pipeline_state.json` is orchestration convenience, not the integrity mechanism.

### Regression strategy
- Start with a manifested 3-fixture real-paper regression harness:
  - AQA 74081 JUN22 QP+MS
  - AQA 74081 NOV21 QP
  - Edexcel 1MA1/1F 2022 QP+MS

### Review semantics
Separate:
- review action
- lifecycle state
- resolution outcome

`resolved` is a closure state, not a synonym for approved.

### Placeholder policy
- placeholder creation allowed only if exam already exists / exam id is found
- placeholders must be explicitly flagged
- placeholders must be upgraded in place
- placeholders should be excluded by default from downstream content-facing flows

---

## Biggest unresolved risks

1. current system is still not DB-idempotent
2. historical duplicate data likely exists
3. placeholder/real-row collisions may already exist
4. `review_app.py` can still reintroduce semantic drift if used actively
5. regression harness is specified but not yet implemented
6. stricter placeholder policy may reduce automation in the short term, which is acceptable for safety

---

## What is ready for Sprint 2

### Implementation-ready workstreams
1. DB idempotency foundations
2. regression fixture harness setup
3. placeholder-policy minimum viable enforcement
4. review-semantics minimum viable enforcement

### Highest-priority files
- `src/database/manager.py`
- `src/database/session.py`
- `src/database/models.py`
- `src/utils/pdf_markscheme_llm_ingestion_agent.py`
- `src/utils/pdf_llm_ingestion_agent.py`

---

## Bottom line

Sprint 1 did not change runtime behavior, but it de-risked execution significantly.

The repo now has:
- a stabilisation strategy
- implementation-ready specs
- defined workflow ownership
- a concrete regression plan
- a clear bridge from MVP hardening to later generation/publishing work

Sprint 2 should now focus on turning these decisions into enforceable code and tests.
