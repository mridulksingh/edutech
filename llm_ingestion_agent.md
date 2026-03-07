# `pdf_llm_ingestion_agent.py` Step-by-Step

This document explains how `src/utils/pdf_llm_ingestion_agent.py` works from CLI start to database writes.

## 1. Bootstrapping and imports
1. Loads standard libs, `requests`, `dotenv`, and `pydantic`.
2. Adds project root to `sys.path` so script-mode execution can still import `src.*` modules.
3. Imports DB manager/session/models, domain types, metadata extractor, feedback framework client, and logger.

## 2. Output schemas used for validation
The agent defines strict Pydantic models for LLM output:
1. `ExamOutputModel`: exam metadata fields.
2. `ImageRefModel` and `TableRefModel`: pointers to extracted assets.
3. `QuestionOutputModel`: one normalized question with text/marks/pages/tags/images/tables.
4. `ReviewItemModel`: issues that should become HITL records.
5. `ChunkOutputModel`: per-chunk result containing `questions` + `review_items`.

These models are the first guardrail before any DB write.

## 3. Pre-write validation rules
`_validate_extracted_questions(...)` checks the combined question list for:
1. Duplicate `(question_number, sub_question_number)` keys.
2. Repeated top-level question numbers.
3. Non-monotonic top-level order (backward jumps).
4. Large missing-number gaps in top-level sequence.

It returns:
- `errors`: hard issues.
- `warnings`: soft issues.
- counts for extracted/top-level questions.

## 4. Salvage mode when validation still fails
`_sanitize_questions_for_write(...)` is a fallback that drops:
1. Rows with missing `question_number`.
2. Duplicate `(question_number, sub_question_number)` rows.

This lets ingestion continue instead of hard-failing.

## 5. LLM client behavior
`LLMClient` supports `openai` and `gemini`:
1. `extract_exam(...)`: asks LLM for exam metadata JSON.
2. `extract_chunk_raw(...)`: asks LLM for chunk JSON (`questions`, `review_items`) with strict instructions:
   - no duplicate question keys
   - do not treat MCQ options A/B/C/D as questions
   - use only provided image/table refs
3. Provider-specific HTTP calls:
   - OpenAI: `/v1/chat/completions` with `response_format=json_object`.
   - Gemini: `generateContent` with `responseMimeType=application/json`.

## 6. Input loading and page bundling
For each run in `run_summary.json`, `ingest_run(...)` does:
1. Load three JSON files:
   - `question_json`
   - `images_json`
   - `tables_json`
2. Build unified page bundles using `_build_page_bundle(...)`:
   - page text
   - images per page
   - tables per page
3. Read `pdf` path and first page text for metadata extraction.

## 7. Metadata extraction and merge
1. `ExamMetadataExtractor` parses metadata from filename + first-page text (deterministic parsing).
2. LLM extracts metadata from filename + first-page text.
3. `_merge_exam_metadata(...)` merges both, preferring LLM field when present, otherwise filename-derived value.

## 8. Chunk extraction loop
Inside `ingest_run(...)`, `_extract_once(...)`:
1. Splits pages by `chunk_size` via `_chunk_pages(...)`.
2. Sends each chunk to LLM.
3. Validates raw output with `ChunkOutputModel.model_validate(...)`.
4. On chunk validation failure:
   - creates fallback review item (`validation_error`)
   - continues processing remaining chunks.
5. Optionally logs chunk-level feedback to feedback framework.
6. Merges all chunk questions and reviews into two flat lists.

## 9. Retry with stricter rules
After first extraction:
1. Run `_validate_extracted_questions(...)`.
2. If errors and retries remain:
   - send feedback record (`schema_fail`) to framework
   - re-run extraction with strict `extra_rules` containing prior validation errors
   - optionally switch to `fallback_model`
3. Re-validate results.

## 10. Final fallback (non-blocking)
If validation errors still remain after retries:
1. Emit feedback (`schema_fail`, salvage mode).
2. Apply `_sanitize_questions_for_write(...)`.
3. Add a synthetic review item `precheck_salvage_applied` with dropped-row details.
4. Re-run validation for reporting.

Important: this path intentionally does **not** stop ingestion.

## 11. Build image/table lookup maps
Before writing questions:
1. `image_map[(page_number, image_index)] -> image_path`
2. `table_map[(page_number, table_index)] -> table_rows`

These are used to attach only valid referenced assets to each saved question.

## 12. Dry-run behavior
If `--dry-run` is set, returns summary only:
- pdf
- merged exam metadata
- extracted question count
- review count
- precheck result
- `dry_run: true`

No DB writes happen in this mode.

## 13. Database write transaction
If not dry-run, `ingest_run(...)` opens session and atomic transaction:
1. `get_or_create_exam(...)` using merged metadata.
2. For each extracted question:
   - normalize question number via `_normalize_question_number(...)`
   - save question via `db.save_question(...)`
   - link image refs using `db.save_question_image(...)`
   - link table refs using `db.save_question_table(...)`
3. Auto-create HITL review rows for:
   - missing question number
   - very short question text (`< 20 chars`)
4. Persist all LLM-generated `review_items` as HITL rows.
5. Return run result payload (exam id, counts, precheck, dry_run=false).
6. Optionally send final `eval_result` feedback to framework.

## 14. CLI entrypoint (`main`)
`main()` performs orchestration:
1. `load_dotenv()`.
2. Parse CLI args:
   - `--run-summary`
   - `--provider` (`openai|gemini`)
   - `--model`
   - `--chunk-size`
   - `--dry-run`
   - `--fallback-model`
   - `--max-precheck-retries`
3. Pick default model if omitted:
   - OpenAI: `gpt-4o-mini`
   - Gemini: `gemini-1.5-flash`
4. Resolve API key (`OPENAI_API_KEY` or `GEMINI_API_KEY/GOOGLE_API_KEY`).
5. Initialize DB (`init_db()`).
6. Read `run_summary.json`, iterate each run, and for each:
   - create feedback-framework run id
   - call `ingest_run(...)`
   - mark framework run status completed/failed
7. Print JSON of all run results.

## 15. Error handling model
1. Chunk-level schema errors do not stop the run; they are converted into review items.
2. Pre-write numbering/sequence errors trigger retry and then salvage mode.
3. Fatal exception in a run:
   - logs framework `error` feedback
   - marks run failed in framework
   - re-raises exception.

## 16. Practical flow summary
1. Read extraction artifacts.
2. Ask LLM for metadata + chunked questions.
3. Validate and retry when numbering quality is poor.
4. Salvage if still inconsistent.
5. Write exam/questions/images/tables/reviews in one transaction.
6. Emit telemetry/feedback events to external feedback framework.
