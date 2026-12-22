"""Conditional-edge routing. Translates the Supervisor's `next_action` into node names.

Returning a list of node names makes LangGraph execute them in parallel in the
same super-step; both edge back to the Supervisor, which then runs once after
both finish (fan-out / fan-in).
"""

from __future__ import annotations

from app.state import Actions, AgentHiveState

SUPERVISOR = "supervisor"
RESEARCHER = "researcher"
ANALYST = "analyst"
WRITER = "writer"
REVIEWER = "reviewer"
HUMAN_APPROVAL = "human_approval"
FINALIZE = "finalize"
REJECTED = "rejected"
FAILED = "failed"

ROUTE_TABLE: dict[str, list[str]] = {
    Actions.RESEARCH: [RESEARCHER],
    Actions.ANALYZE: [ANALYST],
    Actions.RESEARCH_AND_ANALYZE: [RESEARCHER, ANALYST],
    Actions.WRITE: [WRITER],
    Actions.REVIEW: [REVIEWER],
    Actions.HUMAN_APPROVAL: [HUMAN_APPROVAL],
    Actions.FINALIZE: [FINALIZE],
    Actions.END_REJECTED: [REJECTED],
    Actions.FAIL: [FAILED],
}

ALL_TARGETS = sorted({node for nodes in ROUTE_TABLE.values() for node in nodes})


def route_from_supervisor(state: AgentHiveState) -> list[str]:
    action = state.get("next_action")
    return ROUTE_TABLE.get(action, [FAILED])
