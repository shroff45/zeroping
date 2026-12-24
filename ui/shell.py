# ui/shell.py
# The frame around every page: left menu, numbered tabs on the right, menu button.
# Every page stays rendered and CSS hides the others, so switching page never
# loses something half typed.

from __future__ import annotations

import streamlit as st

PAGES = (                       # key, name, icon (Streamlit's own icon font, so it works offline)
    ("dashboard", "Dashboard", ":material/home:"),
    ("invoices", "Invoices", ":material/description:"),
    ("recovery", "Recovery", ":material/handshake:"),
    ("forecast", "Forecast", ":material/show_chart:"),
    ("bills", "Bills", ":material/receipt_long:"),
    ("data", "Data", ":material/database:"),
)
MORE = "more"                   # behind the menu button, not in the menus


def current() -> str:
    return st.session_state.get("page", PAGES[0][0])


def go(page: str, client: str | None = None) -> None:
    """Button callback: open a page, and for Recovery optionally one customer's invoice."""
    st.session_state.page = page
    st.session_state.page_changed = True
    if client:
        st.session_state.recovery_client = client


def page(key: str):
    return st.container(key=f"page_{key}")


def render_menus() -> None:
    """Both menus, plus the CSS that shows only the current page."""
    now = current()
    hidden = ",".join(f".st-key-page_{k}" for k in (*(p[0] for p in PAGES), MORE) if k != now)
    st.html(f"<style>{hidden}{{display:none!important}}"
            f".stApp .st-key-nav_{now} .stButton > button{{background:var(--peach)!important}}"
            f".stApp .st-key-tab_{now} .stButton > button{{background:var(--green)!important;color:var(--cream)!important}}"
            f".stApp .st-key-tab_{now} .stButton > button *{{color:var(--cream)!important}}</style>")
    with st.container(key="left_menu"):
        st.html('<div class="logo">LA<span>✦</span></div>')
        for key, name, icon in PAGES:
            st.button(name, icon=icon, key=f"nav_{key}", on_click=go, args=(key,))
        st.button("Settings", icon=":material/settings:", key="nav_more", on_click=go, args=(MORE,))
    with st.container(key="right_tabs"):
        for key, name, _ in PAGES:
            st.button(name, key=f"tab_{key}", on_click=go, args=(key,))
    # A new page starts at its top, not where the last one was scrolled to
    with st.container(key="scroll_top"):
        if st.session_state.pop("page_changed", False):
            st.html(f"<script>/* {now} */document.querySelector('[data-testid=\"stMain\"]')?.scrollTo(0,0)</script>",
                    unsafe_allow_javascript=True)
