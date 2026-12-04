"""User-visible isolation, delivery, and safe retry checks without real networking."""

import io
import json
from pathlib import Path
from urllib.error import HTTPError, URLError

from streamlit.testing.v1 import AppTest

UI = Path(__file__).resolve().parents[1] / "ui" / "streamlit_app.py"


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


class DemoApi:
    def __init__(self):
        self.tokens = {}
        self.calls = []
        self.fail_chat_once = False
        self.unavailable = False
        self.expired = False

    def __call__(self, request, timeout):
        if self.unavailable:
            raise URLError("connection refused")
        path = request.full_url.split("8000", 1)[-1]
        body = json.loads(request.data) if request.data else None
        token = request.headers.get("Authorization", "").replace("Bearer ", "")
        persona = self.tokens.get(token, "guest")
        self.calls.append((request.method, path, body, persona))
        if path == "/health":
            result = {"status": "ok", "provider": "mock"}
        elif path == "/demo/sessions" and request.method == "POST":
            persona = body["persona"]
            token = f"session-{persona}-{len(self.calls)}"
            self.tokens[token] = persona
            result = {
                "access_token": token,
                "customer": None if persona == "guest" else {"id": persona, "name": persona.title()},
            }
        elif path == "/demo/sessions" and request.method == "DELETE":
            self.tokens.pop(token, None)
            result = {}
        elif self.expired:
            raise HTTPError(request.full_url, 401, "expired", {}, io.BytesIO(b"{}"))
        elif path == "/me/subscription":
            result = {
                "subscription": {
                    "id": f"sub-{persona}",
                    "plan": f"{persona.title()} plan",
                    "status": "active",
                    "channel": "web",
                    "renewal_date": "2026-11-01",
                    "amount_cents": 1299,
                    "currency": "USD",
                }
            }
        elif path == "/me/transactions":
            result = {
                "transactions": [
                    {
                        "id": f"tx_{persona}_001",
                        "created_at": "2026-10-31",
                        "amount_cents": 1499,
                        "currency": "EUR",
                        "status": "paid",
                    }
                ]
            }
        elif path.startswith("/articles?"):
            assert "language=uk" in path
            result = {
                "articles": [
                    {
                        "id": "refund_process",
                        "title": "Умови повернення",
                        "content": "Кожне звернення розглядає оператор.",
                        "source": "Довідка",
                    }
                ]
            }
        elif path == "/me/tickets":
            result = {"tickets": []}
        elif path == "/chat":
            if self.fail_chat_once:
                self.fail_chat_once = False
                raise URLError("lost response")
            result = {
                "response_id": body["event_id"],
                "receipt_token": "receipt-secret",
                "message": f"Help for {persona}: {body['message']}",
                "intent": "GENERAL_FAQ",
                "requires_authentication": False,
                "confidence": 0.9,
                "sources": [],
                "data": {},
                "ticket": None,
                "delivery_status": "generated",
                "case_status": "answered",
                "debug": {
                    "classification_source": "mock",
                    "selected_tool": "get_help_articles",
                    "routing_decision": "public_help",
                    "execution_result": "ok",
                },
            }
        elif path.endswith("/ack"):
            result = {"response_id": path.split("/")[2], "delivery_status": "delivered"}
        else:
            raise AssertionError(f"Unexpected request: {request.method} {path}")
        return FakeResponse(result)


def launch(monkeypatch):
    backend = DemoApi()
    monkeypatch.setattr("urllib.request.urlopen", backend)
    # The review page imports this module; its transport alias survives AppTest runs.
    monkeypatch.setattr("ui.streamlit_app.urlopen", backend)
    monkeypatch.setenv("API_URL", "http://127.0.0.1:8000")
    return AppTest.from_file(str(UI), default_timeout=10).run(), backend


def find_button(app, label):
    return next(button for button in app.button if button.label == label)


def test_guest_and_account_switch_clear_private_chat(monkeypatch):
    app, backend = launch(monkeypatch)
    assert not app.exception
    assert not any(path.startswith("/me/") for _, path, _, _ in backend.calls)
    app.selectbox[0].select("alex").run()
    app.chat_input[0].set_value("Show my account").run()
    assert app.session_state["messages"]
    old_token = app.session_state["session_token"]
    app.selectbox[0].select("blair").run()
    assert not app.exception
    assert app.session_state["messages"] == []
    assert app.session_state["subscription"]["plan"] == "Blair plan"
    assert old_token not in backend.tokens
    assert app.session_state["transaction_id_input"] == ""
    assert not app.session_state["human_request_input"]


def test_customer_selector_stays_consistent_after_review_page_navigation(monkeypatch):
    app, backend = launch(monkeypatch)
    app.selectbox[0].select("alex").run()
    app.chat_input[0].set_value("Show my billing history").run()
    token = app.session_state["session_token"]
    app.switch_page("pages/1_Human_Review.py").run()
    assert not app.exception
    assert "reviewer_key_active" not in app.session_state
    app.switch_page("streamlit_app.py").run()
    assert not app.exception
    assert app.selectbox[0].value == "alex"
    assert app.session_state["session_token"] == token
    assert app.session_state["subscription"]["plan"] == "Alex plan"
    app.selectbox[0].select("guest").run()
    assert app.session_state["messages"] == []
    assert app.session_state["customer"] is None
    assert app.session_state["subscription"] is None
    assert token not in backend.tokens


def test_delivery_requires_explicit_acknowledgement(monkeypatch):
    app, backend = launch(monkeypatch)
    app.chat_input[0].set_value("How do I sign in?").run()
    assert not app.exception
    assert not any(path.endswith("/ack") for _, path, _, _ in backend.calls)
    assert not app.session_state["messages"][0]["delivered"]
    find_button(app, "Підтвердити отримання").click().run()
    assert not app.exception
    assert app.session_state["messages"][0]["delivered"]
    assert sum(path.endswith("/ack") for _, path, _, _ in backend.calls) == 1


def test_transport_failure_retry_reuses_exact_submission(monkeypatch):
    app, backend = launch(monkeypatch)
    backend.fail_chat_once = True
    app.chat_input[0].set_value("I need a refund").run()
    first = [body for _, path, body, _ in backend.calls if path == "/chat"][0]
    find_button(app, "Повторити надсилання").click().run()
    submissions = [body for _, path, body, _ in backend.calls if path == "/chat"]
    assert submissions == [first, first]
    assert len(app.session_state["messages"]) == 1
    assert app.session_state["messages"][0]["response"]
    assert not app.exception


def test_backend_down_is_recoverable_without_traceback(monkeypatch):
    backend = DemoApi()
    backend.unavailable = True
    monkeypatch.setattr("urllib.request.urlopen", backend)
    app = AppTest.from_file(str(UI), default_timeout=10).run()
    assert not app.exception
    assert app.error
    assert find_button(app, "Під’єднатися повторно")
    backend.unavailable = False
    find_button(app, "Під’єднатися повторно").click().run()
    assert not app.exception
    assert app.chat_input


def test_expired_session_clears_account_and_pending_chat(monkeypatch):
    app, backend = launch(monkeypatch)
    app.selectbox[0].select("alex").run()
    backend.expired = True
    app.chat_input[0].set_value("Show my billing history").run()
    assert not app.exception
    assert app.session_state["messages"] == []
    assert app.session_state["customer"] is None
    assert app.session_state["subscription"] is None
    assert app.session_state["session_token"] is None
    assert find_button(app, "Розпочати нову сесію")


def test_reviewer_requires_explicit_key_and_can_lock(monkeypatch):
    backend = DemoApi()
    reviewer_calls = []

    def review_api(request, timeout):
        if request.full_url.endswith("/review/tickets"):
            key = request.headers.get("X-reviewer-key")
            reviewer_calls.append(key)
            if key != "review-secret":
                raise HTTPError(request.full_url, 403, "denied", {}, io.BytesIO(b"{}"))
            return FakeResponse(
                {
                    "tickets": [
                        {
                            "id": "tkt_example",
                            "customer_ref": "usr_alex",
                            "category": "REFUND_REQUEST",
                            "description": "Please review this charge",
                            "status": "open",
                            "transaction_id": "tx_alex_001",
                            "created_at": "2026-10-18",
                            "escalation_reason": "Financial review required",
                        }
                    ]
                }
            )
        return backend(request, timeout)

    monkeypatch.setattr("urllib.request.urlopen", review_api)
    monkeypatch.setattr("ui.streamlit_app.urlopen", review_api)
    monkeypatch.setenv("REVIEWER_API_KEY", "must-not-be-read-by-ui")
    page = UI.parent / "pages" / "1_Human_Review.py"
    app = AppTest.from_file(str(page), default_timeout=10).run()
    assert not app.exception
    assert reviewer_calls == []
    app.text_input[0].set_value("wrong-key")
    find_button(app, "Відкрити чергу").click().run()
    assert app.error
    assert "reviewer_key_active" not in app.session_state
    app.text_input[0].set_value("review-secret")
    find_button(app, "Відкрити чергу").click().run()
    assert not app.exception
    assert len(app.session_state["reviewer_tickets"]) == 1
    assert reviewer_calls[0] == "wrong-key"
    assert all(key == "review-secret" for key in reviewer_calls[1:])
    find_button(app, "Закрити доступ").click().run()
    assert "reviewer_tickets" not in app.session_state
    assert "reviewer_key_active" not in app.session_state


def test_dossier_navigation_tracks_ticket_identity_and_closes_payment(monkeypatch):
    tickets = [
        dict(
            id=f"tkt_{idx}",
            category="REFUND_REQUEST",
            status="open",
            customer_ref="usr_alex",
            transaction_id="tx_alex_001" if idx == 0 else None,
            created_at="2026-12-01",
            escalation_reason="Financial review required",
            description=f"Запит {idx}",
        )
        for idx in range(2)
    ]

    def reviewer_api(method, path, *, reviewer_key):
        assert reviewer_key == "review-key"
        if path == "/review/tickets":
            return {"tickets": tickets.copy()}
        if path == "/review/tickets/tkt_0/subscription":
            return {
                "subscription": dict(plan="Annual", channel="web", status="active", renewal_date="2026-12-31")
            }
        assert path == "/review/tickets/tkt_0/transaction"
        return {
            "transaction": dict(
                id="tx_alex_001", amount_cents=1299, currency="USD", status="paid", created_at="2026-12-01"
            )
        }

    monkeypatch.setattr("ui.streamlit_app.api", reviewer_api)
    app = AppTest.from_file(str(UI.parent / "pages" / "1_Human_Review.py")).run()
    app.text_input[0].set_value("review-key")
    find_button(app, "Відкрити чергу").click().run()
    assert not app.exception
    assert app.session_state["reviewer_selected"] == "tkt_0"
    assert find_button(app, "← Попередня справа").disabled
    find_button(app, "Переглянути операцію →").click().run()
    assert any("12,99 USD" in el.proto.body for el in app.get("html"))
    assert not any(b.label == "Переглянути операцію →" for b in app.button)
    find_button(app, "Згорнути операцію").click().run()
    assert "reviewer_payment" not in app.session_state
    assert not any(b.label == "Згорнути операцію" for b in app.button)
    find_button(app, "Переглянути операцію →").click().run()
    find_button(app, "Переглянути підписку").click().run()
    assert any(
        "Річний тариф" in el.proto.body and "31 грудня 2026" in el.proto.body for el in app.get("html")
    )
    find_button(app, "Наступна справа →").click().run()
    assert "reviewer_subscription" not in app.session_state
    assert app.session_state["reviewer_selected"] == "tkt_1"
    assert "reviewer_transaction_for" not in app.session_state
    assert find_button(app, "Наступна справа →").disabled
    tickets.reverse()
    find_button(app, "Оновити чергу").click().run()
    assert app.session_state["reviewer_selected"] == "tkt_1"
    find_button(app, "← До черги").click().run()
    app.text_input(key="reviewer_search").set_value("невідомий запис").run()
    assert app.info and not any(b.key == "case_tkt_0" for b in app.button)
    app.text_input(key="reviewer_search").set_value("TX_ALEX_001").run()
    assert not any(b.key == "case_tkt_1" for b in app.button)
    app.button(key="case_tkt_0").click().run()
    assert app.session_state["reviewer_selected"] == "tkt_0"
    tickets.clear()
    find_button(app, "Оновити чергу").click().run()
    assert any("Черга порожня" in el.proto.body for el in app.get("html"))
    find_button(app, "Закрити доступ").click().run()
    assert not app.exception
    assert "reviewer_tickets" not in app.session_state


def test_refund_information_and_new_dialog_keep_account(monkeypatch):
    app, backend = launch(monkeypatch)
    app.selectbox[0].select("alex").run()
    token = app.session_state["session_token"]
    app.button(key="quick_refund").click().run()
    assert not app.exception
    assert any("Кожне звернення розглядає оператор" in el.proto.body for el in app.get("html"))
    assert any("14,99 €" in el.proto.body and "31 жовтня 2026" in el.proto.body for el in app.get("html"))
    assert not any(method == "POST" and path in {"/chat", "/tickets"} for method, path, _, _ in backend.calls)
    find_button(app, "Новий діалог").click().run()
    assert not app.exception
    assert app.session_state["session_token"] == token
    assert app.session_state["article"] is None
    assert sum(path.startswith("/articles?") for _, path, _, _ in backend.calls) == 1
    assert sum(path == "/me/transactions" for _, path, _, _ in backend.calls) == 1


def test_composer_checks_attachment_and_handoff_applies_once(monkeypatch):
    app, backend = launch(monkeypatch)
    app.selectbox[0].select("alex").run()
    app.text_input(key="transaction_id_input").set_value("invalid").run()
    assert app.chat_input[0].disabled
    assert not any(path == "/chat" for _, path, _, _ in backend.calls)
    app.text_input(key="transaction_id_input").set_value("tx_alex_001").run()
    app.toggle(key="human_request_input").set_value(True).run()
    app.chat_input[0].set_value("Перевірте мій платіж").run()
    app.chat_input[0].set_value("Дякую").run()
    assert not app.exception
    first, second = [body for _, path, body, _ in backend.calls if path == "/chat"]
    assert first["transaction_id"] == "tx_alex_001" and first["request_human"]
    assert "transaction_id" not in second and not second["request_human"]


def test_theme_survives_page_navigation(monkeypatch):
    app, _ = launch(monkeypatch)
    app.radio(key="theme_inbox").set_value("Темна").run()
    app.switch_page("pages/1_Human_Review.py").run()
    assert app.radio(key="theme_review").value == "Темна"
    app.radio(key="theme_review").set_value("Світла").run()
    app.switch_page("streamlit_app.py").run()
    assert app.radio(key="theme_inbox").value == "Світла"
    assert not app.exception


def test_handoff_selects_returned_case_over_previous_selection(monkeypatch):
    backend = DemoApi()
    tickets = [
        dict(
            id="tkt_old",
            category="REFUND_REQUEST",
            status="open",
            created_at="2026-12-02",
            description="Попередня справа",
        )
    ]

    def transport(request, timeout):
        response = backend(request, timeout)
        if request.full_url.endswith("/chat"):
            ticket = dict(tickets[0], id="tkt_a2625f3b99", description="Нова справа")
            tickets.append(ticket)
            response.payload.update(
                ticket=ticket, message="Звернення " + ticket["id"] + " передано оператору."
            )
        elif request.full_url.endswith("/me/tickets"):
            response.payload["tickets"] = tickets
        return response

    monkeypatch.setenv("API_URL", "http://127.0.0.1:8000")
    monkeypatch.setattr("urllib.request.urlopen", transport)
    app = AppTest.from_file(str(UI)).run()
    app.selectbox(key="persona_choice").select("alex").run()
    assert app.selectbox(key="history_alex").value == "tkt_old"
    app.chat_input[0].set_value("Прошу перевірити платіж").run()
    assert app.selectbox(key="history_alex").value == "tkt_a2625f3b99"
    assert app.session_state["chosen_ticket"] == "tkt_a2625f3b99"
    assert app.success[0].value == "Звернення № A2625F3B передано оператору."
    app.selectbox(key="history_alex").select("tkt_old").run()
    assert app.session_state["chosen_ticket"] == "tkt_old"


def test_conversation_context_stops_at_account_answers_and_is_bounded():
    from ui.streamlit_app import conversation_history

    def event(text, model):
        return {
            "payload": {"message": text},
            "response": {"message": "x" * 500, "debug": {"answer_model": model}},
        }

    events = [event("old", "qwen"), event("account", None), event("recent", "qwen")]
    assert conversation_history(events[:2]) == []
    assert conversation_history(events) == [{"user": "recent", "assistant": "x" * 320}]
    assert [t["user"] for t in conversation_history(events + [event("next", "qwen")])] == ["recent", "next"]
