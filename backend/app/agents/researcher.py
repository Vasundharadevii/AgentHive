"""Researcher Agent: Tavily web search + LLM extraction of cited findings."""

from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.base import BaseAgent, error_entry
from app.prompts import templates as P
from app.schemas.agent_outputs import ResearchSynthesis
from app.state import AgentHiveState
from app.tools.web_search import SearchError

MAX_SOURCES_FOR_SYNTHESIS = 15
MAX_CONTENT_CHARS = 700


class ResearcherAgent(BaseAgent):
    name = "researcher"

    def describe_task(self, state: AgentHiveState) -> str:
        pending = self._pending_queries(state)
        return f"Web research: {len(pending)} query(ies) — " + "; ".join(pending)[:300]

    @staticmethod
    def _pending_queries(state: AgentHiveState) -> list[str]:
        done = set((state.get("research_results") or {}).get("queries_run", []))
        return [q for q in (state.get("research_tasks") or []) if q not in done]

    def summarize(self, update: dict[str, Any]) -> dict[str, Any]:
        r = update.get("research_results") or {}
        return {"status": r.get("status"), "sources": len(r.get("sources", [])),
                "findings": len(r.get("findings", [])), "dropped_unsupported": r.get("dropped_unsupported", 0)}

    def on_failure(self, state: AgentHiveState, exc: Exception) -> dict[str, Any]:
        previous = state.get("research_results") or {}
        return {"research_results": {**previous, "status": previous.get("status", "failed")
                                     if previous.get("findings") else "failed",
                                     "error": f"{type(exc).__name__}: {str(exc)[:300]}"}}

    def run(self, state: AgentHiveState, config: RunnableConfig) -> dict[str, Any]:
        workflow_id = state["conversation_id"]
        previous = state.get("research_results") or {}
        sources: list[dict[str, Any]] = list(previous.get("sources", []))
        seen_urls = {s["url"] for s in sources}
        queries_run: list[str] = list(previous.get("queries_run", []))
        errors: list[dict[str, Any]] = []
        failed_queries: list[str] = []

        for query in self._pending_queries(state):
            with self.deps.observability.tool_span(workflow_id, "tool.tavily_search", input={"query": query}) as span:
                try:
                    results = self.deps.search.search(query)
                except SearchError as exc:
                    failed_queries.append(query)
                    errors.append(error_entry(self.name, f"Search failed for '{query}': {exc}"))
                    span.update(level="ERROR", status_message=str(exc))
                    queries_run.append(query)
                    continue
                span.update(output={"results": len(results)})
            queries_run.append(query)
            for result in results:
                if result.url in seen_urls:
                    continue
                seen_urls.add(result.url)
                sources.append({
                    "id": f"S{len(sources) + 1}",
                    "title": result.title,
                    "url": result.url,
                    "content": result.content[:2000],
                    "published_date": result.published_date,
                    "query": result.query,
                    "score": result.score,
                    "demo": self.deps.search.is_mock,
                })

        base = {"queries_run": queries_run, "sources": sources, "provider": self.deps.search.provider,
                "demo": self.deps.search.is_mock, "failed_queries": failed_queries}
        if not sources:
            return {"research_results": {**base, "status": "failed", "findings": [], "summary": "",
                                         "error": "Web search returned no results."},
                    "errors": errors or [error_entry(self.name, "Web search returned no results.")]}

        ranked = sorted(sources, key=lambda s: s.get("score") or 0, reverse=True)[:MAX_SOURCES_FOR_SYNTHESIS]
        sources_block = "\n\n".join(
            f"[{s['id']}] {s['title']} ({s['url']})\n{s['content'][:MAX_CONTENT_CHARS]}" for s in ranked
        )
        plan = state.get("execution_plan") or {}
        extra = ""
        if state.get("revision_target") == "researcher" and state.get("revision_instructions"):
            extra = f"Revision instructions:\n{state['revision_instructions']}\n"
        synthesis = self.deps.llm.structured(
            ResearchSynthesis,
            P.RESEARCHER_SYSTEM,
            P.RESEARCHER_USER.format(objective=plan.get("objective", state["user_request"]),
                                     extra_instructions=extra, sources_block=sources_block),
            agent=self.name,
            context={"sources": ranked, "user_request": state["user_request"]},
        )

        valid_ids = {s["id"] for s in sources}
        findings, dropped = [], 0
        for finding in synthesis.findings:
            ids = [sid for sid in finding.source_ids if sid in valid_ids]
            if not ids:
                dropped += 1  # unsupported claims never enter shared state
                continue
            findings.append({**finding.model_dump(), "source_ids": ids})

        if not findings:
            status = "insufficient"
        elif failed_queries or len(findings) < 2:
            status = "partial"
        else:
            status = "ok"
        update: dict[str, Any] = {"research_results": {
            **base, "status": status, "summary": synthesis.summary, "findings": findings,
            "gaps": synthesis.gaps, "dropped_unsupported": dropped, "error": None,
        }}
        if errors:
            update["errors"] = errors
        return update
