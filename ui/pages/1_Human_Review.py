"""Reviewer workspace. All queue and transaction requests require the reviewer key."""

from urllib.parse import quote

import streamlit as st

from app.uk import label, money
from ui import editorial as design
from ui.streamlit_app import ApiError, api


def lock_review() -> None:
    for key in list(st.session_state):
        if key.startswith("reviewer_"):
            del st.session_state[key]


def open_case(ticket_id: str | None) -> None:
    st.session_state.reviewer_selected = ticket_id
    st.session_state.pop("reviewer_transaction_for", None)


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
        api("GET", "/review/tickets", reviewer_key=key)
    except ApiError as exc:
        errors = {
            403: "Доступ відхилено. Перевірте ключ оператора.",
            503: "Черга недоступна. Перевірте сервер і налаштування доступу оператора.",
        }
        st.error(errors.get(exc.status, str(exc)))
        return
    st.session_state.reviewer_key_active = key
    st.session_state.pop("reviewer_key_input", None)
    st.rerun()


def queue_controls() -> None:
    with st.container(key="queue_tools"):
        st.button("Оновити чергу")
        st.button("Закрити доступ", on_click=lock_review)


def case_list(tickets: list[dict], selected: str | None) -> None:
    for ticket in tickets:
        case_id = ticket["id"]
        name = design.customer_name(ticket)
        caption = f"**Справа {design.short_id(ticket)}**  \n{label(ticket['category'])}  \n{name}"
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
        if st.button("Переглянути операцію →", type="primary"):
            st.session_state.reviewer_transaction_for = ticket["id"]
        else:
            return
    try:
        path = f"/review/tickets/{quote(ticket['id'], safe='')}/transaction"
        operation = api("GET", path, reviewer_key=st.session_state.reviewer_key_active)["transaction"]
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
                ("Сума", money(operation["amount_cents"], operation["currency"])),
                ("Статус", label(operation["status"])),
                ("Дата", operation["created_at"][:10]),
            ],
        )
    if st.button("Згорнути операцію"):
        st.session_state.pop("reviewer_transaction_for", None)
        st.rerun()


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
            transaction(ticket)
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
            st.caption(f"Зареєстровано {ticket['created_at'][:10]} · {ticket['id']}")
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
        with st.container(key="overview_items"):
            case_list(tickets, None)
        queue_controls()


if __name__ == "__main__":
    main()
