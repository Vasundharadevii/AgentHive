"""Builds the AgentHive LangGraph StateGraph."""

from __future__ import annotations

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.analyst import AnalystAgent
from app.agents.base import AgentDependencies
from app.agents.human_approval import HumanApprovalNode, make_terminal_node
from app.agents.researcher import ResearcherAgent
from app.agents.reviewer import ReviewerAgent
from app.agents.supervisor import SupervisorAgent
from app.agents.writer import WriterAgent
from app.graph import routing as R
from app.state import AgentHiveState


def build_graph(deps: AgentDependencies, checkpointer: BaseCheckpointSaver | None) -> CompiledStateGraph:
    graph = StateGraph(AgentHiveState)

    graph.add_node(R.SUPERVISOR, SupervisorAgent(deps))
    graph.add_node(R.RESEARCHER, ResearcherAgent(deps))
    graph.add_node(R.ANALYST, AnalystAgent(deps))
    graph.add_node(R.WRITER, WriterAgent(deps))
    graph.add_node(R.REVIEWER, ReviewerAgent(deps))
    graph.add_node(R.HUMAN_APPROVAL, HumanApprovalNode(deps))
    graph.add_node(R.FINALIZE, make_terminal_node(deps, "finalize"))
    graph.add_node(R.REJECTED, make_terminal_node(deps, "rejected"))
    graph.add_node(R.FAILED, make_terminal_node(deps, "failed"))

    graph.add_edge(START, R.SUPERVISOR)
    graph.add_conditional_edges(R.SUPERVISOR, R.route_from_supervisor, R.ALL_TARGETS)

    # Every worker reports back to the Supervisor (hub-and-spoke).
    for worker in (R.RESEARCHER, R.ANALYST, R.WRITER, R.REVIEWER, R.HUMAN_APPROVAL):
        graph.add_edge(worker, R.SUPERVISOR)

    for terminal in (R.FINALIZE, R.REJECTED, R.FAILED):
        graph.add_edge(terminal, END)

    return graph.compile(checkpointer=checkpointer, name="agenthive")
