from __future__ import annotations

import streamlit as st

import api_client as api
from ui import cards, header, pill, require_workflow


def render() -> None:
    header("Research Workspace", "Findings extracted by the Researcher agent, each linked to its web sources.")
    workflow_id = require_workflow()
    if not workflow_id:
        return
    try:
        data = api.research(workflow_id)
    except api.ApiError as exc:
        st.error(str(exc))
        return
    results = data.get("research_results")
    if not results:
        st.info("No research yet — either the Researcher has not run, or the Supervisor decided research isn't needed.")
        return
    if results.get("demo"):
        st.markdown('<div class="ah-banner"><b>Demo search:</b> these are labelled placeholder results, '
                    'not real web pages. Set <code>TAVILY_API_KEY</code> for live research.</div>',
                    unsafe_allow_html=True)
    cards([
        ("Status", results.get("status", "—"), results.get("provider", "")),
        ("Queries run", len(results.get("queries_run", [])), f"{len(results.get('failed_queries', []))} failed"),
        ("Sources", len(results.get("sources", [])), "deduplicated by URL"),
        ("Findings", len(results.get("findings", [])), f"{results.get('dropped_unsupported', 0)} unsupported dropped"),
    ])
    if results.get("error"):
        st.error(results["error"])
    if results.get("summary"):
        st.markdown("##### Summary")
        st.write(results["summary"])

    sources = {s["id"]: s for s in results.get("sources", [])}
    st.markdown("##### Findings")
    for finding in results.get("findings", []):
        links = " ".join(f"[{sid}]({sources[sid]['url']})" for sid in finding["source_ids"] if sid in sources)
        st.markdown(f"- {finding['claim']} &nbsp; {links} &nbsp; {pill('completed' if finding['confidence']=='high' else 'waiting' if finding['confidence']=='medium' else 'failed')}"
                    f" <small>{finding['confidence']} confidence</small>", unsafe_allow_html=True)
    if results.get("gaps"):
        st.markdown("##### Gaps")
        for gap in results["gaps"]:
            st.markdown(f"- {gap}")

    st.markdown("##### Sources")
    for source in results.get("sources", []):
        with st.expander(f"[{source['id']}] {source['title']}"):
            st.markdown(f"[{source['url']}]({source['url']})")
            st.caption(f"query: {source.get('query')} · score: {source.get('score')} · published: {source.get('published_date') or 'n/a'}")
            st.write(source.get("content", "")[:1200])
