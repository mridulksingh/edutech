# MVP Workflow Boundaries

_Last updated: 2026-03-25_

## Purpose

Define which current surfaces own which workflows during the MVP period, so feature work and operator behavior stop drifting across overlapping tools.

## Current surface map

### `src/ui/review_app.py`
Older combined Streamlit surface.

Contains a mixture of:
- reviewer queue navigation
- approve / reject / escalate / edit actions
- media/history views
- undo stack
- embedded operations dashboard behavior
- leftover print-related state

This is a mixed surface and should not continue growing.

### `src/ui/hitl_review_ui.py`
Current strongest reviewer workbench.

Supports:
- exam/document filters
- grouped question-set review
- question and answer edits
- metadata edits
- image/table review actions
- manual HITL creation and status updates
- original PDF cross-check
- feedback integration

### `src/ui/operations_dashboard.py`
Ops/admin surface.

Supports:
- pipeline overview
- exam inventory
- pipeline-state inspection
- pending HITL visibility
- scheduler management
- recent runs and logs

### `src/ui/print_app.py`
Builder/print surface.

Supports:
- question search/filter
- manual paper building
- print/save-as-PDF generation
- optional mark scheme inclusion
- randomisation/grouping/blank lines

### `src/api/review_api.py`
Programmatic integration/API surface.

Supports:
- review data access
- question group retrieval
- patch/edit actions
- image/table/HITL endpoints
- tokenized print rendering

During MVP, this should remain an integration/service layer rather than the primary human workflow surface.

---

## Boundary decisions for MVP

## 1. Reviewer workflow
**Canonical surface:** `src/ui/hitl_review_ui.py`

### Owns
- reviewer workflow
- grouped review of question/answer content
- manual HITL submission and resolution
- question/answer/meta correction during review
- image/table review actions
- original-PDF verification

### Why
It is the cleanest current reviewer flow and best matches real review work.

---

## 2. Ops/admin workflow
**Canonical surface:** `src/ui/operations_dashboard.py`

### Owns
- ingestion visibility
- run/scheduler operations
- exam inventory tracking
- operational debugging
- pipeline-state inspection

### Why
This is clearly an ops tool and should remain separate from reviewer workflows.

---

## 3. Print/builder workflow
**Canonical surface:** `src/ui/print_app.py`

### Owns
- paper composition
- question selection
- print/export generation
- builder-specific options

### Why
This is already a distinct workflow and should stay separate from review and ops.

---

## 4. API/integration workflow
**Canonical surface:** `src/api/review_api.py`

### Owns
- programmatic access to review data/actions
- support for future web clients
- support for integrations/tools
- print token + print view support

### Why
Useful as backend/service layer, but not the primary manual MVP workflow.

---

## 5. Legacy surface
**Legacy/frozen surface:** `src/ui/review_app.py`

### Status during MVP
- legacy fallback only
- bug fixes only if needed
- no net-new workflow ownership

### Why
It mixes reviewer and ops concerns and will worsen surface sprawl if it keeps growing.

---

## What to freeze / avoid

### Freeze net-new feature work in `review_app.py`
Do not add:
- new reviewer features
- new ops features
- new print/builder features

### Avoid dual ownership between `review_app.py` and `hitl_review_ui.py`
Do not implement the same review logic in both places.

### Avoid embedding ops inside reviewer workflows
Ops stays in `operations_dashboard.py`, not inside the main reviewer surface.

### Avoid making API a second manual MVP front door
Do not create another primary human review path through API/web during MVP.

### Avoid mixing builder logic into review or ops surfaces
Keep print/builder as its own flow.

---

## Practical operating rule for MVP

- **Reviewers:** use `hitl_review_ui.py`
- **Ops/admin:** use `operations_dashboard.py`
- **Builder/content workflow:** use `print_app.py`
- **Integrations/future frontend:** use `review_api.py`
- **Legacy/fallback only:** `review_app.py`

---

## Transition notes

### Near-term
1. Stop directing primary users to `review_app.py`
2. Freeze `review_app.py` except for continuity fixes
3. Keep the 3-surface MVP split explicit:
   - review
   - ops
   - print/builder

### Post-MVP
If/when migration happens later, unify only after:
- semantics are stable
- regression coverage is real
- API/service boundaries are clear

---

## Bottom line

For MVP, the clean split is already visible in the repo:
- `hitl_review_ui.py` = reviewer workbench
- `operations_dashboard.py` = ops/admin
- `print_app.py` = builder/print
- `review_api.py` = integration layer
- `review_app.py` = legacy/frozen

The highest-leverage decision is to **freeze `review_app.py`** and stop letting it muddy the boundaries.
