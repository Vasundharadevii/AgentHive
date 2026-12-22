"""Supervisor Agent: plans the work and decides the next step from shared state.

The Supervisor is the only node with outgoing conditional edges to the
specialists. It writes `next_action`; `graph.routing.route_from_supervisor`
translates that into the next node(s). It runs after every specialist returns,
reads the state they produced, and decides what happens next.
"""

from __future__ import annotations

import time
from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.base import BaseAgent, error_entry
from app.prompts import templates as P
from app.schemas.agent_outputs import ExecutionPlan, FeedbackRouting
from app.state import Actions, AgentHiveState, ApprovalStatus, ExecutionStatus
from app.tools.data_analysis import profile_for_prompt

MAX_SUPERVISOR_ITERATIONS = 30
_DISPATCH_ACTIONS = {Actions.RESEARCH, Actions.ANALYZE, Actions.RESEARCH_AND_ANALYZE}


class SupervisorAgent(BaseAgent):
    name = "supervisor"

    def describe_task(self, state: AgentHiveState) -> str:
        if not state.get("execution_plan"):
            return "Plan the workflow"
        return f"Decide next step after '{state.get('next_action', 'start')}'"

    def summarize(self, update: dict[str, Any]) -> dict[str, Any]:
        summary: dict[str, Any] = {"next_action": update.get("next_action")}
        if update.get("revision_target"):
            summary["revision_target"] = update["revision_target"]
        if "execution_plan" in update and update["execution_plan"]:
            plan = update["execution_plan"]
            summary["plan"] = {
                "needs_research": plan["needs_research"],
                "needs_analysis": plan["needs_analysis"],
                "research_queries": plan["research_queries"],
            }
        if update.get("execution_metadata", {}).get("decision_reason"):
            summary["reason"] = update["execution_metadata"]["decision_reason"]
        return summary

    def on_failure(self, state: AgentHiveState, exc: Exception) -> dict[str, Any]:
        return {
            "next_action": Actions.FAIL,
            "execution_status": ExecutionStatus.FAILED,
            "errors": [error_entry(self.name, f"Supervisor failed: {exc}", recoverable=False)],
        }

    # ------------------------------------------------------------------ core
    def run(self, state: AgentHiveState, config: RunnableConfig) -> dict[str, Any]:
        iteration = state.get("iteration_count", 0) + 1
        base: dict[str, Any] = {"iteration_count": iteration}

        deadline = (config or {}).get("configurable", {}).get("deadline_ts")
        if deadline and time.time() > deadline:
            return {**base, **self._fail("Workflow timed out before completion.")}
        if iteration > MAX_SUPERVISOR_ITERATIONS:
            return {**base, **self._fail("Maximum supervisor iterations exceeded.")}

        if not state.get("execution_plan"):
            return {**base, **self._plan(state)}

        last = state.get("next_action")
        if last in _DISPATCH_ACTIONS:
            return {**base, **self._after_specialists(state)}
        if last == Actions.WRITE:
            return {**base, **self._after_writer(state)}
        if last == Actions.REVIEW:
            return {**base, **self._after_review(state)}
        if last == Actions.HUMAN_APPROVAL:
            return {**base, **self._after_human(state)}
        return {**base, **self._fail(f"Supervisor reached an unexpected state (last action: {last}).")}

    # ------------------------------------------------------------- planning
    def _plan(self, state: AgentHiveState) -> dict[str, Any]:
        settings = self.deps.settings
        file_meta = state.get("uploaded_file_metadata")
        profile = (file_meta or {}).get("profile")
        dataset_summary = (
            f"yes — '{file_meta['original_name']}'\n{profile_for_prompt(profile)}" if profile else "no"
        )
        plan = self.deps.llm.structured(
            ExecutionPlan,
            P.SUPERVISOR_PLAN_SYSTEM.format(max_queries=settings.max_research_queries),
            P.SUPERVISOR_PLAN_USER.format(user_request=state["user_request"], dataset_summary=dataset_summary),
            agent=self.name,
            context={"user_request": state["user_request"], "dataset": profile,
                     "max_queries": settings.max_research_queries},
        )
        notes: list[str] = []
        if plan.needs_analysis and not profile:
            plan.needs_analysis = False
            notes.append("Analysis requested but no valid dataset was uploaded; analysis skipped.")
        if not plan.needs_analysis and not plan.needs_research:
            plan.needs_analysis = bool(profile)
            plan.needs_research = not profile
            notes.append("Plan selected no specialist; defaulted based on dataset availability.")
        if plan.needs_research and not plan.research_queries:
            plan.research_queries = [state["user_request"][:200]]
        plan.research_queries = plan.research_queries[: settings.max_research_queries]

        if plan.needs_research and plan.needs_analysis:
            action = Actions.RESEARCH_AND_ANALYZE
        elif plan.needs_research:
            action = Actions.RESEARCH
        else:
            action = Actions.ANALYZE
        update: dict[str, Any] = {
            "execution_plan": plan.model_dump(),
            "research_tasks": plan.research_queries if plan.needs_research else [],
            "next_action": action,
            "execution_status": ExecutionStatus.RUNNING,
            "approval_status": ApprovalStatus.NOT_REQUESTED,
            "execution_metadata": {"decision_reason": plan.rationale or "Initial plan", "plan_notes": notes},
        }
        if notes:
            update["errors"] = [error_entry(self.name, n) for n in notes]
        return update

    # ------------------------------------------------------------- routing
    def _after_specialists(self, state: AgentHiveState) -> dict[str, Any]:
        plan = state["execution_plan"] or {}
        research = state.get("research_results") or {}
        analysis = state.get("analysis_results") or {}
        research_ok = research.get("status") in ("ok", "partial", "insufficient") and bool(research.get("findings"))
        analysis_ok = analysis.get("status") == "ok"
        if not research_ok and not analysis_ok:
            reasons = [r.get("error") for r in (research, analysis) if r.get("error")]
            return self._fail("No usable research or analysis results. " + "; ".join(filter(None, reasons)))
        missing = []
        if plan.get("needs_research") and not research_ok:
            missing.append("research")
        if plan.get("needs_analysis") and not analysis_ok:
            missing.append("analysis")
        reason = "Specialist results collected"
        if missing:
            reason += f"; proceeding without {', '.join(missing)} (failed)"
        return {"next_action": Actions.WRITE, "execution_metadata": {"decision_reason": reason}}

    def _after_writer(self, state: AgentHiveState) -> dict[str, Any]:
        if not state.get("writer_draft"):
            return self._fail("Writer did not produce a draft.")
        return {"next_action": Actions.REVIEW,
                "execution_metadata": {"decision_reason": "Draft ready; sending to Reviewer"}}

    def _after_review(self, state: AgentHiveState) -> dict[str, Any]:
        feedback = state.get("reviewer_feedback") or []
        if not feedback:
            return self._fail("Reviewer produced no verdict.")
        latest = feedback[-1]
        if latest["decision"] == "APPROVED":
            return self._to_human("Reviewer approved the draft")
        attempts = state.get("review_attempts", 0)
        limit = self.deps.settings.max_review_attempts
        if attempts >= limit:
            return {**self._to_human(f"Review limit ({limit}) reached; escalating to human with open issues"),
                    "execution_metadata": {"review_limit_reached": True,
                                           "decision_reason": f"Review limit ({limit}) reached"}}

        plan = state.get("execution_plan") or {}
        issues = latest.get("issues", [])
        blocking = [i for i in issues if i.get("severity") == "high"] or issues
        targets = {i.get("target_agent", "writer") for i in blocking}
        instructions = "\n".join(f"- [{i['category']}] {i['description']}" for i in blocking)
        if "researcher" in targets and plan.get("needs_research"):
            extra = [i["description"][:150] for i in blocking if i.get("target_agent") == "researcher"][:2]
            return {"next_action": Actions.RESEARCH, "revision_target": "researcher",
                    "revision_instructions": instructions,
                    "research_tasks": (state.get("research_tasks") or []) + extra,
                    "execution_metadata": {"decision_reason": "Reviewer requested more research"}}
        if "analyst" in targets and plan.get("needs_analysis"):
            return {"next_action": Actions.ANALYZE, "revision_target": "analyst",
                    "revision_instructions": instructions,
                    "execution_metadata": {"decision_reason": "Reviewer requested more analysis"}}
        return {"next_action": Actions.WRITE, "revision_target": "writer",
                "revision_instructions": instructions,
                "execution_metadata": {"decision_reason": "Reviewer requested a rewrite"}}

    def _after_human(self, state: AgentHiveState) -> dict[str, Any]:
        status = state.get("approval_status")
        if status == ApprovalStatus.APPROVED:
            return {"next_action": Actions.FINALIZE,
                    "execution_metadata": {"decision_reason": "Human approved the report"}}
        if status == ApprovalStatus.REJECTED:
            return {"next_action": Actions.END_REJECTED,
                    "execution_metadata": {"decision_reason": "Human rejected the report"}}
        if status == ApprovalStatus.PENDING:  # invalid/missing decision: ask again
            return self._to_human("No valid human decision received; requesting approval again")
        if status != ApprovalStatus.CHANGES_REQUESTED:
            return self._fail(f"Unexpected approval status '{status}'.")

        count = state.get("human_revision_count", 0)
        if count >= self.deps.settings.max_human_revisions:
            return {**self._to_human("Maximum human revision rounds reached; awaiting final decision"),
                    "execution_metadata": {"human_revision_limit_reached": True}}
        feedback = (state.get("human_feedback") or [{}])[-1].get("feedback", "")
        research = state.get("research_results")
        analysis = state.get("analysis_results")
        routing = self.deps.llm.structured(
            FeedbackRouting,
            P.SUPERVISOR_FEEDBACK_SYSTEM,
            P.SUPERVISOR_FEEDBACK_USER.format(
                user_request=state["user_request"], feedback=feedback,
                has_analysis=bool(analysis), has_research=bool(research)),
            agent=self.name,
            context={"feedback": feedback, "user_request": state["user_request"],
                     "has_research": bool(research), "has_analysis": bool(analysis)},
        )
        target = routing.target_agent
        if target == "researcher" and not research:
            target = "writer"
        if target == "analyst" and not analysis:
            target = "writer"
        update: dict[str, Any] = {
            "human_revision_count": count + 1,
            "review_attempts": 0,
            "approval_status": ApprovalStatus.PENDING,
            "revision_target": target,
            "revision_instructions": f"Human feedback: {feedback}\nSupervisor instructions: {routing.instructions}",
            "execution_metadata": {"decision_reason": f"Human requested changes; routed to {target}"},
        }
        if target == "researcher":
            queries = routing.additional_research_queries[:3] or [feedback[:150]]
            update["research_tasks"] = (state.get("research_tasks") or []) + queries
            update["next_action"] = Actions.RESEARCH
        elif target == "analyst":
            update["next_action"] = Actions.ANALYZE
        else:
            update["next_action"] = Actions.WRITE
        return update

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _to_human(reason: str) -> dict[str, Any]:
        return {"next_action": Actions.HUMAN_APPROVAL, "approval_status": ApprovalStatus.PENDING,
                "execution_metadata": {"decision_reason": reason}}

    def _fail(self, message: str) -> dict[str, Any]:
        return {"next_action": Actions.FAIL, "execution_status": ExecutionStatus.FAILED,
                "errors": [error_entry(self.name, message, recoverable=False)],
                "execution_metadata": {"decision_reason": message}}
