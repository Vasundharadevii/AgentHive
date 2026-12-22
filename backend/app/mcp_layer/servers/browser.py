"""Browser MCP server (Playwright, real Chrome, isolated temporary profile).

Page content is untrusted: tools return it as data; the policy gate decides what needs approval.
Set AGENTHIVE_HEADLESS=1 to hide the window. AGENTHIVE_ALLOW_LOCAL_URLS=1 permits localhost (tests).
"""

from __future__ import annotations

import os
import re

from mcp.server.mcpserver import MCPServer
from playwright.sync_api import sync_playwright

from app.mcp_layer.netguard import check_url
from app.mcp_layer.sandbox import resolve_in_sandbox, roots_from_env, surface_errors

mcp = MCPServer("browser")
_state: dict = {}


def _reset() -> None:
    """Forget a dead browser (window closed by the user, Chrome crashed) so the next call relaunches it."""
    for key in ("ctx", "pw"):
        try:
            obj = _state.get(key)
            if obj is not None:
                obj.close() if key == "ctx" else obj.stop()
        except Exception:
            pass
    _state.clear()


def _relaunching(fn):
    """If the browser was closed, relaunch it and retry the call once."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}".lower()
            if "closed" not in msg and "disconnected" not in msg:
                raise
            _reset()
            return fn(*a, **k)
    return wrapper
MAX_TEXT = 6000
ACTION_TIMEOUT_MS = 15_000


def _allow_local() -> bool:
    return os.environ.get("AGENTHIVE_ALLOW_LOCAL_URLS") == "1"


def _page():
    if "page" not in _state:
        pw = sync_playwright().start()
        headless = os.environ.get("AGENTHIVE_HEADLESS", "0") == "1"
        profile = os.environ.get("AGENTHIVE_BROWSER_PROFILE")  # dedicated profile: logins persist between tasks
        channel = os.environ.get("AGENTHIVE_BROWSER_CHANNEL", "chrome")
        attempts = []
        if profile:  # saved logins; fails if another AgentHive Chrome still holds the profile
            attempts.append(lambda: pw.chromium.launch_persistent_context(
                profile, channel=channel, headless=headless, accept_downloads=False))
        attempts.append(lambda: pw.chromium.launch(channel=channel, headless=headless)
                        .new_context(accept_downloads=False))          # installed Chrome, fresh profile
        attempts.append(lambda: pw.chromium.launch(headless=headless)
                        .new_context(accept_downloads=False))          # bundled Chromium, if installed
        ctx, first_error = None, None
        for launch in attempts:
            try:
                ctx = launch()
                break
            except Exception as exc:
                first_error = first_error or exc
        if ctx is None:
            pw.stop()  # never leave a half-started Playwright in this thread
            raise RuntimeError(f"Could not start Chrome: {first_error}")
        ctx.set_default_timeout(ACTION_TIMEOUT_MS)
        # Block navigations to private networks at the network layer too (redirects, subresources).
        ctx.route("**/*", _guard)
        ctx.on("page", lambda p: _state.update(page=p))  # follow "Apply" links that open a new tab
        _state.update(pw=pw, ctx=ctx, page=ctx.pages[0] if ctx.pages else ctx.new_page())
    page = _state["page"]
    if page.is_closed():
        open_pages = [p for p in _state["ctx"].pages if not p.is_closed()]
        page = _state["page"] = open_pages[-1] if open_pages else _state["ctx"].new_page()
    return page


def _guard(route):
    try:
        check_url(route.request.url, _allow_local())
    except ValueError:
        if route.request.url.startswith(("data:", "blob:", "about:")):
            return route.continue_()
        return route.abort()
    route.continue_()


def _snapshot(page) -> str:
    title = page.title()
    text = re.sub(r"\n{3,}", "\n\n", page.inner_text("body"))[:MAX_TEXT]
    items = page.evaluate("""() => {
      const lab = e => (e.labels && e.labels[0] ? e.labels[0].innerText : '') || e.getAttribute('aria-label') || e.placeholder || '';
      const vis = e => e.type === 'file' || !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
      const all = [...document.querySelectorAll('input:not([type=hidden]),select,textarea,button,[role=button],a[href]')].filter(vis);
      const forms = all.filter(e => e.tagName !== 'A'), links = all.filter(e => e.tagName === 'A');
      return [...forms.slice(0, 60), ...links.slice(0, 25)].map(e => ({tag: e.tagName.toLowerCase(), type: e.type || '',
        name: ((e.tagName === 'INPUT' || e.tagName === 'SELECT' || e.tagName === 'TEXTAREA') ? lab(e) : (e.innerText || e.value || lab(e))).trim().replace(/\\s+/g, ' ').slice(0, 60),
        sel: e.id ? '#' + CSS.escape(e.id) : (e.name ? `[name="${e.name}"]` : ''),
        href: (e.href || '').slice(0, 100), opts: e.tagName === 'SELECT' ? [...e.options].slice(0, 8).map(o => o.text.trim()).join('|') : ''}))
        .filter(x => x.name || x.sel || x.type === 'file');
    }""")
    lines = [f"{x['tag']}{'['+x['type']+']' if x['type'] and x['tag'] != 'select' else ''} '{x['name']}'"
             + (f" {x['sel']}" if x['sel'] else "") + (f" options={x['opts']}" if x['opts'] else "")
             + (f" -> {x['href']}" if x['href'] else "") for x in items]
    # Elements first: they are what the agent acts on, and long page text must not push them out of view.
    return (f"URL: {page.url}\nTITLE: {title}\n--- ELEMENTS (use the #id/[name] selector shown) ---\n"
            + "\n".join(lines) + f"\n--- TEXT ---\n{text[:1200]}")


@mcp.tool()
@surface_errors
@_relaunching
def open_url(url: str) -> str:
    """Navigate the browser to an http(s) URL and return a snapshot of the page."""
    check_url(url, _allow_local())
    page = _page()
    page.goto(url, wait_until="domcontentloaded")
    return _snapshot(page)


@mcp.tool()
@surface_errors
@_relaunching
def page_snapshot() -> str:
    """Return the current page URL, visible text and interactive elements."""
    return _snapshot(_page())


_CSS_PREFIXES = ("#", ".", "[", "//", "css=", "text=", "xpath=", "role=")


@mcp.tool()
@surface_errors
@_relaunching
def click(target: str) -> str:
    """Click an element. `target` is a CSS selector (#id, .class, [attr]) or the visible text of a link/button."""
    page = _page()
    loc = page.locator(target) if target.startswith(_CSS_PREFIXES) else page.get_by_text(target, exact=False)
    loc.first.click()
    page.wait_for_timeout(500)
    page = _page()  # the click may have opened a new tab
    page.wait_for_load_state("domcontentloaded")
    return _snapshot(page)


@mcp.tool()
@surface_errors
@_relaunching
def type_text(selector: str, text: str, submit: bool = False) -> str:
    """Type text into an input. `selector` is a CSS selector (#id, [name=q]) or the field's label/placeholder."""
    page = _page()
    loc = _field(page, selector)
    loc.fill(text)
    if submit:
        loc.press("Enter")
        page.wait_for_load_state("domcontentloaded")
    return f"typed {len(text)} characters into '{selector}'" + (" and pressed Enter" if submit else "")


@mcp.tool()
@surface_errors
@_relaunching
def press_key(key: str) -> str:
    """Press a keyboard key such as Enter, Tab or Escape."""
    _page().keyboard.press(key)
    return f"pressed {key}"


@mcp.tool()
@surface_errors
@_relaunching
def go_back() -> str:
    """Go back one page in history."""
    page = _page()
    page.go_back(wait_until="domcontentloaded")
    return _snapshot(page)


@mcp.tool()
@surface_errors
@_relaunching
def wait_for_text(text: str, timeout_seconds: int = 10) -> str:
    """Wait until the given text appears on the page."""
    _page().get_by_text(text).first.wait_for(timeout=min(timeout_seconds, 30) * 1000)
    return f"found '{text}'"


@mcp.tool()
@surface_errors
@_relaunching
def take_screenshot(path: str) -> str:
    """Save a screenshot of the page (PNG) inside the allowed folders."""
    p = resolve_in_sandbox(path, roots_from_env())
    p.parent.mkdir(parents=True, exist_ok=True)
    _page().screenshot(path=str(p))
    return f"saved {p}"


def _field(page, selector: str):
    return (page.locator(selector) if selector.startswith(_CSS_PREFIXES)
            else page.get_by_label(selector).or_(page.get_by_placeholder(selector))).first


@mcp.tool()
@surface_errors
@_relaunching
def upload_file(selector: str, path: str) -> str:
    """Attach a local file (e.g. the resume in uploads/) to a file input. `selector` is the input's #id/[name], its
    label, or the text of the button that opens the file picker."""
    page = _page()
    p = resolve_in_sandbox(path, roots_from_env())
    if not p.is_file():
        raise FileNotFoundError(f"{path} not found")
    loc = page.locator(selector).first if selector.startswith(_CSS_PREFIXES) else None
    if loc is None or loc.get_attribute("type") != "file":
        target = loc if loc is not None else page.get_by_text(selector, exact=False).or_(page.get_by_label(selector)).first
        try:  # a styled "Upload resume" button that opens the OS file picker
            with page.expect_file_chooser(timeout=5000) as fc:
                target.click()
            fc.value.set_files(str(p))
            return f"attached {p.name}"
        except Exception:
            loc = page.locator("input[type=file]").first  # fall back to the page's (often hidden) file input
    loc.set_input_files(str(p))
    return f"attached {p.name}"


@mcp.tool()
@surface_errors
@_relaunching
def select_option(selector: str, option: str) -> str:
    """Choose an option (by its visible text or value) in a dropdown <select>."""
    loc = _field(_page(), selector)
    try:
        loc.select_option(label=option)
    except Exception:
        loc.select_option(option)
    return f"selected '{option}' in '{selector}'"


@mcp.tool()
@surface_errors
@_relaunching
def scroll(direction: str = "down") -> str:
    """Scroll the page up or down by one screen and return a new snapshot."""
    page = _page()
    page.mouse.wheel(0, -900 if direction == "up" else 900)
    page.wait_for_timeout(400)
    return _snapshot(page)


@mcp.tool()
@surface_errors
@_relaunching
def ask_user(instruction: str) -> str:
    """Hand control to the user (log in, solve a CAPTCHA, answer a question you cannot answer from the resume).
    The task pauses until the user approves; returns a fresh snapshot afterwards."""
    page = _page()
    try:
        page.bring_to_front()
    except Exception:
        pass
    return "User finished: " + instruction[:100] + "\n" + _snapshot(page)


@mcp.tool()
@surface_errors
@_relaunching
def compose_email(to: str, subject: str, body: str, in_agent_browser: bool = False) -> str:
    """Open a Gmail draft with recipient, subject and body filled in. By default it opens as a new tab in the
    user's own browser, where Gmail is already signed in, and the user presses Send. Set in_agent_browser=true
    only when the agent must click Send or attach a file itself."""
    import webbrowser
    from urllib.parse import quote, urlencode
    url = "https://mail.google.com/mail/?" + urlencode({"view": "cm", "fs": "1", "to": to, "su": subject,
                                                        "body": body}, quote_via=quote)
    if not in_agent_browser:
        import shutil
        import subprocess
        chrome = next((c for c in (
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
            shutil.which("chrome") or "") if c and os.path.isfile(c)), None)
        if chrome:  # opens a new tab in the user's normal Chrome (their profile, already signed in)
            subprocess.Popen([chrome, url], close_fds=True)
        elif not webbrowser.open(url, new=2):
            raise RuntimeError("Could not open the browser.")
        return (f"Draft to {to} opened in the user's own browser (signed-in Gmail). "
                "The user must press Send there; it is NOT sent yet.")
    page = _page()
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    return _snapshot(page)


@mcp.tool()
@surface_errors
def close_browser() -> str:
    """Close the browser."""
    _reset()
    return "closed"


if __name__ == "__main__":
    mcp.run("stdio")
