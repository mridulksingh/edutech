# Ingestion Pilot Drill

Safe drill for one downloaded QP + MS pair. Do not start with the broad
`pipeline_runner` command unless the catalog and state file have been narrowed
to exactly one paper.

## Recommended Pilot

Use the already-downloaded Edexcel A-Level Physics 2017 Paper 1 pair:

- QP: `downloads\Edexcel\Physics\A-Level\2017\9PH0_01_que_20170615.pdf`
- MS: `downloads\Edexcel\Physics\A-Level\2017\9PH0_01_msc_20170816.pdf`

Extraction only, no LLM and no database writes:

```powershell
venv\Scripts\python.exe -m src.utils.pdf_question_extraction_agent `
  downloads\Edexcel\Physics\A-Level\2017\9PH0_01_que_20170615.pdf `
  --output-root outputs\pilot_pdf_question_extraction

venv\Scripts\python.exe -m src.utils.pdf_markscheme_extraction_agent `
  downloads\Edexcel\Physics\A-Level\2017\9PH0_01_msc_20170816.pdf `
  --output-root outputs\pilot_pdf_markscheme_extraction
```

LLM pilot with no database writes:

```powershell
venv\Scripts\python.exe -m src.utils.pdf_llm_ingestion_agent `
  --run-summary outputs\pilot_pdf_question_extraction\run_summary.json `
  --provider openai `
  --model gpt-4o-mini `
  --question-text-format auto `
  --chunk-size 5 `
  --dry-run

venv\Scripts\python.exe -m src.utils.pdf_markscheme_llm_ingestion_agent `
  --run-summary outputs\pilot_pdf_markscheme_extraction\run_summary.json `
  --provider openai `
  --model gpt-4o-mini `
  --chunk-size 5 `
  --dry-run
```

Write pilot after dry-run output looks sane:

```powershell
venv\Scripts\python.exe -m src.utils.pdf_llm_ingestion_agent `
  --run-summary outputs\pilot_pdf_question_extraction\run_summary.json `
  --provider openai `
  --model gpt-4o-mini `
  --question-text-format auto `
  --chunk-size 5

venv\Scripts\python.exe -m src.utils.pdf_markscheme_llm_ingestion_agent `
  --run-summary outputs\pilot_pdf_markscheme_extraction\run_summary.json `
  --provider openai `
  --model gpt-4o-mini `
  --chunk-size 5
```

## Why Not Broad Pipeline First

`pipeline_runner` is good for the staged batch route, but the CLI filters by
board, subject, level, and year only. It has no paper-level limit. It also runs
taxonomy enrichment after QP ingestion; that enrichment operates over all
currently unenriched questions in the database, not just the pilot paper.

For a true `pipeline_runner` pilot, create a temporary catalog containing only
one target QP/MS pair and use a temporary state file:

```powershell
venv\Scripts\python.exe -m src.pipeline.pipeline_runner `
  --catalog scratch\pilot_catalog_edexcel_physics_2017_p1.json `
  --state-file scratch\pipeline_state_pilot_edexcel_physics_2017_p1.json `
  --downloads-dir downloads `
  --qp-output-root outputs\pilot_pdf_question_extraction `
  --ms-output-root outputs\pilot_pdf_markscheme_extraction `
  --boards Edexcel `
  --subjects Physics `
  --levels A-Level `
  --years 2017 `
  --provider openai `
  --model gpt-4o-mini `
  --workers 1 `
  --chunk-size 5 `
  --ingestion-timeout 1800
```

Do not point this at the full `catalog.json` for a pilot.

## State And Resume

`pipeline_state.json` stores one paper entry keyed by QP URL. Each entry has
stage records for `qp_download`, `qp_extraction`, `qp_ingestion`,
`ms_download`, `ms_extraction`, `ms_ingestion`, and `taxonomy`.

Statuses treated as complete are `done`, `skipped`, and `not_found`. A failed
stage is retried on the next matching run because only done-equivalent statuses
are skipped.

Reset options exposed by the runner:

```powershell
venv\Scripts\python.exe -m src.pipeline.pipeline_runner --status
venv\Scripts\python.exe -m src.pipeline.pipeline_runner --reset-not-found --status
venv\Scripts\python.exe -m src.pipeline.pipeline_runner --reset-years 2024 --status
```

`--reset-years` clears all stage entries for matching years, so use a temporary
state file for pilots and be careful with the production state file.

## Verification

After extraction:

```powershell
Get-ChildItem outputs\pilot_pdf_question_extraction\9PH0_01_que_20170615
Get-ChildItem outputs\pilot_pdf_markscheme_extraction\9PH0_01_msc_20170816
```

Expected QP files:

- `questions_pagewise.json`
- `images_relevant.json`
- `tables_relevant.json`

Expected MS files:

- `markscheme_pagewise.json`
- `images_pagewise.json`
- `tables_pagewise.json`

After LLM dry-run, check stdout for:

- QP: `questions_extracted`, `coverage_metrics`, `reviews_created`,
  `dry_run: true`
- MS: `known_question_references`, `answers_extracted`,
  `mark_schemes_extracted`, `reviews_created`, `dry_run: true`

After write pilot, verify the DB using a small read-only query:

```powershell
venv\Scripts\python.exe -c "from src.database.session import get_session; from src.database.models import Exam,Question,Answer,MarkingScheme,HITLReview; from sqlalchemy import func; s=get_session().__enter__(); e=s.query(Exam).filter(Exam.examboard=='Edexcel', Exam.subject=='Physics', Exam.examyear==2017, Exam.papernumber=='1').order_by(Exam.examid.desc()).first(); print('exam', e.examid if e else None); print('questions', s.query(func.count(Question.questionid)).filter(Question.examid==e.examid).scalar() if e else 0); print('answers', s.query(func.count(Answer.answerid)).join(Question).filter(Question.examid==e.examid).scalar() if e else 0); print('mark_schemes', s.query(func.count(MarkingScheme.markingschemeid)).join(Question).filter(Question.examid==e.examid).scalar() if e else 0); print('hitl', s.query(func.count(HITLReview.reviewid)).filter(HITLReview.examid==e.examid).scalar() if e else 0)"
```

## Risks

- LLM cost: QP ingestion calls metadata extraction plus one call per page chunk,
  plus possible retries and classification fallback. MS ingestion does the same
  for mark-scheme chunks.
- Database writes: QP ingestion creates/updates exams and questions; MS
  ingestion creates answers, marking schemes, placeholders, and HITL reviews.
- Duplicate behavior: exams/questions/answers/images/tables/marking schemes
  are mostly idempotent by lookup/update, but HITL reviews can accumulate.
- Missing environment: `OPENAI_API_KEY` or `GEMINI_API_KEY`/`GOOGLE_API_KEY`
  is required. The configured database is PostgreSQL on localhost.
- Runtime: keep `--workers 1`; large papers can take many minutes. The runner
  default per-paper ingestion timeout is 1800 seconds.
- Feedback framework: if configured but unavailable, ingestion logs warnings
  and continues.

## Staged Sequence

1. Pilot: run the per-paper extraction commands, then LLM ingestion with
   `--dry-run`, then the write commands for one QP+MS pair.
2. Subject batch: use `pipeline_runner` with a narrow subject/year window and
   `--workers 1`; prefer a temporary state file until counts look right.
3. Full MVP: run the full catalog scope only after the pilot and subject batch
   have clean extraction outputs, acceptable HITL counts, and verified DB rows.
