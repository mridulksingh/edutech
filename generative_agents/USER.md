# Using the Question Generation Pipeline

Step-by-step guide for generating AI-authored GCSE and A-Level exam questions.

---

## Quick start

```python
import asyncio
from generative_agents import QuestionGenerationOrchestrator

async def main():
    orchestrator = QuestionGenerationOrchestrator()

    result = await orchestrator.run(
        board="AQA",
        subject="Physics",
        tier="Higher",
        qualification_level="a_level",
    )

    print(result.status)          # "approved" | "hitl_queued" | "failed"
    print(result.question)        # GeneratedQuestion
    print(result.mark_scheme)     # GeneratedMarkScheme
    print(result.qa_verdict)      # QAVerdict with 7 dimension scores
    print(result.mlflow_run_id)   # MLflow parent run ID

asyncio.run(main())
```

---

## GenerationRequest fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `board` | `str` | Yes | Exam board: `"AQA"`, `"Edexcel"`, `"OCR"`, `"WJEC"` |
| `subject` | `str` | Yes | Subject name: `"Physics"`, `"Chemistry"`, `"Economics"` … |
| `tier` | `str` | Yes | `"Higher"`, `"Foundation"` (GCSE); `"AS"`, `"A2"` (A-Level) |
| `qualification_level` | `str` | Yes | `"gcse"` or `"a_level"` |
| `requested_topic` | `str` | No | Pin a specific topic. Skips Agent 1's priority selection. |
| `difficulty_level` | `str` | No | `"foundation"`, `"higher"`, `"standard"`. Default: Agent 1 decides. |
| `target_marks` | `int` | No | Override the mark allocation (1–25). Default: Agent 1 decides. |
| `question_type` | `str` | No | `"structured"`, `"extended_response"`, `"mcq"`, `"calculation"` |
| `additional_context` | `dict` | No | Free-form JSON passed to Agent 1 as extra context. |

```python
result = await orchestrator.run(
    board="Edexcel",
    subject="Chemistry",
    tier="Higher",
    qualification_level="gcse",
    requested_topic="Rates of Reaction",
    target_marks=6,
    question_type="structured",
)
```

---

## Understanding the result

```python
result.status
# "approved"    — pipeline passed QA automatically; question is in gen_approved_questions
# "hitl_queued" — borderline quality; queued for human review
# "failed"      — pipeline error; details in result.error
```

```python
result.question.question_text     # Full question stem
result.question.parts             # List of question parts with text + marks
result.question.total_marks       # Total mark allocation

result.mark_scheme.parts          # List of mark scheme parts
result.mark_scheme.parts[0]       # {part_label, mark_points, is_levels_based, ...}

result.qa_verdict.total_score     # 0–100 composite QA score
result.qa_verdict.verdict_label   # "pass" / "hitl" / "fail"

# Score breakdown
result.qa_verdict.scores.curriculum_alignment   # max 20
result.qa_verdict.scores.cognitive_demand       # max 15
result.qa_verdict.scores.language_clarity       # max 15
result.qa_verdict.scores.mark_scheme_quality    # max 20
result.qa_verdict.scores.originality            # max 10
result.qa_verdict.scores.board_authenticity     # max 10
result.qa_verdict.scores.pedagogical_value      # max 10
```

---

## Routing outcomes

### Approved (score ≥ 85)

The question and mark scheme are written to `gen_approved_questions` and `gen_approved_mark_schemes`. They are immediately available to the student query endpoint.

```python
if result.status == "approved":
    approved_question_id = ...   # retrieve from DB using result.question
```

### HITL queued (score 70–84, or two failed attempts at < 70)

The item sits in `gen_hitl_review_queue` with `status = "pending"`.
Use the `HITLReviewQueueRepository` to manage the review workflow:

```python
from repositories import HITLReviewQueueRepository
from repositories.db_session import get_async_db_session

async with get_async_db_session() as session:
    repo = HITLReviewQueueRepository(session)

    # Fetch all pending items, highest priority first
    queue = await repo.get_pending_by_priority()

    # Assign to a reviewer
    item = await repo.assign_reviewer(id=queue[0].id, reviewer_id=42)

    # Record decision
    item = await repo.complete_review(
        id=item.id,
        status="approved",          # or "rejected" or "edited"
        notes="Minor wording tweak applied.",
        edited_question=None,       # pass new text if status="edited"
        edited_mark_scheme=None,
    )
```

### Failed

An unrecoverable error occurred (e.g. repeated JSON parse failures, marks validation error). The error is logged to `gen_pipeline_errors` and to MLflow.

```python
if result.status == "failed":
    print(result.error)   # exception message
```

---

## Fetching approved questions for students

```python
from repositories import ApprovedQuestionRepository
from repositories.db_session import get_async_db_session

async with get_async_db_session() as session:
    repo = ApprovedQuestionRepository(session)

    questions = await repo.get_for_student_query(
        board="AQA",
        subject="Physics",
        tier="Higher",
        topic="Forces",
        limit=10,
    )
    # Returns only published=True, retired=False rows
```

---

## Updating performance analytics

After students attempt a question, write back the performance data:

```python
async with get_async_db_session() as session:
    repo = ApprovedQuestionRepository(session)

    await repo.update_performance_stats(
        id=question_id,
        times_attempted=143,
        avg_score=61.4,         # mean % score across attempts
        discrimination_index=0.42,
    )
```

---

## SLA monitoring for the HITL queue

```python
async with get_async_db_session() as session:
    repo = HITLReviewQueueRepository(session)
    breaches = await repo.get_sla_breaches()

    for item in breaches:
        print(f"Item {item.id} breached SLA at {item.sla_breach_at}")
        # trigger escalation / notification here
```

---

## Running individual agents

Each agent can be called independently for testing or custom pipelines:

```python
from generative_agents import TopicIntelligenceAgent, QuestionArchitectAgent

# Agent 1 — produce a brief
agent1 = TopicIntelligenceAgent()
brief = await agent1.run(
    board="AQA", subject="Physics", tier="Higher", qualification_level="a_level"
)

# Agent 2 — design scaffold from brief
agent2 = QuestionArchitectAgent()
scaffold = await agent2.run(brief)
```

---

## MLflow tracking

Every pipeline run is automatically logged. To view results:

```bash
mlflow ui --host 0.0.0.0 --port 5000
```

Navigate to the `question_generation_pipeline` experiment. Each row is one orchestrator call. Expand a run to see nested agent calls, LLM prompt/response artifacts, and QA score metrics.

Useful filters in the MLflow UI:

| Tag / Metric | Filter | Meaning |
|---|---|---|
| `final_status` | `= approved` | Auto-passed questions |
| `final_status` | `= hitl_queued` | Items awaiting human review |
| `human_review_required` | `= 1` | Same as `hitl_queued` |
| `final_qa_score` | `< 70` | Low-quality attempts |
| `pipeline_failed` | `= 1` | Error runs |

---

## Database setup

### First-time setup

```bash
# 1. Install asyncpg for the async session
pip install asyncpg

# 2. Run the Alembic migration (creates all gen_* tables)
alembic -c alembic/alembic.ini upgrade head
```

### Connection

The pipeline uses the same PostgreSQL connection as the rest of the edtech app (`DATABASE_URL` in `src/utils/config.py`).
The async repository layer auto-converts the URL to use `asyncpg`.

### Required PostgreSQL extensions

The originality check in Agent 5 uses `pg_trgm` for similarity search against the approved question bank. The Alembic migration runs `CREATE EXTENSION IF NOT EXISTS pg_trgm` automatically.

---

## Troubleshooting

**`JSONDecodeError` in agent logs**
Claude returned malformed JSON. Each agent has one automatic retry with a stricter prompt suffix. If it fails twice, the pipeline writes the error to `gen_pipeline_errors` and returns `status="failed"`. Check `result.error` and the MLflow artifact for the raw LLM response.

**Marks validation error**
Agent 3 or Agent 4 produced a mark total that diverged from the scaffold by more than ±1 (writer) or produced a part with ≤ 0 marks after correction (architect). Review the MLflow `question_scaffold.json` artifact to check the target mark allocation.

**All questions routing to HITL**
The QA rubric threshold may be misconfigured. Check `gen_qa_rubric` for the `board` + `tier` combination in use — the `pass_threshold` defaults to 85.

**`asyncpg` not installed**
The repository layer requires `asyncpg`. The agents themselves use the sync session from `src.database.session` and do not require it. Install with `pip install asyncpg`.
