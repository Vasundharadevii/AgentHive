"""AgentHive — Streamlit frontend. Run: streamlit run frontend/app.py"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import api_client as api  # noqa: E402
from ui import demo_banner, inject_css, pill  # noqa: E402
from views import activity, analysis, approval, dashboard, history, report, research  # noqa: E402

st.set_page_config(page_title="AgentHive", page_icon="⬡", layout="wide")
inject_css()

PAGES = {
    "Dashboard / New Task": dashboard.render,
    "Research Workspace": research.render,
    "Data Analysis": analysis.render,
    "Agent Activity": activity.render,
    "Report Preview": report.render,
    "Approval and Review": approval.render,
    "Execution History": history.render,
}

try:
    health = api.health()
    backend_error = None
except api.ApiError as exc:
    health, backend_error = None, str(exc)

with st.sidebar:
    st.markdown('<div class="ah-brand">Agent<span>Hive</span></div>'
                '<div class="ah-tag">Supervisor-led multi-agent intelligence</div>', unsafe_allow_html=True)
    st.write("")
    if "_goto_page" in st.session_state:  # navigation requested by a view on the previous run
        st.session_state["page"] = st.session_state.pop("_goto_page")
    page = st.radio("Navigate", list(PAGES), key="page", label_visibility="collapsed")
    st.divider()
    workflow_id = st.session_state.get("workflow_id")
    st.caption("Selected workflow")
    st.markdown(f"`{workflow_id}`" if workflow_id else "—")
    st.divider()
    st.caption("Backend")
    if health:
        st.markdown(pill("completed") + " API online", unsafe_allow_html=True)
        st.caption(f"LLM: {health['llm_provider']} · {health['llm_model']}")
        st.caption(f"Search: {health['search_provider']}")
        st.caption("Langfuse: " + ("enabled" if health["langfuse_enabled"] else "disabled"))
    else:
        st.markdown(pill("failed") + " API offline", unsafe_allow_html=True)

if backend_error:
    st.error(backend_error)
    st.stop()

demo_banner(health)
PAGES[page]()
