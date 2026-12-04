"""Small customer-facing demo UI; all authorization stays in the API."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from time import monotonic
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

import streamlit as st

from app.uk import label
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
    "transactions": [],
    "chosen_ticket": None,
    "pending_ticket": None,
    "topic": None,
    "article": None,
    "refresh_requested": False,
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
        if key.startswith(("ack_", "retry_", "debug_", "reviewer_", "history_", "composer_")):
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
    transactions = api("GET", "/me/transactions", token=token)
    st.session_state.transactions = transactions.get("transactions", [])
    st.session_state.subscription = subscription.get("subscription")
    st.session_state.tickets = tickets.get("tickets", [])
    st.session_state.account_loaded = True


def send_event(event: dict[str, Any]) -> None:
    """Every retry sends exactly the original payload and original event UUID."""
    began = monotonic()
    try:
        result = api("POST", "/chat", event["payload"], token=st.session_state.session_token)
        required = {"response_id", "receipt_token", "message", "intent", "debug"}
        if not required.issubset(result):
            raise ApiError("Сервер повернув неповну відповідь. Повторіть спробу.")
        event["elapsed_ms"] = round((monotonic() - began) * 1000)
        event["response"] = result
        event["error"] = None
        event["delivered"] = False
        event["answered_at"] = datetime.now(timezone.utc).isoformat()
        if result.get("ticket"):
            st.session_state.pending_ticket = result["ticket"]["id"]
            st.session_state.account_loaded = False
    except ApiError as exc:
        if exc.status == 401:
            expire_session()
        else:
            event["error"] = str(exc)


def request_refresh() -> None:
    st.session_state.account_loaded = False
    st.session_state.pop("health_checked_at", None)
    st.session_state.refresh_requested = True


def new_dialog() -> None:
    st.session_state.messages = []
    for key in ("composer_message", "composer_reset"):
        st.session_state.pop(key, None)
    st.session_state.topic = None
    st.session_state.article = None
    st.session_state.transaction_id_input = ""
    st.session_state.human_request_input = False


def draw_account() -> None:
    customer = st.session_state.customer
    if not customer:
        design.folder("Картка клієнта", [("Доступ", "Публічна довідка")], person="Гість")
        st.caption("Оберіть демоакаунт, щоб побачити підписку та платежі.")
        return
    subscription = st.session_state.subscription or {}
    fields = [("Акаунт", customer["id"])]
    if subscription:
        fields += [("Тариф", label(subscription["plan"])), ("Канал", label(subscription["channel"]))]
        if subscription.get("amount_cents") is not None:
            fields.append(("Вартість", design.amount(subscription["amount_cents"], subscription["currency"])))
        if subscription.get("renewal_date"):
            fields.append(("Продовження", design.date_label(subscription["renewal_date"])))
    else:
        fields.append(("Підписка", "Відсутня"))
    transactions = st.session_state.transactions
    if transactions:
        last = transactions[0]
        fields.append(
            (
                "Останній платіж",
                f"{design.amount(last['amount_cents'], last['currency'])} · {design.date_label(last['created_at'])}",
            )
        )
    else:
        fields.append(("Платежі", "Операцій ще немає"))
    design.folder("Картка клієнта", fields, person=customer["name"], status=subscription.get("status", ""))
    st.button("Оновити дані", icon=":material/refresh:", on_click=request_refresh)


def draw_tickets() -> None:
    if not st.session_state.customer:
        return
    tickets = st.session_state.tickets
    st.html('<h2 class="section-title">Ваші звернення</h2>')
    if not tickets:
        st.caption("Поки що у вас немає звернень.")
        return
    selected = st.session_state.chosen_ticket
    ticket = next((t for t in tickets if t["id"] == selected), tickets[0])
    with st.expander(f"{label(ticket['category'])} · {design.short_id(ticket)}", expanded=bool(selected)):
        st.html(design.case_meta(ticket) + f'<p class="excerpt">{design.text(ticket["description"])}</p>')
        st.caption(design.date_label(ticket["created_at"], show_time=True))
        if ticket.get("transaction_id"):
            st.caption(f"Операція · {ticket['transaction_id']}")
        if ticket.get("escalation_reason"):
            st.caption(label(ticket["escalation_reason"]))


def draw_history():
    st.html('<h2 class="rail-title">Історія звернень</h2>')
    tickets = st.session_state.tickets
    if not tickets:
        st.caption("Зареєстровані звернення з’являться тут.")
        return
    by_id = {t["id"]: t for t in tickets}

    def entry(case_id):
        ticket = by_id[case_id]
        return f"{label(ticket['category'])} · {design.short_id(ticket)} · {design.date_label(ticket['created_at'])}"

    selected = st.session_state.chosen_ticket
    ids = list(by_id)
    history_key = "history_" + st.session_state.customer["id"]
    pending = st.session_state.pop("pending_ticket", None)
    if pending in by_id:
        st.session_state[history_key] = pending
    case_id = st.selectbox(
        "Переглянути звернення",
        ids,
        index=ids.index(selected) if selected in ids else 0,
        format_func=entry,
        key=history_key,
    )
    st.session_state.chosen_ticket = case_id


def conversation_history(events: list[dict]) -> list[dict[str, str]]:
    history = []
    for event in reversed(events[-2:]):
        response = event.get("response") or {}
        if not (response.get("debug") or {}).get("answer_model"):
            break
        history.append({"user": event["payload"]["message"][:320], "assistant": response["message"][:320]})
    return history[::-1]


def draw_trace(result: dict, event: dict) -> None:
    debug = result.get("debug") or {}
    rows = [
        ("Намір", result.get("intent")),
        ("Класифікатор", debug.get("classification_source")),
        ("Модель відповіді", debug.get("answer_model")),
        ("Причина резервної обробки", debug.get("fallback_reason")),
        ("Маршрут", debug.get("routing_decision")),
        ("Інструмент", debug.get("selected_tool")),
        ("Результат", debug.get("execution_result")),
        ("Стан звернення", result.get("case_status")),
    ]
    if event.get("elapsed_ms") is not None:
        rows.append(("Запит до API", f"{event['elapsed_ms']} мс"))
    with st.expander("Як оброблено звернення"):
        items = "".join(
            f"<li><span>{design.text(k)}</span><code>{design.text(v)}</code></li>" for k, v in rows if v
        )
        st.html(f'<ol class="trace">{items}</ol>')


def draw_event(event: dict[str, Any]) -> None:
    with st.chat_message("user", avatar=":material/person:"):
        customer = st.session_state.customer or {}
        st.caption(customer.get("name", "Гість"))
        st.html(f'<p class="user-copy">{design.text(event["payload"]["message"])}</p>')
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
        st.caption(
            "SupportDeskAI"
            + (
                " · " + design.date_label(event["answered_at"], show_time=True)
                if event.get("answered_at")
                else ""
            )
        )
        data = result.get("data", {})
        payments = data.get("transactions")
        if payments:
            rows = "".join(
                f'<tr><th scope="row">{design.text(design.date_label(row["created_at"]))}</th>'
                f"<td>{design.text(row['id'])}</td><td>{design.text(design.amount(row['amount_cents'], row['currency']))}</td>"
                f"<td>{design.text(label(row['status']))}</td></tr>"
                for row in payments
            )
            st.html(
                '<div class="ledger"><table><caption>Історія платежів</caption><thead><tr><th>Дата</th>'
                "<th>Операція</th><th>Сума</th><th>Статус</th></tr></thead><tbody>"
                + rows
                + "</tbody></table></div>"
            )
        elif ticket := result.get("ticket"):
            message = result["message"].replace(ticket["id"], "№ " + design.short_id(ticket))
            st.success(message, icon=":material/check_circle:")
            if result["ticket"].get("category") == "REFUND_REQUEST":
                st.caption("Рішення щодо повернення коштів ухвалює оператор.")
        elif model := (result.get("debug") or {}).get("answer_model"):
            st.text(result["message"])
            st.caption(f"Відповідь мовної моделі · {model} · без перевірки за джерелами")
        else:
            st.markdown(result["message"], unsafe_allow_html=False)
        sources = [s["title"] for s in result.get("sources", []) if s.get("title")]
        if "transactions" in data:
            sources.append("Історія платежів акаунта")
        if "subscription" in data:
            sources.append("Дані підписки")
        if sources:
            tags = "".join(f"<li>{design.text(source)}</li>" for source in sources)
            st.html(f'<aside class="citations"><strong>Джерела інформації</strong><ul>{tags}</ul></aside>')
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
        debug = result.get("debug") or {}
        if debug.get("fallback_reason"):
            if debug.get("classification_source") == "mock_fallback":
                st.caption("Категорію звернення визначили резервні правила.")
            elif debug.get("routing_decision") == "public_knowledge":
                st.caption("Для добору довідкових статей використано резервний пошук.")
        draw_trace(result, event)


TOPICS = [
    ("subscription", "Підписка", "Переглянути або скасувати підписку", "subscriptions"),
    ("payments", "Платежі", "Переглянути історію платежів", "credit_card"),
    ("refund", "Повернення коштів", "Дізнатися про умови повернення", "assignment_return"),
    ("technical", "Технічна допомога", "Вирішити проблему з доступом", "build"),
]


def welcome() -> str | None:
    st.html('<div class="kicker">Центр підтримки</div>')
    design.title(
        "Чим можемо допомогти?",
        "Запитайте про підписку, платежі чи роботу сервісу або почніть розмову з моделлю.",
    )
    st.html(
        '<div class="welcome"><i class="brand-icon" aria-hidden="true"></i><div><strong>SupportDeskAI</strong>'
        "<p>Опишіть запит своїми словами або оберіть тему нижче.</p></div></div>"
    )
    with st.container(key="topics"):
        for topic, name, caption, icon in TOPICS:
            if st.button(
                f"**{name}**  \n{caption}",
                icon=f":material/{icon}:",
                key=f"quick_{topic}",
                use_container_width=True,
            ):
                st.session_state.topic = topic
                if topic == "payments":
                    return "Покажи мої платежі"
                if topic == "technical":
                    return "Не можу увійти до акаунта. Як відновити доступ?"
    if st.session_state.topic == "subscription":
        if st.button("Переглянути підписку"):
            return "Який статус моєї підписки?"
        if st.button("Як скасувати підписку?"):
            return "Як скасувати підписку?"
    if st.session_state.topic == "refund":
        if st.session_state.article is None:
            try:
                query = urlencode({"q": "Повернення коштів", "language": "uk"})
                articles = api("GET", f"/articles?{query}").get("articles", [])
                st.session_state.article = next((a for a in articles if a["id"] == "refund_process"), None)
            except ApiError as exc:
                st.warning(str(exc))
        article = st.session_state.article
        if article:
            st.html(
                '<div class="review-reason"><h2>Умови повернення</h2>'
                f"<p>{design.text(article['content'])}</p></div>"
            )
            st.caption("Джерело · " + article["source"])
        else:
            st.caption("Не вдалося отримати умови повернення.")
            st.button("Повторити завантаження довідки")
    return None


def main() -> None:
    persona = st.session_state.get("selected_persona", "guest")
    identity = PERSONAS.get(persona, PERSONAS["guest"]).split(" ·")[0]
    design.header("inbox", identity[:1], identity)
    initialize()
    with st.container(key="inbox_layout"):
        left, conversation, details = st.columns([1.05, 2.75, 1.45], gap="medium")
    rail = left.container(key="customer_rail")
    with rail:
        profile = st.empty()
        st.selectbox(
            "Оберіть акаунт",
            list(PERSONAS),
            format_func=PERSONAS.get,
            key="persona_choice",
            on_change=select_persona,
        )
    if st.session_state.session_notice:
        conversation.warning(st.session_state.session_notice)
    if st.session_state.session_expired:
        if conversation.button("Розпочати нову сесію"):
            st.session_state.session_expired = False
            st.rerun()
        return

    try:
        checked = st.session_state.get("health_checked_at")
        if checked is None or monotonic() - checked >= 30:
            st.session_state.provider = api("GET", "/health")["provider"]
            st.session_state.health_checked_at = monotonic()
        if not st.session_state.session_token:
            start_session()
        if not st.session_state.account_loaded:
            with details, st.spinner("Завантажуємо картку…"):
                load_account()
            if st.session_state.refresh_requested:
                st.toast("Картку клієнта оновлено.")
                st.session_state.refresh_requested = False
    except ApiError as exc:
        st.session_state.pop("health_checked_at", None)
        if exc.status == 401:
            expire_session()
            st.rerun()
        with conversation:
            st.error(str(exc))
            st.code("python scripts/run_demo.py", language="bash")
            if st.session_state.pending_revocation:
                st.caption("Перемикання акаунта завершиться після закриття попередньої сесії.")
            if st.button("Під’єднатися повторно"):
                st.rerun()
        return

    customer = st.session_state.customer or {}
    full_name = customer.get("name", identity)
    initials = "".join(part[0] for part in full_name.split()[:2])
    profile.html(
        f'<div class="profile"><span class="avatar">{design.text(initials)}</span>'
        f"<div><strong>{design.text(full_name)}</strong><small>Демо</small></div></div>"
    )
    with rail:
        st.button(
            "Новий діалог",
            icon=":material/edit_square:",
            on_click=new_dialog,
            use_container_width=True,
        )
        draw_history()
        mode = (
            "Деморежим · без виклику LLM" if st.session_state.provider == "mock" else "Налаштовано API моделі"
        )
        st.html(f'<div class="service-state"><span>Сервер доступний</span><small>{mode}</small></div>')
    with details:
        draw_account()
        draw_tickets()

    with conversation:
        quick = None
        if st.session_state.messages:
            st.html('<div class="kicker">Центр підтримки</div>')
            design.title("Ваш діалог")
            with st.container(key="transcript", height=430, border=False):
                for event in list(st.session_state.messages):
                    draw_event(event)
        else:
            quick = welcome()

        if st.session_state.pop("composer_reset", False):
            st.session_state.transaction_id_input = ""
            st.session_state.human_request_input = False
        with st.container(key="composer"):
            with st.expander("Додати номер операції", icon=":material/receipt_long:"):
                tx_id = st.text_input(
                    "Номер операції (за наявності)",
                    key="transaction_id_input",
                    max_chars=63,
                    placeholder="tx_alex_001",
                    help="Скопіюйте номер з історії ваших платежів.",
                ).strip()
            invalid = bool(tx_id and not re.fullmatch(r"tx_[a-z0-9_]{1,60}", tx_id))
            if invalid:
                st.warning(
                    "Номер має починатися з tx_ та містити лише малі латинські літери, цифри або підкреслення."
                )
            st.toggle(
                "Передати оператору",
                key="human_request_input",
                help="Застосовується до наступного повідомлення.",
            )
            typed = st.chat_input(
                "Напишіть ваше запитання…", key="composer_message", max_chars=2000, disabled=invalid
            )
            st.caption("За потреби звернення може бути передано оператору.")
        message = (quick or typed or "").strip()
        if message and (quick or not invalid):
            event_id = str(uuid4())
            payload = {
                "message": message,
                "event_id": event_id,
                "request_human": bool(typed and st.session_state.human_request_input),
            }
            if history := conversation_history(st.session_state.messages):
                payload["chat_history"] = history
            if typed and tx_id:
                payload["transaction_id"] = tx_id
            event = {"id": event_id, "payload": payload, "response": None, "error": None, "delivered": False}
            st.session_state.messages.append(event)
            if typed:
                st.session_state.composer_reset = True
            with st.spinner("Обробляємо звернення…"):
                send_event(event)
            st.rerun()


if __name__ == "__main__":
    main()
