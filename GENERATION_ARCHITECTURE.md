# Generation Architecture (Phase 3+)

_Last updated: 2026-03-25_

## Purpose

Define how the platform evolves from an ingestion/review system into a generation platform built on trusted canonical educational content.

## Core principle

**Canonical reviewed Q&A in the database is the source of truth.**
Generated content must be traceable back to:
- source exams/questions/mark schemes
- taxonomy/category/subcategory/tags
- generation prompts/settings
- approval/review decisions

---

## Target capability ladder

### Stage 1 — Canonical content foundation
Inputs:
- ingested question papers
- ingested mark schemes
- taxonomy
- linked media/tables
- reviewer corrections

Output:
- trusted, structured, searchable canonical Q&A corpus

### Stage 2 — New question generation
Generate:
- fresh questions derived from patterns, topic coverage, difficulty, and source exemplars
- variation by category/subcategory/tags
- practice sets and targeted revision questions

### Stage 3 — Answer and explanation generation
Generate:
- concise answers
- worked solutions
- teacher explanations
- exam technique commentary

### Stage 4 — Multimodal enrichment
Generate or attach:
- diagrams
- charts
- tables
- figure descriptions
- visual explanation assets

### Stage 5 — Teaching script and publishing assets
Generate:
- lesson scripts
- shorts scripts
- worked-example walkthroughs
- video package metadata and asset bundles

---

## Proposed architecture

## 1. Canonical content layer
This remains the existing trusted DB content after review.

Needs:
- strong identity rules
- quality flags
- provenance to source paper
- reviewed taxonomy
- media linkage

This layer should remain clearly separate from generated derivatives.

---

## 2. Generated content layer
Do **not** initially mix generated questions directly into canonical source tables without clear flags and provenance.

Recommended model:
- generated question entities
- generated answer entities
- generated asset entities
- generation run metadata
- review/approval status
- lineage to source canonical questions

This can be implemented either:
- in separate generated-content tables, preferred
- or in shared tables with strict type/provenance markers, less preferred for MVP growth

### Recommended generated content metadata
For every generated asset store:
- source question IDs
- generation objective (e.g. easier variant, harder variant, different wording, topic drill)
- model/provider/version
- prompt template/version
- generation timestamp
- reviewer status
- approval/rejection reason
- publication eligibility flag

---

## 3. Generation agents

### A. Question Generation Agent
Inputs:
- source canonical questions
- taxonomy filters
- target difficulty
- style/instruction template

Outputs:
- structured generated questions
- metadata about novelty and intended learning objective

Needs:
- duplication checks
- topic coverage checks
- review queue integration

### B. Answer / Worked Solution Agent
Inputs:
- canonical or generated question
- mark scheme style requirements
- target explanation depth

Outputs:
- answer key
- worked solution
- teaching explanation

Needs:
- marking-aligned structure
- explicit reasoning sections where useful
- review/approval gate

### C. Multimodal Asset Agent
Inputs:
- question/answer/script context
- requirement for diagram/table/figure/visual explanation

Outputs:
- image prompt or asset spec
- structured diagram/table asset metadata
- asset references for render/publishing layer

Needs:
- visual correctness review
- safe storage of generated asset references

### D. Script Generation Agent
Inputs:
- approved Q&A and explanations
- topic and audience level
- channel/template type

Outputs:
- lesson script
- short-form explainer
- worked example script
- revision recap

Needs:
- editorial approval
- style templates by channel/audience

---

## 4. Review and approval model
Generated content must not bypass review.

Recommended stages:
1. generated
2. pending review
3. approved
4. rejected
5. revised
6. publish-ready
7. published

Review should check:
- curriculum correctness
- novelty / non-duplication
- difficulty alignment
- multimodal relevance/correctness
- script quality and tone

---

## 5. Provenance and lineage
This is mandatory if generation becomes a product line.

Every generated asset should answer:
- What source content did this come from?
- Which model and prompt created it?
- Was it reviewed by a human?
- Is it approved for student-facing use?
- Has it been published anywhere?

Without this, generated-content quality will become unmanageable.

---

## 6. Quality gates

### For generated questions
- schema valid
- topic/category valid
- difficulty aligned
- not near-duplicate of source question without explicit intent
- reviewer approved

### For generated answers
- matches question intent
- aligns with marking expectations
- explanation depth appropriate
- reviewer approved

### For multimodal assets
- references correct concepts/data
- visually relevant
- review approved

### For scripts
- pedagogically coherent
- channel-appropriate
- factually aligned with approved content
- editorially approved

---

## 7. MVP path for generation

### Generation MVP
Start small:
- generate new text-based questions from approved canonical questions
- generate concise answers and worked solutions
- store them with provenance
- route all generated outputs to review before use

### Multimodal MVP
Then add:
- diagram specs
- figure prompts
- table/visual packaging

### Publishing MVP
Later:
- script generation
- video package metadata
- manual approval before publishing

---

## Recommended implementation sequence

1. strengthen canonical content trust
2. define generated-content schema and provenance model
3. build question-generation agent
4. build answer/worked-solution agent
5. add review flow for generated content
6. add multimodal asset support
7. add script generation
8. add publishing workflow

---

## Design decisions to settle later

- separate generated tables vs shared tables with flags
- whether generation uses same review UI or a dedicated generated-content review surface
- how similarity/novelty is measured
- whether multimodal generation creates prompts only or actual assets in-platform
- what publishing channels are first after YouTube

---

## Bottom line

The business path is strong:
**canonical Q&A corpus → generated questions/answers → multimodal assets → scripts → publishable learning content.**

But that only works well if generated content is treated as a first-class reviewed derivative with provenance, not as an untracked side effect.