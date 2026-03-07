import importlib
import json
import sys
import types

import pytest


class _DummyResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _load_module():
    if "mlflow" not in sys.modules:
        sys.modules["mlflow"] = types.SimpleNamespace(
            set_tracking_uri=lambda *args, **kwargs: None,
            set_experiment=lambda *args, **kwargs: None,
            autolog=lambda *args, **kwargs: None,
        )
    return importlib.import_module("src.utils.pdf_llm_ingestion_agent")


@pytest.mark.parametrize(
    "provider,model,override_model",
    [
        ("openai", "gpt-4o-mini", "gpt-4.1-mini"),
        ("gemini", "gemini-2.5-flash-lite", "gemini-2.5-flash"),
    ],
)
def test_llm_client_extract_exam_both_providers(monkeypatch, provider, model, override_model):
    mod = _load_module()
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        if provider == "openai":
            return _DummyResponse(
                {
                    "choices": [
                        {
                            "message": {
                                "content": '{"exam_board":"AQA","subject":"Physics","exam_year":2022}'
                            }
                        }
                    ]
                }
            )
        return _DummyResponse(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": '{"exam_board":"OCR","subject":"Biology","exam_year":2021}'
                                }
                            ]
                        }
                    }
                ]
            }
        )

    monkeypatch.setattr(mod.requests, "post", fake_post)

    client = mod.LLMClient(provider=provider, model=model, api_key="test-key")
    out = client._ask_json("prompt", {"k": "v"}, model_override=override_model)

    assert calls, "requests.post should be called exactly once"
    call = calls[0]
    assert call["timeout"] == 120

    if provider == "openai":
        assert call["url"] == "https://api.openai.com/v1/chat/completions"
        assert call["headers"]["Authorization"] == "Bearer test-key"
        assert call["json"]["model"] == override_model
        assert call["json"]["response_format"] == {"type": "json_object"}
        assert json.loads(call["json"]["messages"][1]["content"]) == {"k": "v"}
        assert out == {"exam_board": "AQA", "subject": "Physics", "exam_year": 2022}
    else:
        assert call["url"].startswith(
            f"https://generativelanguage.googleapis.com/v1beta/models/{override_model}:generateContent"
        )
        assert "key=test-key" in call["url"]
        assert call["json"]["generationConfig"]["responseMimeType"] == "application/json"
        parts = call["json"]["contents"][0]["parts"]
        assert json.loads(parts[1]["text"]) == {"k": "v"}
        assert out == {"exam_board": "OCR", "subject": "Biology", "exam_year": 2021}
