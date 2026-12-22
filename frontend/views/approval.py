from __future__ import annotations

import streamlit as st

import api_client as api
from ui import header, pill, report_markdown, require_workflow


def render() -> None:
    header("Approval and Review", "Approve, request changes, or reject. The workflow is paused at a persisted checkpoint.")
    workflow_id = require_workflow()
    if not workflow_id:
        return
    try:
        status = api.status(workflow_id)
        report = api.report(workflow_id)
    except api.ApiError as exc:
        st.error(str(exc))
        return
    wf_status = status["workflow"]["status"]
    st.markdown(f"Workflow `{workflow_id}` {pill(wf_status)} &nbsp; approval {pill(status.get('approval_status'))}",
                unsafe_allow_html=True)

    if wf_status == "interrupted":
        st.warning("This workflow was interrupted (e.g. the server restarted mid-run). Resume it from its last checkpoint.")
        if st.button("Resume from checkpoint", type="primary"):
            _act(lambda: api.resume(workflow_id))
        return
    if wf_status != "awaiting_approval":
        messages = {"running": "Agents are still working — the approval step appears when the Reviewer is done.",
                    "completed": "This report has been approved.", "rejected": "This report was rejected.",
                    "failed": f"Workflow failed: {status['workflow'].get('error')}"}
        st.info(messages.get(wf_status, f"Status: {wf_status}"))
        _history(report)
        return

    review = (report.get("reviewer_feedback") or [{}])[-1]
    left, right = st.columns([3, 2])
    with left:
        with st.container(height=560, border=False):
            report_markdown(report.get("draft") or "")
    with right:
        st.markdown(f"**Reviewer verdict** {pill(review.get('decision'))}", unsafe_allow_html=True)
        st.caption(review.get("summary", ""))
        if status["execution_metadata"].get("review_limit_reached"):
            st.warning("The review limit was reached; open reviewer issues remain.")
        for issue in review.get("issues", []):
            st.markdown(f"- **{issue['severity']}** · {issue['description']}")
        st.divider()
        if st.button("Approve report", type="primary", width="stretch"):
            _act(lambda: api.approve(workflow_id, "approve"))
        with st.form("changes"):
            feedback = st.text_area("Request changes", placeholder="e.g. Add a section comparing regions; cite more recent sources.")
            submitted = st.form_submit_button("Send feedback to agents", width="stretch")
        st.caption(f"Revision rounds used: {status.get('human_revision_count', 0)}")
        if submitted:
            if len(feedback.strip()) < 3:
                st.error("Please enter feedback.")
            else:
                _act(lambda: api.request_changes(workflow_id, feedback.strip()))
        if st.button("Reject report", width="stretch"):
            _act(lambda: api.approve(workflow_id, "reject"))
    _history(report)


def _act(call) -> None:
    try:
        result = call()
        st.success(result.get("message", "Submitted."))
        st.rerun()
    except api.ApiError as exc:
        st.error(str(exc))


def _history(report: dict) -> None:
    if report.get("human_feedback"):
        st.markdown("##### Your previous feedback")
        for item in report["human_feedback"]:
            st.markdown(f"- (draft v{item.get('draft_version')}) {item['feedback']}")
