"""Web research MCP server: keyless web search (DuckDuckGo HTML) and page text fetch."""

from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from mcp.server.mcpserver import MCPServer

from app.mcp_layer.netguard import check_url
from app.mcp_layer.sandbox import surface_errors

mcp = MCPServer("web")
UA = {"User-Agent": "Mozilla/5.0 (compatible; AgentHive/1.0)"}
_ANCHOR = re.compile(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_SNIPPET = re.compile(r'class="result__snippet"[^>]*>(.*?)</a>', re.S)


def _clean(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def parse_results(page: str, limit: int) -> list[dict]:
    out = []
    anchors = list(_ANCHOR.finditer(page))
    for i, m in enumerate(anchors):
        href, title = m.group(1), m.group(2)
        end = anchors[i + 1].start() if i + 1 < len(anchors) else len(page)
        sn = _SNIPPET.search(page, m.end(), end)
        q = parse_qs(urlparse(html.unescape(href)).query)
        url = unquote(q["uddg"][0]) if "uddg" in q else html.unescape(href)
        if url.startswith("//"):
            url = "https:" + url
        if url.startswith("http"):
            out.append({"title": _clean(title), "url": url, "snippet": _clean(sn.group(1)) if sn else ""})
        if len(out) >= limit:
            break
    return out


@mcp.tool()
@surface_errors
def search_web(query: str, max_results: int = 5) -> list[dict]:
    """Search the web. Returns title, url and snippet for each result."""
    import os
    key = os.environ.get("TAVILY_API_KEY", "").strip()
    if key:
        r = httpx.post("https://api.tavily.com/search", timeout=20,
                       json={"api_key": key, "query": query, "max_results": max(1, min(max_results, 10))})
        if r.status_code == 200:
            return [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": (x.get("content") or "")[:300]}
                    for x in r.json().get("results", [])]
    r = httpx.post("https://html.duckduckgo.com/html/", data={"q": query}, headers=UA, timeout=20,
                   follow_redirects=True)
    r.raise_for_status()
    results = parse_results(r.text, max(1, min(max_results, 10)))
    if not results:
        raise RuntimeError("No results parsed (search provider may have blocked or changed its format).")
    return results


@mcp.tool()
@surface_errors
def fetch_page(url: str, max_chars: int = 6000) -> str:
    """Download a web page and return its readable text (no JavaScript execution)."""
    check_url(url)
    r = httpx.get(url, headers=UA, timeout=20, follow_redirects=True)
    r.raise_for_status()
    body = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", r.text)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body))).strip()
    return f"URL: {url}\n{text[:min(max_chars, 20000)]}"


if __name__ == "__main__":
    mcp.run("stdio")
