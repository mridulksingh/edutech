# Exam Paper Download & Ingestion Pipeline

Automates the end-to-end process of downloading UK exam papers from board
websites, extracting questions and mark schemes, and ingesting them into
the PostgreSQL database.

---

## Overview

```
catalog.json
    |
    v
url_resolver.py  -->  downloader.py  -->  downloads/
                                               |
                                               v
                              pdf_question_extraction_agent
                              pdf_markscheme_extraction_agent
                                               |
                                               v
                              pdf_llm_ingestion_agent
                              pdf_markscheme_llm_ingestion_agent
                                               |
                                               v
                              question_taxonomy_enrichment_agent
                                               |
                                               v
                                        PostgreSQL DB
```

Every paper is tracked through 7 stages in `pipeline_state.json`.
Re-running the pipeline after a failure or interruption skips any stage
already marked done — nothing is processed twice.

---

## Prerequisites

### 1. Python dependencies

```bash
pip install requests beautifulsoup4 lxml
```

The following are already used by the project and must also be present:

```
sqlalchemy  pydantic  python-dotenv  fitz(PyMuPDF)  pdfplumber
openai      google-generativeai  streamlit  mlflow
```

### 2. Environment variables

Create a `.env` file at the project root (or set in your shell):

```env
# Required: LLM provider key
OPENAI_API_KEY=sk-...
# or
GOOGLE_API_KEY=...

# Optional: override database URL (defaults to config.py value)
# DATABASE_URL=postgresql://user:pass@host:5432/dbname

# Optional: feedback framework integration
# FEEDBACK_FRAMEWORK_API_URL=...
# FEEDBACK_FRAMEWORK_PROJECT_ID=...
```

### 3. Database

The database must be running and the schema must exist.
Run this once if you have not already:

```bash
python -c "from src.database.session import init_db; init_db()"
```

---

## Quick Start

All commands are run from the **project root** (`c:\Users\pverm\repos\edtech`).

### See what would be downloaded (no side effects)

```bash
python -m src.pipeline.pipeline_runner \
  --boards AQA \
  --subjects Physics \
  --levels A-Level \
  --years 2022 2023 2024 \
  --dry-run
```

### Download PDFs only (no LLM processing)

```bash
python -m src.pipeline.pipeline_runner \
  --boards AQA \
  --subjects Physics \
  --levels A-Level \
  --years 2022 2023 2024 \
  --download-only
```

### Full pipeline (download + extract + ingest + taxonomy)

```bash
python -m src.pipeline.pipeline_runner \
  --boards AQA \
  --subjects Physics Chemistry \
  --levels A-Level GCSE \
  --years 2022 2023 2024
```

### Check pipeline progress at any time

```bash
python -m src.pipeline.pipeline_runner --status
```

Output:
```
--------------------------------------------------
  Pipeline state -- 42 papers tracked
--------------------------------------------------
  qp_download             42 done
  qp_extraction           42 done
  qp_ingestion            38 done
  ms_download             35 done
  ms_extraction           35 done
  ms_ingestion            32 done
  taxonomy                38 done
--------------------------------------------------
```

### Resume after an interruption

Just re-run the same command. Completed stages are skipped automatically:

```bash
python -m src.pipeline.pipeline_runner \
  --boards AQA \
  --subjects Physics \
  --levels A-Level
```
# Clear all not_found entries and re-download everything that was missing
python -m src.pipeline.pipeline_runner \
  --boards AQA \
  --subjects Physics \
  --levels A-Level \
  --years 2022 2023 2024 \
  --reset-not-found \
  --download-only


---

## All Options

```
--boards          One or more: AQA  Edexcel  OCR  WJEC
                  (default: AQA)

--subjects        Filter by subject name, e.g.:
                    Physics  Chemistry  Biology  Mathematics
                    "English Language"  History  Geography
                    Economics  Psychology  "Computer Science"
                  Omit to process all subjects in catalog.json

--levels          Filter by level, e.g.:
                    A-Level  AS-Level  GCSE
                  Omit to process all levels

--years           Filter by exam year, e.g.:  2019 2022 2023 2024
                  Omit to process all sessions listed in catalog.json

--provider        LLM provider for ingestion agents
                    openai (default)  |  gemini

--model           Override LLM model name.
                  Leave blank to use each agent's own default:
                    openai  → gpt-4o-mini
                    gemini  → gemini-2.5-flash-lite

--workers         Parallel paper-processing threads (default: 3)
                  Each thread handles one paper through all stages.
                  Downloads are sequential (rate limiting).

--rate-delay      Seconds between HTTP download requests (default: 1.2)
                  Increase if a board returns 429 errors.

--skip-ms         Do not download or ingest mark schemes.
                  Useful for a first pass, or if MS PDFs are unavailable.

--dry-run         Resolve URLs and print them. No downloads, no processing.

--download-only   Download PDFs but do not run any agent processing.

--status          Print the current pipeline_state.json summary and exit.

--catalog         Path to catalog.json (default: catalog.json)

--state-file      Path to pipeline state file (default: pipeline_state.json)

--downloads-dir   Root folder for downloaded PDFs (default: downloads/)

--qp-output-root  Root folder for QP extraction outputs
                  (default: outputs/pdf_question_extraction)

--ms-output-root  Root folder for MS extraction outputs
                  (default: outputs/pdf_markscheme_extraction)
```

---

## Adding Subjects or Sessions

Edit `catalog.json` at the project root.

### Add a new AQA subject

```json
"Sociology": {
  "A-Level": [
    {"spec_code": "7192/1", "paper": "1"},
    {"spec_code": "7192/2", "paper": "2"},
    {"spec_code": "7192/3", "paper": "3"}
  ]
}
```

Spec codes are on the AQA website under each subject's past papers page.
The URL is built as:
`filestore.aqa.org.uk/sample-papers-and-mark-schemes/{year}/{month}/AQA-{code_nodash}-QP-{MON}{yy}.PDF`

### Add a new exam session

```json
"sessions": [
  {"year": 2025, "month": "june"},
  ...
]
```

### Add an Edexcel subject

Add an entry under `boards.Edexcel.aggregator_urls`:

```json
"Biology": {
  "A-Level": "https://revisionscience.com/.../edexcel-a-level-biology-past-papers"
}
```

---

## Output Structure

```
downloads/
  AQA/
    Physics/
      A-Level/
        2024/  AQA-74081-QP-JUN24.PDF
               AQA-74081-MS-JUN24.PDF
        2023/  ...
      GCSE-Higher/
        2023/  AQA-84631H-QP-JUN23.PDF
    Chemistry/
      ...

outputs/
  pdf_question_extraction/
    AQA-74081-QP-JUN22/
      questions_pagewise.json
      images_relevant.json
      tables_relevant.json
      _pipeline_run_summary.json    <- written by pipeline, used for ingestion
  pdf_markscheme_extraction/
    AQA-74081-MS-JUN22/
      markscheme_pagewise.json
      images_pagewise.json
      tables_pagewise.json

pipeline_state.json    <- stage tracking for every paper
```

---

## Pipeline Stages

Each paper tracked in `pipeline_state.json` passes through these stages:

| Stage | What happens |
|---|---|
| `qp_download` | PDF downloaded from board CDN, validated, saved to `downloads/` |
| `qp_extraction` | Text, images, tables extracted from PDF to `outputs/pdf_question_extraction/` |
| `qp_ingestion` | LLM reads extracted content, writes questions to `questions` table |
| `ms_download` | Mark scheme PDF downloaded (same process as QP) |
| `ms_extraction` | Text/tables extracted from MS PDF |
| `ms_ingestion` | LLM reads MS, writes answers + marking schemes to DB |
| `taxonomy` | Categories, subcategories, tags populated on all new questions |

Each stage records one of these statuses:

| Status | Meaning |
|---|---|
| `done` | Completed successfully |
| `skipped` | Was already on disk / already done from a prior run |
| `not_found` | HTTP 404 — paper does not exist for this session (normal, not an error) |
| `failed` | An error occurred (error message stored in state for diagnosis) |

---

## Inspecting Failures

Open `pipeline_state.json` and look for `"status": "failed"` entries:

```json
"https://filestore.aqa.org.uk/.../AQA-74081-QP-JUN22.PDF": {
  "stages": {
    "qp_ingestion": {
      "status": "failed",
      "ts": "2024-06-01T10:23:45Z",
      "error": "LLM call failed: rate limit exceeded"
    }
  }
}
```

To retry only failed papers, simply re-run the same pipeline command.
Only stages with status `done`, `skipped`, or `not_found` are skipped.
`failed` stages are retried.

---

## Example Workflows

### Ingest all AQA sciences for the last three years

```bash
python -m src.pipeline.pipeline_runner \
  --boards AQA \
  --subjects Physics Chemistry Biology \
  --levels A-Level GCSE \
  --years 2022 2023 2024 \
  --provider openai \
  --workers  
```

### Download everything first, then process later

```bash
# Step 1: Download all AQA maths papers
python -m src.pipeline.pipeline_runner \
  --boards AQA --subjects Mathematics --download-only

# Step 2: Run agents when ready
python -m src.pipeline.pipeline_runner \
  --boards AQA --subjects Mathematics
```

### Questions only, skip mark schemes

```bash
python -m src.pipeline.pipeline_runner \
  --boards AQA \
  --subjects Physics \
  --levels A-Level \
  --skip-ms
```

### Use Gemini instead of OpenAI

```bash
python -m src.pipeline.pipeline_runner \
  --boards AQA \
  --subjects Chemistry \
  --provider gemini \
  --model gemini-2.5-flash
```

---

## File Reference

| File | Purpose |
|---|---|
| `catalog.json` | Board/subject/spec-code registry — edit to add new content |
| `pipeline_state.json` | Auto-generated; tracks every paper through every stage |
| `src/pipeline/url_resolver.py` | Builds AQA URLs; scrapes Edexcel/OCR aggregators |
| `src/pipeline/downloader.py` | HTTP download with retry, rate limiting, hash dedup |
| `src/pipeline/pipeline_state.py` | Thread-safe state manager |
| `src/pipeline/pipeline_runner.py` | Main orchestrator (entry point) |
