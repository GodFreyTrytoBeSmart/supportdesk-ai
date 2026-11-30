"""Separate, explicitly unlocked view of the minimal human-review queue."""

import streamlit as st

from app.uk import label
from ui.streamlit_app import ApiError, api


def lock_review() -> None:
    st.session_state.pop("reviewer_key_active", None)
    st.session_state.pop("reviewer_key_input", None)
    st.session_state.pop("reviewer_tickets", None)


def main() -> None:
    st.set_page_config(page_title="Черга оператора · SupportDesk AI", page_icon="📥", layout="centered")
    st.title("Черга оператора")
    st.caption("Демонстраційні звернення клієнтів")
    st.info(
        "Для перегляду черги використовуйте ключ оператора. Тут зібрані звернення, що потребують ручної перевірки."
    )

    if st.session_state.get("reviewer_notice"):
        st.warning(st.session_state.pop("reviewer_notice"))
    if not st.session_state.get("reviewer_key_active"):
        with st.form("reviewer_unlock"):
            key = st.text_input("Ключ оператора", type="password", key="reviewer_key_input")
            unlock = st.form_submit_button("Відкрити чергу")
        st.caption("Для доступу введіть ключ, налаштований на сервері через REVIEWER_API_KEY.")
        if unlock:
            if not key:
                st.warning("Введіть ключ оператора.")
                return
            try:
                result = api("GET", "/review/tickets", reviewer_key=key)
            except ApiError as exc:
                if exc.status == 403:
                    st.error("Доступ відхилено. Перевірте ключ оператора.")
                elif exc.status == 503:
                    st.error("Черга недоступна. Перевірте сервер і налаштування доступу оператора.")
                else:
                    st.error(str(exc))
                return
            st.session_state.reviewer_key_active = key
            st.session_state.reviewer_tickets = result.get("tickets", [])
            st.session_state.pop("reviewer_key_input", None)
            st.rerun()
        return

    controls = st.columns(2)
    with controls[0]:
        st.button("Оновити чергу", use_container_width=True)
    with controls[1]:
        if st.button("Закрити доступ", use_container_width=True):
            lock_review()
            st.rerun()
    try:
        result = api("GET", "/review/tickets", reviewer_key=st.session_state.reviewer_key_active)
        st.session_state.reviewer_tickets = result.get("tickets", [])
    except ApiError:
        lock_review()
        st.session_state.reviewer_notice = "Сесію завершено або черга недоступна. Увійдіть повторно."
        st.rerun()
    st.caption("Останні 100 звернень. Використовуйте лише демонстраційні дані.")
    tickets = st.session_state.get("reviewer_tickets", [])
    if not tickets:
        st.success("Черга порожня.")
    for ticket in tickets:
        with st.container(border=True):
            st.markdown(f"**{ticket.get('id', 'Ticket')}** · {label(ticket.get('status', 'open'))}")
            st.caption(
                f"Акаунт клієнта: {ticket.get('customer_ref', '')} · {label(ticket.get('category', ''))}"
            )
            st.write(ticket.get("description", ""))
            if ticket.get("transaction_id"):
                st.caption(f"Підтверджена операція: {ticket['transaction_id']}")
            st.caption(f"Створено: {ticket.get('created_at', '')}")
            st.write(label(ticket.get("escalation_reason", "")))


if __name__ == "__main__":
    main()
