import httpx
from pydantic import BaseModel

from app.config import Settings
from app.services.llm import LLMError, OllamaLLMService


class Out(BaseModel):
    answer: str


def make(handler, **kw):
    svc = OllamaLLMService(Settings(llm_max_retries=1, **kw))
    svc._client = httpx.Client(transport=httpx.MockTransport(handler))
    return svc


def reply(content):
    return httpx.Response(200, json={"message": {"content": content}})


def test_structured_ok_and_schema_sent():
    seen = {}

    def h(req):
        import json
        seen.update(json.loads(req.content))
        return reply('{"answer": "hi"}')

    assert make(h).structured(Out, "s", "u", agent="t").answer == "hi"
    assert seen["format"]["properties"]["answer"] and seen["stream"] is False


def test_structured_retries_on_invalid_json_then_fails():
    calls = []

    def h(req):
        calls.append(1)
        return reply('{"wrong": 1}')

    try:
        make(h).structured(Out, "s", "u", agent="t")
        assert False
    except LLMError:
        assert len(calls) == 2


def test_check_reports_missing_model():
    def h(req):
        return httpx.Response(200, json={"models": [{"name": "other:1b"}]})

    r = make(h, ollama_model="qwen2.5:7b").check()
    assert not r["ok"] and "ollama pull qwen2.5:7b" in r["reason"]


def test_check_unreachable():
    def h(req):
        raise httpx.ConnectError("down")

    assert not make(h).check()["ok"]
