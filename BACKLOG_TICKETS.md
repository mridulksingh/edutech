# EdTech Backlog Tickets

_Last updated: 2026-04-26_

## Product Objective

Ingest all AQA and Edexcel exam questions and mark schemes into a trustworthy canonical database, then generate sample papers for every supported subject.

The backlog is ordered around that objective:

1. define exact board, subject, qualification, year, and paper coverage
2. complete AQA and Edexcel catalog/resolver support
3. run ingestion safely at scale
4. review, reconcile, and validate canonical content
5. generate sample papers and mark schemes from trusted content

## Current Known State

- AQA catalog coverage exists for 11 subjects and 69 spec-paper entries across GCSE, AS-Level, and A-Level.
- Edexcel catalog coverage is currently empty in `catalog.json`.
- `pipeline_state.json` currently tracks AQA Physics A-Level question-paper rows only.
- The extraction/ingestion pipeline exists and supports QP/MS stages.
- Real-paper regression fixture harness baseline exists.
- Question, image, and table persistence idempotency work has landed.
- Placeholder rows have an explicit `is_placeholder` flag.
- Mark-scheme placeholder creation is blocked when exam context is missing.
- Placeholder rows can upgrade in place during question-paper ingestion.
- DB integrity audit tooling exists, but still needs operational gating and remediation flow.
- Generated-question pipeline exists, including topic intelligence, question writing, mark scheme generation, QA, and HITL routing.

## Decisions Locked

These decisions define the MVP and full release path:

- Qualifications: GCSE and A-Level are in scope for the full release.
- MVP starts with A-Level only.
- Years: 2017-2024 where public PDFs are available.
- MVP subjects: Mathematics, Economics, Physics.
- Edexcel should mirror the current AQA subject list where possible.
- Public sample papers should use newly generated questions, not copied past-paper questions.
- Output will be distributed on a website and social media.

## Remaining Open Questions

These still need answers before full release:

- Should generated sample papers follow official board paper structures exactly, or create topic-focused/revision papers as well?
- What is the minimum acceptable review level before content can be used in generated sample papers?
- What site format is required first: HTML page, PDF download, or both?
- What social channels are first: YouTube, TikTok, Instagram, LinkedIn, X, or another channel?
- What cadence is expected after MVP: weekly papers, subject packs, or campaign-style drops?

## Status Values

- Not started
- In progress
- Blocked
- Needs review
- Completed
- Validated

---

## Ticket 1 - Define AQA/Edexcel Coverage Scope
**Priority:** P0  
**Owners:** Product/Assessment Domain  
**Status:** In progress

### Objective
Define the exact ingestion target for AQA and Edexcel before large batch work starts.

### Scope
- Boards: AQA, Edexcel
- MVP: A-Level Maths, Economics, Physics
- Full release: GCSE and A-Level across mirrored AQA/Edexcel subjects where possible
- Years and exam sessions: 2017-2024
- Question papers and mark schemes
- Public availability assumptions

### Tasks
- Record locked qualification and year scope.
- Define canonical subject names for MVP and full release.
- Define paper/session naming conventions.
- Decide how to handle unavailable or retired papers.
- Record coverage target in a machine-readable manifest.

### Acceptance criteria
- AQA and Edexcel coverage target is explicit.
- Each board/subject/level/year/paper has an expected QP/MS status.
- Unknown scope no longer blocks catalog expansion.

---

## Ticket 2 - Build Board Coverage Manifest
**Priority:** P0  
**Owners:** Ingestion Platform + Product/Assessment Domain  
**Status:** In progress

### Objective
Create a coverage manifest that tracks expected, discovered, downloaded, ingested, reviewed, and approved content.

### Scope
- AQA coverage already represented in `catalog.json`
- Edexcel coverage still to be added
- QP and MS coverage
- Per-board, per-subject, per-level, per-year status

### Work already done
- MVP coverage manifest builder added for AQA + Edexcel A-Level Mathematics, Physics, and Economics, 2017-2024.
- `coverage_manifest.json` records expected, discovered, downloaded, ingested, reviewed, and approved status fields.
- PM dashboard Coverage tab surfaces manifest readiness and gaps.

### Tasks
- Define manifest schema.
- Add expected status fields for QP and MS separately.
- Add actual pipeline status fields from `pipeline_state.json`.
- Add review/approval status fields from DB where possible.
- Surface manifest summary in the PM dashboard.

### Acceptance criteria
- Team can see how far ingestion is from "all AQA/Edexcel".
- Missing papers, failed downloads, ingestion failures, HITL items, and approved content are visible.

---

## Ticket 3 - Complete AQA Catalog Coverage
**Priority:** P0  
**Owners:** Ingestion Platform  
**Status:** In progress

### Objective
Make AQA catalog coverage complete enough to drive batch ingestion across all in-scope subjects.

### Scope
- Existing AQA subjects in `catalog.json`
- GCSE, AS-Level, and A-Level as confirmed by Ticket 1
- Question papers and mark schemes

### Tasks
- Audit current AQA subjects, levels, and spec-paper entries.
- Add missing paper variants, options, tiers, and mark-scheme mappings.
- Confirm AQA combined mark-scheme fallback behavior.
- Run dry-run URL resolution across all in-scope AQA entries.
- Record known unavailable/not-found public PDFs.

### Acceptance criteria
- AQA catalog covers all in-scope subjects and papers.
- Dry-run output produces expected QP/MS URLs or documented unavailable entries.
- AQA batch ingestion can be launched without manual catalog edits.

---

## Ticket 4 - Add Edexcel Catalog Coverage
**Priority:** P0  
**Owners:** Ingestion Platform + Assessment Domain  
**Status:** Not started

### Objective
Add Edexcel subject, specification, paper, tier, and mark-scheme metadata to `catalog.json`.

### Scope
- Edexcel GCSE, AS-Level, and A-Level as confirmed by Ticket 1
- Subject list confirmed by product/assessment
- QP/MS metadata needed by the resolver

### Tasks
- Define canonical Edexcel subject list.
- Add Edexcel spec codes and paper codes.
- Add tiers/options where required.
- Add mark-scheme code mappings.
- Add unit tests for representative Edexcel specs.
- Run dry-run resolution for all Edexcel entries.

### Acceptance criteria
- `catalog.json` contains Edexcel coverage for all in-scope subjects.
- Edexcel dry-run creates plausible QP/MS targets.
- Missing public URLs are tracked as known gaps rather than silent failures.

---

## Ticket 5 - Harden Edexcel URL Discovery And Downloading
**Priority:** P0  
**Owners:** Ingestion Platform  
**Status:** Not started

### Objective
Make Edexcel QP/MS discovery and downloading reliable enough for large batch ingestion.

### Scope
- `src/pipeline/url_resolver.py`
- `src/pipeline/downloader.py`
- Edexcel aggregator/scrape behavior
- Fallback URL handling

### Tasks
- Audit current Edexcel resolver behavior.
- Add deterministic URL patterns where available.
- Add scraper fallback for public Pearson pages.
- Normalize paper metadata from Edexcel labels.
- Add rate-limit and retry behavior appropriate for Edexcel.
- Add tests for discovery, fallback, and metadata parsing.

### Acceptance criteria
- Representative Edexcel QP/MS files can be resolved and downloaded.
- Failures are recorded as not-found/failed with reason.
- Batch ingestion can retry Edexcel failures safely.

---

## Ticket 6 - Batch Ingestion Scheduler And Runbook
**Priority:** P0  
**Owners:** Ingestion Platform + Ops  
**Status:** In progress

### Objective
Run large AQA/Edexcel ingestion batches safely and resumably.

### Scope
- `src/pipeline/pipeline_runner.py`
- `src/pipeline/scheduler.py`
- `pipeline_state.json`
- `pipeline_scheduler_state.json`
- PM dashboard manual queue

### Tasks
- Define batch sizes by board/subject/level/year.
- Define safe worker counts and rate limits.
- Add or document pause/resume behavior.
- Add command presets for dry-run, download-only, full ingestion, and retry.
- Store run summaries by batch.
- Add operator runbook.

### Acceptance criteria
- A large ingestion batch can stop and resume without duplicate canonical rows.
- Operators know which command to run for AQA, Edexcel, retry, and status checks.
- Batch progress is visible without reading raw logs.

---

## Ticket 7 - Idempotent Canonical Persistence
**Priority:** P0  
**Owners:** Ingestion Platform + Data/Runtime Foundations  
**Status:** In progress

### Objective
Ensure rerunning ingestion on the same paper does not create duplicate canonical records.

### Scope
- Exams
- Questions
- Images
- Tables
- Answers
- Mark schemes
- HITL rows where dedupe is appropriate

### Work already done
- Question persistence is idempotent by logical key.
- Image persistence is idempotent.
- Table persistence is idempotent.
- DB regression tests exist for core idempotency behavior.

### Tasks
- Finish answer persistence idempotency.
- Finish mark-scheme persistence idempotency.
- Add DB constraints/indexes for canonical identities where safe.
- Define rerun semantics for partial and full reprocessing.
- Add regression tests proving QP/MS reruns do not duplicate rows.

### Acceptance criteria
- Same paper can be reprocessed without duplicate canonical rows.
- Duplicate creation is blocked by tests and DB constraints where appropriate.
- Manual state-file workarounds are no longer required for safe reruns.

---

## Ticket 8 - Mark Scheme Matching And Placeholder Reconciliation
**Priority:** P0  
**Owners:** Assessment Domain + Ingestion Platform  
**Status:** In progress

### Objective
Prevent unmatched mark schemes and placeholders from corrupting canonical question quality.

### Work already done
- Placeholder rows have explicit `is_placeholder`.
- Mark-scheme placeholder creation is blocked when exam context is missing.
- Placeholder rows upgrade in place during question-paper saves.

### Tasks
- Finish downstream placeholder exclusion in print/taxonomy/query paths.
- Add placeholder reconciliation report.
- Add HITL queue entries for unresolved QP/MS mismatches.
- Add tests for unmatched mark-scheme references.
- Define when unresolved placeholders block sample-paper generation.

### Acceptance criteria
- Placeholder behavior is explicit and test-covered.
- Synthetic rows are visible and excluded from content-facing flows by default.
- Sample-paper generation cannot use unresolved placeholders.

---

## Ticket 9 - Regression Fixture Pack For AQA And Edexcel
**Priority:** P0  
**Owners:** Test Lead  
**Status:** In progress

### Objective
Create a repeatable real-paper regression suite that protects ingestion across both boards.

### Work already done
- Real-data regression fixture harness baseline exists.
- Initial fixture plan exists.

### Tasks
- Add AQA Physics QP/MS fixture assertions.
- Add Edexcel Maths QP/MS fixture assertions once Edexcel resolver works.
- Add image/table-heavy fixture.
- Add known-bad paper fixture.
- Add rerun/idempotency pack for QP and MS.
- Document local and pre-batch test commands.

### Acceptance criteria
- Regression suite covers AQA and Edexcel.
- Critical extraction, ingestion, matching, and idempotency failures are caught automatically.
- The suite is small enough to run before risky pipeline changes.

---

## Ticket 10 - DB Integrity Audit Gate
**Priority:** P0  
**Owners:** Data/Runtime Foundations + Ops  
**Status:** In progress

### Objective
Turn DB integrity audit tooling into an operational gate before and after ingestion batches.

### Work already done
- `src/utils/audit_edtech_db.py` exists.
- Tests exist for core duplicate/orphan/placeholder audit behavior.

### Tasks
- Define pass/fail thresholds.
- Add pre-batch and post-batch runbook steps.
- Persist audit output per batch.
- Add remediation instructions for each finding type.
- Surface latest audit summary in the PM/ops dashboard.

### Acceptance criteria
- Operators can run a health audit and understand whether ingestion can proceed.
- Duplicate, orphan, placeholder, and missing-taxonomy risks are actionable.
- Batch completion requires a clean or explicitly accepted audit result.

---

## Ticket 11 - Pipeline Quality Metrics Model
**Priority:** P0  
**Owners:** Ingestion Platform + Ops  
**Status:** Not started

### Objective
Expose paper-level quality metrics, not just stage success.

### Scope
- Coverage
- Question count
- Mark-scheme match count
- Total marks checks
- Retry/fallback count
- HITL count
- Placeholder count
- Extraction warnings

### Tasks
- Define metrics schema.
- Persist metrics per paper and per batch.
- Add quality summary generation after ingestion.
- Add dashboard visibility.
- Add thresholds that block sample-paper readiness.

### Acceptance criteria
- Ops can inspect quality per paper/run.
- Quality drift is visible without manual digging.
- Sample-paper generation can filter to quality-approved content.

---

## Ticket 12 - HITL Review Workflow For Ingested Content
**Priority:** P1  
**Owners:** Review Workbench + Assessment Domain  
**Status:** In progress

### Objective
Ensure ingestion exceptions, placeholders, mismatches, and low-confidence outputs are reviewable and resolvable.

### Work already done
- Reviewer surface exists.
- Workflow boundaries have been documented.
- Review semantics spec and MVP code slice have landed.

### Tasks
- Finish review semantics write-path enforcement in active UI/API paths.
- Add queue filters for board, subject, level, issue type, and batch.
- Add resolution outcomes for ingestion-specific issues.
- Add SLA/priority handling for batch blockers.
- Add tests for active review transitions.

### Acceptance criteria
- Reviewers can resolve ingestion blockers without editing raw DB rows.
- Resolution outcome is distinct from lifecycle state.
- Approved content state is trustworthy enough for sample-paper generation.

---

## Ticket 13 - Canonical Content Approval Rules
**Priority:** P1  
**Owners:** Assessment Domain + Review Workbench  
**Status:** Not started

### Objective
Define when ingested questions and mark schemes are approved for sample-paper use.

### Scope
- Past-paper questions
- Mark schemes
- Media/table assets
- Taxonomy tags
- Review provenance

### Tasks
- Define approval statuses for canonical content.
- Decide what can be auto-approved.
- Decide what requires human review.
- Define batch-level approval criteria.
- Add DB/API support if existing fields are insufficient.

### Acceptance criteria
- Sample-paper generation can query only approved/eligible content.
- Approval state is auditable.
- Ingested but unreviewed content cannot silently enter generated outputs.

---

## Ticket 14 - AQA Full Ingestion Batch
**Priority:** P1  
**Owners:** Ops + Ingestion Platform  
**Status:** Not started

### Objective
Run the complete AQA ingestion target through download, extraction, ingestion, taxonomy, audit, and review triage.

### Dependencies
- Ticket 1
- Ticket 2
- Ticket 3
- Ticket 6
- Ticket 7
- Ticket 10

### Tasks
- Run AQA dry-run and fix blockers.
- Run AQA download-only batch.
- Run AQA full ingestion by subject/level/year batches.
- Run post-batch quality metrics and DB audit.
- Queue review issues.
- Mark coverage manifest statuses.

### Acceptance criteria
- All in-scope AQA QP/MS files are done, unavailable, or explicitly failed with reason.
- Canonical AQA content has audit and quality summaries.
- Review blockers are visible and prioritized.

---

## Ticket 15 - Edexcel Full Ingestion Batch
**Priority:** P1  
**Owners:** Ops + Ingestion Platform  
**Status:** Not started

### Objective
Run the complete Edexcel ingestion target through download, extraction, ingestion, taxonomy, audit, and review triage.

### Dependencies
- Ticket 1
- Ticket 2
- Ticket 4
- Ticket 5
- Ticket 6
- Ticket 7
- Ticket 10

### Tasks
- Run Edexcel dry-run and fix blockers.
- Run Edexcel download-only batch.
- Run Edexcel full ingestion by subject/level/year batches.
- Run post-batch quality metrics and DB audit.
- Queue review issues.
- Mark coverage manifest statuses.

### Acceptance criteria
- All in-scope Edexcel QP/MS files are done, unavailable, or explicitly failed with reason.
- Canonical Edexcel content has audit and quality summaries.
- Review blockers are visible and prioritized.

---

## Ticket 16 - Taxonomy Completion And Normalisation
**Priority:** P1  
**Owners:** Assessment Domain + Ingestion Platform  
**Status:** Not started

### Objective
Ensure ingested questions have usable subject/topic taxonomy for filtering and sample-paper balancing.

### Scope
- AQA
- Edexcel
- Subject/topic/category/difficulty tags
- Placeholder exclusion

### Tasks
- Define required taxonomy fields by subject.
- Run taxonomy enrichment for all eligible ingested content.
- Exclude placeholders and unresolved content.
- Add missing-taxonomy report.
- Add tests for taxonomy rerun safety.

### Acceptance criteria
- Sample-paper generation can select questions by subject/topic/difficulty.
- Missing taxonomy is visible and reviewable.
- Taxonomy enrichment reruns are safe.

---

## Ticket 17 - PM Dashboard Coverage And Readiness View
**Priority:** P1  
**Owners:** Ops + Product/UX  
**Status:** In progress

### Objective
Make project progress visible around the new objective.

### Work already done
- PM dashboard has Control Room, Sprint, Backlog, Papers, Tests, and Docs tabs.
- Coverage tab now reads `coverage_manifest.json`.

### Tasks
- Add coverage manifest summary.
- Add board/subject/level readiness matrix.
- Add batch run summaries.
- Add latest DB audit and quality metrics panels.
- Add sample-paper readiness indicators.

### Acceptance criteria
- Ed can see what is ready, blocked, ingested, reviewed, and sample-paper eligible.
- Dashboard reflects objective progress, not just paper pipeline status.

---

## Ticket 18 - Generated Sample Paper Requirements And Templates
**Priority:** P1  
**Owners:** Assessment Domain + Product  
**Status:** Not started

### Objective
Define what "generated sample paper" means for each subject, board, and level.

### Scope
- Official-style board paper structures
- Topic/revision sample papers
- Marks totals
- Sections and optional questions
- Calculator/non-calculator rules where applicable
- Required mark scheme output
- Public site/social distribution requirements

### Tasks
- Define paper templates by board/subject/level.
- Define marks and topic-distribution constraints.
- Define question selection eligibility.
- Define generated-question originality and grounding policy.
- Define output formats.

### Acceptance criteria
- The generator has clear templates and constraints.
- Every supported subject has at least one sample-paper template.
- Ambiguities are recorded as product decisions, not hidden code assumptions.

---

## Ticket 19 - Generated Sample Paper Engine
**Priority:** P1  
**Owners:** Assessment Domain + Generation Platform  
**Status:** Not started

### Objective
Generate new sample papers from approved canonical references using template constraints.

### Dependencies
- Ticket 13
- Ticket 16
- Ticket 18

### Tasks
- Build reference-content eligibility query.
- Implement paper planning by marks, topics, difficulty, and board style.
- Generate new questions against the plan.
- Support board/subject/level templates.
- Check originality against ingested past-paper content.
- Store generated paper manifests with reference provenance.

### Acceptance criteria
- System can generate a valid sample paper for one pilot subject.
- Every generated question has reference provenance and originality checks.
- Output is deterministic/reproducible when seeded.

---

## Ticket 20 - Sample Mark Scheme Assembly
**Priority:** P1  
**Owners:** Assessment Domain + Generation Platform  
**Status:** Not started

### Objective
Create complete mark schemes for assembled sample papers.

### Dependencies
- Ticket 19

### Tasks
- Pull approved mark schemes for selected questions.
- Preserve part labels and mark totals.
- Render mark scheme in paper order.
- Detect missing or unresolved mark-scheme content.
- Add mark-scheme export to sample-paper output.

### Acceptance criteria
- Every generated sample paper has a matching mark scheme.
- Missing mark-scheme content blocks export or creates a review item.
- Marks in paper and mark scheme reconcile.

---

## Ticket 21 - Generated Question Fill-Gap Workflow
**Priority:** P2  
**Owners:** Generation Platform + Assessment Domain  
**Status:** In progress

### Objective
Use the generated-question pipeline to fill sample-paper gaps where canonical content is insufficient.

### Work already done
- Five-agent generation pipeline exists.
- Generated question, mark scheme, QA, approved, and HITL tables exist.
- QA routing exists for approved/HITL/retry.

### Tasks
- Define when generated questions are allowed.
- Ground generation in approved canonical content and taxonomy.
- Add board/subject/level template awareness.
- Add sample-paper compatibility metadata.
- Route generated content through review before use.

### Acceptance criteria
- Generated questions cannot enter sample papers without QA/review approval.
- Generated content has provenance and template compatibility metadata.
- Gaps can be filled without weakening trust in the sample paper.

---

## Ticket 22 - Sample Paper Export And Print Flow
**Priority:** P2  
**Owners:** Product/UX + Review Workbench  
**Status:** Not started

### Objective
Export sample papers and mark schemes in usable teacher/student formats.

### Scope
- Existing print view/API
- PDF/HTML export
- Student paper
- Mark scheme
- Metadata cover sheet

### Tasks
- Define export layout.
- Add sample-paper print endpoint or reuse existing print flow.
- Include mark scheme toggle/output.
- Include provenance/internal metadata separately from student output.
- Add smoke tests for export.

### Acceptance criteria
- User can generate and export a complete sample paper and mark scheme.
- Student-facing output does not expose internal review/provenance details.
- Internal output preserves traceability.

---

## Ticket 23 - Sample Paper Review And Approval Workflow
**Priority:** P2  
**Owners:** Review Workbench + Assessment Domain  
**Status:** Not started

### Objective
Review assembled sample papers before they are treated as publishable.

### Tasks
- Define sample-paper review states.
- Add reviewer checklist for coverage, difficulty, wording, and mark scheme completeness.
- Add edit/regenerate controls where needed.
- Store approval history.
- Add tests for approval transitions.

### Acceptance criteria
- Sample papers have a review lifecycle.
- Approved sample papers are traceable to questions and mark schemes.
- Rejected papers can be revised or regenerated.

---

## Ticket 24 - Subject Rollout Plan For Sample Papers
**Priority:** P2  
**Owners:** Product + Assessment Domain + Ops  
**Status:** Not started

### Objective
Roll out sample-paper generation across all supported subjects in a controlled order.

### Tasks
- Choose pilot subject and level.
- Define rollout order by content readiness.
- Define readiness gates per subject.
- Track sample-paper coverage by board/subject/level.
- Record blockers and subject-specific constraints.

### Acceptance criteria
- Every supported subject has a readiness status.
- Pilot-to-all-subject rollout has a clear order.
- Blocked subjects have named reasons and next actions.

---

## Ticket 25 - Copyright And Usage Policy For Past-Paper Content
**Priority:** P0  
**Owners:** Product + Legal/Policy  
**Status:** Not started

### Objective
Clarify how ingested AQA/Edexcel past-paper content may be used in exported sample papers.

### Tasks
- Decide internal-only vs learner-facing use of original past-paper questions.
- Define attribution/metadata requirements.
- Define generated derivative content policy.
- Define storage and export restrictions if needed.
- Record policy in project docs.

### Acceptance criteria
- Sample-paper generation follows a clear usage policy.
- The system can enforce or at least surface restrictions.
- Operators know what content can be exported.

---

## Ticket 26 - Operational Backup And Recovery Plan
**Priority:** P1  
**Owners:** Data/Runtime Foundations + Ops  
**Status:** Not started

### Objective
Protect the database and artifacts before large ingestion batches.

### Tasks
- Define backup command and storage location.
- Define restore procedure.
- Backup before major AQA/Edexcel batches.
- Preserve raw downloads and extraction outputs.
- Add recovery notes to runbook.

### Acceptance criteria
- Large ingestion runs can be rolled back or recovered from.
- Operators know how to restore DB/artifact state.
- Batch risk is reduced before full-scale processing.
