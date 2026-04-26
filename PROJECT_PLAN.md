# EdTech MVP Backlog & Project Plan

_Last updated: 2026-04-26_

## Goal

Ingest all in-scope AQA and Edexcel exam questions and mark schemes into a trustworthy canonical database, then generate sample papers for every supported subject.

## Release Strategy

MVP release:
- A-Level only
- AQA and Edexcel
- Mathematics, Physics, and Economics
- 2017-2024 question papers and mark schemes
- newly generated sample papers and mark schemes for website and social distribution

Full release:
- GCSE and A-Level
- AQA and Edexcel
- mirror the current AQA subject set across Edexcel where possible
- 2017-2024 question papers and mark schemes
- generated sample papers, mark schemes, web exports, and social publishing workflow

Detailed plan: `MVP_RELEASE_PLAN.md`.

## Strategic product vision

Near-term mission:
- define exact AQA and Edexcel coverage by subject, level, year, paper, and document type
- ingest high-quality canonical questions and mark schemes into the database
- make ingestion, review, and reruns safe enough to trust at full-board scale
- expose coverage, quality, audit, and review status clearly enough to run the project operationally
- generate new sample papers and mark schemes from approved, traceable reference content

Longer-term vision (after full-board ingestion and sample-paper foundations):
- use canonical Q&A, taxonomy, and media assets to generate **new questions and answers**
- support **multimodal generation** where diagrams, tables, figures, worked steps, and visual explanations are needed
- generate **teaching scripts** from the structured content
- generate **video-ready lesson assets** and publish to **YouTube and multiple channels**
- create agent-driven pipelines for content generation, review, packaging, and publishing

## Operating principles

- Work in **25-hour sprints**, structured as **5 sessions of 5 hours each**.
- Each 5-hour session must have a clear objective, bounded deliverables, and saved outputs.
- Update the project plan **after every session** with progress, decisions, and next actions.
- Every sprint must have a clearly stated goal and success criteria.
- If token/context pressure rises, persist context to files immediately rather than relying on chat continuity.
- Ed acts as CTO/orchestrator: define goals, delegate execution, review outputs, and maintain direction.
- Execution work should be **offloaded to agents/sub-agents wherever practical**.
- Ed is responsible for verifying that delegated work is correct, coherent, and aligned with the sprint goal.
- Use the team primarily for **bounded context ownership**, not just parallel execution.
- Maintain written context packets for specialist roles so implementation does not depend on chat memory.
- Prefer stable source-of-truth files over repeated re-discovery of context.
- When delegating, give each agent only the context needed for its role: development, testing, UX, ops, or architecture.
- Ed remains the integration point across role-specific contexts and makes final merge/commit decisions.
- Do not start React migration until workflows, semantics, test harness, and data integrity are stable enough.
- Treat canonical Q&A and mark schemes in the DB as the foundation for downstream sample-paper and generation products.

## Sprint model

### Sprint cadence
- **1 sprint = 25 hours total**
- **5 sessions × 5 hours**
- Every session should end with:
  - updated plan/state
  - saved context/handoff notes
  - clear status against sprint goal

### Session structure
Each 5-hour session should aim to produce:
1. a session objective
2. execution delegated to appropriate agents
3. review of outputs/results
4. written updates to planning/context files
5. clear next-session starting point

---

## 5-hour execution window pattern

This pattern applies to each individual session.

### Hour 1 — Lock scope and assign work
- confirm session objective
- identify exact tickets/tasks for the session
- delegate execution to the right agents
- define review criteria for outputs

### Hour 2 — Execution pass 1
- agents work on highest-priority tasks
- gather initial outputs
- inspect for correctness and drift

### Hour 3 — Execution pass 2 / correction loop
- request revisions where needed
- close gaps found in first pass
- stabilise deliverables

### Hour 4 — Consolidation and integration
- merge outputs into project artifacts
- update plans/docs/backlog
- identify blockers and dependencies

### Hour 5 — Review, save context, define next session
- verify deliverables against objective
- write session update and handoff
- update project plan with progress and next actions

### Expected output of each 5-hour session
- completed or advanced deliverables against session objective
- updated plan and backlog state
- saved context for next session
- reviewed agent outputs rather than unchecked delegation

---

## Sprint goals

## Sprint 1 goal — Stabilise the foundation
**Primary objective:** remove unsafe ambiguity from the current MVP foundation.

### Sprint 1 success criteria
- idempotency design/spec is complete
- fixture dataset plan is defined
- real-paper regression strategy is documented
- workflow boundaries across current Streamlit tools are documented
- placeholder-question policy direction is defined
- planning artifacts are updated after every session

## Sprint 2 goal — Begin implementation of trust and safety controls
**Primary objective:** start converting the design work into enforceable technical safeguards.

### Sprint 2 success criteria
- initial idempotency implementation is underway or complete
- first regression fixtures/tests exist
- first DB integrity checks exist
- review semantics are documented in implementation-ready form

## Sprint 3 goal — Consolidate MVP operations and prepare generation foundations
**Primary objective:** reduce MVP sprawl and prepare the platform for generation capabilities.

### Sprint 3 success criteria
- one primary review path is identified for MVP
- duplicate logic reduction is underway
- generation architecture is implementation-ready
- data model/provenance strategy for generated content is clarified

## Sprint 4 goal — Deliver first generation capabilities
**Primary objective:** create the first grounded generation workflows on top of trusted canonical Q&A.

### Sprint 4 success criteria
- first question-generation workflow exists
- first answer/worked-solution generation workflow exists
- generated content review path is defined or partially implemented

## Sprint 5 goal — Content factory pipeline foundations
**Primary objective:** prepare script, multimodal, and publishing workflows.

### Sprint 5 success criteria
- script-generation design is implementation-ready
- multimodal asset workflow is defined
- video packaging/publishing workflow is planned with approval controls

---

## Priority framework

- **P0** = must do now; blocks safe progress
- **P1** = next most important; required to stabilise MVP
- **P2** = important but can follow once platform is safer
- **P3** = later / expansion after workflows stabilise
- **P4** = strategic growth / new product capability after core platform is trusted

---

## Backlog by priority

## P0 — Data Integrity, Workflow Clarity, and Test Foundations

### P0.1 Make ingestion idempotent at DB level
**Owner:** Ingestion Platform + Data/Runtime Foundations

**Problem**
Current pipeline relies too much on `pipeline_state.json` to avoid duplicate writes. Canonical DB protection is not strong enough.

**Tasks**
- Audit canonical uniqueness rules for:
  - exams
  - questions
  - answers
  - marking schemes
  - HITL rows where dedupe is appropriate
- Add DB constraints/indexes for canonical identities
- Implement safe upsert/merge behavior in ingestion paths
- Define rerun semantics for partial and full paper reprocessing
- Add regression tests proving reruns do not duplicate data

**Definition of done**
- Re-running ingestion on the same paper does not duplicate canonical rows
- Duplicate creation is blocked by DB constraints and covered by tests
- Manual skip workarounds are no longer needed

---

### P0.2 Create Test Lead workstream and golden fixture dataset
**Owner:** Test Lead

**Problem**
Current coverage exists, but not enough to safely refactor or harden ingestion/review workflows.

**Tasks**
- Define fixture dataset using real representative papers
- Create locked golden expectations for each fixture
- Add test categories:
  - extraction
  - question ingestion
  - mark scheme ingestion
  - taxonomy
  - review workflow
  - print flow
  - DB integrity/idempotency
- Add one known-bad historical paper for regression testing
- Document how to run full regression locally

**Suggested fixture mix**
- AQA Physics question paper
- AQA Physics mark scheme
- Edexcel Maths paper
- One image-heavy/table-heavy paper
- One known problematic paper requiring HITL/manual handling

**Definition of done**
- Team can run a repeatable regression pack against real fixture data
- Golden outputs exist for key papers
- Breakages are caught before changes land

---

### P0.3 Clarify MVP workflow boundaries across current Streamlit apps
**Owner:** Review Workbench + Product/UX

**Problem**
There is overlap across `review_app.py`, `hitl_review_ui.py`, `operations_dashboard.py`, and `print_app.py`.

**Tasks**
- Define explicit purpose of each current surface
- Write the canonical reviewer journey
- Write the canonical ops/admin journey
- Write the canonical print/paper-builder journey
- Freeze net-new overlapping features until ownership is clear
- Decide which current app is used for each workflow during MVP

**Definition of done**
- Team knows which tool is for which job
- No new duplicate feature work starts accidentally
- Reviewer and ops workflows are documented

---

### P0.4 Tighten mark scheme ↔ question matching policy
**Owner:** Assessment Domain + Ingestion Platform

**Problem**
Placeholder questions preserve throughput but risk contaminating canonical data.

**Tasks**
- Audit current placeholder-question behavior
- Decide policy:
  - HITL-first by default, or
  - placeholders only with explicit flags
- Add reconciliation checks for:
  - orphan answers
  - placeholder questions
  - unmatched mark schemes
- Add regression tests for unknown reference behavior

**Definition of done**
- Placeholder behavior is explicit and test-covered
- Downstream reporting can distinguish canonical vs synthetic rows

---

## P1 — Observability, Service Boundaries, and Review Hardening

### P1.1 Promote pipeline quality metrics to first-class outputs
**Owner:** Ingestion Platform

**Tasks**
- Persist per-paper metrics:
  - extraction counts
  - question coverage ratio
  - marks reconciliation ratio
  - answer linkage counts
  - fallback/retry counts
  - HITL count by type
  - placeholder count
- Surface summary views in `operations_dashboard.py`
- Define thresholds for alert-worthy degradation

**Definition of done**
- Ops can see not just status, but quality of each paper/run

---

### P1.2 Build DB integrity and reconciliation checks
**Owner:** Data/Runtime Foundations

**Tasks**
- Add checks/reports for:
  - orphan answers
  - orphan mark schemes
  - duplicate canonical question identities
  - unresolved placeholders
  - missing taxonomy on expected rows
- Make this runnable as a repeatable audit command

**Definition of done**
- Team can audit production-like data health on demand

---

### P1.3 Define and implement canonical review actions/semantics
**Owner:** Review Workbench + Assessment Domain

**Tasks**
- Define exact meaning of:
  - approve
  - reject
  - escalate
  - edit
  - resolve HITL
- Standardise statuses and audit semantics
- Document transition rules
- Add tests for status transitions and edits

**Definition of done**
- Review behavior is consistent and explicit across current tools

---

### P1.4 Start extracting shared review service layer
**Owner:** Review Workbench

**Tasks**
- Identify duplicate logic in Streamlit and FastAPI review flows
- Extract shared services for:
  - review queries
  - review mutations
  - HITL actions
  - print preparation
- Keep UI unchanged initially; reduce logic duplication underneath

**Definition of done**
- Business logic begins moving out of UI files
- Future migration path becomes clearer

---

## P2 — UX Consolidation and Architecture Cleanup

### P2.1 Consolidate Streamlit MVP surfaces
**Owner:** Review Workbench + Product/UX

**Tasks**
- Decide whether `review_app.py` or `hitl_review_ui.py` becomes the main review surface during MVP
- Remove or deprecate duplicate flows from the non-primary app
- Keep `operations_dashboard.py` separate as an admin surface
- Keep `print_app.py` separate as a builder/export surface

**Definition of done**
- One main reviewer UI during MVP
- Reduced overlap and lower maintenance drag

---

### P2.2 Refactor `src/utils` into clearer packages
**Owner:** Architecture Lead + relevant teams

**Tasks**
- Propose target package structure
- Move domain logic out of catch-all utils package incrementally
- Separate domain, services, and infra concerns
- Update imports and tests without changing behavior

**Definition of done**
- Core logic is easier to own and reason about

---

### P2.3 Clean config/runtime boundaries
**Owner:** Data/Runtime Foundations

**Tasks**
- Remove hardcoded config leakage
- Stop risky runtime side effects on import where possible
- Define migration strategy for DB schema changes
- Standardise local dev/runtime setup docs

**Definition of done**
- Runtime behavior is more predictable and safer

---

## P3 — Generation Platform Foundations (from canonical Q&A)

### P3.1 Design the content generation architecture
**Owner:** Assessment Domain + Architecture Lead

**Goal**
Use trusted Q&A, taxonomy, and media-linked content in the DB as the source material for generation systems.

**Tasks**
- Define canonical source entities for generation
- Define provenance requirements for generated outputs
- Define review gates for generated content
- Define whether generation writes back into the same DB or separate generated-content tables
- Define quality scoring and approval rules for generated assets

**Definition of done**
- Clear architecture exists for generation on top of canonical content

---

### P3.2 Create agents for new question generation
**Owner:** Assessment Domain

**Goal**
Generate new questions from existing question patterns, taxonomy, mark schemes, and learning objectives.

**Tasks**
- Define generation input contract
- Support generation by category/subcategory/difficulty/tags
- Define novelty and non-duplication checks
- Define human review path for generated questions
- Create regression tests for generation quality and schema validity

**Definition of done**
- System can generate reviewable new questions grounded in approved source content

---

### P3.3 Create agents for answer and worked-solution generation
**Owner:** Assessment Domain

**Goal**
Generate answer keys, worked solutions, and explanation variants from canonical and generated questions.

**Tasks**
- Define answer-generation contract
- Support concise answers, worked solutions, and teaching explanations
- Add marking-aligned output formats
- Add review and correction loop

**Definition of done**
- Generated answers are structured, reviewable, and tied to source questions

---

### P3.4 Add multimodal generation support
**Owner:** Assessment Domain + Ingestion Platform

**Goal**
Support content that requires diagrams, figures, charts, tables, equations, and visual explanation assets.

**Tasks**
- Define multimodal asset model
- Support diagram/image prompt generation or asset composition
- Define storage for generated media references
- Add review flow for visual correctness and curriculum fit

**Definition of done**
- Platform can generate or package multimodal learning assets tied to questions/answers

---

## P4 — Teaching Script and Publishing Platform

### P4.1 Create teaching-script generation pipeline
**Owner:** Content Studio Lead / Assessment Domain

**Goal**
Generate lesson scripts, explanation scripts, shorts, and topic walkthroughs from Q&A and taxonomy.

**Tasks**
- Define script templates by content type:
  - short explainer
  - worked-example walkthrough
  - revision recap
  - exam technique tips
- Generate scripts at different age/level depths
- Add editorial review workflow

**Definition of done**
- Structured scripts can be generated consistently from approved content

---

### P4.2 Create video packaging pipeline
**Owner:** Content Studio Lead + Multimodal Lead

**Goal**
Turn scripts and assets into video-ready packages.

**Tasks**
- Define video package schema:
  - title
  - description
  - chapter markers
  - visual asset list
  - voiceover script
  - CTA/endcard copy
- Support multiple channel styles/formats
- Add approval status before publish

**Definition of done**
- Approved scripts and assets can be assembled into publishable video packages

---

### P4.3 Add YouTube publishing workflow
**Owner:** Publishing/Ops Lead

**Goal**
Publish approved content to YouTube and other channels safely.

**Tasks**
- Define channel-specific metadata strategy
- Define manual approval gate before publishing
- Add scheduling, retries, and publish logs
- Track source lineage from DB content → generated asset → published video

**Definition of done**
- Publishing workflow exists with traceability and approval controls

---

### P4.4 Expand to multi-channel publishing
**Owner:** Publishing/Ops Lead

**Goal**
Reuse generated assets and scripts across multiple channels and formats.

**Tasks**
- Define distribution targets
- Repackage long-form into shorts, clips, posts, and revision assets
- Track channel-specific performance metadata

**Definition of done**
- Same approved content can be repurposed across channels systematically

---

## Suggested delivery plan

## Sprint 1 (25 hours): Stabilise the foundation
**Primary focus:** P0

### Session 1
- create planning artifacts
- define sprint goal and success criteria
- convert backlog to execution tickets
- define test lead charter and roadmap artifacts

### Session 2
- produce idempotency spec
- produce fixture dataset plan
- audit schema and rerun risks
- status: completed on 2026-03-25
- outputs:
  - `IDEMPOTENCY_SPEC.md`
  - `FIXTURE_DATASET_PLAN.md`
- key findings:
  - ingestion is stage-idempotent via `pipeline_state.json` but not DB-idempotent
  - question-paper ingestion is the highest duplicate-risk path
  - real-paper regression fixtures should start with AQA 74081 JUN22, AQA 74081 NOV21, and Edexcel 1MA1/1F 2022

### Session 3
- produce workflow boundary note
- define review semantics
- audit placeholder question behavior
- status: completed on 2026-03-25
- outputs:
  - `WORKFLOW_BOUNDARIES.md`
  - `REVIEW_SEMANTICS.md`
  - `PLACEHOLDER_POLICY.md`
- key decisions:
  - canonical reviewer surface for MVP is `src/ui/hitl_review_ui.py`
  - ops/admin surface for MVP is `src/ui/operations_dashboard.py`
  - print/builder surface for MVP is `src/ui/print_app.py`
  - `src/ui/review_app.py` is legacy/frozen for MVP
  - review actions and HITL lifecycle state must be separated via action + status + resolution outcome semantics
  - placeholders are allowed only as explicitly flagged temporary shells within a known exam (exam id found) and must be upgraded in place

### Session 4
- assign implementation tasks to agents
- review outputs for idempotency/test/workflow changes
- update plan based on results
- status: completed on 2026-03-25
- outputs:
  - `IDEMPOTENCY_IMPLEMENTATION_CHECKLIST.md`
  - `FIXTURE_SETUP_CHECKLIST.md`
  - `REVIEW_PLACEHOLDER_IMPLEMENTATION_CHECKLIST.md`
- key implementation conclusions:
  - `src/database/manager.py` is the most important first implementation file
  - `src/database/session.py` is the effective migration surface in the current repo
  - fixture harness should start with a manifested 3-fixture pack and 4 narrow integration tests
  - Sprint 2 should implement explicit placeholder flagging, exam-exists-only placeholder creation, placeholder upgrade in place, and lifecycle/outcome separation for HITL semantics

### Session 5
- consolidate Sprint 1 outputs
- record status against sprint goal
- define Sprint 2 starting backlog
- save full handoff context
- status: completed on 2026-03-25
- outputs:
  - `SPRINT_1_SUMMARY.md`
  - `SPRINT_2_EXECUTION_PLAN.md`
  - `FIRST_IMPLEMENTATION_BATCH.md`
- sprint closure:
  - Sprint 1 goal achieved: MVP hardening effort is now sequenced into implementation-ready workstreams
  - Sprint 2 starts with idempotency foundations, fixture harness setup, placeholder-policy enforcement, and minimum viable review-semantics enforcement

## Sprint 2 (25 hours): Begin trust/safety implementation
**Primary focus:** P0/P1 implementation

### Progress so far (2026-03-25)
Completed/landed:
- committed Sprint 1 planning/spec pack
- created manifested real-data regression fixture harness baseline
- added fixture loader and integration tests for manifest + extraction contracts
- ran fixture tests against real repo data and corrected expectations to match actual artifacts
- made `DatabaseManager.save_question()` idempotent by logical key
- added DB-backed regression tests for exam/question idempotency
- made `save_question_image()` and `save_question_table()` idempotent
- added explicit `Question.is_placeholder`
- added additive migration for `questions.is_placeholder`
- enforced mark-scheme placeholder exam-context guard (placeholder only if exam exists)
- made placeholder rows explicitly flagged on creation
- made placeholder questions upgrade in place during save

Commits landed in repo:
- `d47698a` — planning/specs/sprint prep
- `3a60f81` — real-data regression fixture harness baseline
- `6e606a4` — question persistence idempotency + DB regression tests
- `302c64c` — image and table persistence idempotency
- `1ebb2ab` — placeholder flag + exam-context guard
- `aac875e` — placeholder upgrade in place during saves

Current Sprint 2 status:
- regression harness: in progress
- idempotent persistence foundations: in progress
- placeholder policy MVP enforcement: in progress
- review semantics MVP enforcement: not started in code
- DB integrity audit tooling: in progress

Additional Sprint 2 progress after initial plan update:
- placeholders excluded from print and taxonomy flows by default
- scheduler presets added for periodic A-Level Physics and Economics runs using existing scheduler infrastructure
- scheduler presets then restricted to AQA + Edexcel only
- DB integrity audit command added for duplicate exams/questions, placeholder collisions, orphan answers/mark schemes, and unresolved placeholders
- MVP review semantics code slice landed in active API/UI paths using action + resolution outcome metadata

## Sprint 3 (25 hours): Consolidate MVP and prepare generation foundation
**Primary focus:** P2 + P3.1

## Sprint 4 (25 hours): Build first generation workflows
**Primary focus:** P3.2–P3.4

## Sprint 5 (25 hours): Script, video, and publishing foundations
**Primary focus:** P4

---

## Team ownership summary

### Ingestion Platform
- P0.1
- P0.4
- P1.1
- support multimodal asset ingestion/storage for generated content

### Assessment Domain
- P0.4
- P1.3
- P3.1
- P3.2
- P3.3
- P3.4
- content correctness across generated assets

### Review Workbench
- P0.3
- P1.3
- P1.4
- P2.1
- future review flows for generated content

### Data/Runtime Foundations
- P0.1
- P1.2
- P2.3
- support generation/publishing data models as platform evolves

### Test Lead
- P0.2
- all regression strategy and release confidence gates
- generation-quality and publishing-safety regression checks later

### Content Studio / Publishing (future role)
- P4.1
- P4.2
- P4.3
- P4.4

---

## Recommended next 5 tickets to open immediately

1. **Idempotency audit for ingestion writes**
2. **Golden fixture dataset definition and storage plan**
3. **Reviewer/Ops/Print workflow boundary document**
4. **Placeholder question policy and reconciliation rules**
5. **Regression test pack for rerun/duplicate prevention**

---

## What we are intentionally not doing yet

- Full React migration
- Broad UI redesign before workflows are clarified
- Large architectural rewrites without regression protection
- Expanding overlapping features across multiple Streamlit apps
- Starting automated publishing before approval and traceability controls exist

---

## Success criteria for MVP hardening

We are ready for the next phase when:
- reruns are safe and idempotent
- real-paper regression suite exists and is used
- reviewer/ops/print workflows are clear
- duplicate Streamlit logic is reduced
- data quality is visible, not guessed
- future generation systems have trustworthy canonical Q&A to build from
- future React migration has stable semantics to target
