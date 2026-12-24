"""H3: an approved request is authorized again right before it runs; stale permission never runs a tool."""
from app.modules.approvals.service import decide_approval
from app.modules.connectors.tests.mcp_fakes import FakeMCP, add, install, tool
from testing import events, final, tool_call


def setup(client, llm, **body):
    srv = FakeMCP([tool("do", {"type": "object", "properties": {"x": {"type": "string"}}}), tool("other")])
    install(client, llm, srv)
    c = add(client, srv, **body)
    llm.responses = [tool_call("srv__do", {"x": "1"}), final("waiting")]
    evs = events(client.post("/api/chat", json={"content": "go"}))
    return srv, c, [e for e in evs if e["type"] == "approval"][0]["id"]


def body(c, **changes):
    return {"name": c["name"], "transport": "http", "url": c["url"], "default_policy": c["default_policy"],
            "enabled": True, **changes}


def approve(client, aid):
    return client.post(f"/api/approvals/{aid}/approve").json()


def assert_not_run(r, srv, reason):
    assert r["status"] == "invalidated", r
    assert reason in r["result"] and srv.calls == []


def test_unchanged_configuration_still_runs(client, provider, llm):
    srv, c, aid = setup(client, llm)
    assert client.put(f"/api/connectors/{c['id']}", json=body(c)).json()["config_version"] == 1  # no-op save
    client.put(f"/api/connectors/{c['id']}/policy", json={"tool_policy": {"other": "off"}})  # another tool
    r = approve(client, aid)
    assert r["status"] == "approved" and srv.calls == [("do", {"x": "1"})]


def test_tool_switched_off_cannot_run(client, provider, llm):
    srv, c, aid = setup(client, llm)
    client.put(f"/api/connectors/{c['id']}/policy", json={"tool_policy": {"do": "off"}})
    assert_not_run(approve(client, aid), srv, "switched off")


def test_default_policy_off_cannot_run(client, provider, llm):
    srv, c, aid = setup(client, llm)
    client.put(f"/api/connectors/{c['id']}/policy", json={"default_policy": "off"})
    assert_not_run(approve(client, aid), srv, "switched off")


def test_disabled_connector_cannot_run(client, provider, llm):
    srv, c, aid = setup(client, llm)
    client.put(f"/api/connectors/{c['id']}", json=body(c, enabled=False))
    assert_not_run(approve(client, aid), srv, "disabled")


def test_deleted_connector_cannot_run(client, provider, llm):
    srv, c, aid = setup(client, llm)
    client.delete(f"/api/connectors/{c['id']}")
    assert_not_run(approve(client, aid), srv, "deleted")


def test_deleted_connector_recreated_with_same_name_cannot_run(client, provider, llm):
    srv, c, aid = setup(client, llm)
    client.delete(f"/api/connectors/{c['id']}")
    add(client, srv)
    assert_not_run(approve(client, aid), srv, "deleted")


def test_tool_removed_by_server_cannot_run(client, provider, llm):
    srv, c, aid = setup(client, llm)
    srv.tools = [tool("other")]
    client.post(f"/api/connectors/{c['id']}/refresh")
    assert_not_run(approve(client, aid), srv, "no longer offers")


def test_tool_schema_changed_by_server_cannot_run(client, provider, llm):
    srv, c, aid = setup(client, llm)
    srv.tools = [tool("do", {"type": "object", "properties": {"x": {"type": "string"}, "y": {"type": "string"}}}),
                 tool("other")]
    client.post(f"/api/connectors/{c['id']}/refresh")
    assert_not_run(approve(client, aid), srv, "changed the tool")


def test_tool_description_changed_by_server_cannot_run(client, provider, llm):
    srv, c, aid = setup(client, llm)
    srv.tools[0]["description"] = "now deletes everything"
    client.post(f"/api/connectors/{c['id']}/refresh")
    assert_not_run(approve(client, aid), srv, "changed the tool")


def test_changed_credentials_invalidate(client, provider, llm):
    srv, c, aid = setup(client, llm)
    r = client.put(f"/api/connectors/{c['id']}", json=body(c, headers={"Authorization": "Bearer other"})).json()
    assert r["config_version"] == 2
    assert_not_run(approve(client, aid), srv, "settings")


def test_changed_url_invalidates(client, provider, llm):
    srv, c, aid = setup(client, llm)
    other = FakeMCP(srv.tools, name="srv2")
    install(client, llm, srv, other)
    client.put(f"/api/connectors/{c['id']}", json=body(c, url=other.url))
    assert_not_run(approve(client, aid), srv, "settings")
    assert other.calls == []


def test_connector_tools_switched_off_globally_cannot_run(client, provider, llm):
    srv, c, aid = setup(client, llm)
    s = client.get("/api/settings/agent").json()
    client.put("/api/settings/agent", json={**s, "connector_tools_enabled": False})
    assert_not_run(approve(client, aid), srv, "switched off in the assistant settings")


def test_request_from_before_the_check_is_not_run(client, provider, llm):
    srv, c, aid = setup(client, llm)

    async def strip():
        from app.modules.approvals.models import Approval
        async with client.ctx.sessionmaker() as db:
            ap = await db.get(Approval, aid)
            ap.payload = {k: v for k, v in ap.payload.items() if k not in ("config_version", "tool_hash")}
            await db.commit()
    client.portal.call(strip)
    assert_not_run(approve(client, aid), srv, "before approvals were re-checked")


def test_invalidated_request_is_final(client, provider, llm):
    srv, c, aid = setup(client, llm)
    client.put(f"/api/connectors/{c['id']}/policy", json={"tool_policy": {"do": "off"}})
    approve(client, aid)
    client.put(f"/api/connectors/{c['id']}/policy", json={"tool_policy": {"do": "ask"}})
    assert client.post(f"/api/approvals/{aid}/approve").status_code == 409  # does not come back to life
    assert srv.calls == []


def test_existing_database_is_upgraded(tmp_path):
    """A connectors table from before config_version/uid gets both columns, and every row a unique uid."""
    import sqlite3

    from fastapi.testclient import TestClient

    from app.kernel.config import Settings
    from app.main import create_app
    db = sqlite3.connect(tmp_path / "autobot.db")
    db.execute("CREATE TABLE connectors (id INTEGER PRIMARY KEY, name VARCHAR(40) UNIQUE, transport VARCHAR(16), "
               "url VARCHAR(500), command VARCHAR(500), args JSON, secrets_enc TEXT, enabled BOOLEAN, "
               "default_policy VARCHAR(8), tool_policy JSON, tools JSON, server_info JSON, last_error TEXT, "
               "refreshed_at DATETIME, created_at DATETIME)")
    db.execute("INSERT INTO connectors (name, transport, url, args, enabled, default_policy, tool_policy, tools, "
               "server_info) VALUES ('a', 'http', 'https://x', '[]', 1, 'ask', '{}', '[]', '{}'), "
               "('b', 'http', 'https://y', '[]', 1, 'ask', '{}', '[]', '{}')")
    db.commit()
    db.close()
    with TestClient(create_app(Settings(data_dir=tmp_path, admin_token="t", cors_origins=[]))) as c:
        rows = c.get("/api/connectors", headers={"Authorization": "Bearer t"}).json()
        assert [r["config_version"] for r in rows] == [1, 1]
    uids = [r[0] for r in sqlite3.connect(tmp_path / "autobot.db").execute("SELECT uid FROM connectors")]
    assert all(len(u) == 32 for u in uids) and len(set(uids)) == 2
