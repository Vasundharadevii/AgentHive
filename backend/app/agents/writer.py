"""Writer Agent: composes the Markdown report from research + analysis."""

from __future__ import annotations

import re
from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.base import BaseAgent
from app.prompts import templates as P
from app.state import AgentHiveState
from app.tools.data_analysis import fmt_num


def research_block(research: dict[str, Any] | None) -> str:
    if not research:
        return "(no research requested)"
    findings = research.get("findings") or []
    if not findings:
        return f"(research unavailable: {research.get('error') or research.get('status')})"
    sources = {s["id"]: s for s in research.get("sources", [])}
    lines = [f"- {f['claim']} (sources: {', '.join(f['source_ids'])}; confidence: {f['confidence']})"
             for f in findings]
    cited = dict.fromkeys(sid for f in findings for sid in f["source_ids"])
    lines.append("\nSources:")
    lines += [f"[{sid}] {sources[sid]['title']} — {sources[sid]['url']}" for sid in cited if sid in sources]
    if research.get("demo"):
        lines.append("\nNOTE: these are DEMO placeholder sources; say so in the report.")
    return "\n".join(lines)


def analysis_block(analysis: dict[str, Any] | None) -> str:
    if not analysis:
        return "(no dataset analysed)"
    if analysis.get("status") != "ok":
        return f"(analysis unavailable: {analysis.get('error')})"
    profile = analysis.get("profile", {})
    lines = [f"Dataset: {analysis.get('dataset_name')} — {profile.get('rows')} rows, {profile.get('column_count')} columns."]
    lines += [f"- {fact}" for fact in analysis.get("key_findings", [])]
    for agg in analysis.get("aggregations", [])[:4]:
        top = ", ".join(f"{r['group']}: {fmt_num(r['value'])}" for r in agg["rows"][:5] if r["value"] is not None)
        lines.append(f"- {agg['title']} (top): {top}")
    return "\n".join(lines)


def _strip_fences(text: str) -> str:
    text = text.strip()
    match = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```$", text, re.S)
    return match.group(1).strip() if match else text


class WriterAgent(BaseAgent):
    name = "writer"

    def describe_task(self, state: AgentHiveState) -> str:
        version = state.get("draft_version", 0) + 1
        return f"Write report draft v{version}" + (" (revision)" if state.get("revision_instructions") else "")

    def summarize(self, update: dict[str, Any]) -> dict[str, Any]:
        draft = update.get("writer_draft") or ""
        return {"draft_version": update.get("draft_version"), "characters": len(draft),
                "headings": re.findall(r"^##\s+(.+)$", draft, re.M)}

    def run(self, state: AgentHiveState, config: RunnableConfig) -> dict[str, Any]:
        plan = state.get("execution_plan") or {}
        revision = state.get("revision_instructions")
        revision_text = ""
        if revision:
            revision_text = f"REVISION REQUIRED. Address all of the following:\n{revision}\n"
            if state.get("writer_draft"):
                revision_text += f"\nPrevious draft:\n---\n{state['writer_draft'][:6000]}\n---\n"
        human_notes = [h["feedback"] for h in (state.get("human_feedback") or [])]
        report = self.deps.llm.text(
            P.WRITER_SYSTEM,
            P.WRITER_USER.format(
                user_request=state["user_request"],
                sections=", ".join(plan.get("report_sections", [])),
                research_block=research_block(state.get("research_results")),
                analysis_block=analysis_block(state.get("analysis_results")),
                revision_block=revision_text,
            ),
            agent=self.name,
            context={
                "user_request": state["user_request"],
                "research_results": state.get("research_results"),
                "analysis_results": state.get("analysis_results"),
                "revision_notes": human_notes,
            },
        )
        return {
            "writer_draft": _strip_fences(report),
            "draft_version": state.get("draft_version", 0) + 1,
            "revision_instructions": None,
            "revision_target": None,
        }
