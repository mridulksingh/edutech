# generative_agents

AI-powered exam question generation pipeline for UK GCSE and A-Level.
Built on Anthropic Claude, SQLAlchemy 2.0, MLflow, and PostgreSQL.

---

## Architecture

```
GenerationRequest
       │
       ▼
┌─────────────────────┐
│  Agent 1            │  TopicIntelligenceAgent
│  Topic Intelligence │  Analyses question bank, computes priority scores,
│                     │  produces a structured QuestionBrief
└──────────┬──────────┘
           │ QuestionBrief
           ▼
┌─────────────────────┐
│  Agent 2            │  QuestionArchitectAgent
│  Question Architect │  Designs question structure (parts, marks, command
│                     │  words) without writing text → QuestionScaffold
└──────────┬──────────┘
           │ QuestionScaffold
           ▼
┌─────────────────────┐
│  Agent 3            │  QuestionWriterAgent
│  Question Writer    │  Writes original question text for each part
│                     │  → GeneratedQuestion   (temperature 0.8)
└──────────┬──────────┘
           │ GeneratedQuestion        ┌── (concurrent DB prefetch)
           ▼                          │
┌─────────────────────┐               │
│  Agent 4            │  MarkSchemeAgent
│  Mark Scheme        │  Generates examiner-ready mark scheme aligned to
│                     │  board conventions → GeneratedMarkScheme
└──────────┬──────────┘
           │ GeneratedMarkScheme
           ▼
┌─────────────────────┐
│  Agent 5            │  QAExaminerAgent
│  QA Examiner        │  7-dimension quality gate; routes to PASS / HITL /
│                     │  FAIL+retry; writes to DB + MLflow
└──────────┬──────────┘
           │ QAVerdict
           ▼
      PipelineResult
  (approved | hitl_queued | failed)
```

---

## Package layout

```
generative_agents/
├── __init__.py                      Package exports
├── base_agent.py                    Abstract base class shared by all agents
├── topic_intelligence_agent.py      Agent 1
├── question_architect_agent.py      Agent 2
├── question_writer_agent.py         Agent 3
├── mark_scheme_agent.py             Agent 4
├── qa_examiner_agent.py             Agent 5
├── pipeline_orchestrator.py         Full pipeline orchestrator
├── generated_questions.py           SQLAlchemy 2.0 ORM models (gen_* tables)
└── generated_questions_schemas.py   Pydantic v2 schemas for JSONB fields
```

---

## Agent reference

### Agent 1 — TopicIntelligenceAgent

**File:** `topic_intelligence_agent.py`
**Temperature:** 0.3
**Input:** `board`, `subject`, `tier`, `qualification_level`
**Output:** `QuestionBrief`

Queries the legacy `questions` + `exams` tables to compute a priority score for every topic:

```
base_score = years_absent × 10
× 1.5   if core topic
− 20    if appeared in last 2 years
```

Calls Claude once to produce a structured brief (topic, difficulty, marks, question type) guided by the priority ranking.

---

### Agent 2 — QuestionArchitectAgent

**File:** `question_architect_agent.py`
**Temperature:** 0.4
**Input:** `QuestionBrief`
**Output:** `QuestionScaffold`

Fetches board conventions from `gen_board_conventions` (2-level fallback: exact board+subject → board-only → hardcoded defaults) and designs the question structure without writing text.
Auto-corrects mark totals within ±n by adjusting the largest part; raises if correction would make any part ≤ 0.

---

### Agent 3 — QuestionWriterAgent

**File:** `question_writer_agent.py`
**Temperature:** 0.8
**Input:** `QuestionScaffold`
**Output:** `GeneratedQuestion`
**Max attempts:** 2

Writes original question text part-by-part, guided by style references (3–5 real questions) and banned-phrase quality rules. On a retry, the rejection feedback from Agent 5 is injected as a mandatory prompt section.
Auto-corrects mark totals by ±1; raises on larger divergence.

---

### Agent 4 — MarkSchemeAgent

**File:** `mark_scheme_agent.py`
**Temperature:** 0.3
**Input:** `GeneratedQuestion`
**Output:** `GeneratedMarkScheme`

Generates mark scheme parts with explicit `part_total_marks` so totals are unambiguous.
Hard rules enforced (raise on violation):

| Rule | Detail |
|------|--------|
| Total marks match | Sum of part totals must equal question total |
| Levels-based enforcement | Parts ≥ 6 marks **must** use `is_levels_based = True` |
| Worked solutions | Calculation command words require a `worked_solution` |

Advisory warning (stored, not a failure): missing key terms from `gen_topic_content_rules`.

---

### Agent 5 — QAExaminerAgent

**File:** `qa_examiner_agent.py`
**Temperature:** 0.1
**Input:** `GeneratedQuestion` + `GeneratedMarkScheme`
**Output:** `QAVerdict`

#### 7-dimension scoring (max 100)

| Dimension | Max |
|-----------|-----|
| Curriculum alignment | 20 |
| Cognitive demand | 15 |
| Language clarity | 15 |
| Mark scheme quality | 20 |
| Originality (pg_trgm similarity vs approved bank) | 10 |
| Board authenticity | 10 |
| Pedagogical value | 10 |

#### Routing logic

| Score | Attempt | Route |
|-------|---------|-------|
| ≥ 85 | any | **PASS** → `gen_approved_questions` |
| 70–84 | any | **HITL** → `gen_hitl_review_queue` |
| < 70 | 1 | **FAIL** → retry (Agent 3 or Agent 4) |
| < 70 | ≥ 2 | **HITL** → `gen_hitl_review_queue` |

---

### Orchestrator — QuestionGenerationOrchestrator

**File:** `pipeline_orchestrator.py`
**Input:** `GenerationRequest`
**Output:** `PipelineResult`

Manages the full run under a single parent MLflow run. Agents 3 and 4 run with a concurrent DB prefetch (`asyncio.gather`) to warm the Agent 4 context without blocking. Unhandled exceptions are caught, written to `gen_pipeline_errors`, and returned as `PipelineResult(status="failed")` — the orchestrator never raises.

---

## Data layer

### ORM models — `generated_questions.py`

SQLAlchemy 2.0 (`Mapped[]` / `mapped_column()`), separate `DeclarativeBase` from the legacy tables.

| Table | Model | Description |
|-------|-------|-------------|
| `gen_question_briefs` | `QuestionBrief` | Agent 1 output; one row per pipeline run |
| `gen_question_scaffolds` | `QuestionScaffold` | Agent 2 output |
| `gen_generated_questions` | `GeneratedQuestion` | Agent 3 output; multiple rows per scaffold (retries) |
| `gen_generated_mark_schemes` | `GeneratedMarkScheme` | Agent 4 output |
| `gen_question_qa_results` | `QuestionQAResult` | Agent 5 audit log (always written) |
| `gen_approved_questions` | `ApprovedQuestion` | Public question store (published + retired flags) |
| `gen_approved_mark_schemes` | `ApprovedMarkScheme` | Paired with `ApprovedQuestion` |
| `gen_hitl_review_queue` | `HITLReviewQueue` | Human review queue with SLA tracking |

Run the Alembic migration to create all tables:

```bash
alembic -c alembic/alembic.ini upgrade head
```

### Pydantic schemas — `generated_questions_schemas.py`

JSONB field schemas (used to validate nested column values):
`QuestionPartSchema`, `QuestionPartTextSchema`, `MarkPointSchema`, `LevelDescriptorSchema`, `MarkSchemePartSchema`

ORM read/create/update schemas for each model — all with `ConfigDict(from_attributes=True)`.

---

## Configuration

| Environment variable | Default | Purpose |
|---------------------|---------|---------|
| `ANTHROPIC_API_KEY` | *(required)* | Claude API key |
| `DATABASE_URL` | hardcoded in `src/utils/config.py` | PostgreSQL connection string |
| `MLFLOW_TRACKING_URI` | `http://localhost:5000` | MLflow server |
| `LOG_LEVEL` | `INFO` | Python logging level |

---

## MLflow experiment

All pipeline runs log under the `"question_generation_pipeline"` experiment.
Each `QuestionGenerationOrchestrator.run()` call creates a parent run; each agent opens a nested child run. Final tags written to the parent:

- `final_status`: `approved` / `hitl_queued` / `failed`
- `qa_verdict`: `pass` / `hitl` / `fail`

Metrics: `pipeline_duration_seconds`, `total_attempts`, `final_qa_score`, `pipeline_failed`.

HITL items are additionally tagged `review_status = pending_human_review` with metric `human_review_required = 1`.

---

## Database tables used (read)

| Table | Used by | Purpose |
|-------|---------|---------|
| `exams` | Agent 1 | Topic frequency analysis |
| `questions` | Agent 1, 2, 3, 4 | Style references, originality check source |
| `gen_board_conventions` | Agent 2 | Board-specific question conventions |
| `gen_question_quality_rules` | Agent 3 | Banned phrases / patterns |
| `gen_board_markscheme_rules` | Agent 4 | Mark scheme format per board |
| `gen_topic_content_rules` | Agent 4 | Key terms, misconceptions per topic |
| `gen_qa_rubric` | Agent 5 | Scoring weights + pass threshold |
| `gen_approved_questions` | Agent 5 | Originality similarity search (pg_trgm) |

---

## Dependencies

```
anthropic>=0.40
sqlalchemy>=2.0
asyncpg
pydantic>=2.0
mlflow>=2.0
```
