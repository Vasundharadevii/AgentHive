"""6. Reviewer approval  7. Revision workflow  8. Max-iteration protection
9. Checkpoint persistence  10. Human approval & resume."""

from __future__ import annotations

import pytest

from app.agents.reviewer import ReviewerAgent
from app.schemas.agent_outputs import ReviewVerdict
from app.services.workflow_service import WorkflowError
from app.tools.report_checks import check_report
from conftest import (COMBINED_REQUEST, DATA_REQUEST, RESEARCH_REQUEST, build_service, events_for,
                      run_to_pause, sample_upload)

RESEARCH = {"status": "ok", "findings": [{"claim": "c", "source_ids": ["S1"], "confidence": "high"}],
            "sources": [{"id": "S1", "title": "T", "url": "https://u"}]}
ANALYSIS = {"status": "ok", "key_findings": ["Revenue totalled 1,234.50 across 48 rows."],
            "profile": {"rows": 48}, "trends": [{"pct_change": 626.7}]}
GOOD = ("# R\n## Executive Summary\nok\n## Research Findings\nA thing happened [S1].\n"
        "## Data Analysis\nRevenue totalled 1,234.50 across 48 rows, up +626.7%.\n## References\n- [S1] T — https://u\n")


# ------------------------------------------------------------------ deterministic checks

def test_checks_pass_on_good_report():
    assert check_report(GOOD, RESEARCH, ANALYSIS) == []


def test_checks_flag_bad_citation_fabricated_number_and_missing_section():
    bad = GOOD.replace("[S1].", "[S7].").replace("1,234.50", "9,999.99").replace("## References\n- [S1] T — https://u\n", "")
    categories = {i["category"] for i in check_report(bad, RESEARCH, ANALYSIS)}
    assert {"unsupported_claim", "numeric_mismatch", "missing_section"} <= categories


# ------------------------------------------------------------------ reviewer agent

def _review_state(report):
    return {"conversation_id": "wf", "user_request": "r", "writer_draft": report, "draft_version": 1,
            "research_results": RESEARCH, "analysis_results": ANALYSIS, "review_attempts": 0}


def test_reviewer_approves_good_report(deps):
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    update = ReviewerAgent(deps)(_review_state(GOOD), {})
    assert update["reviewer_feedback"][-1]["decision"] == "APPROVED"
    assert update["review_attempts"] == 1


def test_automated_findings_override_llm_approval(deps, llm):
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    llm.structured_overrides[ReviewVerdict] = lambda ctx: ReviewVerdict(decision="APPROVED", summary="looks fine")
    update = ReviewerAgent(deps)(_review_state(GOOD.replace("1,234.50", "5,555")), {})
    verdict = update["reviewer_feedback"][-1]
    assert verdict["decision"] == "REVISION_REQUIRED"
    assert any(i["category"] == "numeric_mismatch" for i in verdict["issues"])


# ------------------------------------------------------------------ revision loop through the graph

def _writer_bad_then_good(bad_drafts: int):
    def writer(ctx, n):
        from app.services.demo_llm import _render_demo_report
        report = _render_demo_report(ctx)
        if n <= bad_drafts:
            report = report.replace("## Executive Summary", "## Overview")  # missing required section
        return report
    return writer


def test_reviewer_revision_loop_reroutes_to_writer(service, llm):
    llm.text_override = _writer_bad_then_good(1)
    wid = run_to_pause(service, DATA_REQUEST, sample_upload())
    state = service.get_state(wid)
    decisions = [r["decision"] for r in state["reviewer_feedback"]]
    assert decisions == ["REVISION_REQUIRED", "APPROVED"]
    assert state["draft_version"] == 2
    assert len(events_for(service, wid, "writer")) == 2
    assert service.get_record(wid)["status"] == "awaiting_approval"


def test_max_review_attempts_escalates_to_human(service, llm):
    llm.text_override = _writer_bad_then_good(99)  # writer never fixes the issue
    wid = run_to_pause(service, DATA_REQUEST, sample_upload())
    state = service.get_state(wid)
    assert state["review_attempts"] == service.settings.max_review_attempts
    assert len(state["reviewer_feedback"]) == service.settings.max_review_attempts
    assert state["execution_metadata"]["review_limit_reached"] is True
    assert service.get_record(wid)["status"] == "awaiting_approval"


def test_graph_recursion_limit_stops_runaway(settings, llm, search):
    settings.max_review_attempts = 10
    settings.graph_recursion_limit = 10
    service = build_service(settings, llm, search)
    llm.text_override = _writer_bad_then_good(99)
    wid = run_to_pause(service, DATA_REQUEST, sample_upload())
    record = service.get_record(wid)
    assert record["status"] == "failed"
    assert "Maximum graph execution steps" in record["error"]


# ------------------------------------------------------------------ checkpoint & human-in-the-loop

def test_checkpoint_survives_restart_and_resumes_without_rework(settings, llm, search):
    first = build_service(settings, llm, search)
    wid = run_to_pause(first, COMBINED_REQUEST, sample_upload())
    assert first.get_record(wid)["status"] == "awaiting_approval"
    research_before = first.get_state(wid)["research_results"]

    # Simulate an API restart: brand-new graph, store and checkpointer on the same SQLite files.
    second = build_service(settings, llm, search)
    assert second.get_record(wid)["status"] == "awaiting_approval"
    assert second.pending_nodes(wid) == ["human_approval"]
    assert second.get_state(wid)["research_results"] == research_before

    second.submit_decision(wid, "approve")
    second.wait(wid, 30)
    final = second.get_state(wid)
    assert second.get_record(wid)["status"] == "completed"
    assert final["final_report"] == final["writer_draft"]
    assert len(events_for(second, wid, "researcher")) == 1  # no re-research after resume
    assert len(events_for(second, wid, "analyst")) == 1
    assert len(search.queries) == len(final["research_tasks"])


def test_request_changes_regenerates_and_reviews_again(service):
    wid = run_to_pause(service, COMBINED_REQUEST, sample_upload())
    service.submit_decision(wid, "request_changes", "Make the recommendations more specific")
    service.wait(wid, 30)
    state = service.get_state(wid)
    assert service.get_record(wid)["status"] == "awaiting_approval"
    assert state["draft_version"] == 2 and state["human_revision_count"] == 1
    assert len(state["reviewer_feedback"]) == 2
    assert "Make the recommendations more specific" in state["writer_draft"]
    assert state["research_results"]["sources"]  # earlier work preserved
    service.submit_decision(wid, "approve")
    service.wait(wid, 30)
    assert service.get_record(wid)["status"] == "completed"


def test_feedback_about_sources_routes_to_researcher(service, search):
    wid = run_to_pause(service, RESEARCH_REQUEST)
    queries_before = len(search.queries)
    service.submit_decision(wid, "request_changes", "Please add more research sources on EU policy")
    service.wait(wid, 30)
    assert len(search.queries) > queries_before
    assert len(events_for(service, wid, "researcher")) == 2


def test_reject_ends_workflow(service):
    wid = run_to_pause(service, RESEARCH_REQUEST)
    service.submit_decision(wid, "reject")
    service.wait(wid, 30)
    assert service.get_record(wid)["status"] == "rejected"
    assert service.get_state(wid)["final_report"] is None


def test_human_revision_limit_enforced(settings, llm, search):
    settings.max_human_revisions = 1
    service = build_service(settings, llm, search)
    wid = run_to_pause(service, RESEARCH_REQUEST)
    service.submit_decision(wid, "request_changes", "shorter please")
    service.wait(wid, 30)
    with pytest.raises(WorkflowError) as exc:
        service.submit_decision(wid, "request_changes", "even shorter")
    assert exc.value.status_code == 409


def test_cannot_approve_when_not_waiting(service):
    wid = run_to_pause(service, RESEARCH_REQUEST)
    service.submit_decision(wid, "approve")
    service.wait(wid, 30)
    with pytest.raises(WorkflowError) as exc:
        service.submit_decision(wid, "approve")
    assert exc.value.status_code == 409


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_crashed_run_is_resumable_from_checkpoint(settings, llm, search):
    """Simulate the process dying inside the Writer; a restarted API resumes at the Writer,
    keeping the Researcher/Analyst results from the checkpoint."""

    class ProcessDied(BaseException):  # not an Exception: bypasses agent error handling, like a kill
        pass

    def dying_writer(ctx, n):
        raise ProcessDied()

    llm.text_override = dying_writer
    first = build_service(settings, llm, search)
    wid = first.start(COMBINED_REQUEST, sample_upload())
    first.wait(wid, 30)
    assert first.get_record(wid)["status"] == "running"  # thread died without cleanup

    llm.text_override = None
    second = build_service(settings, llm, search)  # startup marks stale runs as interrupted
    assert second.get_record(wid)["status"] == "interrupted"
    assert second.pending_nodes(wid) == ["writer"]
    second.resume(wid)
    second.wait(wid, 30)
    assert second.get_record(wid)["status"] == "awaiting_approval"
    assert len(events_for(second, wid, "researcher")) == 1
    assert len(events_for(second, wid, "analyst")) == 1
