# In-Progress Ticket Triage

_Last updated: 2026-04-26_

This note records the next concrete action for every backlog ticket currently marked `In progress`.

## Ticket 1 - Define AQA/Edexcel Coverage Scope

Next action: finish the machine-readable coverage target by confirming whether 2020 should be recorded as unavailable/no-exam for each MVP subject.

## Ticket 2 - Build Board Coverage Manifest

Next action: use `coverage_manifest.json` as the current source of truth, then connect review/approval status once canonical content approval fields are available.

## Ticket 3 - Complete AQA Catalog Coverage

Next action: audit AQA A-Level Mathematics, Physics, and Economics paper variants against the manifest and record unavailable papers as explicit gaps.

## Ticket 6 - Batch Ingestion Scheduler And Runbook

Next action: add manifest-driven batch presets for dry-run, download-only, full ingestion, retry, audit, and quality checks.

## Ticket 7 - Idempotent Canonical Persistence

Next action: complete answer and mark-scheme idempotency checks before running broad QP/MS reruns.

## Ticket 8 - Mark Scheme Matching And Placeholder Reconciliation

Next action: add a reconciliation report and block sample-paper eligibility when unresolved placeholders or unmatched mark schemes remain.

## Ticket 9 - Regression Fixture Pack For AQA And Edexcel

Next action: add Edexcel Maths QP/MS fixture assertions after Edexcel resolver coverage becomes deterministic enough to avoid network fragility.

## Ticket 10 - DB Integrity Audit Gate

Next action: persist latest audit output per batch and expose the summary in the PM dashboard next to coverage readiness.

## Ticket 12 - HITL Review Workflow For Ingested Content

Next action: add queue filters by board, subject, level, issue type, and batch so review work can unblock manifest gaps.

## Ticket 17 - PM Dashboard Coverage And Readiness View

Next action: validate the Coverage tab against the first manifest and add audit/quality panels after those outputs are persisted.

## Ticket 21 - Generated Question Fill-Gap Workflow

Next action: define compatibility metadata that links generated questions to board, subject, level, template, topic, and readiness gates.
