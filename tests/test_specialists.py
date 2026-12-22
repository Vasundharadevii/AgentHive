"""3. Researcher output structure  4. Analyst calculations  5. Writer report generation."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from app.agents.analyst import AnalystAgent
from app.agents.researcher import ResearcherAgent
from app.agents.writer import WriterAgent
from app.schemas.agent_outputs import AggregationSpec, AnalysisPlan, ResearchFinding, ResearchSynthesis, TrendSpec
from app.tools.data_analysis import DatasetError, load_dataset, profile_dataset, run_analysis
from conftest import SAMPLE_CSV, FakeSearch

# ------------------------------------------------------------------ researcher


def _research_state(queries):
    return {"conversation_id": "wf", "user_request": "r", "research_tasks": queries,
            "execution_plan": {"objective": "o"}}


def test_researcher_returns_structured_cited_findings(deps, llm):
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    llm.structured_overrides[ResearchSynthesis] = lambda ctx: ResearchSynthesis(
        summary="s",
        findings=[ResearchFinding(claim="Supported claim", source_ids=["S1", "S2"]),
                  ResearchFinding(claim="Hallucinated source", source_ids=["S99"]),
                  ResearchFinding(claim="Second supported", source_ids=["S3"], confidence="high")],
    )
    update = ResearcherAgent(deps)(_research_state(["q1", "q2"]), {})
    results = update["research_results"]
    assert results["status"] == "ok"
    assert {"sources", "findings", "queries_run", "summary", "gaps"} <= results.keys()
    assert [s["id"] for s in results["sources"]] == ["S1", "S2", "S3", "S4"]
    assert all(s["url"].startswith("https://") for s in results["sources"])
    claims = [f["claim"] for f in results["findings"]]
    assert "Hallucinated source" not in claims  # unsupported claim dropped
    assert results["dropped_unsupported"] == 1
    assert all(f["source_ids"] for f in results["findings"])


def test_researcher_handles_search_failure_gracefully(deps):
    deps.search = FakeSearch(fail=True)
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    update = ResearcherAgent(deps)(_research_state(["q1"]), {})
    assert update["research_results"]["status"] == "failed"
    assert update["research_results"]["findings"] == []
    assert any("Search failed" in e["message"] for e in update["errors"])


def test_researcher_only_runs_new_queries_on_revision(deps, search):
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    agent = ResearcherAgent(deps)
    first = agent(_research_state(["q1"]), {})["research_results"]
    state = {**_research_state(["q1", "q2"]), "research_results": first}
    second = agent(state, {})["research_results"]
    assert search.queries == ["q1", "q2"]
    assert len(second["sources"]) == 4  # accumulated, not replaced


# ------------------------------------------------------------------ analyst

@pytest.fixture
def small_df() -> pd.DataFrame:
    return pd.DataFrame({
        "year": [2021, 2021, 2022, 2022, 2023, 2023],
        "segment": ["A", "B", "A", "B", "A", "B"],
        "revenue": [10.0, 20.0, 15.0, 25.0, 30.0, 30.0],
        "cost": [5.0, 9.0, 7.0, 12.0, 14.0, 15.0],
    })


def test_analyst_calculations_are_exact(small_df):
    profile = profile_dataset(small_df, "t.csv")
    kinds = {c["name"]: c["kind"] for c in profile["columns"]}
    assert kinds == {"year": "time_like", "segment": "categorical", "revenue": "numeric", "cost": "numeric"}
    plan = AnalysisPlan(aggregations=[AggregationSpec(group_by="segment", metric="revenue", agg="sum")],
                        trends=[TrendSpec(time_column="year", metric="revenue", agg="sum")],
                        correlation_columns=["revenue", "cost"])
    res = run_analysis(small_df, plan, profile)
    agg = res["aggregations"][0]
    assert agg["rows"] == [{"group": "B", "value": 75.0}, {"group": "A", "value": 55.0}]
    assert agg["total"] == 130.0
    trend = res["trends"][0]
    assert [p["value"] for p in trend["points"]] == [30.0, 40.0, 60.0]
    assert trend["pct_change"] == 100.0
    expected_r = round(small_df["revenue"].corr(small_df["cost"]), 3)
    assert res["correlation"]["strongest_pairs"][0]["r"] == pytest.approx(expected_r)
    assert any("'B' has the highest sum of revenue: 75" in f for f in res["key_findings"])


def test_analyst_rejects_invalid_columns_from_llm(small_df):
    profile = profile_dataset(small_df, "t.csv")
    plan = AnalysisPlan(aggregations=[AggregationSpec(group_by="nonexistent", metric="revenue")],
                        trends=[TrendSpec(time_column="segment", metric="revenue")])
    res = run_analysis(small_df, plan, profile)
    assert res["aggregations"] == [] and res["trends"] == []
    assert len(res["warnings"]) >= 2


def test_dataset_validation(tmp_path: Path):
    empty = tmp_path / "e.csv"
    empty.write_text("")
    with pytest.raises(DatasetError):
        load_dataset(empty)
    header_only = tmp_path / "h.csv"
    header_only.write_text("a,b\n")
    with pytest.raises(DatasetError):
        load_dataset(header_only)
    bad = tmp_path / "x.json"
    bad.write_text("{}")
    with pytest.raises(DatasetError, match="Unsupported"):
        load_dataset(bad)


def test_analyst_agent_on_sample_dataset(deps, tmp_path):
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    state = {"conversation_id": "wf", "user_request": "r",
             "uploaded_file_metadata": {"original_name": "s.csv", "stored_path": str(SAMPLE_CSV)},
             "execution_plan": {"analysis_objectives": ["trends"]}}
    result = AnalystAgent(deps)(state, {})["analysis_results"]
    df = pd.read_csv(SAMPLE_CSV)
    assert result["status"] == "ok" and result["profile"]["rows"] == len(df)
    trend = next(t for t in result["trends"] if t["metric"] == "revenue_musd")
    by_year = df.groupby("year")["revenue_musd"].sum()
    assert trend["first"] == pytest.approx(round(by_year.iloc[0], 4))
    assert trend["last"] == pytest.approx(round(by_year.iloc[-1], 4))
    assert result["charts"] and all((deps.settings.artifact_dir / "wf" / "charts" / c["image"]).exists()
                                    for c in result["charts"])


def test_analyst_agent_reports_invalid_file(deps, tmp_path):
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"not really excel")
    state = {"conversation_id": "wf", "user_request": "r",
             "uploaded_file_metadata": {"original_name": "b.xlsx", "stored_path": str(broken)}}
    result = AnalystAgent(deps)(state, {})["analysis_results"]
    assert result["status"] == "failed" and "parse" in result["error"]


# ------------------------------------------------------------------ writer

def test_writer_generates_report_with_inputs(deps, llm):
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    llm.text_override = lambda ctx, n: "```markdown\n# Title\n\n## Executive Summary\nok\n```"
    state = {"conversation_id": "wf", "user_request": "Make a report", "draft_version": 0,
             "execution_plan": {"report_sections": ["Executive Summary"]},
             "research_results": {"status": "ok", "findings": [{"claim": "C", "source_ids": ["S1"], "confidence": "high"}],
                                  "sources": [{"id": "S1", "title": "T", "url": "https://u"}]},
             "analysis_results": {"status": "ok", "dataset_name": "d.csv", "profile": {"rows": 3, "column_count": 2},
                                  "key_findings": ["Revenue rose to 1,234.50."], "aggregations": []}}
    update = WriterAgent(deps)(state, {})
    assert update["writer_draft"].startswith("# Title")  # code fences stripped
    assert update["draft_version"] == 1
    prompt = llm.last_user_prompt["text"]
    assert "[S1] T — https://u" in prompt and "Revenue rose to 1,234.50." in prompt


def test_demo_writer_uses_only_computed_numbers(deps):
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    from app.tools.report_checks import check_report
    analysis = {"status": "ok", "dataset_name": "d", "profile": {"rows": 6}, "key_findings": ["Total revenue was 130."]}
    research = {"status": "ok", "findings": [{"claim": "X happened.", "source_ids": ["S1"], "confidence": "medium"}],
                "sources": [{"id": "S1", "title": "T", "url": "https://u"}]}
    state = {"conversation_id": "wf", "user_request": "Research X and analyse data", "draft_version": 0,
             "research_results": research, "analysis_results": analysis}
    draft = WriterAgent(deps)(state, {})["writer_draft"]
    assert check_report(draft, research, analysis) == []
