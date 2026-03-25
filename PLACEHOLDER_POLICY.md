# Placeholder Question Policy

_Last updated: 2026-03-25_

## Purpose

Define when placeholder questions are allowed, how they must be flagged, how they are upgraded, and how they are prevented from polluting canonical content.

## Problem

Placeholder questions are currently a useful stopgap for mark-scheme-first ingestion, but they are too weakly distinguished and can coexist with later real question rows.

That creates risks around:
- duplicate logical questions
- fragmented answer/mark-scheme linkage
- UI/reporting confusion
- placeholder leakage into downstream features

---

## Current behavior summary

Placeholders are currently created during mark-scheme ingestion when:
- a question reference parses successfully, and
- no matching question row exists

They are currently identified mainly by:
- sentinel placeholder text
- `hitl_placeholder` tag
- associated HITL review

Current gaps:
- no explicit `is_placeholder` field
- no guaranteed logical uniqueness by exam/question/subquestion
- placeholder policy needs the stronger rule that placeholder creation is only allowed once the exam row is already known/found
- question-paper ingestion does not reliably upgrade placeholder rows in place

---

## Policy

## 1. Placeholder creation is allowed, but narrowly
Create a placeholder only when all are true:
1. **exam id is already found / exam row already exists**
2. reference parses successfully to canonical question identity
3. no matching real question exists for that exam
4. source is mark-scheme/answer ingestion, not question-paper ingestion
5. provenance is attached
6. placeholder is immediately flagged for HITL/reconciliation

---

## 2. Do not create placeholders when
- exam id is not found / exam row does not exist
- reference is unparseable
- known ingested questions already exist and the normalized ref is unknown
- placeholder already exists for that logical identity
- placeholder creation exceeds a safety threshold for the exam/run

### Safety threshold recommendation
If placeholder volume exceeds a small threshold (for example more than 3 in a run or more than 10% of distinct refs), stop auto-creating further placeholders and raise exam-level review instead.

---

## 3. Required flagging model

### Recommended explicit field
- `questions.is_placeholder BOOLEAN NOT NULL DEFAULT FALSE`

### Optional helpful fields later
- `placeholder_source`
- `placeholder_status`
- `superseded_by_questionid` or equivalent reconciliation trace

### Interim fallback if schema change is delayed
- keep `hitl_placeholder` tag
- keep sentinel text
- require pending `question_placeholder_created` HITL row

But this should be treated as temporary, not final.

---

## 4. Downstream handling rule

Unresolved placeholders must be excluded from or clearly marked in:
- print/export
- teacher/student search
- taxonomy enrichment
- analytics counts of real questions
- any public-facing retrieval path

Placeholders are scaffolding, not finished content.

---

## Upgrade rule

## Real question ingestion must upgrade placeholders in place
When question-paper ingestion encounters a logical question identity:
1. look up row by logical key
2. if none exists, insert normal question row
3. if matching non-placeholder exists, apply normal duplicate policy
4. if matching placeholder exists, upgrade that row in place

### In-place upgrade should
- replace placeholder text with real question text
- populate raw/latex text
- populate marks and total marks
- attach images/tables
- clear placeholder flag
- remove placeholder-only tag
- resolve related placeholder HITL review(s)
- preserve linked answers and marking scheme on same `questionid`

This preserves child relations cleanly.

---

## Reconciliation rules for historical bad data

If duplicate logical rows already exist:

### Canonical selection priority
1. non-placeholder row with substantive real question text
2. row with richer content/media/raw fields
3. row with richer metadata
4. oldest row only as tie-breaker

### Merge operation
Move child records to canonical row:
- answers
- marking schemes
- images
- tables
- tags (excluding placeholder-only tags when appropriate)

Then:
- mark placeholder as superseded or delete if safe
- resolve related HITL with reconciliation note

---

## Required reconciliation checks

Per exam, support checks for:
1. duplicate logical question identities
2. dangling placeholder + real row collisions
3. old unresolved placeholders
4. placeholder leakage into downstream/public query paths
5. child attachment consistency
6. exams with excessive placeholder volume

---

## Required tests

### Mark-scheme ingestion tests
1. creates placeholder only when allowed
2. does not create placeholder for unparseable refs
3. does not create placeholder for unknown refs when known questions exist
4. reuses existing placeholder for same logical ref

### Question-paper ingestion tests
5. real question upgrades existing placeholder in place
6. real question does not create duplicate logical row when placeholder exists

### Reconciliation tests
7. historical placeholder + real-row collision reconciles correctly
8. duplicate identity audit detects collisions
9. placeholders are excluded from downstream public/query paths by default
10. excessive placeholder creation triggers exam-level concern or stop rule

---

## Bottom line

**A placeholder is a temporary, explicitly flagged shell that must be upgraded in place or reconciled away — never left to coexist as a duplicate logical question.**

That is the correct MVP policy.
