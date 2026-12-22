"""Thin HTTP client for the AgentHive FastAPI backend. The frontend never sees API keys."""

from __future__ import annotations

import os
from typing import Any

import requests

API_URL = os.getenv("AGENTHIVE_API_URL", "http://127.0.0.1:8000/api").rstrip("/")
TIMEOUT = 30


class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _handle(response: requests.Response) -> Any:
    if response.status_code >= 400:
        try:
            body = response.json()
            detail = body.get("detail", response.text)
            if body.get("errors"):
                detail += ": " + "; ".join(f"{e['field']} {e['message']}" for e in body["errors"])
        except ValueError:
            detail = response.text[:300]
        raise ApiError(str(detail), response.status_code)
    if response.headers.get("content-type", "").startswith("application/json"):
        return response.json()
    return response.content


def _get(path: str, **params: Any) -> Any:
    try:
        return _handle(requests.get(f"{API_URL}{path}", params=params or None, timeout=TIMEOUT))
    except requests.ConnectionError as exc:
        raise ApiError(f"Cannot reach the AgentHive API at {API_URL}. Is the backend running?") from exc


def _post(path: str, **kwargs: Any) -> Any:
    try:
        return _handle(requests.post(f"{API_URL}{path}", timeout=TIMEOUT, **kwargs))
    except requests.ConnectionError as exc:
        raise ApiError(f"Cannot reach the AgentHive API at {API_URL}. Is the backend running?") from exc


def health() -> dict[str, Any]:
    return _get("/health")


def start_workflow(request_text: str, file_name: str | None, file_bytes: bytes | None) -> dict[str, Any]:
    files = {"file": (file_name, file_bytes)} if file_name and file_bytes else None
    return _post("/workflows", data={"request": request_text}, files=files)


def list_workflows(limit: int = 50) -> list[dict[str, Any]]:
    return _get("/workflows", limit=limit)


def status(workflow_id: str) -> dict[str, Any]:
    return _get(f"/workflows/{workflow_id}")


def agents(workflow_id: str) -> dict[str, Any]:
    return _get(f"/workflows/{workflow_id}/agents")


def research(workflow_id: str) -> dict[str, Any]:
    return _get(f"/workflows/{workflow_id}/research")


def analysis(workflow_id: str) -> dict[str, Any]:
    return _get(f"/workflows/{workflow_id}/analysis")


def report(workflow_id: str) -> dict[str, Any]:
    return _get(f"/workflows/{workflow_id}/report")


def download(workflow_id: str, fmt: str) -> bytes:
    return _get(f"/workflows/{workflow_id}/report/download", format=fmt)


def chart_url(workflow_id: str, name: str) -> str:
    return f"{API_URL}/workflows/{workflow_id}/charts/{name}"


def approve(workflow_id: str, decision: str, comment: str | None = None) -> dict[str, Any]:
    return _post(f"/workflows/{workflow_id}/approval", json={"decision": decision, "comment": comment})


def request_changes(workflow_id: str, feedback: str) -> dict[str, Any]:
    return _post(f"/workflows/{workflow_id}/feedback", json={"feedback": feedback})


def resume(workflow_id: str) -> dict[str, Any]:
    return _post(f"/workflows/{workflow_id}/resume")
