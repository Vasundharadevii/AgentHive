from __future__ import annotations

import streamlit as st

import api_client as api
from ui import header, pill, report_markdown, require_workflow


def render() -> None:
    header("Report Preview", "The Writer's latest draft, or the final report once you approve it.")
    workflow_id = require_workflow()
    if not workflow_id:
        return
    try:
        data = api.report(workflow_id)
    except api.ApiError as exc:
        st.error(str(exc))
        return
    report = data.get("final_report") or data.get("draft")
    if not report:
        st.info("No draft yet — the Writer runs after research and analysis complete.")
        return
    is_final = bool(data.get("final_report"))
    st.markdown(f"{pill('approved' if is_final else data.get('approval_status'))} &nbsp; "
                f"draft v{data['draft_version']} · {'final report' if is_final else 'not yet approved'}",
                unsafe_allow_html=True)
    col_md, col_pdf, _ = st.columns([1, 1, 3])
    try:
        col_md.download_button("Download Markdown", api.download(workflow_id, "md"),
                               file_name=f"agenthive_report_{workflow_id}.md", mime="text/markdown",
                               width="stretch")
        col_pdf.download_button("Download PDF", api.download(workflow_id, "pdf"),
                                file_name=f"agenthive_report_{workflow_id}.pdf", mime="application/pdf",
                                width="stretch", type="primary")
    except api.ApiError as exc:
        st.error(f"Download unavailable: {exc}")
    st.divider()
    report_markdown(report)
