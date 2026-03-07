import importlib
import json
import os
import sys
import types
from pathlib import Path

import dotenv
import pytest
import requests

dotenv.load_dotenv()


def _load_module():
    if "mlflow" not in sys.modules:
        sys.modules["mlflow"] = types.SimpleNamespace(
            set_tracking_uri=lambda *args, **kwargs: None,
            set_experiment=lambda *args, **kwargs: None,
            autolog=lambda *args, **kwargs: None,
        )
    return importlib.import_module("src.utils.pdf_llm_ingestion_agent")


def _load_real_run():
    run_summary = Path("outputs/pdf_question_extraction/run_summary.json")
    if not run_summary.exists():
        pytest.skip(f"Missing run summary: {run_summary}")
    summary = json.loads(run_summary.read_text(encoding="utf-8"))
    runs = summary.get("runs", [])
    if not runs:
        pytest.skip("No runs in run_summary.json")

    # Prefer the requested AQA sample run when present.
    for run in runs:
        if "AQA-74081-QP-JUN22" in str(run.get("question_json", "")):
            return run
    return runs[0]


@pytest.mark.integration
@pytest.mark.live_llm
@pytest.mark.parametrize(
    "provider,default_model,key_env,model_env",
    [
        ("openai", "gpt-4o-mini", "OPENAI_API_KEY", "OPENAI_REL_MODEL"),
        ("gemini", "gemini-2.5-flash-lite", "GEMINI_API_KEY", "GEMINI_REL_MODEL"),
    ],
)
def test_e2e_ingest_run_live(provider, default_model, key_env, model_env):
    if os.getenv("RUN_LIVE_LLM_TESTS", "").strip() != "1":
        pytest.skip("Set RUN_LIVE_LLM_TESTS=1 to run live provider integration tests")

    api_key = os.getenv(key_env, "").strip()
    if not api_key and provider == "gemini":
        api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not api_key:
        pytest.skip(f"Missing API key env: {key_env}")

    mod = _load_module()
    run = _load_real_run()
    model = os.getenv(model_env, "").strip() or default_model
    llm = mod.LLMClient(provider=provider, model=model, api_key=api_key)

    try:
        result = mod.ingest_run(
            run=run,
            llm=llm,
            chunk_size=3,
            dry_run=True,
            ff_client=None,
            ff_agent_id="",
            ff_run_id="",
            max_precheck_retries=0,
            fallback_model="",
            question_text_format="latex",
        )
    except requests.HTTPError as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        if provider == "gemini" and code in (401, 403):
            pytest.skip(f"Gemini key/project not authorized for model {model}: HTTP {code}")
        raise
    except Exception as exc:
        # Common Gemini SDK/endpoint model-access errors should not fail CI smoke runs.
        if provider == "gemini" and exc.__class__.__name__ in ("NotFound", "PermissionDenied", "Unauthenticated"):
            pytest.skip(f"Gemini model access issue for '{model}': {exc.__class__.__name__}")
        raise

    assert result["dry_run"] is True
    assert result["questions_extracted"] > 0
    assert "coverage_metrics" in result
    assert "precheck" in result
    assert "llm_classify_fallback_count" in result
    assert "skipped_blank_pages" in result
    assert "media_link_reviews" in result

    coverage = float(result["coverage_metrics"].get("question_coverage_ratio", 0.0))
    assert 0.0 <= coverage <= 1.0
    assert result["coverage_metrics"].get("expected_questions_count", 0) >= result["coverage_metrics"].get(
        "extracted_top_level_count", 0
    )
