from src.utils.review_semantics import build_resolveddata, derive_display_status


def test_build_resolveddata_includes_action_and_note():
    payload = build_resolveddata(action="approve", resolution_outcome="approved", resolution_note="looks good")
    assert payload["action"] == "approve"
    assert payload["resolution_outcome"] == "approved"
    assert payload["resolution_note"] == "looks good"
    assert "updated_utc" in payload


def test_derive_display_status_handles_escalated():
    status = derive_display_status("pending", {"action": "escalate"})
    assert status == "escalated"


def test_derive_display_status_prefers_resolution_outcome():
    assert derive_display_status("resolved", {"resolution_outcome": "approved"}) == "approved"
    assert derive_display_status("resolved", {"resolution_outcome": "edited"}) == "edited"
    assert derive_display_status("rejected", {"resolution_outcome": "rejected"}) == "rejected"
