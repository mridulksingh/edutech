# Review + Placeholder Implementation Checklist

_Last updated: 2026-03-25_

## Purpose

Map the MVP review-semantics and placeholder-policy decisions to exact implementation work for Sprint 2.

## Exact files and functions to change

## 1. `src/database/models.py`
### Work
- add `Question.is_placeholder = Column(Boolean, nullable=False, default=False)`

This becomes the primary placeholder flag.

---

## 2. `src/database/session.py`
### Work
- extend `_apply_additive_migrations()` to add `questions.is_placeholder`

This repo currently uses startup additive migrations rather than a formal migration framework.

---

## 3. `src/database/manager.py`
### Work
Add or update logic for:
- logical-key question lookup
- placeholder-aware question persistence
- placeholder upgrade in place

### Recommended helper responsibilities
- `find_question_by_logical_key(...)`
- placeholder creation helper
- placeholder upgrade helper

This is the best shared persistence layer for both ingestion flows.

---

## 4. `src/utils/pdf_markscheme_llm_ingestion_agent.py`
### Work
- enforce new rule: placeholder only if exam row already exists / exam id found
- if exam not found: raise review instead of creating placeholder-backed exam content
- reuse existing placeholder if same logical key already exists
- mark placeholder explicitly with `is_placeholder=True`
- keep tag/sentinel text only as backward-compatible secondary detection

### Key implementation surfaces
- `_find_existing_question(...)`
- `_create_placeholder_question(...)`
- `ingest_run(...)`

---

## 5. `src/utils/pdf_llm_ingestion_agent.py`
### Work
On question-paper ingestion:
- look up logical key before insert
- if matching placeholder exists, upgrade same row in place
- do not create second logical row
- clear placeholder flag and placeholder-only tag on upgrade
- preserve linked answers/mark scheme on same `questionid`
- resolve related placeholder HITL rows

### Main surface
- `ingest_run(...)`

---

## 6. `src/ui/hitl_review_ui.py`
### Work
Stop treating raw `status` as business meaning.

When closing a case, write canonical closure metadata into `resolveddata`, such as:
- `action`
- `resolution_outcome`
- `resolution_note`
- `updated_utc`
- actor if available

### Needed areas
- `_save_hitl_feedback(...)`
- `_update_hitl_status(...)`
- display logic for HITL rows
- add a derivation helper for UI-facing status

---

## 7. `src/api/review_api.py`
### Work
Align API-level HITL updates with canonical semantics.

At minimum:
- extend update payload semantics to carry action/outcome meaning
- store closure meaning in `resolveddata`
- avoid treating raw lifecycle `status` as if it were the business outcome

### Main areas
- `HitlStatusPatchIn`
- `update_hitl_status(...)`
- `create_hitl(...)`
- any display/list path that derives status

---

## 8. `src/ui/review_app.py`
### Work
Preferably freeze/contain rather than enhance.

Minimum action:
- avoid letting this legacy path continue to write contradictory semantics
- if still used, patch the most dangerous derivation behavior or clearly demote it from active use

---

## 9. Downstream placeholder containment

### `src/ui/print_app.py`
Exclude placeholders from print/export selection by default.

### `src/utils/question_taxonomy_enrichment_agent.py`
Exclude placeholders from enrichment by default.

### `src/ui/operations_dashboard.py`
Show placeholder counts distinctly and avoid treating placeholder shells as real question inventory where relevant.

### `src/api/review_api.py`
Decide per endpoint whether placeholders are excluded or clearly marked. Public/print-oriented flows should exclude them by default.

---

## Minimum viable Sprint 2 semantics/policy changes

### Review semantics MVP
- keep `HITLReview.status` as lifecycle only
- store:
  - `action`
  - `resolution_outcome`
  - `resolution_note`
  - `updated_utc`
in `resolveddata`

### Canonical mappings
- approve → `status=resolved`, `resolution_outcome=approved`
- edit → `status=resolved`, `resolution_outcome=edited`
- reject → `status=rejected`, `resolution_outcome=rejected`
- escalate → `status=pending`, `action=escalate`

### Placeholder policy MVP
- add `is_placeholder`
- allow placeholder only if exam already exists / exam id found
- if exam not found: create review concern, not placeholder content
- question-paper ingestion upgrades placeholders in place
- print/export/search/taxonomy exclude placeholders by default

---

## Major risks

1. historical duplicate placeholder + real-row collisions already exist
2. DB-level uniqueness may still be incomplete until idempotency work lands
3. legacy `review_app.py` can reintroduce semantic drift if still actively used
4. old placeholder rows may still need dual detection by tag/text during transition
5. stricter placeholder policy may reduce automatic coverage temporarily, but that is safer than inventing badly anchored content

---

## Must-have tests

### Existing test expansion
- `tests/test_markscheme_ingestion_agent.py`
  - placeholder only when exam exists
  - no placeholder when exam missing
  - placeholder reuse for same logical ref

### New tests
- placeholder upgrade in place
- same `questionid` preserved after upgrade
- answers/mark scheme remain attached after upgrade
- downstream placeholder exclusion from print/query/taxonomy paths
- derived UI/API status uses action/outcome, not raw `resolved`

---

## Bottom line

Sprint 2 should implement the smallest real version of this policy:
- explicit placeholder flag
- placeholder only inside known exam context
- in-place upgrade on real question ingestion
- lifecycle/outcome separation for HITL semantics
- placeholder exclusion from downstream content-facing flows
