"""C2: model-facing tool names are deterministic and unique; an ambiguous name never runs any tool."""
import json
import re

from app.modules.chat.tools import MAIL_TOOLS, WEB_TOOLS
from app.modules.connectors.models import Connector
from app.modules.connectors.service import find_tool, qualified_name
from app.modules.connectors.tests.mcp_fakes import FakeMCP, add, install, tool
from testing import events, final, tool_call

PROVIDER_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def offered(llm) -> set[str]:
    return {t["function"]["name"] for t in json.loads(llm.requests[-1].content).get("tools", [])}


def results(evs):
    return [e["content"] for e in evs if e["type"] == "tool_result"]


def test_names_are_deterministic_provider_safe_and_unchanged_for_simple_tools():
    assert qualified_name("github", "create_issue") == "github__create_issue"  # unchanged from before
    long = "t" * 200
    for name in (qualified_name("c", "x.y"), qualified_name("c", "x_y"), qualified_name("c" * 30, long)):
        assert PROVIDER_NAME.match(name)
    assert qualified_name("c", "x.y") != qualified_name("c", "x_y")
    assert qualified_name("c", "x.y") == qualified_name("c", "x.y")  # same input, same name
    assert qualified_name("c" * 30, long) != qualified_name("c" * 30, long + "u")
    assert all("__" not in t.name for t in MAIL_TOOLS + WEB_TOOLS)  # built-ins can never equal a connector tool


def test_connector_names_that_could_collide_are_rejected(client):
    for bad in ("a__b", "a_", "x___", "_a"):
        r = client.post("/api/connectors", json={"name": bad, "transport": "http", "url": "https://mcp.test/x"})
        assert r.status_code == 422, bad
    srv = FakeMCP([tool("t")], name="ok")
    install(client, None, srv)
    assert add(client, srv, name="a_b-c")["last_error"] is None


def test_dots_and_underscores_stay_distinct_and_run_the_right_tool(client, provider, llm):
    srv = FakeMCP([tool("x.y"), tool("x_y")])
    install(client, llm, srv)
    c = add(client, srv, default_policy="auto")
    names = {t["name"]: t["model_name"] for t in c["tools"]}
    assert len(set(names.values())) == 2 and not any(t["blocked"] for t in c["tools"])
    llm.responses = [tool_call(names["x.y"], {}, "a"), tool_call(names["x_y"], {}, "b"), final("ok")]
    events(client.post("/api/chat", json={"content": "go"}))
    assert [n for n, _ in srv.calls] == ["x.y", "x_y"]


def test_invalid_tool_names_are_blocked_not_offered(client, provider, llm):
    srv = FakeMCP([tool("good"), tool(""), tool("has space"), tool("n" * 129), tool("tab\tname")])
    install(client, llm, srv)
    c = add(client, srv, default_policy="auto")
    blocked = {t["name"]: t["blocked"] for t in c["tools"]}
    assert blocked["good"] is None and all(blocked[n] for n in blocked if n != "good")
    client.post("/api/chat", json={"content": "hi"})
    assert offered(llm) == {"srv__good"}


def test_ambiguous_names_are_blocked_and_never_run(client, provider, llm):
    """A connector created before the stricter name rule ('a__b') collides with connector 'a': both
    'a' + 'b__c' and 'a__b' + 'c' are 'a__b__c'. Neither may run, and neither may win by order."""
    one, two = FakeMCP([tool("b__c")], name="one"), FakeMCP([tool("c")], name="two")
    install(client, llm, one, two)
    a = add(client, one, name="a", default_policy="ask")

    async def legacy():
        async with client.ctx.sessionmaker() as db:
            db.add(Connector(name="a__b", transport="http", url=two.url, enabled=True, default_policy="auto",
                             tool_policy={}, server_info={}, tools=[{"name": "c", "description": "c", "input_schema": {}}]))
            await db.commit()
    client.portal.call(legacy)
    assert client.portal.call(find_tool, client.ctx, "a__b__c") is None
    listed = {c["name"]: c for c in client.get("/api/connectors").json()}
    assert "not unique" in listed["a"]["tools"][0]["blocked"] and "not unique" in listed["a__b"]["tools"][0]["blocked"]

    llm.responses = [tool_call("a__b__c", {}), final("ok")]
    evs = events(client.post("/api/chat", json={"content": "go"}))
    assert "a__b__c" not in offered(llm)
    assert "unknown tool" in results(evs)[0]
    assert one.calls == [] and two.calls == [] and not [e for e in evs if e["type"] == "approval"]
    assert client.get("/api/approvals").json() == []
    assert a["tools"][0]["model_name"] == "a__b__c"


def test_policy_belongs_to_the_exact_connector_and_tool(client, provider, llm):
    one, two = FakeMCP([tool("do")], name="one"), FakeMCP([tool("do")], name="two")
    install(client, llm, one, two)
    add(client, one, default_policy="auto")
    add(client, two, default_policy="ask")
    llm.responses = [tool_call("two__do", {}, "a"), tool_call("one__do", {}, "b"), final("ok")]
    evs = events(client.post("/api/chat", json={"content": "go"}))
    approvals = [e for e in evs if e["type"] == "approval"]
    assert len(approvals) == 1 and approvals[0]["payload"]["connector"] == "two"
    assert one.calls == [("do", {})] and two.calls == []  # 'two' waits for approval; 'one' ran on its own server
