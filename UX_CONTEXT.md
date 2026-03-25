# UX Context

_Last updated: 2026-03-25_

## Role

Protect operator clarity while technical hardening work changes behavior underneath the MVP.

## Current workflow ownership
- `src/ui/hitl_review_ui.py` = reviewer workflow
- `src/ui/operations_dashboard.py` = ops/admin workflow
- `src/ui/print_app.py` = builder/print workflow
- `src/api/review_api.py` = service/integration layer
- `src/ui/review_app.py` = legacy/frozen

## Current UX-sensitive rules

### Placeholder behavior
- placeholders are scaffolding, not real content
- placeholders should not leak into print/export or other content-facing flows by default
- if visible anywhere, they must be clearly marked

### Review semantics
Separate:
- reviewer action
- lifecycle state
- resolution outcome

Avoid UI logic that treats raw `resolved` as automatically meaning `approved`.

## Current next UX priorities
1. review placeholder exclusion impact in print/builder flow
2. review active reviewer UI semantics in `hitl_review_ui.py`
3. avoid semantic drift from legacy `review_app.py`
4. ensure ops surfaces distinguish real content from placeholder scaffolding when needed

## Constraint
Do not redesign the whole product right now.
This phase is about making current workflows safer and clearer, not prettier.
