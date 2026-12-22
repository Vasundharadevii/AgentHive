from __future__ import annotations

import html
import json
from typing import Any

import streamlit as st

import api_client as api
from ui import AGENT_LABELS, header, pill, require_workflow

ICONS = {"started": "▶", "completed": "✔", "failed": "✖", "awaiting_approval": "⏸", "submitted": "✎",
         "resumed": "↻", "rejected": "■"}


def agent_board(agents: list[dict[str, Any]]) -> None:
    cols = st.columns(len(agents))
    for col, agent in zip(cols, agents):
        duration = f"{agent['last_duration_ms']:,} ms" if agent.get("last_duration_ms") is not None else ""
        col.markdown(
            f'<div class="ah-agent {agent["status"]}"><div class="name">{AGENT_LABELS.get(agent["agent"], agent["agent"])}</div>'
            f'<div style="margin-top:6px">{pill(agent["status"])}</div>'
            f'<div class="task">{html.escape((agent.get("last_task") or "")[:90])}</div>'
            f'<div class="task">runs: {agent["runs"]} {("· " + duration) if duration else ""}</div></div>',
            unsafe_allow_html=True,
        )


def render() -> None:
    header("Agent Activity", "Real execution events recorded by each LangGraph node as it runs.")
    workflow_id = require_workflow()
    if workflow_id:
        _live(workflow_id)


@st.fragment(run_every=2)
def _live(workflow_id: str) -> None:
    try:
        activity = api.agents(workflow_id)
        status = api.status(workflow_id)
    except api.ApiError as exc:
        st.error(str(exc))
        return
    st.markdown(f"Workflow `{workflow_id}` &nbsp; {pill(status['workflow']['status'])}", unsafe_allow_html=True)
    agent_board(activity["agents"])
    st.write("")

    left, right = st.columns([3, 2])
    with left:
        st.markdown("##### Execution timeline")
        for event in activity["events"]:
            detail = event.get("detail")
            label = AGENT_LABELS.get(event["agent"], event["agent"])
            icon = ICONS.get(event["event_type"], "•")
            time_str = event["ts"][11:19]
            duration = f" · {event['duration_ms']:,} ms" if event.get("duration_ms") else ""
            st.markdown(
                f'<div class="ah-event">{icon} <code>{time_str}</code> <b>{label}</b> {pill(event["event_type"])}'
                f' {html.escape(event.get("task") or "")}{duration}</div>',
                unsafe_allow_html=True,
            )
            if detail and event["event_type"] in ("completed", "failed", "awaiting_approval", "submitted"):
                with st.expander("details", expanded=event["event_type"] == "failed"):
                    st.code(json.dumps(detail, indent=2)[:3000], language="json")
    with right:
        plan = status.get("execution_plan")
        st.markdown("##### Supervisor plan")
        if plan:
            st.write(f"**Objective:** {plan['objective']}")
            st.write(f"**Research:** {'yes' if plan['needs_research'] else 'no'} · "
                     f"**Analysis:** {'yes' if plan['needs_analysis'] else 'no'}")
            if plan.get("research_queries"):
                st.write("**Queries:** " + "; ".join(plan["research_queries"]))
            if plan.get("rationale"):
                st.caption(plan["rationale"])
        else:
            st.caption("Planning…")
        st.markdown("##### Reviewer feedback")
        for review in activity["reviewer_feedback"]:
            st.markdown(f"Attempt {review['attempt']} · draft v{review['draft_version']} {pill(review['decision'])}",
                        unsafe_allow_html=True)
            st.caption(review.get("summary", ""))
            for issue in review.get("issues", []):
                st.markdown(f"- **{issue['severity']}** · {issue['category']} → *{issue['target_agent']}*: {issue['description']}")
        if not activity["reviewer_feedback"]:
            st.caption("No reviews yet.")
        st.markdown("##### Errors & warnings")
        errors = status.get("errors") or []
        for err in errors:
            (st.error if not err.get("recoverable", True) else st.warning)(f"{err['agent']}: {err['message']}")
        if not errors:
            st.caption("None.")
        meta = status.get("execution_metadata", {})
        st.markdown("##### Observability")
        st.caption(f"Langfuse: {'enabled' if meta.get('langfuse_enabled') else 'disabled'}"
                   + (f" · trace `{meta['trace_id']}`" if meta.get("trace_id") else ""))
