from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional


def build_resolveddata(*, action: str, resolution_outcome: Optional[str], resolution_note: Optional[str]) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "action": action,
        "updated_utc": datetime.utcnow().isoformat(),
        "resolution_note": resolution_note,
    }
    if resolution_outcome is not None:
        payload["resolution_outcome"] = resolution_outcome
    return payload


def derive_display_status(status: str, resolveddata: Optional[Dict[str, Any]]) -> str:
    resolveddata = resolveddata or {}
    action = resolveddata.get("action")
    outcome = resolveddata.get("resolution_outcome")

    if status == "pending" and action == "escalate":
        return "escalated"
    if outcome == "edited":
        return "edited"
    if outcome == "approved":
        return "approved"
    if outcome == "rejected" or status == "rejected":
        return "rejected"
    return "pending" if status == "pending" else status
