import pytest

from app.mcp_layer.netguard import check_url
from app.mcp_layer.servers.web import parse_results
from app.security.policy import Risk, Verdict, classify


@pytest.mark.parametrize("tool,args,verdict,risk", [
    ("browser.open_url", {"url": "https://example.com"}, Verdict.ALLOW, Risk.READ),
    ("browser.open_url", {"url": "file:///C:/secret.txt"}, Verdict.DENY, Risk.BLOCKED),
    ("browser.open_url", {"url": "javascript:alert(1)"}, Verdict.DENY, Risk.BLOCKED),
    ("browser.click", {"target": "Search flights"}, Verdict.ALLOW, Risk.WRITE),
    ("browser.click", {"target": "Pay now"}, Verdict.APPROVE, Risk.EXTERNAL),
    ("browser.click", {"target": "Confirm booking"}, Verdict.APPROVE, Risk.EXTERNAL),
    ("browser.click", {"target": "#place-order"}, Verdict.ALLOW, Risk.WRITE),  # selector text alone is not trusted...
    ("browser.type_text", {"selector": "From", "text": "Hyderabad"}, Verdict.ALLOW, Risk.WRITE),
    ("browser.type_text", {"selector": "Card number", "text": "4111"}, Verdict.APPROVE, Risk.EXTERNAL),
    ("browser.type_text", {"selector": "#password", "text": "x"}, Verdict.APPROVE, Risk.EXTERNAL),
    ("web.search_web", {"query": "flights"}, Verdict.ALLOW, Risk.READ),
    ("documents.create_docx", {"path": "a.docx"}, Verdict.ALLOW, Risk.WRITE),
])
def test_browser_policy(tool, args, verdict, risk):
    d = classify(tool, args)
    assert (d.verdict, d.risk) == (verdict, risk)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.com", "http://localhost:8000", "http://127.0.0.1/",
                                 "http://192.168.1.1/", "http://169.254.169.254/latest/meta-data", "http://[::1]/", ""])
def test_netguard_blocks(url):
    with pytest.raises(ValueError):
        check_url(url)


def test_netguard_allows_local_only_when_enabled():
    assert check_url("http://127.0.0.1:9/", allow_local=True)


def test_parse_search_results():
    page = ('<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa&rut=1">'
            'Flights <b>HYD</b>-DEL</a><a class="result__snippet" href="x">Cheap &amp; fast</a>'
            '<a class="result__a" href="https://other.org/b">Other</a>')
    r = parse_results(page, 5)
    assert r[0] == {"title": "Flights HYD-DEL", "url": "https://example.com/a", "snippet": "Cheap & fast"}
    assert r[1]["url"] == "https://other.org/b"
