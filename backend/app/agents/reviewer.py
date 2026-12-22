"""Reviewer Agent: deterministic checks + LLM judgement -> APPROVED / REVISION_REQUIRED."""

from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.base import BaseAgent
from app.agents.writer import analysis_block
from app.prompts import templates as P
from app.schemas.agent_outputs import ReviewVerdict
from app.state import AgentHiveState
from app.tools.report_checks import check_report


class ReviewerAgent(BaseAgent):
    name = "reviewer"

    def describe_task(self, state: AgentHiveState) -> str:
        return (f"Review draft v{state.get('draft_version', 0)} "
                f"(attempt {state.get('review_attempts', 0) + 1}/{self.deps.settings.max_review_attempts})")

    def summarize(self, update: dict[str, Any]) -> dict[str, Any]:
        latest = (update.get("reviewer_feedback") or [{}])[-1]
        return {"decision": latest.get("decision"), "issues": len(latest.get("issues", [])),
                "summary": latest.get("summary")}

    def run(self, state: AgentHiveState, config: RunnableConfig) -> dict[str, Any]:
        report = state.get("writer_draft") or ""
        research = state.get("research_results")
        analysis = state.get("analysis_results")
        automated = check_report(report, research, analysis)
        automated_text = "\n".join(f"- ({i['severity']}) {i['category']}: {i['description']}"
                                   for i in automated) or "- none"
        source_ids = ", ".join(s["id"] for s in (research or {}).get("sources", [])) or "none"

        verdict = self.deps.llm.structured(
            ReviewVerdict,
            P.REVIEWER_SYSTEM,
            P.REVIEWER_USER.format(user_request=state["user_request"], source_ids=source_ids,
                                   analysis_block=analysis_block(analysis),
                                   automated_findings=automated_text, report=report[:12000]),
            agent=self.name,
            context={"automated_issues": automated, "report": report},
        )

        # Automated high-severity findings are authoritative: the LLM cannot override them.
        llm_issues = [i.model_dump() for i in verdict.issues]
        known = {(i["category"], i["description"]) for i in llm_issues}
        issues = llm_issues + [i for i in automated if (i["category"], i["description"]) not in known]
        blocking_automated = any(i["severity"] == "high" for i in automated)
        decision = "REVISION_REQUIRED" if blocking_automated else verdict.decision
        if decision == "REVISION_REQUIRED" and not issues:
            issues = [{"category": "quality", "description": verdict.summary, "severity": "high",
                       "target_agent": "writer"}]

        attempt = state.get("review_attempts", 0) + 1
        return {
            "review_attempts": attempt,
            "reviewer_feedback": [{
                "attempt": attempt,
                "draft_version": state.get("draft_version", 0),
                "decision": decision,
                "summary": verdict.summary,
                "quality_score": verdict.quality_score,
                "answers_request": verdict.answers_request,
                "issues": issues,
                "automated_issue_count": len(automated),
            }],
        }
