"""Small customer-facing demo UI; all authorization stays in the API."""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

import streamlit as st

from app.uk import label, money
from ui import editorial as design

API_URL = os.getenv("API_URL", "http://127.0.0.1:8000").rstrip("/")
PERSONAS = {
    "guest": "Гість · публічна довідка",
    "alex": "Алекс · демоакаунт",
    "blair": "Блер · демоакаунт",
    "casey": "Кейсі · демоакаунт",
}
PRIVATE_DEFAULTS = {
    "messages": [],
    "subscription": None,
    "tickets": [],
    "customer": None,
    "account_loaded": False,
    "transaction_id_input": "",
    "human_request_input": False,
}


class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def api(
    method: str,
    path: str,
    payload: dict | None = None,
    *,
    token: str | None = None,
    reviewer_key: str | None = None,
) -> dict:
    """Use a bounded request; mutation retries are explicit and preserve event IDs."""
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if reviewer_key:
        headers["X-Reviewer-Key"] = reviewer_key
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(f"{API_URL}{path}", data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=200) as response:
            raw = response.read()
        result = json.loads(raw) if raw else {}
        if not isinstance(result, dict):
            raise ValueError("Expected an object")
        return result
    except HTTPError as exc:
        if exc.code == 401:
            message = "Термін сесії минув. Розпочніть нову сесію."
        elif exc.code == 403:
            message = "Ці дані недоступні для поточної сесії."
        elif exc.code == 404:
            message = "У цьому акаунті запису не знайдено. Перевірте номер операції."
        elif exc.code == 409:
            message = "Дані змінилися. Надішліть оновлене звернення окремим повідомленням."
        elif exc.code == 422:
            message = "Перевірте текст повідомлення та номер операції."
        elif exc.code == 429:
            message = "Сервіс перевантажений. Зачекайте й натисніть «Повторити»."
        else:
            message = "Не вдалося обробити запит. Можна повторити спробу."
        raise ApiError(message, exc.code) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise ApiError("Сервіс підтримки недоступний. Перевірте запуск сервера та повторіть спробу.") from exc
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        raise ApiError("Не вдалося прочитати відповідь сервера. Повторіть спробу.") from exc


def initialize() -> None:
    defaults = {
        **PRIVATE_DEFAULTS,
        "selected_persona": "guest",
        "session_token": None,
        "pending_revocation": None,
        "session_expired": False,
        "session_notice": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value.copy() if isinstance(value, list) else value
    # Streamlit removes widget state when navigating to a page without that widget.
    # Keep the chosen identity separately so the label still matches the session.
    if "persona_choice" not in st.session_state:
        st.session_state.persona_choice = st.session_state.selected_persona


def clear_private_state() -> None:
    for key, value in PRIVATE_DEFAULTS.items():
        if key in {"transaction_id_input", "human_request_input"}:
            # Deletion also works when expiry is discovered after widgets render.
            st.session_state.pop(key, None)
        else:
            st.session_state[key] = value.copy() if isinstance(value, list) else value
    # Streamlit widget state can retain acknowledgement/retry controls after a switch.
    for key in list(st.session_state):
        if key.startswith(("ack_", "retry_", "debug_", "reviewer_")):
            del st.session_state[key]


def select_persona() -> None:
    """Clear data immediately; do not establish the new account until logout succeeds."""
    st.session_state.selected_persona = st.session_state.persona_choice
    old_token = st.session_state.session_token
    clear_private_state()
    st.session_state.session_token = None
    if old_token:
        st.session_state.pending_revocation = old_token
    st.session_state.session_expired = False
    st.session_state.session_notice = None


def start_session() -> None:
    if st.session_state.pending_revocation:
        try:
            api("DELETE", "/demo/sessions", token=st.session_state.pending_revocation)
        except ApiError as exc:
            if exc.status != 401:  # An expired token already has no authority.
                raise
        st.session_state.pending_revocation = None
    result = api("POST", "/demo/sessions", {"persona": st.session_state.persona_choice})
    token = result.get("access_token")
    if not isinstance(token, str) or not token:
        raise ApiError("Не вдалося відкрити демосесію. Повторіть спробу.")
    st.session_state.session_token = token
    st.session_state.customer = result.get("customer")
    st.session_state.session_expired = False
    st.session_state.session_notice = None


def expire_session() -> None:
    clear_private_state()
    st.session_state.session_token = None
    st.session_state.session_expired = True
    st.session_state.session_notice = "Термін сесії минув. Приватні дані прибрано з екрана."


def load_account() -> None:
    if not st.session_state.customer:
        st.session_state.account_loaded = True
        return
    token = st.session_state.session_token
    subscription = api("GET", "/me/subscription", token=token)
    tickets = api("GET", "/me/tickets", token=token)
    st.session_state.subscription = subscription.get("subscription")
    st.session_state.tickets = tickets.get("tickets", [])
    st.session_state.account_loaded = True


def send_event(event: dict[str, Any]) -> None:
    """Every retry sends exactly the original payload and original event UUID."""
    try:
        result = api("POST", "/chat", event["payload"], token=st.session_state.session_token)
        required = {"response_id", "receipt_token", "message", "intent", "debug"}
        if not required.issubset(result):
            raise ApiError("Сервер повернув неповну відповідь. Повторіть спробу.")
        event["response"] = result
        event["error"] = None
        event["delivered"] = False
        st.session_state.account_loaded = False
    except ApiError as exc:
        if exc.status == 401:
            expire_session()
        else:
            event["error"] = str(exc)


def draw_account() -> None:
    customer = st.session_state.customer
    if not customer:
        design.folder("Картка доступу", [("Профіль", "Гість"), ("Доступ", "Публічна довідка")])
        st.caption("Щоб переглянути підписку або платежі, оберіть демоакаунт.")
        return
    fields = [("Клієнт", customer.get("name", "Демоакаунт"))]
    subscription = st.session_state.subscription
    if subscription:
        fields.extend(
            [
                ("Тариф", label(subscription.get("plan", "Підписка"))),
                ("Статус", label(subscription.get("status", "Статус невідомий"))),
                ("Канал покупки", label(subscription.get("channel", ""))),
            ]
        )
        if subscription.get("amount_cents") is not None:
            fields.append(("Вартість", money(subscription["amount_cents"], subscription.get("currency", ""))))
        if subscription.get("renewal_date"):
            fields.append(("Продовження", subscription["renewal_date"]))
    else:
        fields.append(("Підписка", "Відсутня"))
    design.folder("Картка клієнта", fields)
    if st.button("Оновити дані", use_container_width=True):
        st.session_state.account_loaded = False
        st.rerun()


def draw_tickets() -> None:
    if not st.session_state.customer:
        return
    with st.expander(f"Ваші звернення · {len(st.session_state.tickets)}"):
        if not st.session_state.tickets:
            st.caption("Звернень поки немає. Повернення коштів і спірні платежі розглядає оператор.")
        for ticket in st.session_state.tickets:
            st.html(
                '<article class="ticket-record">'
                + design.case_meta(ticket)
                + f"<h3>{design.text(label(ticket['category']))}</h3>"
                + f"<p>{design.text(ticket['description'])}</p></article>"
            )
            st.caption(f"{ticket['created_at'][:10]} · {ticket['id']}")
            if ticket.get("transaction_id"):
                st.caption(f"Пов’язана операція: {ticket['transaction_id']}")
            if ticket.get("escalation_reason"):
                st.caption(label(ticket["escalation_reason"]))


def draw_event(event: dict[str, Any]) -> None:
    with st.chat_message("user", avatar=":material/person:"):
        st.write(event["payload"]["message"])
    if event.get("error"):
        with st.chat_message("assistant", avatar=":material/forum:"):
            st.warning(event["error"])
            if st.button("Повторити надсилання", key=f"retry_{event['id']}"):
                with st.spinner("Повторно надсилаємо звернення…"):
                    send_event(event)
                st.rerun()
        return
    result = event.get("response")
    if not result:
        return
    with st.chat_message("assistant", avatar=":material/forum:"):
        st.write(result["message"])
        if result.get("ticket"):
            st.success(f"Передано оператору · Звернення {result['ticket']['id']}")
            st.caption("Заявку зареєстровано. Рішення щодо повернення коштів ухвалює оператор.")
        if result.get("sources"):
            st.caption(
                "Джерела: "
                + " · ".join(source.get("title", "Довідкова стаття") for source in result["sources"])
            )
        if event.get("delivered"):
            st.caption("✓ Ви підтвердили отримання відповіді. Статус звернення не змінився.")
        elif st.button(
            "Підтвердити отримання",
            key=f"ack_{event['id']}",
            help="Позначте відповідь як прочитану. Звернення залишиться відкритим.",
        ):
            try:
                ack = api(
                    "POST",
                    f"/responses/{result['response_id']}/ack",
                    {"receipt_token": result["receipt_token"]},
                    token=st.session_state.session_token,
                )
                if ack.get("delivery_status") != "delivered":
                    raise ApiError("Не вдалося підтвердити отримання. Повторіть спробу.")
                event["delivered"] = True
                st.rerun()
            except ApiError as exc:
                if exc.status == 401:
                    expire_session()
                    st.rerun()
                st.warning(str(exc))
        if result.get("debug", {}).get("fallback_reason"):
            st.caption("Під час обробки замість моделі спрацювали резервні правила.")
        with st.expander("Як оброблено звернення"):
            debug = result.get("debug", {})
            st.json(
                {
                    "intent": result.get("intent"),
                    "case_status": result.get("case_status"),
                    "requires_authentication": result.get("requires_authentication"),
                    "confidence_hint": result.get("confidence"),
                    **{
                        key: debug.get(key)
                        for key in (
                            "classification_source",
                            "fallback_reason",
                            "selected_tool",
                            "routing_decision",
                            "execution_result",
                        )
                    },
                }
            )
            st.caption(
                "Оцінка впевненості допомагає обрати маршрут. Ключі доступу та вміст приватних записів тут приховані."
            )


def main() -> None:
    persona = st.session_state.get("selected_persona", "guest")
    identity = PERSONAS.get(persona, PERSONAS["guest"]).split(" ·")[0]
    design.header("inbox", identity[:1], identity)
    initialize()
    with st.container(key="inbox_layout"):
        left, conversation, details = st.columns([1.03, 2.5, 1.45], gap="medium")
    with left.container(key="customer_rail"):
        st.html('<h2 class="rail-title">Кабінет клієнта</h2>')
        st.selectbox(
            "Оберіть акаунт",
            list(PERSONAS),
            format_func=PERSONAS.get,
            key="persona_choice",
            on_change=select_persona,
        )
        st.caption("Навчальний сервіс. Акаунти та платежі демонстраційні.")
        connection = st.empty()
    with conversation:
        design.title("Служба підтримки", "Запитайте про підписку, платіж або роботу сервісу.")
    if st.session_state.session_notice:
        st.warning(st.session_state.session_notice)
    if st.session_state.session_expired:
        if st.button("Розпочати нову сесію"):
            st.session_state.session_expired = False
            st.rerun()
        return

    try:
        health = api("GET", "/health")
        connection.caption(f"Сервер доступний · {health.get('provider', 'configured')}")
        if not st.session_state.session_token:
            start_session()
        if not st.session_state.account_loaded:
            load_account()
    except ApiError as exc:
        if exc.status == 401:
            expire_session()
            st.rerun()
        st.error(str(exc))
        st.code("python scripts/run_demo.py", language="bash")
        st.caption(
            "Запустіть команду з каталогу проєкту. За окремого запуску спочатку увімкніть сервер FastAPI."
        )
        if st.session_state.pending_revocation:
            st.caption(
                "Дані попереднього акаунта прибрано. Перемикання завершиться після закриття попередньої сесії."
            )
        if st.button("Під’єднатися повторно"):
            st.rerun()
        return

    with details:
        draw_account()
        draw_tickets()
    with left:
        st.text_input(
            "Номер операції (за наявності)",
            key="transaction_id_input",
            max_chars=100,
            help="Номер операції можна знайти в історії ваших платежів.",
        )
        st.checkbox("Передати оператору", key="human_request_input")

    message = None
    with conversation:
        if not st.session_state.messages:
            with st.container(key="topics"):
                st.html("<h2>Часті запити</h2>")
                for question in ["Як скасувати підписку?", "Покажи мої платежі", "Як повернути кошти?"]:
                    if st.button(question, use_container_width=True):
                        message = question
        for event in list(st.session_state.messages):
            draw_event(event)
        typed = st.chat_input("Напишіть ваше запитання", max_chars=2000)
        message = typed or message
    if message:
        event_id = str(uuid4())
        payload = {
            "message": message,
            "event_id": event_id,
            "request_human": st.session_state.human_request_input,
        }
        if st.session_state.transaction_id_input.strip():
            payload["transaction_id"] = st.session_state.transaction_id_input.strip()
        event = {"id": event_id, "payload": payload, "response": None, "error": None, "delivered": False}
        st.session_state.messages.append(event)
        with st.spinner("Обробляємо звернення…"):
            send_event(event)
        st.rerun()


if __name__ == "__main__":
    main()
