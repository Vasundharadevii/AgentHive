from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class PlanStep(BaseModel):
    agent: str = Field(description="Name of the specialist agent that performs this step")
    goal: str = Field(description="One concrete, checkable objective for this step")


class Plan(BaseModel):
    steps: list[PlanStep] = Field(min_length=1, max_length=6)
    rationale: str = ""


class AgentAction(BaseModel):
    """One turn of an agent: call exactly one tool, or finish with a final answer."""
    thought: str = Field(default="", description="Brief reasoning, one sentence")
    tool: str | None = Field(default=None, description="Qualified tool name 'server.tool', or null when finishing")
    args: dict[str, Any] = Field(default_factory=dict)
    final_answer: str | None = Field(default=None, description="Result for this step, only when finishing")
