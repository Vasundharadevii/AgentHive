"""11. API endpoints  12. Error handling (LLM failures, retries, timeouts, secrets, observability)."""

from __future__ import annotations

import logging
import time

import pytest
from fastapi.testclient import TestClient

from app.agents.supervisor import SupervisorAgent
from app.api.main import create_app
from app.logging_config import RedactSecretsFilter
from app.schemas.agent_outputs import ExecutionPlan
from app.services.container import Container
from app.services.llm import GroqLLMService, LLMError
from app.services.observability import Observability
from conftest import COMBINED_REQUEST, RESEARCH_REQUEST, SAMPLE_CSV, FakeSearch, build_service


@pytest.fixture
def client(settings, llm, search):
    service = build_service(settings, llm, search)
    container = Container(settings=settings, deps=service.deps, workflows=service)
    with TestClient(create_app(settings, container)) as test_client:
        test_client.service = service  # type: ignore[attr-defined]
        yield test_client


def _wait_status(client, wid, wanted, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = client.get(f"/api/workflows/{wid}").json()["workflow"]["status"]
        if status in wanted:
            return status
        time.sleep(0.2)
    raise AssertionError(f"status never reached {wanted}")


# ------------------------------------------------------------------ API

def test_health_reports_modes_and_missing_keys(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok" and body["demo_mode"] is True
    assert body["langfuse_enabled"] is False
    assert "GROQ_API_KEY" in body["missing_keys"]


def test_full_api_workflow(client):
    with open(SAMPLE_CSV, "rb") as fh:
        resp = client.post("/api/workflows", data={"request": COMBINED_REQUEST},
                           files={"file": ("ai.csv", fh, "text/csv")})
    assert resp.status_code == 202
    wid = resp.json()["workflow_id"]
    assert _wait_status(client, wid, {"awaiting_approval"}) == "awaiting_approval"

    status = client.get(f"/api/workflows/{wid}").json()
    assert status["pending_nodes"] == ["human_approval"] and status["execution_plan"]["needs_analysis"]
    agents = client.get(f"/api/workflows/{wid}/agents").json()
    by_name = {a["agent"]: a["status"] for a in agents["agents"]}
    assert by_name["researcher"] == "completed" and by_name["human_approval"] == "waiting"
    assert agents["events"] and agents["reviewer_feedback"]
    assert client.get(f"/api/workflows/{wid}/research").json()["research_results"]["findings"]
    analysis = client.get(f"/api/workflows/{wid}/analysis").json()
    assert analysis["analysis_results"]["status"] == "ok"
    assert "stored_path" not in analysis["uploaded_file"]  # no server paths leaked
    chart = analysis["analysis_results"]["charts"][0]["image"]
    assert client.get(f"/api/workflows/{wid}/charts/{chart}").headers["content-type"] == "image/png"
    assert client.get(f"/api/workflows/{wid}/report").json()["draft"]

    resp = client.post(f"/api/workflows/{wid}/feedback", json={"feedback": "Add more detail on segments"})
    assert resp.status_code == 202
    _wait_status(client, wid, {"awaiting_approval"})
    assert client.get(f"/api/workflows/{wid}/report").json()["draft_version"] == 2

    assert client.post(f"/api/workflows/{wid}/approval", json={"decision": "approve"}).status_code == 202
    assert _wait_status(client, wid, {"completed"}) == "completed"
    report = client.get(f"/api/workflows/{wid}/report").json()
    assert report["final_report"]
    md = client.get(f"/api/workflows/{wid}/report/download", params={"format": "md"})
    assert md.status_code == 200 and md.text.startswith("# ")
    pdf = client.get(f"/api/workflows/{wid}/report/download", params={"format": "pdf"})
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    history = client.get("/api/workflows").json()
    assert any(w["id"] == wid and w["status"] == "completed" for w in history)


def test_api_validation_and_status_codes(client):
    assert client.post("/api/workflows", data={"request": "short"}).status_code == 422
    bad_type = client.post("/api/workflows", data={"request": COMBINED_REQUEST},
                           files={"file": ("x.exe", b"MZ...", "application/octet-stream")})
    assert bad_type.status_code == 415
    empty_csv = client.post("/api/workflows", data={"request": COMBINED_REQUEST},
                            files={"file": ("e.csv", b"a,b\n", "text/csv")})
    assert empty_csv.status_code == 422
    assert client.get("/api/workflows/doesnotexist").status_code == 404
    assert client.post("/api/workflows/doesnotexist/approval", json={"decision": "approve"}).status_code == 404
    assert client.post("/api/workflows/x/approval", json={"decision": "maybe"}).status_code == 422
    assert client.post("/api/workflows/x/feedback", json={"feedback": ""}).status_code == 422


def test_file_size_limit(client, settings):
    big = b"a,b\n" + b"1,2\n" * (settings.max_upload_mb * 1024 * 1024 // 4 + 10)
    resp = client.post("/api/workflows", data={"request": COMBINED_REQUEST}, files={"file": ("big.csv", big, "text/csv")})
    assert resp.status_code == 413


def test_conflicting_actions_return_409(client):
    wid = client.post("/api/workflows", data={"request": RESEARCH_REQUEST}).json()["workflow_id"]
    _wait_status(client, wid, {"awaiting_approval"})
    assert client.post(f"/api/workflows/{wid}/resume").status_code == 409
    client.post(f"/api/workflows/{wid}/approval", json={"decision": "reject"})
    _wait_status(client, wid, {"rejected"})
    assert client.post(f"/api/workflows/{wid}/approval", json={"decision": "approve"}).status_code == 409


def test_chart_path_traversal_blocked(client):
    wid = client.post("/api/workflows", data={"request": RESEARCH_REQUEST}).json()["workflow_id"]
    assert client.get(f"/api/workflows/{wid}/charts/..%2F..%2Fsecret.png").status_code in (400, 404)
    assert client.get(f"/api/workflows/{wid}/charts/BAD NAME.png").status_code == 400


# ------------------------------------------------------------------ error handling

def test_llm_failure_marks_workflow_failed(service, llm):
    def boom(ctx):
        raise LLMError("supervisor: LLM call failed after 3 attempts (RateLimitError)")
    llm.structured_overrides[ExecutionPlan] = boom
    wid = service.start(RESEARCH_REQUEST)
    service.wait(wid, 30)
    record = service.get_record(wid)
    assert record["status"] == "failed" and "LLM call failed" in record["error"]


def test_all_sources_failing_fails_cleanly(settings, llm):
    service = build_service(settings, llm, FakeSearch(fail=True))
    wid = service.start(RESEARCH_REQUEST)
    service.wait(wid, 30)
    record = service.get_record(wid)
    assert record["status"] == "failed"
    assert "No usable research or analysis" in record["error"]
    assert service.get_state(wid).get("writer_draft") is None  # nothing fabricated


def test_partial_failure_continues_with_available_results(settings, llm):
    service = build_service(settings, llm, FakeSearch(fail=True))
    wid = service.start(COMBINED_REQUEST, ("ai.csv", SAMPLE_CSV.read_bytes()))
    service.wait(wid, 30)
    state = service.get_state(wid)
    assert service.get_record(wid)["status"] == "awaiting_approval"
    assert state["research_results"]["status"] == "failed"
    assert "Research unavailable" in state["writer_draft"]


def test_groq_retry_is_bounded(settings, monkeypatch):
    from pydantic import SecretStr
    settings.groq_api_key = SecretStr("gsk_test_not_real")
    settings.llm_max_retries = 2
    service = GroqLLMService(settings, Observability(settings))
    monkeypatch.setattr("app.services.llm.time.sleep", lambda _s: None)
    calls = {"n": 0}

    class Failing:
        def invoke(self, *_a, **_k):
            calls["n"] += 1
            raise ConnectionError("network down")

    with pytest.raises(LLMError, match="after 3 attempts"):
        service._invoke_with_retry(lambda _chat: Failing(), [("human", "hi")], "writer")
    assert calls["n"] == 3


def test_groq_switches_model_when_quota_exhausted(settings, monkeypatch):
    from pydantic import SecretStr
    settings.groq_api_key = SecretStr("gsk_test_not_real")
    settings.groq_fallback_models = "backup-model"
    service = GroqLLMService(settings, Observability(settings))
    monkeypatch.setattr("app.services.llm.time.sleep", lambda _s: None)

    class RateLimitError(Exception):
        pass

    class Chat:
        def __init__(self, model):
            self.model = model

        def invoke(self, *_a, **_k):
            if self.model != "backup-model":
                raise RateLimitError("Rate limit reached. Please try again in 14m24s.")
            return "ok"

    service._make = Chat
    service._chat = Chat("main")
    assert service._invoke_with_retry(lambda chat: chat, [("human", "hi")], "writer") == "ok"
    assert service.model == "backup-model"


def test_supervisor_timeout(deps):
    deps.store.create_workflow("wf", "r", None, "t", "t", True)
    state = {"conversation_id": "wf", "user_request": "r", "execution_plan": {"x": 1}, "next_action": "write",
             "writer_draft": "d"}
    update = SupervisorAgent(deps)(state, {"configurable": {"deadline_ts": time.time() - 1}})
    assert update["next_action"] == "fail" and "timed out" in update["errors"][0]["message"]


def test_secrets_are_redacted_from_logs(caplog):
    record = logging.LogRecord("t", logging.INFO, __file__, 1,
                               "using key gsk_ABCDEFGHIJKLMNOP and tvly-abcdefghijklmn api_key=supersecret", None, None)
    RedactSecretsFilter().filter(record)
    message = record.getMessage()
    assert "gsk_ABCDEF" not in message and "tvly-abc" not in message and "supersecret" not in message


def test_observability_disabled_is_noop(settings):
    obs = Observability(settings)
    assert obs.enabled is False and "disabled" in obs.status_message
    with obs.agent_span("wf", "writer") as span:
        span.update(output="x")
    assert obs.langchain_callbacks() == [] and obs.trace_id_for("wf") is None
