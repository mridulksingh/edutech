from __future__ import annotations

import json
import os
from typing import Any, Optional

import requests
from dotenv import load_dotenv

from src.utils.logger import get_logger

logger = get_logger(__name__)


class FeedbackFrameworkClient:
    def __init__(self) -> None:
        load_dotenv()
        self.base_url = os.getenv("FEEDBACK_FRAMEWORK_API_URL", "http://localhost:8000").rstrip("/")
        self.project_id = (os.getenv("FEEDBACK_FRAMEWORK_PROJECT_ID") or "").strip()
        self.agent_id_qp = (os.getenv("FEEDBACK_FRAMEWORK_AGENT_ID_QP") or "").strip()
        self.agent_id_ms = (os.getenv("FEEDBACK_FRAMEWORK_AGENT_ID_MS") or "").strip()
        self.agent_id_taxonomy = (os.getenv("FEEDBACK_FRAMEWORK_AGENT_ID_TAXONOMY") or "").strip()
        self.timeout = float(os.getenv("FEEDBACK_FRAMEWORK_TIMEOUT", "12"))
        self.enabled = bool(self.project_id)

    def _post(self, path: str, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
        try:
            resp = requests.post(f"{self.base_url}{path}", json=payload, timeout=self.timeout)
            if resp.status_code in (200, 201, 202):
                return resp.json() if resp.content else {}
            logger.warning("Feedback framework POST failed", extra={"path": path, "status": resp.status_code, "body": resp.text[:500]})
            return None
        except Exception as exc:
            logger.warning("Feedback framework POST exception", extra={"path": path, "error": str(exc)})
            return None

    def _patch(self, path: str, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
        try:
            resp = requests.patch(f"{self.base_url}{path}", json=payload, timeout=self.timeout)
            if resp.status_code in (200, 201, 202):
                return resp.json() if resp.content else {}
            logger.warning("Feedback framework PATCH failed", extra={"path": path, "status": resp.status_code, "body": resp.text[:500]})
            return None
        except Exception as exc:
            logger.warning("Feedback framework PATCH exception", extra={"path": path, "error": str(exc)})
            return None

    @staticmethod
    def _to_snapshot(value: Any) -> str:
        try:
            return json.dumps(value, ensure_ascii=True)[:2000]
        except Exception:
            return str(value)[:2000]

    def get_agent_id(self, doc_type: str) -> str:
        if doc_type in {"question_taxonomy_enrichment", "taxonomy"}:
            return self.agent_id_taxonomy or self.agent_id_qp or self.agent_id_ms
        if doc_type == "mark_scheme":
            return self.agent_id_ms or self.agent_id_qp
        return self.agent_id_qp or self.agent_id_ms

    def create_run(self, run_id: str, agent_id: str) -> None:
        if not self.enabled or not agent_id:
            return
        self._post(
            "/runs",
            {
                "run_id": run_id,
                "project_id": self.project_id,
                "agent_ids": [agent_id],
                "status": "running",
            },
        )

    def update_run_status(self, run_id: str, status: str) -> None:
        if not self.enabled:
            return
        self._patch(f"/runs/{run_id}/status", {"status": status})

    def create_feedback(
        self,
        *,
        agent_id: str,
        run_id: str,
        feedback_type: str,
        input_snapshot: Any,
        output_snapshot: Any,
        comment: str | None = None,
        expected_output: Any = None,
        eval_scores: dict[str, float] | None = None,
        resolved: bool = False,
        rating: int | None = None,
    ) -> None:
        if not self.enabled or not agent_id:
            return
        payload = {
            "project_id": self.project_id,
            "agent_id": agent_id,
            "run_id": run_id,
            "prompt_version_id": None,
            "feedback_type": feedback_type,
            "rating": rating,
            "comment": comment,
            "input_snapshot": self._to_snapshot(input_snapshot),
            "output_snapshot": self._to_snapshot(output_snapshot),
            "expected_output": self._to_snapshot(expected_output) if expected_output is not None else None,
            "eval_scores": eval_scores,
            "langfuse_trace_url": None,
            "resolved": resolved,
        }
        self._post("/feedback", payload)
