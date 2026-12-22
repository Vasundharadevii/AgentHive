from __future__ import annotations

import streamlit as st

import api_client as api
from ui import AGENT_LABELS, cards, header, pill
from views.activity import agent_board

EXAMPLES = [
    "Research the latest developments in the AI industry, analyze the uploaded dataset, identify important "
    "trends, compare the findings and prepare a professional business report.",
    "Research the latest developments in Generative AI regulation in the EU and US and prepare a briefing "
    "with references.",
    "Analyze the uploaded dataset: which segments and regions grow fastest, where are the anomalies, and what "
    "should leadership prioritise?",
]


def render() -> None:
    header("New Task", "Describe what you need. The Supervisor plans the work and delegates it to specialist agents.")

    with st.form("new_task", clear_on_submit=False):
        example = st.selectbox("Start from an example (optional)", ["—"] + EXAMPLES, index=0)
        default_text = "" if example == "—" else example
        request_text = st.text_area("Task", value=default_text, height=130,
                                    placeholder="e.g. Research the latest developments in ... and analyse the uploaded data ...")
        upload = st.file_uploader("Dataset (CSV or Excel, optional)", type=["csv", "xlsx", "xls"])
        submitted = st.form_submit_button("Run AgentHive", type="primary", width="stretch")

    if submitted:
        if len(request_text.strip()) < 10:
            st.error("Please describe the task in at least 10 characters.")
        else:
            try:
                created = api.start_workflow(
                    request_text.strip(),
                    upload.name if upload else None,
                    upload.getvalue() if upload else None,
                )
                st.session_state["workflow_id"] = created["workflow_id"]
                st.success(f"Workflow `{created['workflow_id']}` started.")
            except api.ApiError as exc:
                st.error(f"Could not start workflow: {exc}")

    workflow_id = st.session_state.get("workflow_id")
    if workflow_id:
        st.divider()
        live_progress(workflow_id)


@st.fragment(run_every=2)
def live_progress(workflow_id: str) -> None:
    try:
        status = api.status(workflow_id)
        activity = api.agents(workflow_id)
    except api.ApiError as exc:
        st.error(str(exc))
        return
    wf = status["workflow"]
    st.markdown(f"#### Current workflow `{workflow_id}` &nbsp; {pill(wf['status'])}", unsafe_allow_html=True)
    st.caption(wf["user_request"])
    plan = status.get("execution_plan") or {}
    agents_used = [n for n, flag in (("Researcher", plan.get("needs_research")),
                                     ("Data Analyst", plan.get("needs_analysis"))) if flag]
    cards([
        ("Current agent", AGENT_LABELS.get(status.get("current_agent") or "", "—"), "live from backend"),
        ("Specialists", ", ".join(agents_used) or "planning…", "chosen by Supervisor"),
        ("Draft", f"v{status['draft_version']}", f"{status['review_attempts']} review(s) this round"),
        ("Supervisor steps", status["iteration_count"], f"{len(status['errors'])} warning/error(s)"),
    ])
    st.write("")
    agent_board(activity["agents"])
    if wf["status"] == "awaiting_approval":
        st.warning("The report is ready and waiting for your decision — open **Approval and Review**.")
    elif wf["status"] == "completed":
        st.success("Workflow completed. View or download the report in **Report Preview**.")
    elif wf["status"] in ("failed", "interrupted"):
        st.error(f"Workflow {wf['status']}: {wf.get('error') or 'see Agent Activity'}")
