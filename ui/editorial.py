"""Shared typesetting and navigation for the customer and reviewer desks."""

from datetime import date, datetime
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

from app.uk import label, money

STYLES = Path(__file__).with_name("editorial.css")
PAGES = {
    "inbox": ("Підтримка", "streamlit_app.py"),
    "review": ("Розгляд звернень", "pages/1_Human_Review.py"),
}


def text(value: object) -> str:
    return escape(str(value), quote=True)


def header(page: str, initials: str, identity: str) -> None:
    st.set_page_config(
        page_title=f"{PAGES[page][0]} · SupportDeskAI", layout="wide", initial_sidebar_state="collapsed"
    )
    themes = {"Системна": "light dark", "Світла": "light", "Темна": "dark"}
    theme = st.session_state.get("desk_theme", "Системна")
    scheme = themes[theme]
    st.html(f"<style>{STYLES.read_text(encoding='utf-8')}\n:root {{ color-scheme: {scheme}; }}</style>")
    with st.container(key="masthead"):
        brand, nav, profile = st.columns([2.4, 5, 1])
        brand.html('<div class="brand"><i class="brand-icon" aria-hidden="true"></i>SupportDeskAI</div>')
        with nav.container(key="main_nav"):
            for route, (name, script) in PAGES.items():
                if route == page:
                    st.html(f'<span class="current-nav" aria-current="page">{name}</span>')
                elif st.button(name, key=f"nav_{route}"):
                    st.switch_page(script)
            with st.popover("Тема", icon=":material/contrast:"):
                choice = st.radio(
                    "Оформлення", list(themes), index=list(themes).index(theme), key="theme_" + page
                )
                if choice != theme:
                    st.session_state.desk_theme = choice
                    st.rerun()
        profile.html(
            f'<span class="identity" title="{text(identity)}" aria-label="{text(identity)}">{text(initials)}</span>'
        )


def title(heading: str, intro: str = "") -> None:
    body = f'<p class="intro">{text(intro)}</p>' if intro else ""
    st.html(f'<h1 class="desk-title">{text(heading)}</h1>{body}')


MONTHS = (
    "січня",
    "лютого",
    "березня",
    "квітня",
    "травня",
    "червня",
    "липня",
    "серпня",
    "вересня",
    "жовтня",
    "листопада",
    "грудня",
)


def date_label(value: str, *, show_time: bool = False) -> str:
    if not value:
        return "—"
    try:
        if "T" in value:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if dt.tzinfo is not None:
                dt = dt.astimezone(ZoneInfo("Europe/Kyiv"))
            day = dt.date()
            suffix = dt.strftime(" · %H:%M") if show_time else ""
        else:
            day = date.fromisoformat(value)
            suffix = ""
    except ValueError:
        return value
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}{suffix}"


def amount(cents: int, currency: str) -> str:
    symbols = {"EUR": "€", "UAH": "₴"}
    return money(cents, symbols.get(currency, currency))


def status_badge(status: str) -> str:
    tone = {"active": "good", "paid": "good", "open": "pending"}.get(status, "neutral")
    return f'<span class="status {tone}">{text(label(status).capitalize())}</span>'


def folder(name: str, fields: list[tuple[str, str]], *, person: str = "", status: str = "") -> None:
    rows = "".join(f"<div><dt>{text(k)}</dt><dd>{text(v)}</dd></div>" for k, v in fields)
    heading = f'<div class="folder-person">{text(person)}</div>' if person else ""
    badge = status_badge(status) if status else ""
    st.html(f'<section class="folder"><h2>{text(name)}</h2>{heading}{badge}<dl>{rows}</dl></section>')


def short_id(ticket: dict) -> str:
    return ticket["id"].removeprefix("tkt_")[:8].upper()


def customer_name(ticket: dict) -> str:
    ref = ticket["customer_ref"]
    return {"usr_alex": "Алекс", "usr_blair": "Блер", "usr_casey": "Кейсі"}.get(ref, ref)


def case_meta(ticket: dict) -> str:
    return (
        f'<div class="case-meta"><span title="{text(ticket["id"])}">Справа № {text(short_id(ticket))}</span>'
        f"{status_badge(ticket['status'])}</div>"
    )
