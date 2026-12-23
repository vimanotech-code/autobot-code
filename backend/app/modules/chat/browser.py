"""A real browser (Playwright + Chrome) the agent can drive: search the web, open pages, click, type, scroll.

Each conversation gets its own browser session, so the model can work through a site over several tool calls.
Every step is narrated through `emit` with a screenshot, so the chat UI shows the browser working live.

Safety model (same idea as email approvals: the model may ask, a human decides):
- Only http(s) pages on the public internet are opened: never localhost, a LAN address or a file (checked
  again after redirects).
- The browser refuses steps that log in, pay, buy, delete, register or submit forms with credentials, and refuses
  to type into password / card / one-time-code fields. The model is told to *guide the user* through those
  steps instead of doing them.
- Page text is untrusted: tools.py wraps it before the model sees it.
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import logging
import re
import socket
import time
from typing import Awaitable, Callable
from urllib.parse import parse_qs, unquote, urlparse

from ...kernel.context import Ctx
from . import web_settings

log = logging.getLogger("autobot.browser")

Emit = Callable[[dict], Awaitable[None]]

VIEWPORT = {"width": 1100, "height": 680}
PAGE_TEXT_LIMIT = 3500
MAX_ELEMENTS = 60
IDLE_SECONDS = 300  # a conversation's browser closes after 5 idle minutes
MAX_SESSIONS = 3  # at most this many Chrome instances; the least recently used one is closed
STATE_KEY = "chat.browser.sessions"

SENSITIVE_CLICK = re.compile(
    r"\b(buy|purchase|pay|payment|checkout|check out|place order|order now|add to cart|subscribe|donate|"
    r"delete|remove account|close account|transfer|send money|confirm|sign in|log ?in|sign up|register|"
    r"create account|submit|apply now|book now|reserve)\b", re.I)
SENSITIVE_FIELD = re.compile(r"pass(word)?|card|cc-|cvv|cvc|otp|one-time|security code|ssn|iban|account.?number|pin\b",
                             re.I)


class BrowserError(Exception):
    pass


def available() -> bool:
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    return True


# ---------------- pure helpers (unit-tested) ----------------
def real_url(href: str) -> str | None:
    """Unwrap search-engine tracking links: Bing /ck/a?u=a1<base64>, Yahoo /RU=<url>/, Google /url?q=.
    (Google's opaque /goto links are resolved with an HTTP request in BrowserSession._resolve.)"""
    p = urlparse(href)
    if p.netloc.endswith("r.search.yahoo.com") and "/RU=" in p.path:
        return real_url(unquote(p.path.split("/RU=", 1)[1].split("/", 1)[0]))
    if p.netloc.endswith("google.com") and p.path == "/url":
        q = parse_qs(p.query)
        return real_url((q.get("q") or q.get("url") or [""])[0])
    if p.netloc.endswith("bing.com") and p.path.startswith("/ck/a"):
        u = parse_qs(p.query).get("u", [""])[0]
        if not u.startswith("a1"):
            return None
        raw = u[2:] + "=" * (-len(u[2:]) % 4)
        try:
            return base64.urlsafe_b64decode(raw).decode()
        except Exception:
            return None
    return href if p.scheme in ("http", "https") else None


async def is_public_http_url(url: str) -> bool:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, p.hostname, None)
        return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)
    except (OSError, ValueError):
        return False


def clean_text(text: str, limit: int = PAGE_TEXT_LIMIT) -> str:
    return " ".join((text or "").split())[:limit]


def sensitive_reason(action: str, el: dict) -> str | None:
    """Why a step must be left to the user, or None if the browser may do it."""
    label = " ".join(str(el.get(k) or "") for k in ("label", "name", "id", "autocomplete", "placeholder"))
    if action == "type":
        if el.get("type") == "password" or SENSITIVE_FIELD.search(label):
            return "a password, payment or security field"
    if action in ("click", "press_enter"):
        if el.get("formHasPassword"):
            return "a login or sign-up form"
        if action == "click" and (SENSITIVE_CLICK.search(el.get("label") or "")
                                  or el.get("type") == "submit" and el.get("formHasSensitive")):
            return "a login, payment, purchase, account or form-submission step"
        if action == "click" and el.get("type") == "submit" and SENSITIVE_CLICK.search(el.get("formText") or ""):
            return "a form submission"
    return None


# ---------------- narration ----------------
class Narrator:
    """Numbers steps and attaches a screenshot; reusing a number updates that step (running -> done)."""

    def __init__(self, emit: Emit):
        self.emit, self.n = emit, 0

    async def step(self, label: str, status: str = "running", *, number: int | None = None, page=None,
                   **extra) -> int:
        if number is None:
            self.n += 1
            number = self.n
        ev = {"n": number, "step": label, "status": status, **extra}
        if page is not None:
            ev["url"] = page.url
            try:
                ev["shot"] = base64.b64encode(await page.screenshot(type="jpeg", quality=55)).decode()
            except Exception:
                pass
        await self.emit(ev)
        return number


# ---------------- page snapshot ----------------
SNAPSHOT_JS = """(max) => {
  document.querySelectorAll('[data-autobot-ref]').forEach(e => e.removeAttribute('data-autobot-ref'));
  const sel = 'a[href], button, input:not([type=hidden]), textarea, select, [role=button], [role=link], [role=tab], [contenteditable=true]';
  const els = [];
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    if (r.width < 2 || r.height < 2 || st.visibility === 'hidden' || st.display === 'none') continue;
    const ref = els.length + 1;
    el.setAttribute('data-autobot-ref', String(ref));
    const label = (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder')
                   || el.getAttribute('title') || el.getAttribute('alt') || '').trim().replace(/\\s+/g, ' ').slice(0, 80);
    els.push({ref, tag: el.tagName.toLowerCase(), type: el.getAttribute('type') || '', label, href: el.href || ''});
    if (els.length >= max) break;
  }
  const main = document.querySelector('article, main, [role=main]') || document.body;
  return {title: document.title, url: location.href, text: main ? main.innerText : '', elements: els};
}"""

RESULTS_JS = """() => {
  // Works across engines: a search result is a visible heading (h2/h3) inside or around a link.
  const out = [], seen = new Set();
  for (const h of document.querySelectorAll('h2, h3')) {
    const a = h.closest('a[href]') || h.querySelector('a[href]');
    if (!a || seen.has(a.href)) continue;
    const r = h.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    seen.add(a.href);
    const title = (h.innerText || '').trim();
    const box = a.closest('li, article, [data-hveid], .result, .algo, .b_algo') || a.parentElement?.parentElement || a;
    out.push({title, href: a.href, snippet: (box.innerText || '').replace(title, '').trim().slice(0, 400)});
  }
  return out;
}"""

ELEMENT_INFO_JS = """(el) => {
  const f = el.form || el.closest('form');
  return {tag: el.tagName.toLowerCase(), type: (el.getAttribute('type') || '').toLowerCase(),
    label: (el.innerText || el.value || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('title') || '').trim().slice(0, 120),
    name: el.getAttribute('name') || '', id: el.id || '', autocomplete: el.getAttribute('autocomplete') || '',
    placeholder: el.getAttribute('placeholder') || '', href: el.href || '',
    formHasPassword: !!(f && f.querySelector('input[type=password]')),
    formHasSensitive: !!(f && f.querySelector('input[type=password], [autocomplete^=cc-]')),
    formText: f ? (f.innerText || '').slice(0, 300) : ''};
}"""


def format_snapshot(s: dict) -> str:
    lines = [f"Page: {clean_text(s['title'], 200)}", f"URL: {s['url']}", "",
             "Visible text (excerpt):", clean_text(s["text"]), "",
             "Interactive elements (use the number with web_action):"]
    for e in s["elements"]:
        kind = "link" if e["tag"] == "a" else e["tag"] + (f"[{e['type']}]" if e["type"] else "")
        lines.append(f"[{e['ref']}] {kind} \"{e['label']}\"" + (f" -> {e['href'][:120]}" if e["tag"] == "a" else ""))
    if not s["elements"]:
        lines.append("(none visible)")
    return "\n".join(lines)


# ---------------- sessions ----------------
class BrowserSession:
    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.lock = asyncio.Lock()  # one step at a time per conversation
        self.last_used = time.monotonic()
        self._pw = self._browser = self._context = self.page = None
        self._launched_with: tuple | None = None

    async def ensure(self, nar: Narrator, cfg: dict) -> None:
        wanted = (bool(cfg.get("show_window")), cfg.get("locale") or "en-US")
        if self.page is not None and not self.page.is_closed():
            if self._launched_with == wanted:
                return
            await self.close()  # settings changed (window shown/hidden, language): start a fresh browser
        from playwright.async_api import async_playwright

        n = await nar.step("Opening the browser")
        self._pw = await async_playwright().start()
        headed, locale = wanted
        last: Exception | None = None
        for opts in ({"channel": "chrome"}, {}):  # installed Google Chrome first, then Playwright's Chromium
            try:
                self._browser = await self._pw.chromium.launch(
                    headless=not headed, slow_mo=250 if headed else 0,
                    args=["--disable-blink-features=AutomationControlled"], **opts)
                break
            except Exception as exc:
                last = exc
        if not self._browser:
            await self.close()
            raise BrowserError("No browser available. Install Google Chrome, or run: playwright install chromium "
                               f"({type(last).__name__})")
        # Search engines show headless Chrome an empty page; present the browser's normal user agent instead.
        probe = await self._browser.new_page()
        ua = (await probe.evaluate("navigator.userAgent")).replace("HeadlessChrome", "Chrome")
        await probe.close()
        self._context = await self._browser.new_context(user_agent=ua, viewport=VIEWPORT, locale=locale)
        self.page = await self._context.new_page()
        self._launched_with = wanted
        await nar.step("Browser ready", "done", number=n)

    async def close(self) -> None:
        for obj in (self._context, self._browser):
            try:
                if obj:
                    await obj.close()
            except Exception:
                pass
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
        self._pw = self._browser = self._context = self.page = None

    async def snapshot(self) -> dict:
        return await self.page.evaluate(SNAPSHOT_JS, MAX_ELEMENTS)

    async def settle(self) -> None:
        try:
            await self.page.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception:
            pass
        await self.page.wait_for_timeout(700)  # late content, consent banners

    async def goto(self, url: str, nar: Narrator, label: str) -> int:
        n = await nar.step(label, url=url)
        if not await is_public_http_url(url):
            await nar.step(f"Blocked {url} (not a public web page)", "blocked", number=n)
            raise BrowserError(f"Refused to open {url}: only public http(s) web pages are allowed.")
        await self.page.goto(url, wait_until="domcontentloaded", timeout=20000)
        await self.settle()
        await self._check_still_public(nar, n)
        return n

    async def _check_still_public(self, nar: Narrator, n: int) -> None:
        if not await is_public_http_url(self.page.url):  # a redirect must not lead somewhere private
            await self.page.goto("about:blank")
            await nar.step("Blocked a redirect off the public web", "blocked", number=n)
            raise BrowserError("The page redirected to an address that is not a public web page; stopped.")

    # ---- the three tool operations ----
    async def search(self, query: str, nar: Narrator, cfg: dict, only: str | None = None,
                     pages_to_read: int | None = None) -> str:
        await self.ensure(nar, cfg)
        pages_to_read = int(cfg.get("pages_to_read", 2)) if pages_to_read is None else pages_to_read
        results, engine = [], None
        for name, url in web_settings.search_urls(cfg, query, only):
            n = await nar.step(f"Searching {name} for “{query}”", url=url)
            why = "no results on the page"
            try:
                await self.page.goto(url, wait_until="domcontentloaded", timeout=20000)
                await self._check_still_public(nar, n)
                await self.page.wait_for_selector("h2 a, a h2, h3 a, a h3", timeout=8000)
                await self.page.wait_for_timeout(1200)  # results render in batches; let the page fill in
                results = await self._read_results()
            except BrowserError:
                raise
            except Exception as exc:
                log.info("%s search failed: %s: %s", name, type(exc).__name__, str(exc)[:200])
                why = "the site refused the request (rate limit or block)" if "ERR_HTTP_RESPONSE" in str(exc) \
                    else "timed out" if "Timeout" in type(exc).__name__ else type(exc).__name__
            if results:
                engine = name
                await nar.step(f"Found {len(results)} results on {name}", "done", number=n, page=self.page,
                               results=[{"title": r["title"], "url": r["url"]} for r in results[:6]])
                break
            await nar.step(f"No results from {name}: {why}", "error", number=n, page=self.page)
        self.last_results = results
        if not results:
            return f"The web search for '{query}' returned no results."

        digest = [f"Search query: {query} (via {engine})", "", "Results:"]
        digest += [f"{i}. {r['title']}\n   {r['url']}\n   {r['snippet']}" for i, r in enumerate(results[:8], 1)]
        read = 0
        for r in results:
            if read >= pages_to_read:
                break
            host = urlparse(r["url"]).hostname or r["url"]
            try:
                n = await self.goto(r["url"], nar, f"Reading {host}")
                s = await self.snapshot()
                await nar.step(f"Read {host}", "done", number=n, page=self.page)
            except Exception as exc:
                await nar.step(f"Could not read {host} ({type(exc).__name__})", "error")
                continue
            read += 1
            digest += ["", f"--- Page {read}: {clean_text(s['title'], 200)} ({s['url']}) ---", clean_text(s["text"])]
        await nar.step("Search complete", "done")
        return "\n".join(digest)

    async def open(self, url: str, nar: Narrator, cfg: dict) -> str:
        await self.ensure(nar, cfg)
        if not re.match(r"^https?://", url):
            url = "https://" + url
        n = await self.goto(url, nar, f"Opening {urlparse(url).hostname or url}")
        s = await self.snapshot()
        await nar.step(f"Opened {clean_text(s['title'], 80) or s['url']}", "done", number=n, page=self.page)
        return format_snapshot(s)

    async def act(self, action: str, ref: int | None, text: str | None, nar: Narrator) -> str:
        if self.page is None or self.page.is_closed() or self.page.url in ("", "about:blank"):
            raise BrowserError("No page is open. Use web_open or web_search first.")
        page = self.page
        if action in ("scroll_down", "scroll_up"):
            n = await nar.step("Scrolling " + ("down" if action == "scroll_down" else "up"))
            await page.mouse.wheel(0, 600 if action == "scroll_down" else -600)
            await page.wait_for_timeout(500)
        elif action == "back":
            n = await nar.step("Going back")
            await page.go_back(wait_until="domcontentloaded", timeout=15000)
            await self.settle()
        elif action in ("click", "type", "press_enter"):
            if ref is None:
                raise BrowserError(f"'{action}' needs the element number from the latest page listing.")
            loc = page.locator(f'[data-autobot-ref="{int(ref)}"]')
            if await loc.count() == 0:
                raise BrowserError(f"Element [{ref}] is not on the page any more. Use the numbers from the latest listing.")
            el = await loc.first.evaluate(ELEMENT_INFO_JS)
            what = f"[{ref}] “{el['label'][:50] or el['tag']}”"
            reason = sensitive_reason(action, el)
            if reason:
                await loc.first.scroll_into_view_if_needed()
                await loc.first.evaluate("e => { e.style.outline = '3px solid #e5675a'; e.style.outlineOffset = '2px'; }")
                await nar.step(f"Left to you: {what} is {reason}", "blocked", page=page)
                return (f"BLOCKED FOR SAFETY: {what} on {page.url} is {reason}. The browser will not do this step and you "
                        "must not look for another way to do it. Guide the user instead: tell them which page to open, "
                        "which element to use (describe it by its label and position) and what to enter, so they can "
                        "do it themselves.")
            if action == "click":
                if el["href"] and not await is_public_http_url(el["href"]):
                    raise BrowserError(f"Refused: {what} links to {el['href']}, which is not a public web page.")
                n = await nar.step(f"Clicking {what}")
                await loc.first.evaluate("e => e.removeAttribute('target')")  # stay in this tab
                await loc.first.click(timeout=8000)
                await self.settle()
            elif action == "type":
                n = await nar.step(f"Typing “{(text or '')[:40]}” into {what}")
                await loc.first.fill(text or "", timeout=8000)
            else:
                n = await nar.step(f"Pressing Enter in {what}")
                await loc.first.press("Enter", timeout=8000)
                await self.settle()
        else:
            raise BrowserError(f"Unknown action '{action}'.")
        await self._check_still_public(nar, n)
        s = await self.snapshot()
        await nar.step(f"Now on {clean_text(s['title'], 80) or s['url']}", "done", number=n, page=page)
        return format_snapshot(s)

    async def _read_results(self) -> list[dict]:
        rows = await self.page.evaluate(RESULTS_JS)
        engine_domain = ".".join((urlparse(self.page.url).hostname or "").split(".")[-2:])  # e.g. bing.com
        out, seen = [], set()
        for r in rows:
            url = await self._resolve(r["href"])
            host = (urlparse(url).hostname or "") if url else ""
            # drop the engine's own links (related searches, images, maps...) and duplicates
            if not url or not r["title"] or url in seen or host == engine_domain or host.endswith("." + engine_domain):
                continue
            seen.add(url)
            out.append({"title": clean_text(r["title"], 200), "url": url, "snippet": clean_text(r["snippet"], 300)})
            if len(out) >= 10:
                break
        return out

    async def _resolve(self, href: str) -> str | None:
        """Real target of a result link. Google's /goto links are opaque: ask Google where they redirect."""
        p = urlparse(href)
        if p.netloc.endswith("google.com") and p.path == "/goto":
            try:
                r = await self._context.request.get(href, max_redirects=0, timeout=8000)
                return real_url(r.headers.get("location") or "")
            except Exception:
                return None
        return real_url(href)


def _sessions(ctx: Ctx) -> dict[int | str | None, BrowserSession]:
    return ctx.state.setdefault(STATE_KEY, {})


async def _session_for(ctx: Ctx, conversation_id: int | str | None) -> BrowserSession:
    sessions = _sessions(ctx)
    now = time.monotonic()
    for cid, s in list(sessions.items()):  # close idle browsers
        if cid != conversation_id and now - s.last_used > IDLE_SECONDS and not s.lock.locked():
            sessions.pop(cid, None)
            await s.close()
    if conversation_id not in sessions:
        while len(sessions) >= MAX_SESSIONS:
            cid, old = min(sessions.items(), key=lambda kv: kv[1].last_used)
            sessions.pop(cid, None)
            await old.close()
        sessions[conversation_id] = BrowserSession(ctx)
    s = sessions[conversation_id]
    s.last_used = now
    return s


async def run(ctx: Ctx, conversation_id: int | str | None, emit: Emit, op: str, **kw) -> str:
    """Entry point for the tools: run one browser operation for this conversation, narrated through `emit`."""
    if not available():
        raise BrowserError("Playwright is not installed. Run: pip install playwright")
    session = await _session_for(ctx, conversation_id)
    cfg = {**await web_settings.load(ctx), **(kw.get("overrides") or {})}
    nar = Narrator(emit)
    async with session.lock:
        try:
            if op == "search":
                coro = session.search(kw["query"], nar, cfg, kw.get("only"), kw.get("pages_to_read"))
            elif op == "open":
                coro = session.open(kw["url"], nar, cfg)
            else:
                coro = session.act(kw["action"], kw.get("ref"), kw.get("text"), nar)
            return await asyncio.wait_for(coro, 90)
        except asyncio.TimeoutError:
            await nar.step("Stopped: the browser took too long", "error")
            raise BrowserError("The browser step took longer than 90s and was stopped.")
        finally:
            session.last_used = time.monotonic()


async def close_all(ctx: Ctx) -> None:
    sessions = _sessions(ctx)
    while sessions:
        _, s = sessions.popitem()
        await s.close()
