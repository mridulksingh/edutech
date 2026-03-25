# Product Roadmap: MVP to Content Factory

_Last updated: 2026-03-25_

## Vision

Build a platform that transforms exam papers and mark schemes into a trusted educational content engine:

1. ingest and structure canonical Q&A
2. review and improve quality with humans in the loop
3. generate new questions, answers, and teaching assets
4. package content into scripts and video-ready formats
5. publish across YouTube and other channels

---

## Stage 0 — Current MVP reality

Current strengths:
- working ingestion pipeline
- real PDF extraction and LLM ingestion
- taxonomy enrichment
- review tooling in Streamlit
- operational dashboard and print surface

Current weaknesses:
- duplicate/overlapping internal tools
- idempotency risk
- weak regression harness
- incomplete workflow standardisation
- observability stronger on status than on quality

### Success condition for leaving Stage 0
- safe reruns
- regression harness with real papers
- clear workflow ownership
- visible data-quality metrics

---

## Stage 1 — Trusted Canonical Content Platform

### Objective
Make the database trustworthy enough to serve as the foundation for all future content generation.

### Key capabilities
- idempotent ingestion
- DB integrity checks
- canonical review semantics
- stable reviewer workflow
- quality metrics and auditability

### Team focus
- Ingestion Platform
- Data/Runtime Foundations
- Review Workbench
- Test Lead

### Success criteria
- approved canonical Q&A can be trusted as source material
- regressions are caught early
- operators know which tools to use and why

---

## Stage 2 — Workflow Consolidation and Platform Cleanup

### Objective
Reduce MVP sprawl without disrupting operations.

### Key capabilities
- one primary review surface during MVP
- shared review services
- cleaner package boundaries
- clearer separation between review, ops, and print

### Success criteria
- less duplicate logic
- lower maintenance overhead
- stable semantics for future API/UI evolution

---

## Stage 3 — Generation Platform

### Objective
Generate new learning content from trusted canonical Q&A.

### Capabilities
- question generation by topic/category/difficulty
- answer and worked-solution generation
- explanation variants
- provenance-aware generated content storage
- review flow for generated outputs

### Success criteria
- generated content is reviewable, traceable, and grounded in approved source material

---

## Stage 4 — Multimodal Learning Assets

### Objective
Extend generation beyond text.

### Capabilities
- diagram and figure support
- table/visual asset generation or asset specification
- visual explanation packaging
- multimodal review and correctness checks

### Success criteria
- generated multimodal assets are tied to content lineage and reviewed before release

---

## Stage 5 — Script and Lesson Production

### Objective
Turn content into teaching-ready narratives.

### Capabilities
- lesson scripts
- worked example walkthroughs
- short explainer scripts
- revision recap scripts
- editorial review workflows

### Success criteria
- approved scripts can be produced reliably in multiple formats and depths

---

## Stage 6 — Video Packaging and Publishing

### Objective
Turn approved educational content into publishable media products.

### Capabilities
- video package metadata
- asset bundles
- channel-specific formatting
- approval-to-publish controls
- YouTube publishing workflow
- multi-channel reuse later

### Success criteria
- publish-ready assets have lineage, approval, scheduling, and audit history

---

## What not to do too early

- full React migration before workflow clarity
- broad UI redesign before semantics are stable
- automated publishing before approval and traceability controls exist
- large refactors without real-paper regression protection

---

## Operating principle

Each stage should unlock the next.

If Stage 1 is weak, everything above it becomes expensive and unreliable.
If Stage 1 is strong, the platform can compound:
- better data
- better generation
- better scripts
- better publishing
- stronger learning products

---

## Near-term north star

**Get trustworthy canonical Q&A into the DB and keep it safe while the platform grows.**

That is the leverage point for everything that comes after.