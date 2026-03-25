# Idempotency Spec for Ingestion

_Last updated: 2026-03-25_

## Purpose

Make ingestion safe to rerun without creating duplicate canonical records.

## Problem statement

The current pipeline is only **stage-idempotent** through `pipeline_state.json`. It is **not database-idempotent**.

That means rerunning ingestion can duplicate:
- exams
- questions
- question images
- question tables
- HITL rows
- downstream answers and mark schemes indirectly via duplicate question rows

`pipeline_state.json` should remain an orchestration convenience, not the core integrity mechanism.

---

## Current duplicate-risk map

## 1. Highest risk: question-paper ingestion
Main path:
- `src/utils/pdf_llm_ingestion_agent.py`
- `ingest_run()`
- `db.get_or_create_exam(...)`
- `db.save_question(...)`

### Current failure mode
`db.save_question()` in `src/database/manager.py` is effectively a blind insert.

There is no strong DB-level uniqueness protecting:
- exam identity
- `(examid, questionnumber, subquestionnumber)`

So rerunning question-paper ingestion can duplicate canonical question rows and all linked child records.

---

## 2. High risk: exam identity is incomplete
Current exam lookup appears to omit important identity fields such as:
- `qualificationlevel`
- `speccode`
- `boardcode`

### Risks
- distinct exams may merge incorrectly
- same exam may duplicate if metadata varies slightly between runs

---

## 3. High risk: child rows duplicate on rerun
After question creation, the pipeline can blindly create:
- question images
- question tables
- auto-generated HITL rows

Without deterministic dedupe/upsert behavior, fixing question uniqueness alone is not enough.

---

## 4. Mark-scheme ingestion risk depends on question uniqueness
Main path:
- `src/utils/pdf_markscheme_llm_ingestion_agent.py`

### Risks
If duplicate question rows exist, mark-scheme ingestion can:
- bind unpredictably
- fail on duplicate lookups
- create placeholder questions inconsistently

This means QP idempotency is foundational for MS integrity.

---

## 5. Placeholder question risk
If mark-scheme references cannot be matched cleanly, placeholder question rows may be created.

### Risks
- repeated reruns can create repeated placeholders
- later real question ingestion can create a second row instead of upgrading the placeholder

---

## Recommended uniqueness rules

## Exams
Use a single canonical exam identity.

### Recommended key
- `(examboard, subject, qualificationlevel, tier, papernumber, exammonth, examyear)`

### Notes
- normalize casing and blanks consistently before comparison/write
- `speccode` can be used as a secondary aid if extraction reliability is strong, but should not be the only identity key unless trusted fully

---

## Questions
Canonical uniqueness must be:
- logical question identity per exam

### Recommended rule
- `UNIQUE (examid, questionnumber, coalesce(subquestionnumber, 0))`

### Why
A plain nullable unique constraint is not enough because top-level question rows may use `NULL` for `subquestionnumber`.

---

## Placeholder questions
Use the same canonical question identity.

### Rule
A placeholder must never create a second logical row for the same question reference.
It should later be upgraded by real QP ingestion where identity matches.

---

## Question images
Prevent duplicate linked images:
- `UNIQUE (questionid, page, imagepath)`

---

## Question tables
Prevent duplicate linked tables:
- `UNIQUE (questionid, page, tableindex)`

---

## Marking schemes
Enforce one marking scheme per canonical question:
- `UNIQUE (questionid)` on `markingschemes`

---

## Answers
Protect answer uniqueness at DB level using normalized values.

### Recommended rule
Unique key on normalized:
- `questionid`
- `answertext`
- `coalesce(extrainformation, '')`
- `mark`
- `coalesce(ao, '')`
- `coalesce(specref, '')`

---

## HITL reviews
Avoid repeated auto-generated review floods on rerun.

### Recommendation
Introduce a deterministic dedupe concept for ingestion-generated reviews, e.g.:
- `origin`
- `dedupkey`

At minimum, exact repeated ingestion reviews should not multiply endlessly.

---

## Recommended implementation approach

## Phase A — Schema hardening
### Tasks
1. Add DB migrations for:
   - exam identity unique index
   - question logical-key unique index
   - marking scheme unique index on `questionid`
   - image/table unique indexes
   - answer uniqueness index on normalized values
2. Before constraints land, run cleanup/backfill scripts to:
   - detect duplicate exams
   - detect duplicate logical questions
   - choose canonical survivor rows
   - repoint child foreign keys
   - remove redundant rows

### Outcome
The database itself becomes the first protection layer.

---

## Phase B — Replace blind insert with logical upsert
### Question writes
Replace blind `save_question()` behavior with logical upsert:
- find canonical question by identity key
- if found, update/merge
- else insert

### Merge policy
**Identity fields** remain fixed:
- `examid`
- `questionnumber`
- `subquestionnumber`

**Machine-refreshable fields** can be updated from latest ingestion:
- `questiontext`
- `questiontextraw`
- `questiontextlatex`
- `pagenumbers`
- `marks`
- `totalmarks`
- `ismcq`

**Human-curated metadata** should be preserved conservatively:
- `category`
- `subcategory`
- `difficultylevel`

These should not be overwritten blindly if already edited by a human.

**Tags**
- prefer union/merge rather than blind replacement

---

## Phase C — Make child writes idempotent
### Images/tables
Insert only if not already linked by unique key.

### Answers
Use normalized uniqueness and upsert/do-nothing behavior.

### Marking schemes
Upsert one parent row per question, then refresh levels transactionally.

### HITL rows
Use deterministic dedupe for auto-generated ingestion reviews.

---

## Phase D — Add explicit ingestion provenance
Introduce deterministic document/run identity, such as:
- source document key
- source PDF hash
- ingestion run key

This improves:
- rerun safety
- debugging
- lineage
- later generated-content provenance

---

## Phase E — Harden mark-scheme matching
### Required behavior
- duplicate known-question refs should fail loudly, not be silently overwritten
- placeholder creation must use canonical question key, not blind insert
- real QP ingestion should be able to upgrade a matching placeholder row

---

## Required regression tests

## Question-paper idempotency
1. Rerun same QP ingestion twice
   - no duplicate exams
   - no duplicate questions
   - no duplicate images/tables

2. Partial-write then rerun
   - final result matches a clean single run

3. Placeholder upgrade path
   - placeholder created by MS flow
   - QP ingestion upgrades same logical row rather than inserting a new one

## Mark-scheme idempotency
4. Rerun same MS ingestion twice
   - no duplicate answers
   - no duplicate marking schemes
   - no duplicate levels
   - no duplicate placeholders

5. Duplicate scheme references in one run
   - merged into one canonical target

## Constraint behavior
6. DB uniqueness on logical question identity
7. DB uniqueness on exam identity
8. DB uniqueness on images/tables/answers

## Corruption detection
9. Existing duplicate question rows should trigger explicit integrity failure in matching logic

## Human-edit preservation
10. Rerun after UI/HITL edit should not silently clobber curated fields

---

## Rollout risks

1. Existing duplicates may block new indexes
2. Exam identity normalization may expose previously merged/bad rows
3. Placeholder upgrade rules must be careful not to overwrite good data incorrectly
4. Human-edited metadata could be clobbered without conservative merge rules
5. Nullable uniqueness needs expression-based indexing, not plain unique constraints
6. App-side check-then-insert logic is race-prone; DB-backed upsert is safer

---

## Recommended immediate actions

1. Audit existing duplicates in current DB
2. Finalize canonical uniqueness keys
3. Write cleanup/backfill migration plan
4. Implement logical upsert for questions first
5. Add rerun/idempotency regression tests using real fixtures

---

## Bottom line

The first serious platform hardening task is to move from **stage-idempotent** to **database-idempotent** ingestion.

Priority order:
1. clean duplicates
2. add DB uniqueness constraints
3. convert blind inserts to logical upserts
4. dedupe child writes
5. make placeholders upgradeable instead of duplicative
