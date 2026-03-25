# EdTech Backlog Tickets

_Last updated: 2026-03-25_

This file converts the MVP backlog into practical execution tickets.

## Ticket 1 — Idempotency Audit for Ingestion Writes
**Priority:** P0  
**Owners:** Ingestion Platform + Data/Runtime Foundations
**Status:** Completed (design/spec)

### Objective
Ensure rerunning ingestion on the same paper does not create duplicate canonical records.

### Scope
- Question ingestion
- Mark scheme ingestion
- Taxonomy re-runs where applicable
- Dependent writes (answers, images, tables, HITL rows)

### Tasks
- Audit current uniqueness assumptions for exams/questions/answers/mark schemes/HITL rows
- Identify insert-only write paths in ingestion code
- Propose DB constraints and indexes
- Define upsert/merge behavior
- Define re-run semantics for partial and full reprocessing
- Add tests proving duplicate prevention

### Acceptance criteria
- Same paper can be reprocessed without duplicate canonical rows
- Duplicate rows are blocked by DB constraints and tests
- Manual state-file workarounds are no longer required

---

## Ticket 2 — Golden Fixture Dataset and Storage Plan
**Priority:** P0  
**Owner:** Test Lead
**Status:** Completed (design/spec)

### Objective
Create a representative, stable, real-paper fixture set for regression testing.

### Scope
Use real data already available in the repo where possible.

### Tasks
- Select initial fixture papers:
  - one AQA Physics question paper
  - one AQA Physics mark scheme
  - one Edexcel Maths paper
  - one image/table-heavy paper
  - one known-problematic paper
- Define where fixtures and golden outputs live
- Decide what artifacts are stored vs regenerated
- Define fixture metadata manifest

### Acceptance criteria
- Fixture shortlist is agreed
- Storage structure is documented
- Each fixture has purpose and expected coverage notes

---

## Ticket 3 — Regression Test Pack for MVP Safety
**Priority:** P0  
**Owner:** Test Lead
**Status:** In progress

### Objective
Create a repeatable regression suite covering critical end-to-end behavior.

### Scope
- extraction
- ingestion
- taxonomy
- review actions
- print flow
- rerun safety

### Tasks
- Define test categories and naming
- Create golden assertions for extraction and ingestion
- Add rerun/idempotency tests
- Add regression case for historical failure paper
- Document local run instructions

### Acceptance criteria
- Team can run a standard regression pack before changes land
- Critical regressions are detected automatically

---

## Ticket 4 — Reviewer / Ops / Print Workflow Boundary Document
**Priority:** P0  
**Owners:** Review Workbench + Product/UX
**Status:** Completed (design/spec)

### Objective
Clarify which current MVP tool is used for which job.

### Scope
- `review_app.py`
- `hitl_review_ui.py`
- `operations_dashboard.py`
- `print_app.py`

### Tasks
- Define reviewer workflow
- Define ops/admin workflow
- Define print/builder workflow
- Map each workflow to one primary surface
- Freeze overlapping feature work until clarified

### Acceptance criteria
- Team has a clear operating map for current MVP surfaces
- Duplicate feature development is reduced

---

## Ticket 5 — Placeholder Question Policy and Reconciliation Rules
**Priority:** P0  
**Owners:** Assessment Domain + Ingestion Platform
**Status:** In progress

### Objective
Prevent placeholder question behavior from corrupting canonical data quality.

### Tasks
- Audit placeholder creation paths in mark scheme ingestion
- Decide policy for unmatched references
- Define reconciliation checks and reporting
- Define downstream handling for synthetic rows
- Add regression tests for unmatched reference behavior

### Acceptance criteria
- Placeholder policy is explicit
- Synthetic rows can be identified and handled safely

---

## Ticket 6 — Pipeline Quality Metrics Model
**Priority:** P1  
**Owner:** Ingestion Platform
**Status:** Not started

### Objective
Expose paper-level quality metrics, not just stage success.

### Tasks
- Define metrics schema for per-paper runs
- Include coverage, marks match, retry/fallback count, HITL count, placeholder count
- Persist metrics where operators can inspect them
- Add dashboard visibility

### Acceptance criteria
- Ops can inspect pipeline quality per paper/run
- Quality drift is visible without manual digging

---

## Ticket 7 — DB Integrity Audit Command
**Priority:** P1  
**Owner:** Data/Runtime Foundations
**Status:** Not started

### Objective
Provide a repeatable way to audit canonical data health.

### Tasks
- Define checks for duplicates, orphans, placeholders, missing taxonomy
- Implement an audit command/report
- Document interpretation and remediation paths

### Acceptance criteria
- Team can run a health audit and get actionable output

---

## Ticket 8 — Canonical Review Action Semantics
**Priority:** P1  
**Owners:** Review Workbench + Assessment Domain
**Status:** In progress

### Objective
Standardise review meanings and transitions.

### Tasks
- Define semantics for approve/reject/escalate/edit/resolve-HITL
- Define allowed status transitions
- Define audit/history expectations
- Add tests for transition rules

### Acceptance criteria
- Review semantics are documented and consistent

---

## Ticket 9 — Shared Review Service Extraction
**Priority:** P1  
**Owner:** Review Workbench
**Status:** Not started

### Objective
Reduce duplicate review logic across UI layers.

### Tasks
- Identify duplicated review queries and mutations
- Extract shared service functions/modules
- Keep UI behavior stable while moving logic out of UI files

### Acceptance criteria
- Business logic begins shifting out of UI code
- FastAPI and Streamlit duplication starts shrinking

---

## Ticket 10 — Streamlit MVP Surface Consolidation
**Priority:** P2  
**Owners:** Review Workbench + Product/UX

### Objective
Choose a single primary review UI during MVP.

### Tasks
- Evaluate `review_app.py` vs `hitl_review_ui.py`
- Choose primary reviewer surface
- Deprecate or freeze duplicate flows in the other app
- Keep ops and print as separate tools

### Acceptance criteria
- One main reviewer surface is designated for MVP

---

## Ticket 11 — Generation Architecture Design
**Priority:** P3  
**Owners:** Assessment Domain + Architecture Lead

### Objective
Define how trusted canonical Q&A becomes the source for generated content.

### Tasks
- Define generation source-of-truth entities
- Define generated content storage model
- Define provenance and review requirements
- Define quality gates for generated outputs

### Acceptance criteria
- Clear architecture exists for generation on top of canonical content

---

## Ticket 12 — New Question Generation Agent
**Priority:** P3  
**Owner:** Assessment Domain

### Objective
Generate new questions grounded in approved Q&A and taxonomy.

### Acceptance criteria
- System can generate reviewable new questions with provenance

---

## Ticket 13 — Answer / Worked Solution Generation Agent
**Priority:** P3  
**Owner:** Assessment Domain

### Objective
Generate answer keys, worked solutions, and teaching explanations.

### Acceptance criteria
- System can generate structured, reviewable answer assets

---

## Ticket 14 — Multimodal Generation Support
**Priority:** P3  
**Owners:** Assessment Domain + Ingestion Platform

### Objective
Support generated diagrams, figures, tables, and visual assets tied to generated content.

### Acceptance criteria
- Multimodal generated assets can be stored, reviewed, and linked

---

## Ticket 15 — Teaching Script Generation Pipeline
**Priority:** P4  
**Owners:** Content Studio Lead + Assessment Domain

### Objective
Generate lesson/explainer/worked-example scripts from trusted content.

### Acceptance criteria
- Script generation is templated, reviewable, and tied to source lineage

---

## Ticket 16 — Video Packaging and Publishing Workflow
**Priority:** P4  
**Owners:** Content Studio Lead + Publishing/Ops Lead

### Objective
Package approved scripts and assets into publishable video workflows for YouTube and other channels.

### Acceptance criteria
- Publish-ready packages have approval, traceability, and scheduling metadata
