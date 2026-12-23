"""Settings → Web search: engine choice, fallback, SafeSearch, custom engine, test button."""
from app.modules.chat import browser, web_settings


def test_defaults_and_choices(client):
    r = client.get("/api/settings/web").json()
    assert r["settings"]["engine"] == "bing" and r["settings"]["fallback"] is True
    assert r["settings"]["pages_to_read"] == 2 and r["settings"]["safe_search"] == "moderate"
    assert {e["id"] for e in r["engines"]} == {"bing", "duckduckgo", "google", "startpage", "yahoo", "custom"}


def test_save_and_validate(client):
    base = client.get("/api/settings/web").json()["settings"]
    ok = client.put("/api/settings/web", json={**base, "engine": "duckduckgo", "pages_to_read": 3, "safe_search": "strict"})
    assert ok.status_code == 200
    assert client.get("/api/settings/web").json()["settings"]["engine"] == "duckduckgo"
    bad = [{"engine": "altavista"}, {"engine": "custom", "custom_url": "https://example.com/search"},
           {"engine": "custom", "custom_url": "http://example.com/?q={q}"}, {"pages_to_read": 9},
           {"safe_search": "maybe"}, {"locale": "xx-XX"}]
    for b in bad:
        assert client.put("/api/settings/web", json={**base, **b}).status_code == 422, b
    good_custom = {**base, "engine": "custom", "custom_url": "https://search.example.org/?q={q}"}
    assert client.put("/api/settings/web", json=good_custom).status_code == 200


def test_engine_order_fallback_and_safe_search():
    cfg = {"engine": "google", "fallback": True, "safe_search": "strict"}
    urls = web_settings.search_urls(cfg, "a b")
    assert [n for n, _ in urls][:2] == ["Google", "Bing"] and len(urls) == 5
    assert urls[0][1] == "https://www.google.com/search?q=a+b&hl=en&safe=active"
    assert len(web_settings.search_urls({**cfg, "fallback": False}, "x")) == 1
    assert web_settings.search_urls(cfg, "x", only="yahoo")[0][1].endswith("&vm=r")
    custom = web_settings.search_urls({"engine": "custom", "custom_url": "https://s.example.org/?q={q}",
                                       "fallback": True}, "a b")
    assert custom[0] == ("custom engine (s.example.org)", "https://s.example.org/?q=a+b") and len(custom) == 6


def test_tracking_links_are_unwrapped():
    yahoo = "https://r.search.yahoo.com/_ylt=x/RV=2/RE=1/RO=10/RU=https%3a%2f%2fangular.dev%2fevents%2fv22/RK=2/RS=y-"
    assert browser.real_url(yahoo) == "https://angular.dev/events/v22"
    assert browser.real_url("https://www.google.com/url?q=https://python.org/&sa=U") == "https://python.org/"


def test_test_button_reports_results(client, monkeypatch):
    seen = {}

    async def run(ctx, cid, emit, op, **kw):
        seen.update(kw, cid=cid)
        await emit({"n": 1, "step": "No results from Google: timed out", "status": "error"})
        await emit({"n": 2, "step": "Found 1 results on Bing", "status": "done", "shot": "x",
                    "results": [{"title": "T", "url": "https://t.example"}]})
        return "digest"
    monkeypatch.setattr(browser, "run", run)
    base = client.get("/api/settings/web").json()["settings"]
    r = client.post("/api/settings/web/test", json={"query": "q", "settings": {**base, "engine": "google"}}).json()
    assert r["ok"] and r["results"] == [{"title": "T", "url": "https://t.example"}]
    assert r["tried"] == ["No results from Google: timed out"]
    assert seen["cid"] == "settings-test" and seen["pages_to_read"] == 0 and seen["overrides"]["engine"] == "google"
    bad = client.post("/api/settings/web/test", json={"query": "q", "settings": {**base, "engine": "nope"}})
    assert bad.status_code == 422
