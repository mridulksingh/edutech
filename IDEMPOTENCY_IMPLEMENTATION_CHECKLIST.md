# Idempotency Implementation Checklist

_Last updated: 2026-03-25_

## Purpose

Translate the idempotency design into exact implementation work for Sprint 2.

## Highest-priority implementation target

**Primary file:** `src/database/manager.py`

This is the most important file because it currently owns the blind-insert behavior for canonical records.

---

## Exact files and focus areas

## 1. `src/database/session.py`
### Why first
This is the repo’s practical migration surface.

### Work
- extend/add migration logic for:
  - exam uniqueness support
  - question logical-key uniqueness support
  - marking scheme uniqueness on `questionid`
  - image/table uniqueness
  - normalized answer uniqueness support
  - new HITL dedupe fields if introduced
- support pre-index cleanup/backfill flow before uniqueness is enforced

---

## 2. `src/database/models.py`
### Work
- reflect target schema updates for:
  - exam identity uniqueness intent
  - question logical uniqueness intent
  - one marking scheme per question
  - image/table uniqueness intent
  - normalized answer uniqueness strategy
  - optional HITL dedupe fields such as `origin` and `dedupkey`

Note: nullable `subquestionnumber` means true question uniqueness may require migration/index logic beyond ORM metadata.

---

## 3. `src/database/manager.py`
### Work
#### Exam identity
- centralize canonical exam matching
- include `qualificationlevel` in identity matching
- use `boardcode` / `speccode` as secondary aids if useful

#### Question writes
- convert `save_question()` from blind insert to logical upsert
- add logical-key lookup helper
- preserve human-edited fields conservatively
- merge tags rather than overwrite blindly

#### Child writes
- `save_question_image()` becomes insert-if-missing / get-or-create
- `save_question_table()` becomes logical upsert/get-or-create
- `save_answer()` aligns with normalized uniqueness
- `save_marking_scheme()` keeps one parent row per question and refreshes levels safely
- add deduped HITL helper if using `origin` / `dedupkey`

### Why this matters
This file is the first real protection layer for reruns.

---

## 4. `src/utils/pdf_markscheme_llm_ingestion_agent.py`
### Work
- align exam lookup with canonical exam identity
- fail loudly if duplicate logical question refs are found
- route placeholder creation through safe question upsert
- enforce placeholder policy:
  - placeholder only if exam already exists / exam id found
- ensure review creation can dedupe repeated ingestion reviews

### Hidden risk to fix
Exam lookup here must not disagree with `DatabaseManager.get_or_create_exam()`.

---

## 5. `src/utils/pdf_llm_ingestion_agent.py`
### Work
- use manager-level question upsert safely
- ensure child image/table writes become rerun-safe
- dedupe ingestion-generated HITL rows where practical

### Why later than manager
This flow can stay relatively stable if persistence logic is fixed centrally.

---

## Cleanup and migration considerations

### Required cleanup order
1. dedupe exams
2. repoint questions to canonical exams
3. dedupe questions
4. repoint child foreign keys:
   - answers
   - marking schemes
   - images
   - tables
   - HITL reviews
   - tags
5. dedupe child rows
6. then add unique indexes

### Important caveat
A plain unique constraint on `(examid, questionnumber, subquestionnumber)` is not enough when `subquestionnumber` is nullable. Use normalized/expression-based uniqueness.

---

## Minimal viable Sprint 2 scope

1. make exams idempotent
2. make questions idempotent
3. make images/tables idempotent
4. add minimal deduped ingestion HITL writes
5. add DB-focused rerun/idempotency tests

---

## Must-have tests

- rerun same exam lookup twice → same exam row
- rerun same logical question twice → same row updated, not duplicated
- rerun image/table writes twice → no duplicates
- placeholder then real question upgrade path
- rerun MS answer/mark-scheme writes twice → no duplicate canonical rows
- duplicate logical question corruption should fail loudly in MS matching

---

## Recommended order of implementation

1. `src/database/session.py`
2. `src/database/models.py`
3. duplicate audit/cleanup path
4. `src/database/manager.py`
5. `src/utils/pdf_markscheme_llm_ingestion_agent.py`
6. `src/utils/pdf_llm_ingestion_agent.py`
7. DB/idempotency tests

---

## Bottom line

The most important Sprint 2 technical move is to shift the system from **blind-insert persistence** to **logical-key upsert persistence**, starting in `src/database/manager.py` and backed by cleanup plus uniqueness constraints.
