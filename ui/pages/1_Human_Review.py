"""Reviewer workspace. All queue and transaction requests require the reviewer key."""

from urllib.parse import quote

import streamlit as st

from app.uk import label
from ui import editorial as design
from ui.streamlit_app import ApiError, api


def lock_review() -> None:
    for key in list(st.session_state):
        if key.startswith("reviewer_"):
            del st.session_state[key]


def open_case(ticket_id: str | None) -> None:
    st.session_state.reviewer_selected = ticket_id
    clear_case_details()


def clear_case_details() -> None:
    st.session_state.pop("reviewer_subscription", None)
    clear_payment()


def clear_payment() -> None:
    st.session_state.pop("reviewer_transaction_for", None)
    st.session_state.pop("reviewer_payment", None)


def unlock() -> None:
    with st.container(key="auth_form"):
        design.title("Черга оператора", "Увійдіть, щоб переглянути звернення, передані на ручний розгляд.")
        with st.form("reviewer_unlock"):
            key = st.text_input("Ключ оператора", type="password", key="reviewer_key_input")
            submitted = st.form_submit_button("Відкрити чергу", type="primary")
        st.caption("Використайте ключ, налаштований на сервері через REVIEWER_API_KEY.")
    if not submitted:
        return
    if not key:
        st.warning("Введіть ключ оператора.")
        return
    try:
        with st.spinner("Відкриваємо чергу…"):
            queue = api("GET", "/review/tickets", reviewer_key=key)
    except ApiError as exc:
        errors = {
            403: "Доступ відхилено. Перевірте ключ оператора.",
            503: "Черга недоступна. Перевірте сервер і налаштування доступу оператора.",
        }
        st.error(errors.get(exc.status, str(exc)))
        return
    st.session_state.reviewer_initial_queue = queue
    st.session_state.reviewer_key_active = key
    st.session_state.pop("reviewer_key_input", None)
    st.rerun()


def queue_controls() -> None:
    with st.container(key="queue_tools"):
        st.button("Оновити чергу", icon=":material/refresh:", on_click=clear_case_details)
        st.button("Закрити доступ", on_click=lock_review)


def case_list(tickets: list[dict], selected: str | None) -> None:
    for ticket in tickets:
        case_id = ticket["id"]
        name = design.customer_name(ticket)
        caption = f"**Справа {design.short_id(ticket)}**  \n{label(ticket['category'])}  \n{name}"
        if selected is None:
            caption = (
                f"**Справа № {design.short_id(ticket)}** · {label(ticket['status']).capitalize()}  \n"
                f"{label(ticket['category'])} · {name} · {design.date_label(ticket['created_at'], show_time=True)}  \n"
                f"{label(ticket['escalation_reason'])}"
            )
        st.button(
            caption,
            key=f"case_{case_id}",
            help=case_id,
            use_container_width=True,
            type="primary" if case_id == selected else "secondary",
            on_click=open_case,
            args=(case_id,),
        )


def transaction(ticket: dict) -> None:
    if not ticket["transaction_id"]:
        return
    if st.session_state.get("reviewer_transaction_for") != ticket["id"]:
        st.button(
            "Переглянути операцію →",
            type="primary",
            on_click=st.session_state.update,
            args=({"reviewer_transaction_for": ticket["id"]},),
        )
        return
    st.button("Згорнути операцію", on_click=clear_payment)
    try:
        path = f"/review/tickets/{quote(ticket['id'], safe='')}/transaction"
        if "reviewer_payment" not in st.session_state:
            with st.spinner("Завантажуємо операцію…"):
                st.session_state.reviewer_payment = api(
                    "GET", path, reviewer_key=st.session_state.reviewer_key_active
                )["transaction"]
        operation = st.session_state.reviewer_payment
    except ApiError as exc:
        if exc.status in {401, 403}:
            lock_review()
            st.session_state.reviewer_notice = "Доступ завершено. Увійдіть повторно."
            st.rerun()
        st.warning("Не вдалося завантажити пов’язану операцію.")
    else:
        design.folder(
            "Платіж",
            [
                ("Номер", operation["id"]),
                ("Сума", design.amount(operation["amount_cents"], operation["currency"])),
                ("Статус", label(operation["status"])),
                ("Дата", design.date_label(operation["created_at"])),
            ],
        )


def subscription_details(ticket: dict) -> None:
    if "reviewer_subscription" not in st.session_state:
        if not st.button("Переглянути підписку", icon=":material/subscriptions:"):
            return
        try:
            path = f"/review/tickets/{quote(ticket['id'], safe='')}/subscription"
            with st.spinner("Завантажуємо підписку…"):
                result = api("GET", path, reviewer_key=st.session_state.reviewer_key_active)
            st.session_state.reviewer_subscription = result["subscription"]
        except ApiError as exc:
            if exc.status in {401, 403}:
                lock_review()
                st.session_state.reviewer_notice = "Доступ завершено. Увійдіть повторно."
                st.rerun()
            st.warning("Не вдалося завантажити підписку для цієї справи.")
            return
    subscription = st.session_state.reviewer_subscription
    if subscription:
        fields = [("Тариф", label(subscription["plan"])), ("Канал", label(subscription["channel"]))]
        if subscription["renewal_date"]:
            fields.append(("Продовження", design.date_label(subscription["renewal_date"])))
        design.folder("Поточна підписка", fields, status=subscription["status"])
    else:
        st.caption("Для цього клієнта підписку не зареєстровано.")


def workspace(tickets: list[dict], idx: int) -> None:
    ticket = tickets[idx]
    name = design.customer_name(ticket)
    with st.container(key="review_layout"):
        rail, content, details = st.columns([1.03, 2.5, 1.45], gap="medium")
        with rail.container(key="review_rail"):
            st.html(f'<h2 class="rail-title">Черга звернень <span>{len(tickets)}</span></h2>')
            with st.container(key="queue_items"):
                case_list(tickets, ticket["id"])
            queue_controls()
        with content:
            with st.container(key="back"):
                st.button("← До черги", on_click=open_case, args=(None,))
            st.html(design.case_meta(ticket))
            design.title(label(ticket["category"]))
            st.html(
                '<p class="kicker message-label">Повідомлення клієнта</p>'
                f'<div class="author">{design.text(name)}</div>'
                f'<blockquote class="case-quote">«{design.text(ticket["description"])}»</blockquote>'
                '<section class="review-reason"><h2>Причина ручного розгляду</h2>'
                f"<p>{design.text(label(ticket['escalation_reason']))}</p></section>"
            )
        with details:
            design.folder(
                "Деталі справи",
                [
                    ("Клієнт", name),
                    ("Операція", ticket["transaction_id"] or "Не вказано"),
                    ("Категорія", label(ticket["category"])),
                    ("Статус", label(ticket["status"]).capitalize()),
                ],
            )
            st.caption(
                f"Зареєстровано {design.date_label(ticket['created_at'], show_time=True)} · {ticket['id']}"
            )
            transaction(ticket)
            if ticket["category"] in {
                "REFUND_REQUEST",
                "CANCEL_SUBSCRIPTION",
                "SUBSCRIPTION_STATUS",
                "BILLING_HISTORY",
            }:
                subscription_details(ticket)
    with st.container(key="case_pager"):
        previous, following = st.columns(2)
        previous.button(
            "← Попередня справа",
            disabled=idx == 0,
            on_click=open_case,
            args=(tickets[max(0, idx - 1)]["id"],),
        )
        following.button(
            "Наступна справа →",
            disabled=idx + 1 >= len(tickets),
            on_click=open_case,
            args=(tickets[min(len(tickets) - 1, idx + 1)]["id"],),
        )


def main() -> None:
    design.header("review", "ОП", "Кабінет оператора")
    if notice := st.session_state.pop("reviewer_notice", None):
        st.warning(notice)
    if not st.session_state.get("reviewer_key_active"):
        unlock()
        return

    try:
        result = st.session_state.pop("reviewer_initial_queue", None)
        if result is None:
            with st.spinner("Завантажуємо чергу…"):
                result = api("GET", "/review/tickets", reviewer_key=st.session_state.reviewer_key_active)
    except ApiError:
        lock_review()
        st.session_state.reviewer_notice = "Сесію завершено або черга недоступна. Увійдіть повторно."
        st.rerun()
    tickets = result.get("tickets", [])
    st.session_state.reviewer_tickets = tickets
    if not tickets:
        open_case(None)
        with st.container(key="empty_queue"):
            design.title("Черга порожня", "Тут з’являться звернення, які клієнти передадуть оператору.")
            queue_controls()
        return

    ids = [ticket["id"] for ticket in tickets]
    selected = st.session_state.get("reviewer_selected", ids[0])
    if selected is not None:
        if selected not in ids:
            selected = ids[0]
        if st.session_state.get("reviewer_selected") != selected:
            open_case(selected)
        workspace(tickets, ids.index(selected))
        return

    with st.container(key="overview"):
        design.title("Черга звернень", f"Звернень у черзі: {len(tickets)}. Оберіть справу для перегляду.")
        query = (
            st.text_input(
                "Пошук у черзі", placeholder="Номер справи, клієнт або операція", key="reviewer_search"
            )
            .strip()
            .casefold()
        )
        category = st.selectbox(
            "Категорія",
            [None, *sorted({t["category"] for t in tickets})],
            format_func=lambda c: label(c) if c else "Усі категорії",
            key="reviewer_category",
        )
        matches = []
        for ticket in tickets:
            searchable = " ".join(
                (
                    ticket["id"],
                    design.customer_name(ticket),
                    ticket["customer_ref"],
                    ticket["transaction_id"] or "",
                    label(ticket["category"]),
                    label(ticket["status"]),
                    label(ticket["escalation_reason"]),
                    ticket["description"],
                    design.date_label(ticket["created_at"]),
                )
            )
            if (not category or ticket["category"] == category) and query in searchable.casefold():
                matches.append(ticket)
        if matches:
            with st.container(key="overview_items"):
                case_list(matches, None)
        else:
            st.info("Справ за цим запитом немає. Змініть текст пошуку або категорію.")
        queue_controls()


if __name__ == "__main__":
    main()
