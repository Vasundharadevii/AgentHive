"""Deterministic verification of a report against the agents' actual outputs.

These checks give the Reviewer hard evidence (not LLM opinion) about:
- citations that point to non-existent sources,
- research sections without citations,
- dataset numbers that do not match any Pandas-computed value,
- missing required sections.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

_CITATION = re.compile(r"\[(S\d+)\]")
_NUMBER = re.compile(r"(?<![\w.\[])[-+]?\d[\d,]*(?:\.\d+)?")
_H2 = re.compile(r"^##\s+(.+?)\s*$", re.M)


def split_sections(report: str) -> dict[str, str]:
    sections: dict[str, str] = {}
    matches = list(_H2.finditer(report))
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(report)
        sections[match.group(1).strip().lower()] = report[match.end():end]
    return sections


def _find_section(sections: dict[str, str], keyword: str) -> str | None:
    for title, body in sections.items():
        if keyword in title:
            return body
    return None


def _parse_number(token: str) -> float | None:
    try:
        return float(token.replace(",", ""))
    except ValueError:
        return None


def _walk_numbers(obj: Any) -> Iterable[float]:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        yield float(obj)
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from _walk_numbers(value)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            yield from _walk_numbers(value)
    elif isinstance(obj, str):
        for token in _NUMBER.findall(obj):
            parsed = _parse_number(token)
            if parsed is not None:
                yield parsed


def allowed_numbers(analysis: dict[str, Any] | None) -> list[float]:
    if not analysis:
        return []
    values = set(_walk_numbers(analysis))
    return sorted(values)


def _is_ignorable(value: float, token: str) -> bool:
    if value.is_integer() and 1900 <= value <= 2100 and "," not in token:
        return True  # years
    return value.is_integer() and abs(value) <= 10  # small counts / list numbering


def _matches(value: float, allowed: list[float]) -> bool:
    for candidate in allowed:
        tolerance = max(0.006, abs(candidate) * 0.005)
        if abs(abs(value) - abs(candidate)) <= tolerance:
            return True
    return False


def check_report(
    report: str,
    research: dict[str, Any] | None,
    analysis: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    sections = split_sections(report)
    has_findings = bool(research and research.get("findings"))
    has_facts = bool(analysis and analysis.get("status") == "ok")

    # --- structure
    if "executive summary" not in sections:
        issues.append({"category": "missing_section", "severity": "high", "target_agent": "writer",
                       "description": "Missing '## Executive Summary' section."})
    if has_findings and _find_section(sections, "research") is None:
        issues.append({"category": "missing_section", "severity": "high", "target_agent": "writer",
                       "description": "Research was performed but there is no Research Findings section."})
    if has_facts and _find_section(sections, "data") is None:
        issues.append({"category": "missing_section", "severity": "high", "target_agent": "writer",
                       "description": "Dataset was analysed but there is no Data Analysis section."})
    if has_findings and _find_section(sections, "reference") is None:
        issues.append({"category": "missing_section", "severity": "high", "target_agent": "writer",
                       "description": "Missing '## References' section."})

    # --- citations
    valid_ids = {s["id"] for s in (research or {}).get("sources", [])}
    cited = set(_CITATION.findall(report))
    invalid = sorted(cited - valid_ids)
    if invalid:
        issues.append({"category": "unsupported_claim", "severity": "high", "target_agent": "writer",
                       "description": f"Citations reference unknown sources: {', '.join(invalid)}."})
    research_body = _find_section(sections, "research")
    if has_findings and research_body is not None and not _CITATION.search(research_body):
        issues.append({"category": "missing_citation", "severity": "high", "target_agent": "writer",
                       "description": "Research Findings section contains no source citations."})
    if research and research.get("status") in ("failed", "insufficient"):
        issues.append({"category": "insufficient_research", "severity": "medium", "target_agent": "researcher",
                       "description": f"Research status is '{research.get('status')}': {research.get('error') or 'few results'}."})

    # --- numbers in the data section
    data_body = _find_section(sections, "data")
    if has_facts and data_body:
        allowed = allowed_numbers(analysis)
        unmatched = []
        for token in _NUMBER.findall(data_body):
            value = _parse_number(token)
            if value is None or _is_ignorable(value, token):
                continue
            if not _matches(value, allowed):
                unmatched.append(token)
        if unmatched:
            issues.append({"category": "numeric_mismatch", "severity": "high", "target_agent": "writer",
                           "description": "Numbers in Data Analysis not found in the computed results: "
                                          + ", ".join(sorted(set(unmatched))[:10])})
    return issues
