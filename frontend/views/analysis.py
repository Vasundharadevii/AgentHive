from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

import api_client as api
from ui import BLUE, GOLD, cards, header, require_workflow


def _chart(chart: dict) -> alt.Chart:
    df = pd.DataFrame({"x": chart["x"], "y": chart["y"]})
    if chart["type"] == "line":
        return (alt.Chart(df).mark_line(point=alt.OverlayMarkDef(color=GOLD, size=60), color=BLUE, strokeWidth=2.5)
                .encode(x=alt.X("x:O", title=chart["x_label"]), y=alt.Y("y:Q", title=chart["y_label"]),
                        tooltip=["x", alt.Tooltip("y:Q", format=",.2f")])
                .properties(title=chart["title"], height=300))
    return (alt.Chart(df).mark_bar(color=BLUE, cornerRadiusEnd=3)
            .encode(y=alt.Y("x:N", sort="-x", title=chart["x_label"]), x=alt.X("y:Q", title=chart["y_label"]),
                    tooltip=["x", alt.Tooltip("y:Q", format=",.2f")])
            .properties(title=chart["title"], height=300))


def render() -> None:
    header("Data Analysis", "Every number below is computed by Pandas — the LLM only chooses which analyses to run.")
    workflow_id = require_workflow()
    if not workflow_id:
        return
    try:
        data = api.analysis(workflow_id)
    except api.ApiError as exc:
        st.error(str(exc))
        return
    results = data.get("analysis_results")
    file_meta = data.get("uploaded_file")
    if not file_meta:
        st.info("No dataset was uploaded for this workflow.")
        return
    profile = (results or {}).get("profile") or file_meta.get("profile")
    if results and results.get("status") == "failed":
        st.error(f"Analysis failed: {results.get('error')}")
    if not profile:
        return

    cards([
        ("Dataset", file_meta["original_name"], f"{file_meta['size_bytes']:,} bytes"),
        ("Rows", f"{profile['rows']:,}", f"{profile['duplicate_rows']} duplicate(s)"),
        ("Columns", profile["column_count"], ""),
        ("Missing cells", f"{profile['total_missing']:,}", ""),
    ])

    tab_preview, tab_columns, tab_findings, tab_charts, tab_detail = st.tabs(
        ["Preview", "Columns & missing values", "Key findings", "Charts", "Detailed results"])
    with tab_preview:
        st.dataframe(pd.DataFrame(profile["preview"]), width="stretch", hide_index=True)
        if profile.get("numeric_summary"):
            st.markdown("##### Numeric summary")
            st.dataframe(pd.DataFrame(profile["numeric_summary"]).T, width="stretch")
    with tab_columns:
        cols = pd.DataFrame(profile["columns"])[["name", "kind", "dtype", "unique", "missing", "missing_pct"]]
        st.dataframe(cols, width="stretch", hide_index=True)
        missing = cols[cols["missing"] > 0]
        if len(missing):
            st.altair_chart(alt.Chart(missing).mark_bar(color=GOLD).encode(
                x=alt.X("missing_pct:Q", title="% missing"), y=alt.Y("name:N", sort="-x", title=None)
            ).properties(height=40 + 28 * len(missing)), width="stretch")
        else:
            st.success("No missing values.")
    if not results or results.get("status") != "ok":
        return
    with tab_findings:
        for fact in results["key_findings"]:
            st.markdown(f"- {fact}")
        for warning in results.get("warnings", []):
            st.warning(warning)
        with st.expander("Analysis plan chosen by the LLM"):
            st.json(results.get("plan", {}))
    with tab_charts:
        charts = results.get("charts", [])
        for i in range(0, len(charts), 2):
            cols = st.columns(2)
            for col, chart in zip(cols, charts[i:i + 2]):
                col.altair_chart(_chart(chart), width="stretch")
        if not charts:
            st.caption("No charts were produced.")
    with tab_detail:
        if results.get("correlation"):
            st.markdown("##### Correlation matrix")
            st.dataframe(pd.DataFrame(results["correlation"]["matrix"]), width="stretch")
        for anomaly in results.get("anomalies", []):
            st.markdown(f"##### Outliers in `{anomaly['column']}` ({anomaly['count']})")
            st.caption(f"IQR bounds: [{anomaly['lower_bound']:,}, {anomaly['upper_bound']:,}]")
            st.dataframe(pd.DataFrame(anomaly["examples"]), width="stretch", hide_index=True)
        for agg in results.get("aggregations", []):
            st.markdown(f"##### {agg['title']}")
            st.dataframe(pd.DataFrame(agg["rows"]), width="stretch", hide_index=True)
