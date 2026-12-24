# ui/styles.py
# Design system: cream page, deep green, soft peach. Serif headings.
# Rules:
#   - Light theme only. Base colours are also in .streamlit/config.toml.
#   - Fonts and the picture are served from static/. Nothing comes from the internet.
#   - Semantic risk/severity colours are product data. Keep them readable on cream.
#   - inject_styles() called once at top of app.py only.
#   - No inline styles in ui/*.py, use CSS classes (chart lines and bar widths excepted).

from __future__ import annotations
from core.words import RISK

import streamlit as st

CUSTOM_CSS = """
<style>
@font-face { font-family: 'Jost'; font-weight: 400; src: url(app/static/jost-latin-400-normal.woff2) format('woff2'); }
@font-face { font-family: 'Jost'; font-weight: 500 700; src: url(app/static/jost-latin-500-normal.woff2) format('woff2'); }
@font-face { font-family: 'Playfair Display'; src: url(app/static/playfair-display-latin-400-normal.woff2) format('woff2'); unicode-range: U+0000-00FF, U+2013-2014, U+2018-201D; }
@font-face { font-family: 'Playfair Display'; src: url(app/static/playfair-display-latin-ext-400-normal.woff2) format('woff2'); unicode-range: U+20B9; }

:root {
    --green:  #27402F;
    --cream:  #FFF7EE;
    --peach:  #F0DCCC;
    --copper: #A4694A;

    --canvas:            #F8F4EF;
    --surface-1:         #FBF8F4;
    --surface-2:         #F1E9E1;
    --hairline:          #E2D7CC;
    --hairline-strong:   #C9B7A7;
    --ink:               #27362D;
    --ink-muted:         #3B4A41;
    --ink-subtle:        #5F6A61;
    --ink-tertiary:      #6A6258;
    --primary:           #27402F;
    --primary-hover:     #38583F;
    --primary-focus:     #A4694A;

    --color-critical: #A8321C;
    --color-high:     #A5521A;
    --color-moderate: #7F5C10;
    --color-low:      #24703F;
    --color-info:     #2A6470;
    --color-purple:   #6D4691;

    --font-display: 'Playfair Display', Georgia, serif;
    --font-body:    'Jost', 'Segoe UI', system-ui, 'Noto Sans Devanagari', sans-serif;
    --font-mono:    ui-monospace, Consolas, Menlo, monospace;

    --r-xs: 4px; --r-sm: 8px; --r-md: 12px; --r-lg: 16px;
    --sp-xxs: 4px; --sp-xs: 8px; --sp-sm: 12px; --sp-md: 16px; --sp-lg: 24px;

    --menu-w: 128px;
    --tabs-w: 104px;
}

/* ── Base ───────────────────────────────────────────────────── */
html, body, .stApp {
    background-color: var(--canvas) !important;
    color: var(--ink) !important;
    font-family: var(--font-body) !important;
    font-size: 17px;
    font-weight: 400;
    line-height: 1.50;
}

/* ── Headings ───────────────────────────────────────────────── */
h1, h2, h3, h4 {
    font-family: var(--font-display) !important;
    color: var(--ink) !important;
    font-weight: 400 !important;
    font-variant-numeric: lining-nums;
}
h1 { font-size: 44px; font-weight: 400; line-height: 1.1; }
h2 { font-size: 34px; font-weight: 400; line-height: 1.2; }
h3 { font-size: 28px; font-weight: 400; line-height: 1.25; }
h4 { font-size: 22px; font-weight: 400; line-height: 1.35; }

p, li { color: var(--ink-muted); }

/* ── Metric cards ───────────────────────────────────────────── */
div[data-testid="stMetric"] {
    background-color: var(--surface-1) !important;
    border: 1px solid var(--hairline) !important;
    border-radius: var(--r-lg) !important;
    padding: var(--sp-md) var(--sp-lg) !important;
}

div[data-testid="stMetric"] label {
    color: var(--ink-subtle) !important;
    font-size: 16px !important;
    letter-spacing: 0.05em !important;
    text-transform: uppercase !important;
}

div[data-testid="stMetric"] div[data-testid="stMetricValue"] {
    color: var(--ink) !important;
    font-family: var(--font-display) !important;
    font-size: 28px !important;
}

div[data-testid="stMetric"] div[data-testid="stMetricDelta"] {
    font-size: 15px !important;
}

/* ── Buttons ────────────────────────────────────────────────── */
.stButton > button {
    background-color: var(--surface-1) !important;
    color: var(--ink) !important;
    border: 1px solid var(--hairline) !important;
    border-radius: var(--r-md) !important;
    font-family: var(--font-body) !important;
    font-size: 16px !important;
    font-weight: 500 !important;
    padding: 8px 14px !important;
    transition: background-color 0.15s ease, border-color 0.15s ease !important;
}

.stButton > button:hover {
    background-color: var(--surface-2) !important;
    border-color: var(--hairline-strong) !important;
}

.stButton > button[kind="primary"] {
    background-color: var(--primary) !important;
    color: var(--cream) !important;
    border-color: var(--primary) !important;
}

.stButton > button[kind="primary"] * { color: var(--cream) !important; }

.stButton > button[kind="primary"]:hover {
    background-color: var(--primary-hover) !important;
    border-color: var(--primary-hover) !important;
}

/* ── Selectbox / inputs ─────────────────────────────────────── */
.stSelectbox > div > div,
.stTextInput > div > div > input,
.stTextArea > div > div > textarea {
    background-color: var(--surface-1) !important;
    color: var(--ink) !important;
    border: 1px solid var(--hairline) !important;
    border-radius: var(--r-md) !important;
    font-family: var(--font-body) !important;
    padding: 8px 12px !important;
}

.stSelectbox > div > div:focus-within,
.stTextInput > div > div > input:focus,
.stTextArea > div > div > textarea:focus {
    border-color: var(--primary-focus) !important;
    box-shadow: 0 0 0 2px rgba(164, 105, 74, 0.30) !important;
    outline: none !important;
}

/* ── Expanders ──────────────────────────────────────────────── */
details[data-testid="stExpander"] {
    background-color: var(--surface-1) !important;
    border: 1px solid var(--hairline) !important;
    border-radius: var(--r-lg) !important;
    padding: 0 !important;
    margin: var(--sp-xs) 0 !important;
}

details[data-testid="stExpander"] summary {
    color: var(--ink) !important;
    font-weight: 500 !important;
    font-size: 16px !important;
    padding: var(--sp-sm) var(--sp-md) !important;
    border-radius: var(--r-lg) !important;
}

details[data-testid="stExpander"] summary:hover {
    background-color: var(--surface-2) !important;
}

details[data-testid="stExpander"][open] summary {
    border-bottom: 1px solid var(--hairline) !important;
    border-radius: var(--r-lg) var(--r-lg) 0 0 !important;
}

/* ── Tab styling ────────────────────────────────────────────── */
button[data-baseweb="tab"] {
    color: var(--ink-subtle) !important;
    font-family: var(--font-body) !important;
    font-size: 16px !important;
    font-weight: 500 !important;
    background-color: transparent !important;
    border-bottom: 2px solid transparent !important;
    transition: color 0.15s ease, border-color 0.15s ease !important;
}

button[data-baseweb="tab"]:hover {
    color: var(--ink-muted) !important;
}

button[data-baseweb="tab"][aria-selected="true"] {
    color: var(--ink) !important;
    border-bottom-color: var(--primary) !important;
}

div[data-testid="stTabs"] [data-baseweb="tab-list"] {
    border-bottom: 1px solid var(--hairline) !important;
    gap: 0 !important;
}

/* ── Divider ────────────────────────────────────────────────── */
hr {
    border: none !important;
    border-top: 1px solid var(--hairline) !important;
    margin: var(--sp-lg) 0 !important;
}

/* ── Spinner / progress ─────────────────────────────────────── */
div[data-testid="stStatusWidget"] {
    background-color: var(--surface-1) !important;
    border: 1px solid var(--hairline) !important;
    border-radius: var(--r-md) !important;
}

/* ── Info / warning / success Streamlit alerts ──────────────── */
div[data-testid="stAlert"] {
    border-radius: var(--r-md) !important;
    border-width: 1px !important;
}

div[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) {
    background: #EDE6D8 !important;
    color: var(--ink) !important;
}

/* ── Caption / markdown small text ─────────────────────────── */
small, .stCaption, div[data-testid="stCaptionContainer"], div[data-testid="stCaptionContainer"] p {
    opacity: 1 !important;
    color: var(--ink-subtle) !important;
    font-size: 15px !important;
    letter-spacing: 0 !important;
}

/* ───────────────────────────────────────────────────────────── */
/*  PRODUCT-SPECIFIC CLASSES                                      */
/*  Semantic: tied to financial data severity, not marketing.     */
/* ───────────────────────────────────────────────────────────── */

/* ── Risk level badge ───────────────────────────────────────── */
.risk-badge {
    font-size: 2rem;
    font-weight: 400;
    font-family: var(--font-display);
    padding: 8px 0;
    margin-bottom: 4px;
}

.risk-CRITICAL { color: var(--color-critical); }
.risk-HIGH     { color: var(--color-high); }
.risk-MODERATE { color: var(--color-moderate); }
.risk-LOW      { color: var(--color-low); }

/* ── Anomaly severity rows ──────────────────────────────────── */
.severity-row {
    padding: var(--sp-sm) var(--sp-md);
    border-radius: var(--r-sm);
    margin: var(--sp-xxs) 0;
    font-size: 16px;
    line-height: 1.50;
    color: var(--ink-muted);
}

.severity-ANOMALY {
    background: #F9E6E0;
    border-left: 3px solid var(--color-critical);
}

.severity-WATCH {
    background: #FAEBDD;
    border-left: 3px solid var(--color-high);
}

.severity-NORMAL {
    background: #E6EFE3;
    border-left: 3px solid var(--color-low);
}

/* ── Payment action rows ────────────────────────────────────── */
.payment-row {
    padding: var(--sp-sm) var(--sp-md);
    border-radius: var(--r-sm);
    margin: var(--sp-xxs) 0;
    font-size: 16px;
    color: var(--ink-muted);
}

.pay-PAY_NOW {
    background: #E6EFE3;
    border-left: 3px solid var(--color-low);
}

.pay-SCHEDULED {
    background: #FAEBDD;
    border-left: 3px solid var(--color-high);
}

.pay-DEFER {
    background: var(--surface-1);
    border-left: 3px solid var(--hairline-strong);
    color: var(--ink-tertiary);
}

/* ── Narrative card ─────────────────────────────────────────── */
.narrative-card {
    background: var(--surface-1);
    border: 1px solid var(--hairline);
    border-radius: var(--r-lg);
    padding: var(--sp-md) var(--sp-lg);
    margin: var(--sp-xs) 0;
    line-height: 1.60;
    color: var(--ink-muted);
    font-size: 15px;
}

/* ── Fallback badge ─────────────────────────────────────────── */
.fallback-badge {
    font-size: 14px;
    color: var(--ink-tertiary);
    font-style: italic;
    margin-bottom: var(--sp-xs);
    font-family: var(--font-mono);
}

/* ── Grounding audit panel ──────────────────────────────────── */
.grounding-pass {
    color: var(--color-low);
    font-family: var(--font-mono);
    font-size: 14px;
    letter-spacing: 0;
}

.grounding-fail {
    color: var(--color-critical);
    font-family: var(--font-mono);
    font-size: 14px;
    letter-spacing: 0;
}

/* ── One collection / intervention box ─────────────────────── */
.intervention-box {
    background: var(--surface-2);
    border: 1px solid var(--primary);
    border-radius: var(--r-lg);
    padding: var(--sp-md) var(--sp-lg);
    margin: var(--sp-sm) 0;
}

/* ── Section eyebrow label ──────────────────────────────────── */
.section-label {
    font-size: 14px;
    font-weight: 500;
    letter-spacing: 0.4px;
    text-transform: uppercase;
    color: var(--ink-subtle);
    margin: var(--sp-md) 0 var(--sp-xxs) 0;
    font-family: var(--font-body);
}

/* ── GST Calendar ───────────────────────────────────────────── */
.gst-event {
    padding: var(--sp-sm) var(--sp-md);
    border-radius: var(--r-sm);
    margin: var(--sp-xxs) 0;
    font-size: 15px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    color: var(--ink-muted);
    line-height: 1.50;
}

.gst-urgent  { background: #F9E6E0; border-left: 3px solid var(--color-critical); }
.gst-upcoming{ background: #F8EEDA; border-left: 3px solid var(--color-moderate); }
.gst-future  { background: var(--surface-1); border-left: 3px solid var(--primary); }
.gst-overdue { background: #EFE6F4; border-left: 3px solid var(--color-purple); }

.gst-badge {
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.4px;
    padding: 2px var(--sp-xs);
    border-radius: var(--r-xs);
    text-transform: uppercase;
    font-family: var(--font-body);
    flex-shrink: 0;
}

.gst-badge-URGENT   { background: var(--color-critical); color: #fff; }
.gst-badge-UPCOMING { background: var(--color-moderate); color: #fff; }
.gst-badge-FUTURE   { background: var(--primary);        color: #fff; }
.gst-badge-OVERDUE  { background: var(--color-purple);   color: #fff; }

/* ── Bankability ────────────────────────────────────────────── */
.bankability-card {
    background: var(--surface-1);
    border: 1px solid var(--hairline);
    border-radius: var(--r-lg);
    padding: var(--sp-md) var(--sp-lg);
    margin: var(--sp-xs) 0;
}

.bankability-grade {
    font-size: 3rem;
    font-weight: 400;
    font-family: var(--font-display);
    line-height: 1;
}

.bankability-A { color: var(--color-low); }
.bankability-B { color: var(--color-info); }
.bankability-C { color: var(--color-moderate); }
.bankability-D { color: var(--color-high); }
.bankability-F { color: var(--color-critical); }

.bankability-blocker {
    background: #F8EEDA;
    border-left: 3px solid var(--color-high);
    border-radius: var(--r-xs);
    padding: var(--sp-xs) var(--sp-sm);
    margin: var(--sp-xxs) 0;
    font-size: 15px;
    color: var(--ink-muted);
}

.bankability-scheme {
    display: inline-block;
    background: #E6EFE3;
    color: var(--color-low);
    border: 1px solid rgba(39, 166, 68, 0.40);
    border-radius: var(--r-xs);
    padding: 2px var(--sp-xs);
    margin: 2px 3px;
    font-size: 14px;
    font-weight: 500;
    font-family: var(--font-body);
    letter-spacing: 0;
}

/* ── What-If result ─────────────────────────────────────────── */
.whatif-result-box {
    background: var(--surface-2);
    border: 1px solid var(--primary);
    border-radius: var(--r-lg);
    padding: var(--sp-md) var(--sp-lg);
    margin: var(--sp-sm) 0;
}

.whatif-label {
    font-size: 14px;
    font-weight: 500;
    letter-spacing: 0.4px;
    text-transform: uppercase;
    color: var(--primary-hover);
    margin-bottom: var(--sp-xs);
    font-family: var(--font-body);
}

/* ── Plotly chart background ────────────────────────────────── */
.js-plotly-plot .plotly,
.js-plotly-plot .plotly .bg {
    background: var(--canvas) !important;
}

/* ───────────────────────────────────────────────────────────── */
/*  FRAME: left menu, right tabs, one page at a time              */
/* ───────────────────────────────────────────────────────────── */
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"] { display: none !important; }
[data-testid="stHeader"] { background: transparent !important; height: 0 !important; min-height: 0 !important; }
[data-testid="stMainBlockContainer"] { max-width: 1500px; padding: 34px 40px 40px; }
.stApp:has(.st-key-left_menu) [data-testid="stMainBlockContainer"] { padding-left: calc(var(--menu-w) + 44px); padding-right: calc(var(--tabs-w) + 44px); max-width: 1640px; padding-top: 4px; }
.st-key-page_dashboard { margin-top: -28px; }

.st-key-left_menu { position: fixed; z-index: 50; left: 0; top: 0; bottom: 0; width: var(--menu-w) !important; background: #F3ECE5; gap: 6px !important; align-items: center; overflow-y: auto; scrollbar-width: none; padding-bottom: 14px; }
.st-key-left_menu > * { width: 100% !important; }
.logo { height: 124px; margin-right: 10px; background: var(--green); color: #E8C7AD; border-radius: 0 0 26px 0; font: 38px var(--font-display); letter-spacing: -.08em; text-align: center; padding-top: 26px; margin-bottom: 14px; line-height: 1.1; }
.logo span { display: block; font-size: 17px; }
.st-key-left_menu .stButton { display: flex; justify-content: center; width: 100%; }
.st-key-left_menu .stButton > button { width: 108px; min-height: 76px; border: 0 !important; background: transparent !important; border-radius: 14px !important; padding: 6px 2px !important; }
.st-key-left_menu .stButton > button:hover { background: #EADFD5 !important; }
.st-key-left_menu .stButton > button > div, .st-key-left_menu .stButton > button > div > span { display: flex; flex-direction: column; align-items: center; gap: 5px; }
.st-key-left_menu .stButton p { font-size: 13.5px !important; text-transform: uppercase; letter-spacing: .04em; }
.st-key-left_menu [data-testid="stIconMaterial"] { font-size: 27px !important; font-weight: 300; margin: 0 !important; }

.st-key-right_tabs { position: fixed; z-index: 40; right: 0; top: 104px; width: var(--tabs-w) !important; gap: 8px !important; counter-reset: tab; }
.st-key-right_tabs .stButton { display: flex; justify-content: flex-end; width: 100%; }
.st-key-right_tabs .stButton > button { counter-increment: tab; width: var(--tabs-w); min-height: 86px; border: 0 !important; border-radius: 20px 0 0 20px !important; background: #EFE6DE !important; color: #6B5A4D !important; flex-direction: column; padding: 4px !important; }
.st-key-right_tabs .stButton > button * { color: #6B5A4D !important; }
.st-key-right_tabs .stButton > button::before { content: counter(tab, decimal-leading-zero); font: 25px var(--font-display); font-variant-numeric: lining-nums; }
.st-key-right_tabs .stButton > button:hover { background: var(--peach) !important; }
.st-key-right_tabs .stButton p { font-size: 13px !important; text-transform: uppercase; letter-spacing: .04em; }

/* ───────────────────────────────────────────────────────────── */
/*  DASHBOARD                                                     */
/* ───────────────────────────────────────────────────────────── */
.eyebrow { text-transform: uppercase; letter-spacing: .09em; font-size: 16px; color: var(--ink); }
.icon { font-family: 'Material Symbols Rounded'; font-style: normal; font-size: 25px; line-height: 1; letter-spacing: normal; text-transform: none; white-space: nowrap; font-feature-settings: 'liga'; }
.row-head { display: flex; justify-content: space-between; align-items: baseline; color: var(--ink-subtle); margin-bottom: 8px; }

.brand { color: var(--copper); letter-spacing: .2em; text-transform: uppercase; font-size: 16px; padding-top: 10px; }
.cover h1 { font-size: 80px; line-height: 1; letter-spacing: -.02em; margin: 10px 0 0; padding: 0; }
.planner { color: var(--copper); text-transform: uppercase; letter-spacing: .42em; font-size: 20px; margin: 12px 0 26px 4px; }
.cover-row { display: flex; justify-content: space-between; gap: 14px; }
.cover-row p { font-size: 18px; line-height: 1.7; margin: 34px 0 0 4px; white-space: nowrap; }
.arch { position: relative; flex: 0 1 200px; height: 368px; margin-right: 14px; }
.arch::before { content: ""; position: absolute; inset: -14px -14px 14px 14px; border: 1px solid #CFA88C; border-radius: 110px 0 14px 14px; }
.arch div { position: absolute; inset: 0; border-radius: 110px 6px 14px 14px; background: #E0D6C8 url(app/static/vase.jpg) 50% 70% / cover; }

.top-line { display: flex; justify-content: space-between; align-items: center; }
.top-line i { color: #B3714B; font-style: normal; margin-right: 8px; }
.date { text-align: right; text-transform: uppercase; letter-spacing: .05em; line-height: 1.25; }
.date small { display: block; text-transform: none; letter-spacing: 0; }
.st-key-top_line > :first-child { flex: 1; }
.st-key-dash_menu button { width: 46px; height: 46px; border-radius: 50% !important; background: var(--peach) !important; border: 0 !important; padding: 0 !important; }

.st-key-cash_card { background: linear-gradient(120deg, #2C4736, #1F3427); border-radius: 20px; padding: 22px 0 12px; box-shadow: 0 14px 30px #1F342733; overflow: hidden; gap: 2px !important; }
.cash-top { display: flex; justify-content: space-between; padding: 0 28px; color: var(--cream); }
.cash-top .eyebrow { color: var(--cream); }
.cash-top .big { white-space: nowrap; font: 46px/1.2 var(--font-display); font-variant-numeric: lining-nums; }
.cash-top .aside { text-align: right; color: #CFE0CB; }
.cash-chart { position: relative; margin-top: -14px; }
.cash-chart img { display: block; width: 100%; }
.cash-chart span { position: absolute; transform: translateY(-112%); color: #FBF1E7; font-size: 15px; white-space: nowrap; }
.cash-chart i { position: absolute; width: 10px; height: 10px; margin: -5px 0 0 -5px; border-radius: 50%; background: #FFF4EA; box-shadow: 0 0 0 6px #FFE9D555; }
.st-key-cash_card [data-testid="stButtonGroup"], .st-key-cash_card [data-testid="stSegmentedControl"] { padding: 0 22px; }
.st-key-cash_card button { background: transparent !important; border: 0 !important; border-radius: 14px !important; min-height: 32px !important; padding: 2px 26px !important; }
.st-key-cash_card button * { color: var(--cream) !important; font-size: 16px !important; }
.st-key-cash_card button:hover { background: #ffffff14 !important; }
.st-key-cash_card button[aria-checked="true"], .st-key-cash_card button[kind$="Active"] { background: #ffffff2b !important; }

.snap { display: grid; grid-template-columns: 1fr 1fr; gap: 14px 16px; }
.snap .card { position: relative; background: var(--surface-1); border: 1px solid var(--hairline); border-radius: 16px; padding: 14px 84px 12px 22px; box-shadow: 0 6px 18px #6A4F3510; }
.snap .card b { display: block; font: 30px/1.35 var(--font-display); font-variant-numeric: lining-nums; }
.snap .card small { display: block; }
.snap .card i { position: absolute; right: 20px; top: calc(50% - 28px); width: 56px; height: 56px; border-radius: 50%; display: grid; place-items: center; }
.sage { background: #CFDCCB; } .peach { background: #ECD0BB; }

.st-key-next_step { background: linear-gradient(150deg, #304C3A, #22392B); border-radius: 18px; padding: 24px 26px !important; min-height: 230px; justify-content: center; }
.st-key-next_step i { color: #E8C7AD; font-style: normal; font-size: 20px; }
.st-key-next_step p { color: #F3DCC8 !important; }
.st-key-next_step [data-testid="stHtml"] p { text-transform: uppercase; letter-spacing: .09em; line-height: 1.7; margin: 8px 0 0; overflow-wrap: anywhere; }
.st-key-next_step button, .st-key-dash_see_all button { background: transparent !important; border: 0 !important; padding: 0 !important; min-height: 0 !important; }
.st-key-next_step button p { text-decoration: underline; text-underline-offset: 5px; }
.st-key-dash_see_all button p { color: var(--ink-subtle) !important; }

.priority { display: flex; gap: 14px; padding: 9px 0 8px; align-items: center; line-height: 1.3; }
.priority em { font: 30px var(--font-display); font-variant-numeric: lining-nums; color: #A9673F; width: 44px; flex: none; }
.priority > div { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.priority small { display: block; }
.priority s { display: block; height: 4px; border-radius: 4px; background: #E9DED4; margin-top: 6px; }
.priority u { display: block; height: 4px; border-radius: 4px; background: #C98F6D; }
.priority > span { font-size: 15px; white-space: nowrap; }

.month { display: grid; grid-template-columns: repeat(7, 1fr); text-align: center; row-gap: 2px; font-size: 16px; }
.month > * { position: relative; height: 34px; line-height: 33px; }
.month b { font-weight: 500; font-size: 14px; }
.month .other { color: #857A6F; }
.month .today { width: 34px; margin: 0 auto; border-radius: 50%; background: var(--green); color: var(--cream); }
.month .due::after { content: ""; position: absolute; left: calc(50% - 3px); bottom: 0; width: 6px; height: 6px; border-radius: 50%; background: #B3562C; }
.month .today.due::after { bottom: 3px; background: #F0B48C; }

.st-key-quick .stButton > button { background: var(--surface-2) !important; border: 0 !important; border-radius: 16px !important; min-height: 62px; justify-content: flex-start; }
.stApp .st-key-quick .stButton > button { padding: 0 14px !important; }
.st-key-quick .stButton > button > div { flex: 1; justify-content: flex-start !important; }
.st-key-quick .stButton > button span:has(> [data-testid="stIconMaterial"]) { margin: 0 !important; width: auto !important; min-width: 40px; flex: none; }
.st-key-quick .stButton > button > div > span { display: flex; align-items: center; justify-content: flex-start; gap: 12px; }
.st-key-quick .stButton > button:hover { background: var(--peach) !important; }
.st-key-quick .stButton > button::after { content: "›"; margin-left: auto; font-size: 24px; }
.st-key-quick [data-testid="stIconMaterial"] { width: 40px; height: 40px; border-radius: 50%; background: var(--green); color: var(--cream) !important; flex: none; display: grid !important; place-items: center; font-size: 21px !important; margin: 0 !important; }
.st-key-quick_bill [data-testid="stIconMaterial"], .st-key-quick_claim [data-testid="stIconMaterial"] { background: #A9673F; }

button:focus-visible, a:focus-visible { outline: 3px solid var(--copper) !important; outline-offset: 2px; }

/* ── Smaller screens ────────────────────────────────────────── */
@media (max-width: 1240px) {
    .st-key-right_tabs { display: none !important; }
    .stApp:has(.st-key-left_menu) [data-testid="stMainBlockContainer"] { padding-right: 32px; }
}
@media (max-width: 1000px) {
    .st-key-page_dashboard [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"]) { flex-wrap: wrap; }
    .st-key-page_dashboard [data-testid="stColumn"] { min-width: 100% !important; }
    .st-key-quick [data-testid="stColumn"] { min-width: 40% !important; }
}
@media (max-width: 700px) {
    .st-key-left_menu { flex-direction: row !important; flex-wrap: nowrap !important; bottom: auto; right: 0; width: 100% !important; height: 74px; overflow-x: auto; padding: 0; }
    .st-key-left_menu > * { width: auto !important; flex: none; }
    .st-key-left_menu .stButton > button { width: 92px; min-height: 66px; }
    .logo { display: none; }
    .stApp:has(.st-key-left_menu) [data-testid="stMainBlockContainer"] { padding: 96px 16px 24px; }
    .snap { grid-template-columns: 1fr; }
    .st-key-cash_card button { padding: 2px 12px !important; }
}
@media (max-height: 760px) {
    .logo { height: 84px; padding-top: 12px; margin-bottom: 4px; }
    .st-key-left_menu .stButton > button { min-height: 62px; }
    .st-key-right_tabs { top: 60px; }
    .st-key-right_tabs .stButton > button { min-height: 74px; }
}

</style>
"""


def inject_styles() -> None:
    """
    Inject the design system CSS into the Streamlit app.
    Call exactly once at the top of app.py.
    """
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


def risk_badge_html(risk_level: str, risk_score: int) -> str:
    """
    Return HTML for the hero risk badge.
    risk_level must be one of: CRITICAL, HIGH, MODERATE, LOW
    """
    return (
        f'<div class="risk-badge risk-{risk_level}">'
        f'{RISK[risk_level]} risk&nbsp;&nbsp;{risk_score}/100'
        f'</div>'
    )


def severity_row_html(content: str, severity: str) -> str:
    """
    Wrap content HTML in a severity-coloured row div.
    severity must be one of: ANOMALY, WATCH, NORMAL
    """
    return (
        f'<div class="severity-row severity-{severity}">'
        f'{content}'
        f'</div>'
    )


def payment_row_html(content: str, action: str) -> str:
    """
    Wrap content HTML in a payment-action-coloured row div.
    action must be one of: PAY_NOW, SCHEDULED, DEFER
    """
    return (
        f'<div class="payment-row pay-{action}">'
        f'{content}'
        f'</div>'
    )
