# EdTech MVP And Full Release Plan

_Last updated: 2026-04-26_

## Product Goal

Build an AQA and Edexcel content engine that ingests official questions and mark schemes from 2017-2024, then generates new sample papers and mark schemes for distribution on a website and social media.

The ingested past-paper database is the trusted source for:

- board style
- topic coverage
- command words
- mark distributions
- mark scheme conventions
- difficulty calibration
- gap analysis
- generated-question grounding and QA

Public-facing sample papers should contain newly generated questions, not copied past-paper questions, unless a separate usage policy explicitly allows reuse.

## Release Shape

## MVP Release

### Scope

- Boards: AQA, Edexcel
- Qualification: A-Level only
- Years ingested: 2017-2024
- Subjects:
  - Mathematics
  - Physics
  - Economics
- Documents:
  - question papers
  - mark schemes
- Generated outputs:
  - new sample papers
  - paired mark schemes
  - site/social-ready export packages

### MVP Success Criteria

- AQA and Edexcel A-Level catalog coverage exists for Maths, Physics, and Economics.
- 2017-2024 QP/MS coverage is ingested or each gap is documented.
- Canonical content passes idempotency, audit, and quality gates.
- Topic/difficulty/marks metadata is usable for generation planning.
- Generated sample-paper templates exist for each MVP subject.
- At least one approved generated sample paper exists per subject and board.
- Each sample paper has a reconciled mark scheme.
- Each public export has traceable provenance and approval history.
- Public-facing content avoids direct copying of past-paper text unless explicitly cleared.

## Full Release

### Scope

- Boards: AQA, Edexcel
- Qualifications:
  - GCSE
  - A-Level
- Years ingested: 2017-2024
- Subjects:
  - mirror the current AQA subject set where possible across Edexcel
  - include Maths, Physics, Economics first, then expand by readiness
- Generated outputs:
  - board-style sample papers
  - subject/topic revision papers
  - mark schemes
  - web pages
  - social media post assets
  - later: short explainer scripts and video-ready packages

### Full Release Success Criteria

- Coverage manifest tracks all in-scope AQA/Edexcel board, subject, level, year, paper, and QP/MS combinations.
- Every in-scope paper is downloaded/ingested or marked unavailable/failed with reason.
- Canonical DB audit is clean or has accepted exceptions.
- Review queue is below agreed release threshold.
- Every supported board/subject/level has generation templates.
- Every supported board/subject/level can produce approved sample papers and mark schemes.
- Export pipeline supports site and social distribution.
- Release process includes legal/usage review, content QA, and rollback.

## MVP Delivery Phases

## Phase 0 - Product And Policy Lock

### Objective
Lock MVP scope and public distribution rules before generation work accelerates.

### Deliverables

- MVP scope: A-Level Maths, Physics, Economics for AQA and Edexcel, 2017-2024.
- Public usage rule: generate new public-facing questions; use ingested past papers as reference/grounding/QA.
- Copyright and usage policy checkpoint for site/social distribution.
- Definition of approved generated content.
- Definition of sample-paper acceptance criteria.

### Exit Criteria

- No ambiguity about MVP board/subject/level/year scope.
- Public-facing reuse policy is documented.
- Release readiness gates are known.

## Phase 1 - MVP Coverage And Catalog

### Objective
Make the ingestion target machine-trackable for MVP.

### Deliverables

- Coverage manifest schema.
- AQA A-Level Maths, Physics, Economics coverage audited and completed.
- Edexcel A-Level Maths, Physics, Economics catalog added.
- QP/MS URL resolver tests for representative AQA and Edexcel papers.
- Dry-run report for 2017-2024 MVP scope.

### Exit Criteria

- Every MVP expected paper has a manifest row.
- Every row has expected QP/MS status.
- Resolver produces URLs or documented gaps.

## Phase 2 - Ingestion Factory

### Objective
Run MVP ingestion safely and repeatably.

### Deliverables

- Batch ingestion runbook.
- Pre-batch DB backup procedure.
- Dry-run, download-only, full-ingestion, retry, and status commands.
- AQA MVP batch.
- Edexcel MVP batch.
- Post-batch audit and quality reports.

### Exit Criteria

- MVP papers are ingested, unavailable, or failed with reason.
- Reruns do not duplicate exams, questions, answers, media, tables, or mark schemes.
- Audit results are clean or exceptions are explicitly accepted.

## Phase 3 - Review And Canonical Readiness

### Objective
Turn ingested content into reliable generation reference material.

### Deliverables

- HITL queue filters by board, subject, year, batch, and issue type.
- Placeholder reconciliation report.
- Mark-scheme matching report.
- Taxonomy completion report.
- Sample-paper eligibility rules for reference content.

### Exit Criteria

- No unresolved placeholders are used as generation references.
- Mark schemes reconcile with question structures.
- Required topic/difficulty/marks metadata exists for MVP subjects.
- Review blockers are resolved or explicitly deferred.

## Phase 4 - Generation Templates

### Objective
Define how generated papers should look for each MVP subject and board.

### Deliverables

- AQA A-Level Maths template.
- Edexcel A-Level Maths template.
- AQA A-Level Physics template.
- Edexcel A-Level Physics template.
- AQA A-Level Economics template.
- Edexcel A-Level Economics template.
- Marks, sections, topic distribution, command-word, and difficulty constraints.

### Exit Criteria

- Generator can request a paper by board/subject/year-style/template.
- Templates contain enough constraints to QA structure and marks.
- Subject-specific rules are not hidden in prompts only.

## Phase 5 - Generated Sample Paper Pipeline

### Objective
Generate new sample papers and mark schemes using canonical content as grounding.

### Deliverables

- Generation planner that identifies topic/difficulty/marks targets.
- Prompt/context builder from approved canonical references.
- Batch generation for paper-level outputs, not just individual questions.
- Mark scheme generation and reconciliation.
- Similarity/originality checks against ingested past papers.
- QA scoring and HITL routing.
- Provenance for references, prompts, models, QA verdicts, and reviewer decisions.

### Exit Criteria

- At least one generated sample paper per MVP board/subject combination.
- Every generated paper has a mark scheme.
- Papers pass originality, structure, marks, and subject correctness checks.
- Failed or borderline papers route to HITL.

## Phase 6 - Export, Site, And Social Release

### Objective
Package approved sample papers for public distribution.

### Deliverables

- Student paper export.
- Mark scheme export.
- Website metadata: board, subject, level, topics, marks, version, approval status.
- Social media asset brief or generated post copy.
- Internal provenance bundle kept separate from student-facing output.
- Release checklist.

### Exit Criteria

- Approved MVP sample papers can be published to the site.
- Social posts can link to or preview each sample paper.
- Public output contains no internal audit/review data.
- Versioning allows correction and replacement after publication.

## Full Release Phases

## Phase A - Expand Coverage

- Add all remaining AQA A-Level subjects.
- Add matching Edexcel A-Level subjects where available.
- Add GCSE coverage for AQA and Edexcel.
- Extend manifest, resolver tests, and batch ingestion by subject group.

## Phase B - Scale Ingestion And Review

- Run subject-group batches.
- Add dashboard readiness matrix by board/subject/level.
- Use quality thresholds to decide when a subject is generation-ready.
- Expand review capacity and prioritise release blockers.

## Phase C - Scale Generation

- Add templates for all supported subjects.
- Generate paper packs by board/subject/level.
- Add topic-focused and revision-style paper modes.
- Add generated diagrams/tables where required.

## Phase D - Publishing Platform

- Build site-facing catalogue of sample papers.
- Add versioning, approval, download, and analytics.
- Add social publishing workflow.
- Add editorial calendar for periodic paper releases.

## Phase E - Content Factory

- Add teaching scripts.
- Add worked-solution explainers.
- Add short-form social/video packages.
- Add multi-channel publishing controls.

## MVP Workstreams

## Product/Assessment

- define templates
- define QA rubric
- decide subject rollout order
- review generated paper quality

## Ingestion Platform

- complete AQA/Edexcel MVP catalog
- harden URL resolution
- run ingestion batches
- maintain pipeline state and retry behavior

## Data/Runtime Foundations

- enforce idempotency
- run DB audit gates
- maintain backup/restore process
- preserve raw and processed artifacts

## Review Workbench

- triage ingestion issues
- review generated papers
- approve/reject sample papers
- preserve resolution history

## Generation Platform

- adapt generation from single-question pipeline to whole sample-paper planning
- generate new questions and mark schemes
- run originality and structural QA
- store provenance and approval status

## Product/UX/Publishing

- define site output shape
- define social output shape
- build/export student-facing packages
- manage release checklist

## MVP Definition Of Done

- Scope locked for A-Level Maths, Physics, and Economics.
- AQA and Edexcel 2017-2024 MVP coverage ingested or accounted for.
- Canonical reference content passes quality gates.
- Six MVP paper templates exist: 2 boards x 3 subjects.
- At least six generated sample papers exist: one per board/subject.
- Each generated sample paper has a reconciled mark scheme.
- Every generated paper has provenance, QA result, and approval record.
- Export packages are ready for site/social distribution.
- Public usage/copyright policy has been reviewed and documented.

## Immediate Next Sprint

### Sprint Goal
Make the MVP ingestion and generation target executable.

### Sprint Tickets

1. Lock MVP coverage manifest for AQA/Edexcel A-Level Maths, Physics, Economics, 2017-2024.
2. Complete AQA MVP catalog audit.
3. Add Edexcel MVP catalog entries and resolver tests.
4. Create MVP batch ingestion runbook.
5. Define sample-paper templates for Maths, Physics, and Economics.
6. Define public distribution and originality/usage gates.

### Sprint Success Criteria

- MVP coverage manifest exists.
- AQA and Edexcel MVP dry-runs are possible.
- Gaps are visible.
- Generation templates are implementation-ready.
- Public release constraints are documented.

