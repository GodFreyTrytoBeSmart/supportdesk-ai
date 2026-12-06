"""Coursework regression: exact diagnostic phrases and simulated Gemini transport."""

import json
from dataclasses import replace
from uuid import uuid4

import httpx
import pytest

from app.intelligence import Intelligence

CASES = [
    (
        "alex",
        "Де побачити суми попередніх оплат?",
        "BILLING_HISTORY",
        "authenticated_account_lookup",
        "get_my_transactions",
    ),
    (
        "blair",
        "Як відмовитися від автоматичного поновлення?",
        "CANCEL_SUBSCRIPTION",
        "cancellation_guidance",
        "get_my_subscription + get_help_articles",
    ),
]


def post_chat(client, message, headers):
    response = client.post("/chat", json={"message": message, "event_id": str(uuid4())}, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("persona,message,intent,route,tool", CASES)
@pytest.mark.parametrize("provider", ["mock", "gemini_503"])
def test_exact_course_diagnostic(
    client, app, settings, login, persona, message, intent, route, tool, provider
):
    headers = login(persona)
    before = client.get("/me/subscription", headers=headers).json()
    calls = []

    def unavailable(request):
        calls.append(request)
        return httpx.Response(503)

    if provider == "gemini_503":
        config = replace(
            settings,
            llm_provider="openai_compatible",
            llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            llm_model="gemini-3.1-flash-lite",
            llm_api_key="test-only",
            llm_max_attempts=1,
        )
        with httpx.Client(transport=httpx.MockTransport(unavailable)) as transport:
            app.state.intelligence = Intelligence(config, client=transport)
            answer = post_chat(client, message, headers)
        assert calls
        assert answer["debug"]["fallback_reason"] == "model_server_error"
    else:
        answer = post_chat(client, message, headers)
    assert answer["intent"] == intent
    assert answer["debug"]["routing_decision"] == route
    assert answer["debug"]["selected_tool"] == tool
    assert answer["case_status"] == "answered"
    assert answer["ticket"] is None
    assert client.get("/me/subscription", headers=headers).json() == before
    if intent == "BILLING_HISTORY":
        assert "tx_alex_001" in json.dumps(answer)
        assert "tx_blair_" not in json.dumps(answer)
    else:
        assert "cancel_app_store" in {s["id"] for s in answer["sources"]}


@pytest.mark.parametrize(
    "status,expected", [(401, "model_http_error"), (429, "model_rate_limited"), (503, "model_server_error")]
)
def test_gemini_endpoint_errors(settings, status, expected):
    config = replace(
        settings,
        llm_provider="openai_compatible",
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        llm_model="gemini-3.1-flash-lite",
        llm_api_key="test-only",
        llm_max_attempts=1,
    )
    calls = []

    def handler(request):
        calls.append(request)
        assert str(request.url) == config.llm_base_url + "/chat/completions"
        assert request.headers["authorization"] == "Bearer test-only"
        payload = json.loads(request.content)
        assert payload["model"] == config.llm_model
        assert payload["response_format"] == {"type": "json_object"}
        return httpx.Response(status)

    with httpx.Client(transport=httpx.MockTransport(handler)) as transport:
        result = Intelligence(config, client=transport).classify("Де побачити суми попередніх оплат?")
    assert len(calls) == 1
    assert result.source == "mock_fallback"
    assert result.fallback_reason == expected
    assert result.classification.intent.value == "BILLING_HISTORY"
