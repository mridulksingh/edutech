# Fixture Dataset Plan

_Last updated: 2026-03-25_

## Purpose

Define a small, maintainable, real-paper regression fixture set for MVP hardening.

The goal is to catch regressions in:
- extraction
- ingestion
- mark-scheme linkage
- media handling
- review behavior
- rerun/idempotency

without bloating the repo or relying on synthetic toy data.

---

## Fixture selection strategy

The fixture set should be:
- **real**
- **small**
- **representative**
- **stable enough for regression use**
- **broad enough to cover cross-board and hard-case behavior**

Prefer source assets already present in the repo.

---

## Recommended fixture shortlist

## F1 — AQA Physics A-Level 2022 Paper 1
**QP + MS**

### Source files
- `downloads/AQA/Physics/A-Level/2022/AQA-74081-QP-JUN22.PDF`
- `downloads/AQA/Physics/A-Level/2022/AQA-74081-MS-JUN22.PDF`

### Why this fixture exists
This is the primary baseline for full extraction → ingestion → mark-scheme linking.

### Coverage
- AQA numbering structure
- MCQ + structured questions
- figure/table references
- mark-scheme parsing and linkage
- existing outputs already present in repo

### Role
This should be the **canonical baseline fixture**.

---

## F2 — AQA Physics A-Level 2022 Paper 2
**QP**

### Source file
- `downloads/AQA/Physics/A-Level/2022/AQA-74082-QP-JUN22.PDF`

### Why this fixture exists
Catches paper-specific brittleness within the same board/spec/year.

### Coverage
- second paper structure
- same-board consistency checks
- images/tables variation

---

## F3 — AQA Physics A-Level Nov 2021 Paper 1
**QP**

### Source file
- `downloads/AQA/Physics/A-Level/2021/AQA-74081-QP-NOV21.PDF`

### Why this fixture exists
This is the best current candidate for a hard regression case.

### Coverage
- non-June session variation
- heavier/denser visual structure
- stress case for brittle heuristics

### Role
This should remain in the pack even if slower/noisier.

---

## F4 — AQA Physics A-Level 2023 Paper 1
**QP**

### Source file
- `downloads/AQA/Physics/A-Level/2023/AQA-74081-QP-JUN23.PDF`

### Why this fixture exists
Protects against year/session drift.

### Coverage
- current-ish AQA paper
- year variation guardrail

---

## F5 — Edexcel GCSE Maths 2022 Foundation Paper 1
**QP + MS**

### Source files
- `Edexcel_Maths2022/01a-1ma1-1f-may-2022-examination-paper-pdf.pdf`
- `Edexcel_Maths2022/01c-1ma1-1f-may-2022-mark-scheme-pdf.pdf`

### Why this fixture exists
Must-have non-AQA, non-physics coverage.

### Coverage
- cross-board variability
- maths notation/layout differences
- Edexcel mark-scheme behavior
- path/name handling with long stems

---

## Lean starter pack

If we want the smallest useful first pack, start with:
- **F1** AQA 74081 JUN22 QP+MS
- **F3** AQA 74081 NOV21 QP
- **F5** Edexcel 1MA1/1F 2022 QP+MS

This is the best first implementation target.

---

## Storage and layout proposal

Do not duplicate large PDFs if avoidable.
Use metadata manifests and compact expected outputs instead.

### Recommended layout

```text
tests/
  fixtures/
    regression/
      manifest.yml
      README.md
      aqa_phy_74081_jun22/
        fixture.yml
        expected_metrics.json
        expected_reviews.json
      aqa_phy_74082_jun22/
        fixture.yml
        expected_metrics.json
      aqa_phy_74081_nov21/
        fixture.yml
        expected_metrics.json
        expected_reviews.json
      aqa_phy_74081_jun23/
        fixture.yml
        expected_metrics.json
      edexcel_maths_1ma1_1f_2022/
        fixture.yml
        expected_metrics.json
        expected_reviews.json
```

### What each fixture metadata file should contain
- fixture id
- board / subject / level / year / paper
- source PDF path
- source MS path if present
- existing extracted output directory if used
- test modes covered
- tags such as:
  - `baseline`
  - `cross_board`
  - `edge_case`
  - `year_drift`
  - `markscheme`

---

## Golden output strategy

Use **derived goldens**, not giant raw snapshots.

### Golden layer A — extraction metrics
Store stable expectations such as:
- page count
- top-level question count
- total extracted question count
- subquestion count
- MCQ count where stable
- image reference count
- table reference count
- total marks or acceptable bounded range

### Golden layer B — numbering / anchor expectations
Store must-exist references and normalization expectations.

Examples:
- must-have question refs
- top-level numbering pattern
- selected subquestion anchors

### Golden layer C — mark-scheme linkage expectations
For MS fixtures, store:
- expected number of valid linked references
- expected unknown/unparseable reference count
- selected must-link references

### Golden layer D — review expectations
For harder fixtures, store expected review types present, not brittle full review text.

Examples:
- `unknown_question_reference`
- `missing_figure_ref`
- `duplicate_mark_scheme_reference`

### Golden layer E — DB invariants
For end-to-end ingestion tests, store/assert:
- exam row count delta
- question row count delta
- answer row count delta
- no duplicate logical question identities
- rerun produces no unintended net-new canonical rows

---

## Maintenance rules

1. **Prefer real papers already in repo**
2. **Every fixture must justify its existence**
3. **Keep goldens compact and business-meaningful**
4. **Separate stable assertions from unstable LLM/OCR wording**
5. **Keep one deliberately hard fixture**
6. **Promote real failures into fixture coverage**
7. **Add board diversity before adding more quantity**
8. **Run fixtures in tiers**
9. **Resolve fixtures through manifests, not hardcoded paths**
10. **Update goldens deliberately with reason noted**

---

## Recommended run tiers

### Smoke
- F1 only

### Core regression
- F1 + F5

### Full regression
- F1 + F2 + F3 + F4 + F5

### Rerun / idempotency pack
- F1 + F5

---

## Immediate next actions

1. Create fixture manifest structure under `tests/fixtures/regression/`
2. Define the first 3-fixture starter pack
3. Write compact expected metric files
4. Wire tests to resolve fixtures through manifests
5. Use fixture pack for idempotency and rerun safety tests first

---

## Bottom line

Start with a small, real, high-value fixture pack:
- AQA baseline
- one hard AQA regression case
- one Edexcel cross-board case

That gives the MVP a practical regression harness without inventing fake data or drowning the repo in giant snapshots.
