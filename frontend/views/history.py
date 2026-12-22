from __future__ import annotations

import streamlit as st

import api_client as api
from ui import header, pill


def render() -> None:
    header("Execution History", "All workflows persisted in SQLite. Select one to inspect it across the workspace.")
    try:
        workflows = api.list_workflows(100)
    except api.ApiError as exc:
        st.error(str(exc))
        return
    if not workflows:
        st.info("No workflows yet.")
        return
    for wf in workflows:
        with st.container(border=True):
            left, mid, right = st.columns([6, 2, 1.3])
            left.markdown(f"**{wf['user_request'][:140]}**")
            left.caption(f"`{wf['id']}` · {wf['created_at'][:19].replace('T', ' ')} UTC"
                         + (f" · 📄 {wf['file_name']}" if wf.get("file_name") else "")
                         + (" · demo mode" if wf.get("demo_mode") else ""))
            mid.markdown(pill(wf["status"]), unsafe_allow_html=True)
            if wf.get("error"):
                mid.caption(wf["error"][:80])
            if right.button("Open", key=f"open_{wf['id']}", width="stretch"):
                st.session_state["workflow_id"] = wf["id"]
                st.session_state["_goto_page"] = "Agent Activity"
                st.rerun()
