# End-to-End Agent Usage (EdTech)

This document shows how to run the full pipeline:

1. PDF extraction (question papers + mark schemes)
2. LLM ingestion to database
3. HITL review (Streamlit-first)
4. Optional integration with the Agent Feedback Framework

All commands below are for PowerShell from repo root:
`C:\Users\pverm\repos\edtech`

---

## 1) Prerequisites

- Python venv exists at `venv\`
- PostgreSQL is running
- `.env` contains DB + API keys

Minimum `.env` keys used by ingestion:

```env
OPENAI_API_KEY=...
GOOGLE_API_KEY=...            # if using Gemini
DATABASE_URL=postgresql://trainingagentdb:...@localhost:5432/trainingdb
```

Optional feedback-framework integration keys:

```env
FEEDBACK_FRAMEWORK_API_URL=http://localhost:8000
FEEDBACK_FRAMEWORK_PROJECT_ID=<uuid>
FEEDBACK_FRAMEWORK_AGENT_ID_QP=<uuid>
FEEDBACK_FRAMEWORK_AGENT_ID_MS=<uuid>
FEEDBACK_FRAMEWORK_TIMEOUT=12
```

---

## 2) Question Paper Flow

### 2.1 Extract page-wise question data

```powershell
venv\Scripts\python.exe -m src.utils.pdf_question_extraction_agent `
  "C:\Users\pverm\repos\edtech\AQA_Physics\2022\74081\AQA-74081-QP-JUN22.PDF" `
  "C:\Users\pverm\repos\edtech\Edexcel_Maths2022\01a-1ma1-1f-may-2022-examination-paper-pdf.pdf" `
  --output-root outputs\pdf_question_extraction
```

Outputs:
- `outputs\pdf_question_extraction\run_summary.json`
- per-PDF:
  - `questions_pagewise.json`
  - `images_relevant.json`
  - `tables_relevant.json`

### 2.2 Ingest into DB with LLM

```powershell
venv\Scripts\python.exe -m src.utils.pdf_llm_ingestion_agent `
  --run-summary outputs\pdf_question_extraction\run_summary.json `
  --provider openai `
  --model gpt-4o-mini
```

Dry-run option:

```powershell
venv\Scripts\python.exe -m src.utils.pdf_llm_ingestion_agent `
  --run-summary outputs\pdf_question_extraction\run_summary.json `
  --provider openai `
  --dry-run
```

---

## 3) Mark Scheme Flow

### 3.1 Extract page-wise mark scheme data

```powershell
venv\Scripts\python.exe -m src.utils.pdf_markscheme_extraction_agent `
  "C:\Users\pverm\repos\edtech\Edexcel_Maths2022\01c-1ma1-1f-may-2022-mark-scheme-pdf.pdf" `
  "C:\Users\pverm\repos\edtech\AQA_Physics\2022\74081\AQA-74081-MS-JUN22.PDF" `
  --output-root outputs\pdf_markscheme_extraction
```

Outputs:
- `outputs\pdf_markscheme_extraction\run_summary.json`
- per-PDF:
  - `markscheme_pagewise.json`
  - `images_pagewise.json`
  - `tables_pagewise.json`

### 3.2 Ingest answers + marking schemes into DB

```powershell
venv\Scripts\python.exe -m src.utils.pdf_markscheme_llm_ingestion_agent `
  --run-summary outputs\pdf_markscheme_extraction\run_summary.json `
  --provider openai `
  --model gpt-4o-mini `
  --chunk-size 1
```

---

## 4) HITL Review UI (Streamlit)

Run:

```powershell
venv\Scripts\streamlit.exe run src\ui\hitl_review_ui.py
```

Features in current UI:
- Exam filtering
- Separate document-type filtering (question paper vs mark scheme)
- Question/subquestion grouped review
- Editable question + answer text (instant DB save from UI actions)
- Mark scheme visibility
- Image keep/remove decisions
- Table keep/edit/remove using interactive table grid (not JSON)
- Manual HITL submission for every question (even when no prior HITL row exists)
- HITL status updates and feedback logging
- Open original PDF path for cross-check
- Project/agent-wide feedback events pushed to Agent Feedback Framework (when env vars are set)

---

## 5) Optional Review API (for integrations)

### 5.1 Run backend API

```powershell
venv\Scripts\python.exe -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000 --reload
```

Health:
- `GET http://127.0.0.1:8000/api/health`

Use this only if another client/tool needs REST access. The default review workflow is Streamlit.

---

## 6) Optional: Agent Feedback Framework Loop

If feedback-framework env vars are set, both ingestion agents auto-publish:

- run lifecycle (`/runs`)
- chunk-level feedback (`auto_eval`, `schema_fail`)
- final run summary feedback (`eval_result`)
- error feedback on failures (`error`)

This enables downstream evaluation/proposal workflows in the framework.

---

## 7) Taxonomy Enrichment Agent (Category/Subcategory/Tags)

After question ingestion, enrich question taxonomy directly in DB:

```powershell
venv\Scripts\python.exe -m src.utils.question_taxonomy_enrichment_agent `
  --provider openai `
  --model gpt-4o-mini `
  --only-empty
```

Single exam:

```powershell
venv\Scripts\python.exe -m src.utils.question_taxonomy_enrichment_agent `
  --exam-id 28 `
  --provider openai `
  --only-empty
```

Dry run:

```powershell
venv\Scripts\python.exe -m src.utils.question_taxonomy_enrichment_agent `
  --exam-id 28 `
  --dry-run
```

Notes:
- Writes `category`, `subcategory`, and `tags` on `questions`.
- Creates `HITLReview` rows (`reviewtype=taxonomy_review`) for low-confidence or failed classifications.
- Emits feedback events to Agent Feedback Framework when framework env vars are configured.

---

## 8) Recommended Run Sequence

1. Extract question papers
2. Ingest question papers
3. Extract mark schemes
4. Ingest mark schemes
5. Enrich taxonomy (category/subcategory/tags)
6. Review in Streamlit and add HITL feedback
7. Re-run ingestion after prompt/parser updates

---

## 9) Troubleshooting

- `ModuleNotFoundError: src`
  - Run commands from repo root.

- DB permission errors
  - Ensure DB user can read/write all required tables.

- LLM timeout
  - Lower `--chunk-size` (e.g., `1`).

- Bad structure extraction (e.g., MCQ options treated as questions)
  - Use HITL to flag errors and feed the feedback loop.
- Enable feedback framework integration and edtech evaluators.

---

## 10) Clear EdTech DB Tables (CLI)

Data-only clear (schema preserved), with explicit confirmation:

```powershell
venv\Scripts\python.exe -m src.utils.clear_edtech_db --yes
```

Keep `exams` table rows but clear dependent tables:

```powershell
venv\Scripts\python.exe -m src.utils.clear_edtech_db --yes --keep-exams
```
