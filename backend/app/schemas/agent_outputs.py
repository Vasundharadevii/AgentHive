"""Pydantic models for structured agent outputs.

LLM-produced models are validated before entering shared state; anything that
fails validation is retried a bounded number of times and then reported as an
error rather than being silently replaced.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------- Supervisor


class ExecutionPlan(BaseModel):
    """Supervisor's decomposition of the user's request."""

    objective: str = Field(description="One-sentence restatement of what the user wants.")
    needs_research: bool = Field(description="True if web research is required.")
    needs_analysis: bool = Field(description="True if the uploaded dataset must be analysed.")
    research_queries: list[str] = Field(
        default_factory=list,
        description="Focused web search queries (empty if no research is needed).",
    )
    analysis_objectives: list[str] = Field(
        default_factory=list,
        description="What the data analysis should find out (empty if no analysis).",
    )
    report_sections: list[str] = Field(
        default_factory=list,
        description="Section headings the final report should contain.",
    )
    rationale: str = Field(default="", description="Why these agents were chosen.")

    @field_validator("research_queries", "analysis_objectives", "report_sections")
    @classmethod
    def _strip_empty(cls, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item and item.strip()]


class FeedbackRouting(BaseModel):
    """Supervisor's decision on where human feedback should go."""

    target_agent: Literal["researcher", "analyst", "writer"]
    instructions: str = Field(description="Concrete instructions for the target agent.")
    additional_research_queries: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- Researcher


class ResearchFinding(BaseModel):
    claim: str = Field(description="A single factual finding, stated neutrally.")
    source_ids: list[str] = Field(
        description="IDs of the sources (e.g. 'S1') that support this claim."
    )
    confidence: Literal["high", "medium", "low"] = "medium"


class ResearchSynthesis(BaseModel):
    """LLM extraction of findings from raw search results."""

    summary: str
    findings: list[ResearchFinding]
    gaps: list[str] = Field(
        default_factory=list, description="Questions the sources could not answer."
    )


# ---------------------------------------------------------------- Analyst


class AggregationSpec(BaseModel):
    group_by: str
    metric: str
    agg: Literal["sum", "mean", "median", "count", "max", "min"] = "sum"
    top_n: int = Field(default=10, ge=1, le=50)


class TrendSpec(BaseModel):
    time_column: str
    metric: str
    agg: Literal["sum", "mean", "median", "count", "max", "min"] = "sum"


class AnalysisPlan(BaseModel):
    """LLM chooses *what* to compute; Pandas does the computing."""

    aggregations: list[AggregationSpec] = Field(default_factory=list)
    trends: list[TrendSpec] = Field(default_factory=list)
    correlation_columns: list[str] = Field(default_factory=list)
    anomaly_columns: list[str] = Field(default_factory=list)
    rationale: str = ""


# ---------------------------------------------------------------- Reviewer


class ReviewIssue(BaseModel):
    category: Literal[
        "unsupported_claim",
        "numeric_mismatch",
        "missing_section",
        "missing_citation",
        "contradiction",
        "off_topic",
        "insufficient_research",
        "insufficient_analysis",
        "quality",
    ]
    description: str
    severity: Literal["high", "medium", "low"] = "medium"
    target_agent: Literal["researcher", "analyst", "writer"] = "writer"


class ReviewVerdict(BaseModel):
    decision: Literal["APPROVED", "REVISION_REQUIRED"]
    summary: str
    issues: list[ReviewIssue] = Field(default_factory=list)
    answers_request: bool = True
    quality_score: int = Field(default=7, ge=1, le=10)
