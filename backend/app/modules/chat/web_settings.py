"""Search engine configuration for the browser (Settings → Web search). Stored under the "web" settings key."""
from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus, urlparse

from ...kernel.context import Ctx

SETTINGS_KEY = "web"

# id -> label, search URL ({q} = the query), SafeSearch parameter per level.
ENGINES: dict[str, dict[str, Any]] = {
    "bing": {"label": "Bing", "url": "https://www.bing.com/search?q={q}",
             "safe": {"strict": "&adlt=strict", "moderate": "&adlt=moderate", "off": "&adlt=off"}},
    "duckduckgo": {"label": "DuckDuckGo", "url": "https://duckduckgo.com/?q={q}",
                   "safe": {"strict": "&kp=1", "moderate": "&kp=-1", "off": "&kp=-2"}},
    "google": {"label": "Google", "url": "https://www.google.com/search?q={q}&hl=en",
               "safe": {"strict": "&safe=active", "moderate": "", "off": "&safe=off"}},
    "startpage": {"label": "Startpage (Google results, private)", "url": "https://www.startpage.com/sp/search?query={q}",
                  "safe": {"strict": "&qadf=heavy", "moderate": "&qadf=moderate", "off": "&qadf=none"}},
    "yahoo": {"label": "Yahoo", "url": "https://search.yahoo.com/search?p={q}",
              "safe": {"strict": "&vm=r", "moderate": "&vm=i", "off": "&vm=p"}},
}
FALLBACK_ORDER = ["bing", "duckduckgo", "startpage", "yahoo", "google"]
LOCALES = ["en-US", "en-GB", "en-IN", "en-AU", "en-CA", "de-DE", "fr-FR", "es-ES", "it-IT", "pt-BR", "ja-JP", "hi-IN"]
SAFE_LEVELS = ["strict", "moderate", "off"]


def defaults(ctx: Ctx) -> dict[str, Any]:
    return {
        "engine": "bing",
        "custom_url": "",           # used when engine == "custom"; must contain {q}
        "fallback": True,           # try the other engines when the chosen one returns nothing
        "safe_search": "moderate",
        "locale": "en-US",
        "pages_to_read": ctx.settings.web_search_pages,
        "show_window": ctx.settings.browser_headed,
    }


async def load(ctx: Ctx) -> dict[str, Any]:
    return {**defaults(ctx), **await ctx.get_setting(SETTINGS_KEY)}


def validate_custom_url(url: str) -> str | None:
    """Error message for a custom engine URL, or None if it is fine."""
    url = (url or "").strip()
    if "{q}" not in url:
        return "The custom search URL must contain {q} where the query goes."
    p = urlparse(url.replace("{q}", "x"))
    if p.scheme != "https" or not p.hostname:
        return "The custom search URL must start with https://"
    return None


def search_urls(cfg: dict[str, Any], query: str, only: str | None = None) -> list[tuple[str, str]]:
    """[(engine label, URL)] to try in order: the chosen engine first, then the fallbacks (if enabled)."""
    q = quote_plus(query)
    chosen = only or cfg.get("engine") or "bing"
    order = [chosen] + ([e for e in FALLBACK_ORDER if e != chosen] if cfg.get("fallback") and not only else [])
    out = []
    for e in order:
        if e == "custom":
            if cfg.get("custom_url") and not validate_custom_url(cfg["custom_url"]):
                host = urlparse(cfg["custom_url"].replace("{q}", "x")).hostname
                out.append((f"custom engine ({host})", cfg["custom_url"].replace("{q}", q)))
        elif e in ENGINES:
            eng = ENGINES[e]
            out.append((eng["label"].split(" (")[0], eng["url"].format(q=q) + eng["safe"].get(cfg.get("safe_search"), "")))
    return out
