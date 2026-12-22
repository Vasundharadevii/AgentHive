"""Data Analyst Agent: LLM chooses analyses, Pandas computes every number."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.base import BaseAgent
from app.prompts import templates as P
from app.schemas.agent_outputs import AnalysisPlan
from app.state import AgentHiveState
from app.tools.data_analysis import DatasetError, load_dataset, profile_dataset, profile_for_prompt, run_analysis


class AnalystAgent(BaseAgent):
    name = "analyst"

    def describe_task(self, state: AgentHiveState) -> str:
        meta = state.get("uploaded_file_metadata") or {}
        objectives = (state.get("execution_plan") or {}).get("analysis_objectives", [])
        return f"Analyse '{meta.get('original_name', '?')}': " + "; ".join(objectives)[:250]

    def summarize(self, update: dict[str, Any]) -> dict[str, Any]:
        a = update.get("analysis_results") or {}
        return {"status": a.get("status"), "key_findings": len(a.get("key_findings", [])),
                "charts": len(a.get("charts", [])), "warnings": a.get("warnings", [])[:3],
                "error": a.get("error")}

    def on_failure(self, state: AgentHiveState, exc: Exception) -> dict[str, Any]:
        return {"analysis_results": {"status": "failed", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}}

    def run(self, state: AgentHiveState, config: RunnableConfig) -> dict[str, Any]:
        meta = state.get("uploaded_file_metadata") or {}
        if not meta.get("stored_path"):
            return {"analysis_results": {"status": "failed", "error": "No dataset was uploaded."}}
        try:
            df = load_dataset(Path(meta["stored_path"]), self.deps.settings.max_dataset_rows)
        except DatasetError as exc:
            return {"analysis_results": {"status": "failed", "error": str(exc),
                                         "dataset_name": meta.get("original_name")}}

        profile = profile_dataset(df, meta.get("original_name", "dataset"))
        objectives = (state.get("execution_plan") or {}).get("analysis_objectives") or ["General overview"]
        extra = ""
        if state.get("revision_target") == "analyst" and state.get("revision_instructions"):
            extra = f"Revision instructions:\n{state['revision_instructions']}\n"
        plan = self.deps.llm.structured(
            AnalysisPlan,
            P.ANALYST_PLAN_SYSTEM,
            P.ANALYST_PLAN_USER.format(objectives="\n".join(f"- {o}" for o in objectives),
                                       extra_instructions=extra, profile=profile_for_prompt(profile)),
            agent=self.name,
            context={"profile": profile, "objectives": objectives},
        )
        chart_dir = self.deps.settings.artifact_dir / state["conversation_id"] / "charts"
        with self.deps.observability.tool_span(state["conversation_id"], "tool.pandas_analysis",
                                               input=plan.model_dump()) as span:
            results = run_analysis(df, plan, profile, chart_dir=chart_dir)
            span.update(output={"key_findings": results["key_findings"]})
        return {"analysis_results": {
            "status": "ok",
            "dataset_name": meta.get("original_name"),
            "profile": profile,
            "plan": plan.model_dump(),
            **results,
            "error": None,
        }}
