"""Shared styling and small UI components."""

from __future__ import annotations

import html
from typing import Any

import streamlit as st

NAVY = "#0F172A"
BLUE = "#1E3A8A"
BLUE_LIGHT = "#3B82F6"
GOLD = "#C9A227"

STATUS_COLORS = {
    "pending": ("#F1F5F9", "#475569"),
    "queued": ("#F1F5F9", "#475569"),
    "running": ("#DBEAFE", "#1E40AF"),
    "waiting": ("#FEF3C7", "#92400E"),
    "awaiting_approval": ("#FEF3C7", "#92400E"),
    "completed": ("#DCFCE7", "#166534"),
    "approved": ("#DCFCE7", "#166534"),
    "APPROVED": ("#DCFCE7", "#166534"),
    "failed": ("#FEE2E2", "#991B1B"),
    "rejected": ("#FEE2E2", "#991B1B"),
    "REVISION_REQUIRED": ("#FFEDD5", "#9A3412"),
    "interrupted": ("#FFEDD5", "#9A3412"),
    "skipped": ("#F8FAFC", "#94A3B8"),
    "started": ("#E0E7FF", "#3730A3"),
    "submitted": ("#FEF3C7", "#92400E"),
    "resumed": ("#E0E7FF", "#3730A3"),
}

AGENT_LABELS = {
    "supervisor": "Supervisor",
    "researcher": "Researcher",
    "analyst": "Data Analyst",
    "writer": "Writer",
    "reviewer": "Reviewer",
    "human_approval": "Human Approval",
    "human": "Human",
    "system": "System",
    "finalize": "Finalize",
    "rejected": "Rejected",
    "failed": "Failed",
}

CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"], .stMarkdown, .stTextInput, .stTextArea {{ font-family: 'Inter', system-ui, sans-serif; }}
.block-container {{ padding-top: 2rem; max-width: 1280px; }}
section[data-testid="stSidebar"] {{ background: {NAVY}; }}
section[data-testid="stSidebar"] * {{ color: #E2E8F0; }}
section[data-testid="stSidebar"] .stRadio label p {{ font-size: 0.95rem; }}
section[data-testid="stSidebar"] [data-baseweb="select"] * {{ color: {NAVY}; }}
.ah-brand {{ font-size: 1.5rem; font-weight: 700; letter-spacing: -0.02em; color: #fff; }}
.ah-brand span {{ color: {GOLD}; }}
.ah-tag {{ font-size: 0.78rem; color: #94A3B8; margin-top: -4px; }}
.ah-header h1 {{ font-size: 1.75rem; font-weight: 700; color: {NAVY}; margin-bottom: 0; letter-spacing: -0.02em; }}
.ah-header p {{ color: #64748B; margin-top: 0.25rem; }}
.ah-header .bar {{ width: 48px; height: 3px; background: {GOLD}; border-radius: 2px; margin: 0.4rem 0 1.2rem; }}
.ah-card {{ background: #fff; border: 1px solid #E2E8F0; border-radius: 12px; padding: 1rem 1.1rem;
           box-shadow: 0 1px 2px rgba(15,23,42,0.04); height: 100%; }}
.ah-card .label {{ font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.06em; color: #64748B; }}
.ah-card .value {{ font-size: 1.45rem; font-weight: 700; color: {NAVY}; margin-top: 2px; }}
.ah-card .sub {{ font-size: 0.8rem; color: #64748B; }}
.ah-pill {{ display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; }}
.ah-agent {{ border: 1px solid #E2E8F0; border-radius: 12px; padding: 0.8rem; background: #fff; }}
.ah-agent.running {{ border-color: {BLUE_LIGHT}; box-shadow: 0 0 0 3px rgba(59,130,246,0.15); }}
.ah-agent.waiting {{ border-color: {GOLD}; box-shadow: 0 0 0 3px rgba(201,162,39,0.18); }}
.ah-agent .name {{ font-weight: 600; color: {NAVY}; }}
.ah-agent .task {{ font-size: 0.78rem; color: #64748B; margin-top: 4px; min-height: 2.2em; }}
.ah-banner {{ border-left: 4px solid {GOLD}; background: #FFFBEB; padding: 0.6rem 0.9rem; border-radius: 6px;
             color: #78350F; font-size: 0.88rem; margin-bottom: 1rem; }}
.ah-event {{ font-size: 0.85rem; padding: 6px 0; border-bottom: 1px solid #F1F5F9; }}
.ah-event code {{ font-size: 0.75rem; }}
section[data-testid="stSidebar"] code {{ background: #1E293B; color: {GOLD} !important; }}
.ah-card .value.small {{ font-size: 1rem; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
[class*="st-key-ah_report"] h1 {{ font-size: 1.7rem; color: {NAVY}; }}
[class*="st-key-ah_report"] h2 {{ font-size: 1.25rem; color: {BLUE}; border-bottom: 1px solid #E2E8F0; padding-bottom: 4px; margin-top: 1.2rem; }}
[class*="st-key-ah_report"] h3 {{ font-size: 1.05rem; }}
[class*="st-key-ah_report"] blockquote {{ border-left: 3px solid {GOLD}; background: #FFFBEB; }}
div.stButton > button[kind="primary"] {{ background: {BLUE}; border-color: {BLUE}; }}
div.stButton > button[kind="primary"]:hover {{ background: {NAVY}; border-color: {NAVY}; }}
</style>
"""


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def header(title: str, subtitle: str) -> None:
    st.markdown(
        f'<div class="ah-header"><h1>{html.escape(title)}</h1><p>{html.escape(subtitle)}</p>'
        f'<div class="bar"></div></div>',
        unsafe_allow_html=True,
    )


def pill(status: str | None) -> str:
    status = status or "pending"
    bg, fg = STATUS_COLORS.get(status, ("#F1F5F9", "#334155"))
    label = status.replace("_", " ")
    return f'<span class="ah-pill" style="background:{bg};color:{fg}">{html.escape(label)}</span>'


def metric_card(label: str, value: Any, sub: str = "") -> str:
    return (f'<div class="ah-card"><div class="label">{html.escape(label)}</div>'
            f'<div class="value{" small" if len(str(value)) > 14 else ""}">{html.escape(str(value))}</div><div class="sub">{html.escape(sub)}</div></div>')


def cards(items: list[tuple[str, Any, str]]) -> None:
    cols = st.columns(len(items))
    for col, (label, value, sub) in zip(cols, items):
        col.markdown(metric_card(label, value, sub), unsafe_allow_html=True)


def demo_banner(health: dict[str, Any] | None) -> None:
    if not health or not health.get("demo_mode"):
        return
    parts = []
    if health.get("llm_mock"):
        parts.append("LLM is the deterministic demo model (set <code>GROQ_API_KEY</code>)")
    if health.get("search_mock"):
        parts.append("web search returns labelled placeholder results (set <code>TAVILY_API_KEY</code>)")
    st.markdown(
        '<div class="ah-banner"><b>Demo mode</b> — ' + "; ".join(parts)
        + ". Dataset analysis always uses real Pandas calculations.</div>",
        unsafe_allow_html=True,
    )


def require_workflow() -> str | None:
    workflow_id = st.session_state.get("workflow_id")
    if not workflow_id:
        st.info("Start a task on **Dashboard / New Task** or pick one from **Execution History**.")
    return workflow_id


def report_markdown(markdown_text: str) -> None:
    """Render a report with scaled, branded headings."""
    with st.container(border=True, key=f"ah_report_{abs(hash(markdown_text)) % 10**8}"):
        st.markdown(markdown_text)
