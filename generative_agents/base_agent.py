"""
Abstract base class for all generative agents.

Provides:
- Structured logging via src.utils.logger
- MLflow run lifecycle helpers (start run, log LLM calls as artifacts)
- Error context enrichment

Every subclass must implement `run()`.
"""
from __future__ import annotations

import abc
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import mlflow
from dotenv import load_dotenv

# Ensure project root is on sys.path when running as a script.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

load_dotenv()

from src.utils.logger import get_logger

MLFLOW_TRACKING_URI: str = os.getenv("MLFLOW_TRACKING_URI", "http://localhost:5000")
MLFLOW_EXPERIMENT_NAME: str = os.getenv("MLFLOW_EXPERIMENT_NAME", "Edtech")

mlflow.set_tracking_uri(MLFLOW_TRACKING_URI)
mlflow.set_experiment(MLFLOW_EXPERIMENT_NAME)


class BaseAgent(abc.ABC):
    """
    Abstract async agent.

    Subclasses set the class-level ``AGENT_NAME`` and implement ``run()``.
    """

    AGENT_NAME: str = "base_agent"

    def __init__(self) -> None:
        self._log = get_logger(f"agent.{self.AGENT_NAME}")

    # ------------------------------------------------------------------
    # Abstract interface
    # ------------------------------------------------------------------

    @abc.abstractmethod
    async def run(self, *args: Any, **kwargs: Any) -> Any:
        """Execute the agent. Must be overridden by subclasses."""
        ...

    # ------------------------------------------------------------------
    # MLflow helpers
    # ------------------------------------------------------------------

    def _log_llm_call(
        self,
        run: mlflow.ActiveRun,
        prompt: str,
        response: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        extra_params: Optional[Dict[str, Any]] = None,
    ) -> None:
        """
        Log an LLM call to the active MLflow run.

        Writes the full prompt/response as a JSON artifact under ``llm_calls/``
        and records token counts as metrics.
        """
        mlflow.log_param("model", model)
        mlflow.log_metrics(
            {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": input_tokens + output_tokens,
            }
        )

        if extra_params:
            for key, value in extra_params.items():
                mlflow.log_param(key, str(value)[:250])

        artifact_payload = json.dumps(
            {
                "agent": self.AGENT_NAME,
                "model": model,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "prompt": prompt,
                "response": response,
            },
            ensure_ascii=False,
            indent=2,
        )

        # Write to a named temp file so MLflow can ingest it as an artifact.
        run_id_short = run.info.run_id[:8]
        with tempfile.NamedTemporaryFile(
            mode="w",
            suffix=".json",
            prefix=f"llm_call_{self.AGENT_NAME}_{run_id_short}_",
            delete=False,
            encoding="utf-8",
        ) as tmp:
            tmp.write(artifact_payload)
            tmp_path = tmp.name

        mlflow.log_artifact(tmp_path, artifact_path="llm_calls")
        Path(tmp_path).unlink(missing_ok=True)
