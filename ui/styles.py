"""Visual system for the inspection desk."""

from __future__ import annotations

import streamlit as st


def inject_css() -> None:
    st.markdown(
        """
        <style>
        [data-testid="stSidebar"] {
            background: #0f172a;
            color: #e2e8f0;
        }
        [data-testid="stSidebar"] p,
        [data-testid="stSidebar"] label,
        [data-testid="stSidebar"] [data-testid="stCaptionContainer"] {
            color: #e2e8f0;
        }
        [data-testid="stSidebar"] [data-testid="stRadio"] label {
            padding: 0.35rem 0.55rem;
            border-radius: 8px;
        }
        [data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) {
            background: #115e59;
            color: #ffffff;
            outline: 2px solid #5eead4;
            outline-offset: 1px;
        }
        [data-testid="stSidebar"] [data-testid="stRadio"] label:has(input:checked) p {
            color: #ffffff;
            font-weight: 700;
        }
        [data-testid="stSidebar"] hr {
            border-color: #334155;
        }
        .block-container {
            padding-top: 1.4rem;
            padding-bottom: 3rem;
            max-width: 1180px;
        }
        h1, h2, h3 {
            letter-spacing: -0.02em;
            font-weight: 650;
        }
        [data-testid="stWidgetLabel"] p,
        [data-testid="stMarkdownContainer"] p,
        [data-testid="stCaptionContainer"] {
            color: #142033;
        }
        [data-testid="stTextInput"] input,
        [data-testid="stNumberInput"] input,
        [data-testid="stTextArea"] textarea,
        [data-testid="stSelectbox"] [data-baseweb="select"] > div {
            color: #142033 !important;
            background-color: #ffffff !important;
        }
        [data-testid="stTextInput"] input::placeholder,
        [data-testid="stTextArea"] textarea::placeholder {
            color: #526174 !important;
            opacity: 1;
        }
        [data-testid="stTextInput"] input:disabled,
        [data-testid="stNumberInput"] input:disabled,
        [data-testid="stTextArea"] textarea:disabled {
            color: #475569 !important;
            background-color: #e8edf4 !important;
            opacity: 1 !important;
        }
        [data-testid="stDataFrame"] {
            color: #142033;
        }
        button:focus-visible, input:focus-visible, textarea:focus-visible,
        [role="radio"]:focus-visible, [role="checkbox"]:focus-visible {
            outline: 3px solid #0f766e !important;
            outline-offset: 2px !important;
        }
        .qc-card {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 14px;
            padding: 1rem 1.1rem 0.9rem 1.1rem;
            margin-bottom: 0.8rem;
        }
        .qc-kicker {
            color: #0f766e;
            font-size: 0.78rem;
            font-weight: 700;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            margin-bottom: 0.25rem;
        }
        .qc-muted {
            color: #475569;
            font-size: 0.95rem;
            line-height: 1.45;
        }
        .qc-banner {
            border-radius: 12px;
            padding: 0.75rem 0.9rem;
            font-weight: 650;
            margin: 0.4rem 0 0.8rem 0;
        }
        .qc-banner.warn {
            background: #fff7ed;
            color: #9a3412;
            border: 1px solid #fdba74;
        }
        .qc-banner.bad {
            background: #fef2f2;
            color: #991b1b;
            border: 1px solid #fecaca;
        }
        .qc-banner.ok {
            background: #f0fdfa;
            color: #115e59;
            border: 1px solid #99f6e4;
        }
        .qc-pill {
            display: inline-block;
            border-radius: 999px;
            padding: 0.12rem 0.55rem;
            font-size: 0.75rem;
            font-weight: 700;
            letter-spacing: 0.03em;
            margin-right: 0.35rem;
        }
        .pill-auto { background: #dbeafe; color: #1e3a8a; }
        .pill-manual { background: #ede9fe; color: #5b21b6; }
        .pill-geometry { background: #e2e8f0; color: #0f172a; }
        .pill-unavailable { background: #f1f5f9; color: #526174; }
        div[data-testid="stMetric"] {
            background: #ffffff;
            border: 1px solid #e2e8f0;
            border-radius: 12px;
            padding: 0.4rem 0.6rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def card(title: str, body: str, kicker: str = "") -> None:
    kicker_html = f'<div class="qc-kicker">{kicker}</div>' if kicker else ""
    st.markdown(
        f'<div class="qc-card">{kicker_html}<h3 style="margin:0 0 0.35rem 0;">{title}</h3>'
        f'<div class="qc-muted">{body}</div></div>',
        unsafe_allow_html=True,
    )


def banner(kind: str, text: str) -> None:
    st.markdown(f'<div class="qc-banner {kind}">{text}</div>', unsafe_allow_html=True)
