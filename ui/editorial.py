"""Shared typesetting and navigation for the customer and reviewer desks."""

from html import escape
from pathlib import Path

import streamlit as st

from app.uk import label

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
    st.html("<style>" + STYLES.read_text(encoding="utf-8") + "</style>")
    with st.container(key="masthead"):
        brand, nav, profile = st.columns([2.4, 5, 1])
        brand.html('<div class="brand"><i class="brand-icon" aria-hidden="true"></i>SupportDeskAI</div>')
        with nav.container(key="main_nav"):
            for route, (name, script) in PAGES.items():
                if route == page:
                    st.html(f'<span class="current-nav" aria-current="page">{name}</span>')
                elif st.button(name, key=f"nav_{route}"):
                    st.switch_page(script)
        profile.html(
            f'<span class="identity" title="{text(identity)}" aria-label="{text(identity)}">{text(initials)}</span>'
        )


def title(heading: str, intro: str = "") -> None:
    body = f'<p class="intro">{text(intro)}</p>' if intro else ""
    st.html(f'<h1 class="desk-title">{text(heading)}</h1>{body}')


def folder(name: str, fields: list[tuple[str, str]]) -> None:
    rows = "".join(f"<div><dt>{text(k)}</dt><dd>{text(v)}</dd></div>" for k, v in fields)
    st.html(f'<section class="folder"><h2>{text(name)}</h2><dl>{rows}</dl></section>')


def short_id(ticket: dict) -> str:
    return ticket["id"].removeprefix("tkt_")[:8].upper()


def customer_name(ticket: dict) -> str:
    ref = ticket["customer_ref"]
    return {"usr_alex": "Алекс", "usr_blair": "Блер", "usr_casey": "Кейсі"}.get(ref, ref)


def case_meta(ticket: dict) -> str:
    return (
        f'<div class="case-meta"><span title="{text(ticket["id"])}">Справа {text(short_id(ticket))}</span>'
        f'<span class="status">{text(label(ticket["status"]).capitalize())}</span></div>'
    )
