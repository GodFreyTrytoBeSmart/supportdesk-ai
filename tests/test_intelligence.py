"""Transport-level provider tests; these never call a real model service."""

import json
from dataclasses import replace

import httpx
import pytest

from app.config import Settings
from app.intelligence import Intelligence, rule_classify
from app.knowledge import KnowledgeBase
from app.models import Intent
from app.privacy import redact_sensitive


def provider(handler, **overrides):
    settings = replace(
        Settings(),
        llm_provider="openai_compatible",
        llm_base_url="http://model.test/v1",
        llm_model="configured-test-model",
        llm_api_key="server-only-key",
        **overrides,
    )
    return Intelligence(
        settings, client=httpx.Client(transport=httpx.MockTransport(handler)), sleeper=lambda _: None
    )


def completion(content):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def valid_classification(intent="BILLING_HISTORY", confidence=0.94, requires_authentication=True):
    return json.dumps(
        {"intent": intent, "confidence": confidence, "requires_authentication": requires_authentication}
    )


def test_mock_does_not_need_a_model_or_key():
    result = Intelligence(Settings()).classify("What is my subscription status?")
    assert result.classification.intent == Intent.SUBSCRIPTION_STATUS
    assert result.classification.requires_authentication is True
    assert result.source == "mock"


@pytest.mark.parametrize(
    "message",
    [
        "I want a refund",
        "Cancel and refund my subscription",
        "A suspicious charge appeared",
        "You charged me twice",
        "I don't recognize that payment",
        "I never authorized that charge",
        "There is a charge I do not recognize",
        "I was billed twice",
        "I want to dispute a charge",
    ],
)
def test_financial_policy_override_never_calls_model(message):
    def unexpected(_):
        pytest.fail("Financial policy override must happen before the model")

    result = provider(unexpected).classify(message)
    assert result.classification.intent == Intent.REFUND_REQUEST
    assert result.source == "policy_override"


@pytest.mark.parametrize(
    "message",
    [
        "Show my subscription status and billing history",
        "Які мої підписки та фінансові дані?",
        "Show my receipts and cancel my subscription",
        "When does my plan renew and show transactions?",
    ],
)
def test_multi_intent_requires_clarification_before_model(message):
    def unexpected(_):
        pytest.fail("Ambiguous private requests must not reach the model")

    result = provider(unexpected).classify(message)
    assert result.classification.intent == Intent.UNKNOWN
    assert result.source == "policy_override"


def test_model_auth_flag_cannot_disable_authentication():
    result = provider(lambda _: completion(valid_classification(requires_authentication=False))).classify(
        "Show payments"
    )
    assert result.classification.requires_authentication is True
    assert result.source == "llm"


def test_model_auth_flag_cannot_make_public_instruction_private():
    result = provider(lambda _: completion(valid_classification("CANCEL_SUBSCRIPTION"))).classify(
        "How can I cancel?"
    )
    assert result.classification.requires_authentication is False


@pytest.mark.parametrize(
    "content,reason",
    [
        ("not JSON", "invalid_model_json"),
        ('```json\n{"intent":"UNKNOWN"}\n```', "invalid_model_json"),
        (
            '{"intent":"UNSUPPORTED","confidence":0.9,"requires_authentication":true}',
            "invalid_classification_schema",
        ),
        (
            '{"intent":"BILLING_HISTORY","confidence":1.5,"requires_authentication":true}',
            "invalid_classification_schema",
        ),
        (
            '{"intent":"BILLING_HISTORY","confidence":"0.9","requires_authentication":true}',
            "invalid_classification_schema",
        ),
        (
            '{"intent":"BILLING_HISTORY","confidence":true,"requires_authentication":true}',
            "invalid_classification_schema",
        ),
        (
            '{"intent":"BILLING_HISTORY","confidence":0.9,"requires_authentication":"false"}',
            "invalid_classification_schema",
        ),
        (
            '{"intent":"BILLING_HISTORY","confidence":0.9,"requires_authentication":true,"user_id":"blair"}',
            "invalid_classification_schema",
        ),
        ('["BILLING_HISTORY"]', "invalid_classification_schema"),
        (valid_classification(confidence=0.3), "low_confidence"),
    ],
)
def test_invalid_or_uncertain_model_output_falls_back_without_retry(content, reason):
    calls = []

    def handler(request):
        calls.append(request)
        return completion(content)

    result = provider(handler).classify("Show my transactions")
    assert result.classification.intent == Intent.BILLING_HISTORY
    assert result.source == "mock_fallback"
    assert result.fallback_reason == reason
    assert len(calls) == 1


def test_timeout_has_bounded_retries_and_safe_fallback():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("Secret provider response must not be reflected", request=request)

    result = provider(handler, llm_max_attempts=2).classify("Show my transactions")
    assert len(calls) == 2
    assert result.fallback_reason == "model_timeout"
    assert result.classification.intent == Intent.BILLING_HISTORY


@pytest.mark.parametrize("status", [429, 500, 503])
def test_retryable_status_then_success(status):
    calls, sleeps = [], []

    def handler(request):
        calls.append(request)
        return (
            httpx.Response(status, json={"error": "upstream"})
            if len(calls) == 1
            else completion(valid_classification())
        )

    intelligence = provider(handler)
    intelligence.sleeper = sleeps.append
    result = intelligence.classify("Show my transactions")
    assert result.source == "llm"
    assert len(calls) == 2
    assert sleeps == [0.2]


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_nonretryable_status_including_unsupported_json_mode(status):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={"error": "json_object unsupported"})

    result = provider(handler).classify("Show my transactions")
    assert result.source == "mock_fallback"
    assert result.fallback_reason == "model_http_error"
    assert len(calls) == 1


@pytest.mark.parametrize(
    "envelope", [{"choices": []}, {"choices": [{"message": {"content": None}}]}, {"error": "bad shape"}]
)
def test_invalid_provider_envelope(envelope):
    result = provider(lambda _: httpx.Response(200, json=envelope)).classify("Show my transactions")
    assert result.fallback_reason == "invalid_provider_response"


def test_transport_connection_failure_is_bounded():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ConnectError("model is down", request=request)

    result = provider(handler).classify("Show my transactions")
    assert result.fallback_reason == "model_unavailable"
    assert len(calls) == 2


def test_request_is_real_chat_completions_json_and_redacts_user_secrets():
    seen = []

    def handler(request):
        seen.append(request)
        return completion(valid_classification())

    provider(handler).classify(
        "Show payments: alice@example.test 4242 4242 4242 4242 Bearer private-token api_key=private-key"
    )
    request = seen[0]
    payload = json.loads(request.content)
    assert str(request.url) == "http://model.test/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer server-only-key"
    assert payload["response_format"] == {"type": "json_object"}
    assert payload["model"] == "configured-test-model"
    assert "tools" not in payload
    context = payload["messages"][1]["content"]
    for secret in ("alice@example.test", "4242", "private-token", "private-key", "server-only-key"):
        assert secret not in context


def test_redaction_is_best_effort_and_handles_common_secret_forms():
    text = redact_sensitive(
        "a@example.com 4242424242424242 sk-proj-abcdefgh12345 password=hunter2 access_token=abc"
    )
    assert "example.com" not in text and "4242" not in text and "hunter2" not in text
    assert "abcdefgh" not in text and "=abc" not in text


def test_public_answer_is_built_from_existing_articles():
    article = KnowledgeBase().get("privacy")
    intelligence = provider(lambda _: completion('{"article_ids":["privacy"]}'))
    answer, sources, fallback = intelligence.public_answer(
        "What is your privacy policy?", [KnowledgeBase().get("account_access"), article]
    )
    assert sources == [article]
    assert answer == f"{article.title}: {article.content}"
    assert fallback is None


@pytest.mark.parametrize(
    "content,reason",
    [
        ('{"article_ids":["invented_refund_guarantee"]}', "unsupported_article_id"),
        ('{"article_ids":["privacy","privacy"]}', "unsupported_article_id"),
        ('{"article_ids":["privacy"],"answer":"Refunds are guaranteed"}', "invalid_article_selection"),
        ('{"article_ids":["a","b","c","d"]}', "invalid_article_selection"),
        ('{"article_ids":[123]}', "invalid_article_selection"),
        ("not json", "invalid_model_json"),
    ],
)
def test_untrusted_public_answer_never_adds_policy_text(content, reason):
    article = KnowledgeBase().get("privacy")
    answer, sources, fallback = provider(lambda _: completion(content)).public_answer("Privacy?", [article])
    assert answer == f"{article.title}: {article.content}"
    assert fallback == reason
    assert "guarantee" not in answer


def test_missing_evidence_does_not_call_model():
    def unexpected(_):
        pytest.fail("Do not request a policy answer without evidence")

    answer, sources, fallback = provider(unexpected).public_answer("What is the weather?", [])
    assert sources == []
    assert "do not have" in answer
    assert fallback is None


def test_retrieval_is_bounded_specific_and_can_abstain():
    knowledge = KnowledgeBase()
    assert knowledge.search("cancel via Google Play")[0].id == "cancel_google_play"
    assert knowledge.search("What is your privacy policy?")[0].id == "privacy"
    assert knowledge.search("zebras quantum mechanics") == []
    assert knowledge.search("cancel", limit=0) == []
    assert len(knowledge.search("cancel", limit=2)) == 2
    assert knowledge.get("not_an_article") is None


def test_unknown_rules_and_public_cancellation():
    assert rule_classify("Hello").intent == Intent.GENERAL_CHAT
    result = rule_classify("Cancel my subscription")
    assert result.intent == Intent.CANCEL_SUBSCRIPTION
    assert result.requires_authentication is False


@pytest.mark.parametrize(
    "message,intent",
    [
        ("Could I see everything I was billed in March?", Intent.BILLING_HISTORY),
        ("Please stop future deductions from my account", Intent.CANCEL_SUBSCRIPTION),
        ("What if I was billed twice?", Intent.REFUND_REQUEST),
        ("What are tax deductions?", Intent.GENERAL_CHAT),
        ("How do I disable auto-renewal?", Intent.CANCEL_SUBSCRIPTION),
    ],
)
def test_billing_and_renewal_paraphrases(message, intent):
    assert rule_classify(message).intent == intent


def test_freezing_finds_reviewed_troubleshooting_article():
    assert KnowledgeBase().search("Screen keeps freezing")[0].id == "troubleshooting"


@pytest.mark.parametrize(
    "message,expected",
    [
        ("How do I disable automatic renewal?", Intent.CANCEL_SUBSCRIPTION),
        ("The app keeps crashing", Intent.TECHNICAL_ISSUE),
    ],
)
def test_account_lookup_cannot_replace_clear_help_request(message, expected):
    intelligence = provider(lambda _: completion(valid_classification("SUBSCRIPTION_STATUS")))
    result = intelligence.classify(message)
    assert result.classification.intent == expected
    assert result.source == "policy_override"


def test_ukrainian_provider_contract_and_server_auth():
    def handle(request):
        payload = json.loads(request.content)
        system, user = payload["messages"]
        assert "Ukrainian" in system["content"]
        assert user["content"] == "Коли я востаннє платив?"
        assert request.headers["Authorization"] == "Bearer server-only-key"
        return completion(valid_classification(requires_authentication=False))

    result = provider(handle).classify("Коли я востаннє платив?")
    assert result.source == "llm"
    assert result.classification.requires_authentication is True


def test_compact_router_contract_derives_auth_from_intent():
    answer = provider(lambda _: completion('{"intent":"BILLING_HISTORY","confidence":0.87}')).classify(
        "Коли я востаннє платив?"
    )
    assert answer.source == "llm"
    assert answer.classification.requires_authentication


def test_selector_can_abstain_when_candidates_do_not_answer():
    candidates = [KnowledgeBase().get("privacy"), KnowledgeBase().get("billing_questions")]
    message, found, reason = provider(lambda _: completion('{"article_ids":[]}')).public_answer(
        "Can you deliver this by Tuesday?", candidates
    )
    assert found == [] and reason is None
    assert "do not have" in message


def test_selector_sends_readable_ukrainian_and_only_public_evidence():
    seen = []
    kb = KnowledgeBase(language="uk")

    def handle(request):
        seen.append(json.loads(request.content)["messages"][1]["content"])
        return completion('{"article_ids":["account_access"]}')

    provider(handle).public_answer(
        "Забув пароль. Мій email alice@example.test", [kb.get("account_access"), kb.get("privacy")]
    )
    assert "Забув пароль" in seen[0] and "alice@example.test" not in seen[0]
    assert set(json.loads(seen[0])["articles"][0]) == {"id", "title", "content"}


def test_incomplete_provider_response_is_not_accepted_as_final():
    def handle(request):
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": valid_classification("REFUND_REQUEST")},
                    }
                ]
            },
        )

    result = provider(handle).classify("Show my receipts")
    assert result.source == "mock_fallback"
    assert result.classification.intent == Intent.BILLING_HISTORY


@pytest.mark.parametrize(
    "message,expected",
    [
        ("401 Unauthorized error when I sign in", Intent.TECHNICAL_ISSUE),
        ("I don't need a refund. Show my receipts.", Intent.BILLING_HISTORY),
        ("Повернення коштів мені не потрібне. Покажи мої платежі.", Intent.BILLING_HISTORY),
    ],
)
def test_model_cannot_turn_clear_nonfinancial_request_into_refund(message, expected):
    result = provider(lambda _: completion(valid_classification("REFUND_REQUEST"))).classify(message)
    assert result.classification.intent == expected
    assert result.source == "policy_override"


@pytest.mark.parametrize(
    "origin,uses_proxy",
    [
        ("http://localhost:8081/v1", False),
        ("http://127.0.0.1:8081/v1", False),
        ("http://[::1]:8081/v1", False),
        ("https://model.test/v1", True),
    ],
)
def test_loopback_model_calls_use_direct_transport(monkeypatch, origin, uses_proxy):
    original = httpx.Client

    def client(**kwargs):
        assert kwargs["trust_env"] is uses_proxy
        return original(
            transport=httpx.MockTransport(lambda _: completion(valid_classification())),
            **{**kwargs, "trust_env": False},
        )

    monkeypatch.setattr(httpx, "Client", client)
    config = replace(Settings(), llm_provider="openai_compatible", llm_model="test", llm_base_url=origin)
    assert Intelligence(config).classify("Show payments").source == "llm"


def test_unavailable_proxy_transport_uses_rules(monkeypatch):
    def missing_transport(**kwargs):
        raise ImportError("optional transport is unavailable")

    monkeypatch.setattr(httpx, "Client", missing_transport)
    config = replace(Settings(), llm_provider="openai_compatible", llm_model="test")
    result = Intelligence(config).classify("Show my transactions")
    assert (result.classification.intent, result.fallback_reason) == (
        Intent.BILLING_HISTORY,
        "model_transport_configuration",
    )


@pytest.mark.parametrize(
    "message,suggestion,expected",
    [
        ("Коли я востаннє платила?", "REFUND_REQUEST", Intent.BILLING_HISTORY),
        ("List my receipts for March", "REFUND_REQUEST", Intent.BILLING_HISTORY),
        ("Застосунок зависає під час запуску", "CANCEL_SUBSCRIPTION", Intent.TECHNICAL_ISSUE),
        ("Які персональні дані зберігає сервіс?", "TECHNICAL_ISSUE", Intent.GENERAL_FAQ),
        ("Reverse my payment please", "BILLING_HISTORY", Intent.REFUND_REQUEST),
    ],
)
def test_clear_request_survives_wrong_live_model_route(message, suggestion, expected):
    result = provider(lambda _: completion(valid_classification(suggestion))).classify(message)
    assert result.classification.intent == expected
    assert result.source == "policy_override"


@pytest.mark.parametrize(
    "message,expected",
    [
        ("I don't need a refund.", Intent.UNKNOWN),
        ("Я не хочу повернення коштів.", Intent.UNKNOWN),
        ("What is your policy on refunds?", Intent.GENERAL_FAQ),
        ("I don't need a refund, but this charge was unauthorized.", Intent.REFUND_REQUEST),
        ("I'd like it refunded under the refund policy.", Intent.REFUND_REQUEST),
        ("I never authorized this login. The app shows an error.", Intent.TECHNICAL_ISSUE),
    ],
)
def test_declined_refunds_and_disputes_have_distinct_meanings(message, expected):
    result = provider(lambda _: completion(valid_classification("REFUND_REQUEST"))).classify(message)
    assert result.classification.intent == expected


def test_chat_prediction_cannot_replace_recognized_billing():
    model = provider(lambda _: completion(valid_classification("GENERAL_CHAT")))
    result = model.classify("Покажи мої платежі")
    assert result.classification.intent == Intent.BILLING_HISTORY
    assert result.classification.requires_authentication


@pytest.mark.parametrize("message", ["How do rainbows work?", "Help me write a poem"])
def test_ordinary_questions_do_not_trigger_service_faq(message):
    assert rule_classify(message).intent == Intent.GENERAL_CHAT
