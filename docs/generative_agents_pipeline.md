# AI Question Generation Pipeline

End-to-end pipeline that produces a fully marked exam question from a board and subject name. Five agents run in sequence; each agent's output feeds the next.

---

## Architecture

```
Board + Subject
      │
      ▼
┌─────────────────────────┐
│ Agent 1                 │
│ TopicIntelligenceAgent  │──► QuestionBrief
│                         │    (topic, marks, difficulty)
└─────────────────────────┘
      │
      ▼
┌─────────────────────────┐
│ Agent 2                 │
│ QuestionArchitectAgent  │──► QuestionScaffold
│                         │    (parts, marks per part)
└─────────────────────────┘
      │
      ▼  (concurrent with Agent 4 DB pre-fetch)
┌─────────────────────────┐
│ Agent 3                 │
│ QuestionWriterAgent     │──► GeneratedQuestion
│                         │    (question text per part)
└─────────────────────────┘
      │
      ▼
┌─────────────────────────┐
│ Agent 4                 │
│ MarkSchemeAgent         │──► GeneratedMarkScheme
│                         │    (mark points per part)
└─────────────────────────┘
      │
      ▼
┌─────────────────────────┐
│ Agent 5                 │
│ QAExaminerAgent         │──► QAVerdict (score / routing)
└─────────────────────────┘
      │
      ├── score ≥ 85  →  APPROVED  (written to gen.approved_questions)
      ├── score 70–84 →  HITL      (queued in gen.hitl_review_queue)
      ├── score < 70  →  RETRY     (Agent 3 or 4 re-runs with feedback)
      │       │
      │       └── attempt 2 score < 70  →  HITL (always)
      └── unhandled exception  →  FAILED (logged to gen.pipeline_errors)
```

Every run produces a **parent MLflow run** that links all five agent child runs together.

---

## Prerequisites

| Requirement | Detail |
|---|---|
| Python | 3.11+ |
| PostgreSQL | `trainingdb` running on `localhost:5432` |
| `gen` schema | Created with the pipeline DDL (14 tables) |
| `.env` file | `ANTHROPIC_API_KEY` and `DATABASE_URL` set |
| MLflow | Tracking server or local file store |

### .env minimum

```env
ANTHROPIC_API_KEY=sk-ant-...
DATABASE_URL=postgresql://user:password@localhost:5432/trainingdb
MLFLOW_TRACKING_URI=postgresql://mlflowagent:password@localhost:5432/mlflow
```

---

## CLI Usage

All commands are run from the repo root.

### Basic run — auto-select topic

```bash
python run_pipeline.py --board AQA --subject Physics
```

Output (one line per run):
```
[APPROVED    ] AQA Physics | Waves | QA 87/100 | 48.3s | run=3a9f1c2d
```

---

### Pin to a specific topic

```bash
python run_pipeline.py --board AQA --subject Physics --topic "Waves"
```

Topic Intelligence still runs (to determine difficulty/marks) but the chosen topic is overridden.

---

### Include a tier (GCSE)

```bash
python run_pipeline.py --board Edexcel --subject Biology --tier Higher
```

---

### Pretty-print the question and mark scheme

```bash
python run_pipeline.py --board AQA --subject Physics --print
```

Example output:
```
======================================================================
  PIPELINE RESULT — APPROVED
======================================================================
  Board   : AQA
  Subject : Physics
  Tier    : —
  Topic   : Waves
  Attempts: 1
  Duration: 46.1s
  QA Score: 91/100  (PASS)

----------------------------------------------------------------------
  QUESTION
----------------------------------------------------------------------
  A student investigates the refraction of light through a glass block.

  (a) [2 marks]
    State Snell's law of refraction.

  (b) [3 marks]
    Explain why the speed of light changes when it enters glass from air.

----------------------------------------------------------------------
  MARK SCHEME
----------------------------------------------------------------------
  (a)  (2 marks)
    1. n₁ sin θ₁ = n₂ sin θ₂ (or equivalent)
    2. Where n is the refractive index and θ is the angle to the normal

  (b)  (3 marks)
    1. Light interacts with atoms/electrons in the glass
    2. This causes repeated absorption and re-emission
    3. The effective speed through the medium is reduced (accept: optical
       density is higher in glass)
======================================================================
```

---

### Output JSON (for scripting / integration)

```bash
python run_pipeline.py --board AQA --subject Physics --json
```

Returns the full `PipelineResult` as JSON on stdout. Use `jq` to extract fields:

```bash
python run_pipeline.py --board AQA --subject Physics --json \
  | jq '{status, topic, qa_score: .qa_verdict.total_score}'
```

---

### Run multiple times in sequence

```bash
python run_pipeline.py --board AQA --subject Physics --runs 5
```

Prints a summary at the end:
```
==================================================
  Summary (5 runs)
  Approved    : 3
  HITL queued : 2
  Failed      : 0
  Avg duration: 49.7s
==================================================
```

Combine with `--print` or `--json` to capture each result.

---

### Exit codes

| Code | Meaning |
|---|---|
| `0` | All runs completed without `status=failed` |
| `1` | At least one run had `status=failed` (unhandled exception) |

HITL-queued runs exit `0` — they are expected outcomes, not errors.

---

## Calling from Python

```python
import asyncio
from generative_agents.pipeline_orchestrator import QuestionGenerationOrchestrator

orchestrator = QuestionGenerationOrchestrator()

result = asyncio.run(orchestrator.run(
    board="AQA",
    subject="Physics",
    tier=None,              # optional
    requested_topic="Waves" # optional, overrides Agent 1
))

print(result.status)         # "approved" | "hitl_queued" | "failed"
print(result.topic)          # topic chosen or overridden
print(result.qa_verdict.total_score)
print(result.question.question_stem)
print(result.mlflow_run_id)
```

---

## Database outputs

| Status | Tables written |
|---|---|
| `approved` | `gen.question_briefs`, `gen.question_scaffolds`, `gen.generated_questions`, `gen.generated_mark_schemes`, `gen.question_qa_results`, `gen.approved_questions`, `gen.approved_mark_schemes` |
| `hitl_queued` | All of the above except `approved_questions` / `approved_mark_schemes`; plus `gen.hitl_review_queue` |
| `failed` | `gen.pipeline_errors` (plus any tables already written before the failure) |

---

## MLflow tracking

Each pipeline run creates a **parent MLflow run** tagged with:

| Tag / Param | Value |
|---|---|
| `pipeline` | `question_generation` |
| `board` | e.g. `AQA` |
| `subject` | e.g. `Physics` |
| `tier` | e.g. `Higher` or `all` |
| `final_status` | `approved` / `hitl_queued` / `failed` |
| `qa_verdict` | `pass` / `hitl` / `fail` |

Metrics logged per run:

| Metric | Description |
|---|---|
| `qa_score_attempt_1` | QA score after first generation |
| `qa_score_attempt_2` | QA score after retry (if triggered) |
| `final_qa_score` | Score at terminal verdict |
| `total_attempts` | 1 or 2 |
| `pipeline_duration_seconds` | Wall-clock time |
| `pipeline_failed` | 1 if unhandled exception, 0 otherwise |

View in the MLflow UI:
```bash
mlflow ui --backend-store-uri postgresql://mlflowagent:password@localhost:5432/mlflow
# open http://localhost:5000  →  Experiments  →  question_generation_pipeline
```

---

## Config tables (optional seeding)

The pipeline works without any config rows — all agents fall back to built-in defaults. Seeding these tables enables board-specific behaviour:

| Table | Controls |
|---|---|
| `gen.board_conventions` | Command word rules, mark range rules, stimulus types |
| `gen.question_quality_rules` | Phrases to avoid, structural anti-patterns |
| `gen.board_markscheme_rules` | Separator style, levels descriptor templates |
| `gen.topic_content_rules` | Required key terms, common misconceptions |
| `gen.qa_rubrics` | Score weights, pass threshold (default row seeded at 85/100) |

Example: add AQA-specific conventions:
```sql
INSERT INTO gen.board_conventions (board, subject, command_word_rules, formatting_rules)
VALUES (
    'AQA', 'Physics',
    '{"Describe": "at least 2 linked points", "Calculate": "must show working"}',
    '{"marks_in_brackets": true, "use_bullet_points": false}'
);
```

---

## Retry logic

```
Attempt 1
  └── QA score < 70 and send_back = "question_writer"
        → Agent 3 re-runs with QA feedback injected into prompt
        → Agent 4 re-runs on the new question
        → Attempt 2 QA
              └── any fail  →  HITL (never a third attempt)

  └── QA score < 70 and send_back = "mark_scheme_writer"
        → Agent 4 re-runs only (question unchanged)
        → Attempt 2 QA
              └── any fail  →  HITL

  └── QA score 70–84  →  HITL immediately (no retry)
  └── QA score ≥ 85   →  APPROVED
```

---

## Troubleshooting

**`EnvironmentError: ANTHROPIC_API_KEY not set`**
→ Add `ANTHROPIC_API_KEY=sk-ant-...` to `.env` in the repo root.

**`sqlalchemy.exc.OperationalError: could not connect`**
→ Check `DATABASE_URL` in `.env` and that PostgreSQL is running.

**`gen schema does not exist`**
→ Run `CREATE SCHEMA IF NOT EXISTS gen;` against `trainingdb`, then rerun the pipeline DDL.

**`status=failed` with MLflow error**
→ The pipeline still runs if MLflow is unreachable; check `MLFLOW_TRACKING_URI`. Set it to a local path (`file:./mlruns`) for offline use.

**HITL queue filling up**
→ QA scores are consistently 70–84. Seed `gen.board_conventions` and `gen.question_quality_rules` for the target board/subject to give agents more precise guidance.
