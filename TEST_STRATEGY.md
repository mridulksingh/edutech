# Test Lead Charter and Test Strategy

_Last updated: 2026-03-25_

## Mission

Protect the MVP from regressions while the ingestion pipeline, review workflows, and future generation platform evolve.

The Test Lead owns confidence, not just test count.

## Objectives

1. Create a real-paper regression harness
2. Prove reruns are safe and idempotent
3. Catch regressions in extraction, ingestion, review, print, and taxonomy
4. Establish quality gates before architecture cleanup or future migration
5. Later extend coverage to generation and publishing workflows

---

## Guiding principles

- Prefer **real representative papers** over toy examples
- Test **business-critical flows** first
- Use **golden outputs** for stability-sensitive behavior
- Separate **unit tests**, **integration tests**, and **regression fixtures** clearly
- Make failures easy to interpret and actionable

---

## Initial fixture dataset

### Core fixture set
1. **AQA Physics question paper**
   - baseline question ingestion
   - question numbering coverage
   - marks extraction

2. **AQA Physics mark scheme**
   - answer linkage
   - mark scheme levels
   - question matching behavior

3. **Edexcel Maths paper**
   - cross-board variability
   - formula/math formatting
   - taxonomy differences

4. **Image/table-heavy paper**
   - media linking
   - image/table extraction relevance
   - review editing behavior

5. **Known problematic historical paper**
   - regression target for a previous failure/manual intervention case

### Selection criteria
- already present in repo where possible
- covers multiple document structures
- covers both question papers and mark schemes
- includes at least one difficult edge case

---

## Test layers

## 1. Unit tests
Focus on narrow logic with deterministic inputs.

Examples:
- numbering normalization
- MCQ detection rules
- taxonomy helper logic
- mark scheme reference parsing
- media linking helper behavior

## 2. Integration tests
Focus on module interactions.

Examples:
- extraction output → ingestion input
- DB write paths for question ingestion
- mark scheme linkage to canonical questions
- review action persistence
- print token + print view flow

## 3. Regression fixture tests
Focus on end-to-end safety using real papers.

Examples:
- same fixture paper produces expected top-level question counts
- marks totals remain within expected bounds
- expected HITL items appear for known bad papers
- rerun does not create duplicate rows

---

## MVP critical test categories

### A. Pipeline and ingestion
- download skip behavior when files already exist
- extraction writes expected artifact files
- question ingestion creates expected exam/question rows
- mark scheme ingestion links to expected questions
- taxonomy enrichment behaves consistently on rerun

### B. Data integrity
- duplicate question identities blocked
- rerun is idempotent
- no orphan answers after ingestion
- placeholder rows are flagged correctly
- no silent duplicate creation after partial rerun

### C. Review workflows
- question text edit persists correctly
- answer text edit persists correctly
- HITL status updates follow rules
- image remove/keep behaves correctly
- table edit/remove behaves correctly

### D. Print / export
- print token flow works
- selected questions render to print view correctly
- mark scheme inclusion toggle behaves as expected

### E. Historical regressions
- known-bad paper remains handled
- prior duplicate-insert scenario does not recur
- prior mark scheme matching issue does not recur

---

## Golden output strategy

For each regression fixture, store or derive expected values for:
- exam metadata shape
- top-level question count
- total extracted question count
- expected question numbering pattern
- total marks or acceptable range
- answer count / mark scheme count where relevant
- expected media/table counts where stable
- expected HITL item types for difficult cases

Use snapshot-style assertions only where outputs are stable enough to be meaningful.
Prefer metric/assertion-based golden checks where LLM variance exists.

---

## Release confidence gates

Before major merges affecting ingestion/review:
- unit tests pass
- integration tests pass
- regression fixture pack passes
- idempotency/rerun pack passes
- no new duplicate canonical rows in audit output

Before future generation/publishing work:
- canonical Q&A quality gates pass
- provenance tests pass
- generated content schema validation passes

---

## Ownership model

### Test Lead owns
- fixture dataset
- regression pack design
- golden expectations
- release confidence gates
- test documentation

### Other teams support
- Ingestion Platform: ingestion assertions and rerun safety
- Assessment Domain: canonical correctness expectations
- Review Workbench: review flow and UI/API action tests
- Data/Runtime Foundations: DB integrity and migration safety tests

---

## Immediate deliverables

1. Fixture shortlist
2. Fixture storage structure
3. Regression test matrix
4. Idempotency/rerun test pack
5. Known-bad-paper regression case
6. Local runbook for full test execution

---

## Later extension areas

After MVP hardening, extend tests to:
- generated question quality
- generated answer/worked solution quality
- multimodal asset correctness
- teaching script structure
- publishing approval and lineage safety
