# MVP Review Semantics

_Last updated: 2026-03-25_

## Purpose

Define a canonical review action/state model for the MVP so reviewer behavior, HITL lifecycle state, and future migration work do not drift.

## Problem

The current system mixes:
- UI-facing review statuses such as `approved`, `edited`, `escalated`
- HITL case lifecycle statuses such as `pending`, `resolved`, `rejected`

This causes overloaded meanings, especially around `resolved`.

---

## Canonical model

## 1. Review actions
These express the reviewer’s decision.

- `approve`
- `reject`
- `edit`
- `escalate`
- `reopen` (administrative/system action when needed)

### Canonical meanings
- **approve** = accept as-is
- **reject** = do not accept
- **edit** = modify and accept the modified result
- **escalate** = keep open for another reviewer/tool/step
- **reopen** = move a closed case back into active review

---

## 2. HITL case lifecycle states
These express whether the review case is still open.

- `pending`
- `resolved`
- `rejected`

### Canonical meanings
- **pending** = open; requires follow-up
- **resolved** = closed and handled
- **rejected** = closed by explicit rejection

Important: `resolved` is a closure state, not a business outcome.

---

## 3. Resolution outcome
Because `resolved` is broad, store an explicit closure outcome.

### Recommended outcomes
- `approved`
- `edited`
- `rejected`
- `deleted` (if delete remains in scope)
- `auto_resolved` (optional later)

Recommended storage for MVP:
- `resolveddata.resolution_outcome`

---

## Canonical mapping rules

### Action to lifecycle mapping
- `approve` → `status = resolved`, `resolution_outcome = approved`
- `edit` → `status = resolved`, `resolution_outcome = edited`
- `reject` → `status = rejected`, `resolution_outcome = rejected`
- `escalate` → `status = pending`, with explicit escalation metadata
- `reopen` → `status = pending`, with reopen reason metadata

### If delete remains in use
- `delete` → `status = resolved`, `resolution_outcome = deleted`

---

## Derived UI status rules

UI status should be derived from:
1. `resolution_outcome`
2. latest review action
3. raw lifecycle status only as fallback

### Recommended derived UI statuses
- `pending`
- `approved`
- `rejected`
- `edited`
- `escalated`

### Recommended derivation order
1. latest action is `escalate` and case still open → `escalated`
2. latest closed outcome is `edited` → `edited`
3. latest closed outcome is `approved` → `approved`
4. latest closed outcome is `rejected` → `rejected`
5. otherwise if case open → `pending`

Do **not** derive `approved` from raw `status = resolved` alone.

---

## Transition rules

### New case
- starts as `pending`

### From `pending`
- approve → `resolved`
- edit → `resolved`
- reject → `rejected`
- escalate → remains `pending`

### From `resolved` or `rejected`
- terminal by default
- may reopen only with explicit action and reason

---

## Required audit/history fields

For every review action, store or derive:
- actor / reviewer id or source
- timestamp UTC
- action taken
- prior state
- new state
- resolution outcome if closed
- reason / note
- target entity identifiers
- before/after snapshot or diff for edits when feasible

### Minimum closure metadata
For any non-pending closure:
- `closed_at`
- `closed_by`
- `resolution_outcome`
- `resolution_note`

### Minimum escalation metadata
- `escalated_at`
- `escalated_by`
- `escalation_reason`
- optional escalation target

---

## MVP implementation notes

### 1. Fix status derivation logic
Do not map raw `resolved` to `approved` automatically.
Prefer:
- `resolveddata.resolution_outcome`
- then latest action
- then lifecycle fallback

### 2. Keep lifecycle state and business outcome separate
Use:
- `status` for open/closed lifecycle only
- `resolution_outcome` for business meaning of closure

### 3. Make escalation explicit
Even if escalated cases stay `pending`, store explicit escalation metadata so escalated and untouched pending items are distinguishable.

### 4. Treat `edited` as terminal for MVP
Preferred MVP rule:
- `edit` closes the case as `resolved` with outcome `edited`

If later QA-after-edit is desired, model that explicitly rather than implying it ambiguously.

---

## Bottom line

**Actions describe the reviewer’s decision. `HITLReview.status` describes whether the case is still open. `resolution_outcome` explains what “resolved” actually meant.**

That is the cleanest model for the MVP and the safest bridge to future migration.
