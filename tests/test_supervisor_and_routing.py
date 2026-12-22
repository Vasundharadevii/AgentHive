"""1. Supervisor task planning  2. Correct agent routing (incl. parallel fan-out)."""

from __future__ import annotations

from app.agents.supervisor import SupervisorAgent
from app.graph.routing import route_from_supervisor
from app.schemas.agent_outputs import ExecutionPlan
from app.state import Actions
from conftest import (COMBINED_REQUEST, DATA_REQUEST, RESEARCH_REQUEST, events_for, run_to_pause,
                      sample_upload)

PROFILE_STUB = {"rows": 3, "column_count": 2, "columns": [
    {"name": "year", "kind": "time_like", "dtype": "int64", "unique": 3, "missing": 0, "missing_pct": 0, "sample": [2020]},
    {"name": "revenue", "kind": "numeric", "dtype": "float64", "unique": 3, "missing": 0, "missing_pct": 0, "sample": [1.0]},
]}


def _state(request: str, with_file: bool) -> dict:
    return {"conversation_id": "wf-test", "user_request": request,
            "uploaded_file_metadata": {"original_name": "d.csv", "profile": PROFILE_STUB} if with_file else None}


def test_plan_combined_request_selects_both_specialists(deps):
    deps.store.create_workflow("wf-test", "x", None, "t", "t", True)
    update = SupervisorAgent(deps).run(_state(COMBINED_REQUEST, True), {})
    plan = update["execution_plan"]
    assert plan["needs_research"] and plan["needs_analysis"]
    assert update["next_action"] == Actions.RESEARCH_AND_ANALYZE
    assert 1 <= len(update["research_tasks"]) <= deps.settings.max_research_queries
    assert plan["report_sections"]


def test_plan_disables_analysis_without_dataset(deps, llm):
    llm.structured_overrides[ExecutionPlan] = lambda ctx: ExecutionPlan(
        objective="o", needs_research=True, needs_analysis=True, research_queries=["q1"])
    update = SupervisorAgent(deps).run(_state(COMBINED_REQUEST, False), {})
    assert update["execution_plan"]["needs_analysis"] is False
    assert update["next_action"] == Actions.RESEARCH
    assert any("no valid dataset" in e["message"] for e in update["errors"])


def test_plan_caps_research_queries(deps, llm):
    llm.structured_overrides[ExecutionPlan] = lambda ctx: ExecutionPlan(
        objective="o", needs_research=True, needs_analysis=False, research_queries=[f"q{i}" for i in range(9)])
    update = SupervisorAgent(deps).run(_state(RESEARCH_REQUEST, False), {})
    assert len(update["research_tasks"]) == deps.settings.max_research_queries


def test_route_table():
    assert route_from_supervisor({"next_action": Actions.RESEARCH_AND_ANALYZE}) == ["researcher", "analyst"]
    assert route_from_supervisor({"next_action": Actions.WRITE}) == ["writer"]
    assert route_from_supervisor({"next_action": Actions.HUMAN_APPROVAL}) == ["human_approval"]
    assert route_from_supervisor({"next_action": "garbage"}) == ["failed"]


def test_research_only_workflow_skips_analyst(service):
    wid = run_to_pause(service, RESEARCH_REQUEST)
    assert service.get_record(wid)["status"] == "awaiting_approval"
    assert events_for(service, wid, "researcher") and not events_for(service, wid, "analyst")


def test_data_only_workflow_skips_researcher(service):
    wid = run_to_pause(service, DATA_REQUEST, sample_upload())
    assert service.get_record(wid)["status"] == "awaiting_approval"
    assert events_for(service, wid, "analyst") and not events_for(service, wid, "researcher")


def test_combined_workflow_runs_specialists_in_parallel(service):
    wid = run_to_pause(service, COMBINED_REQUEST, sample_upload())
    order = [(e["agent"], e["event_type"]) for e in service.store.list_events(wid)
             if e["event_type"] in ("started", "completed")]
    # Both specialists start before the supervisor runs again (same LangGraph super-step).
    plan_done = order.index(("supervisor", "completed"))
    next_supervisor = order.index(("supervisor", "started"), plan_done + 1)
    window = order[plan_done + 1: next_supervisor]
    assert ("researcher", "started") in window and ("analyst", "started") in window
    agents_in_order = [a for a, t in order if t == "started"]
    assert agents_in_order[-3:] == ["writer", "supervisor", "reviewer"] or "reviewer" in agents_in_order
