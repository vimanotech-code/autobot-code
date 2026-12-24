"""H4: arguments are checked against the tool's input schema before running or asking for approval."""
import time

from app.modules.approvals.models import Approval
from app.modules.connectors.models import Connector
from app.modules.connectors.tests.mcp_fakes import FakeMCP, add, install, tool
from app.modules.connectors.validation import argument_errors
from testing import events, final, tool_call

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": 20},
        "count": {"type": "integer", "minimum": 1, "maximum": 5},
        "mode": {"enum": ["fast", "safe"]},
        "owner": {"type": "object", "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},
                  "required": ["id"], "additionalProperties": False},
        "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "target": {"$ref": "#/$defs/target"},
        "when": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    },
    "required": ["title"],
    "additionalProperties": False,
    "$defs": {"target": {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}},
}


def errs(args, schema=SCHEMA):
    return argument_errors(args, schema)


def test_valid_arguments_pass():
    assert errs({"title": "x", "count": 2, "mode": "safe", "owner": {"id": 1, "name": "a"}, "tags": ["a"],
                 "target": {"url": "u"}, "when": None}) == []
    assert errs({"title": "x", "count": 3.0}) == []  # 3.0 is an integer in JSON
    assert argument_errors({"anything": 1}, {}) == []  # a tool without a schema accepts any object


def test_missing_required_and_wrong_types():
    assert errs({}) == ["$: missing required property 'title'"]
    assert errs({"title": 5}) == ["$.title: expected string"]
    assert errs({"title": "x", "count": True}) == ["$.count: expected integer"]  # booleans are not numbers
    assert errs({"title": "x", "count": 9}) == ["$.count: must be at most 5"]
    assert errs({"title": ""}) == ["$.title: must be at least 1 characters"]
    assert errs({"title": "x", "mode": "rm -rf"}) == ["$.mode: must be one of 'fast', 'safe'"]
    assert argument_errors("not an object", SCHEMA) == ["$: the arguments must be an object"]


def test_nested_objects_arrays_refs_and_extra_properties():
    assert errs({"title": "x", "owner": {"name": "a"}}) == ["$.owner: missing required property 'id'"]
    assert errs({"title": "x", "owner": {"id": 1, "admin": True}}) == ["$.owner: unexpected property 'admin'"]
    assert errs({"title": "x", "tags": []}) == ["$.tags: must have at least 1 items"]
    assert errs({"title": "x", "tags": ["a", 2]}) == ["$.tags[1]: expected string"]
    assert errs({"title": "x", "target": {}}) == ["$.target: missing required property 'url'"]
    assert errs({"title": "x", "when": 3}) == ["$.when: does not match any allowed form"]
    assert errs({"title": "x", "sneaky": 1}) == ["$: unexpected property 'sneaky'"]
    open_schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    assert argument_errors({"a": "x", "b": 1}, open_schema) == []  # additionalProperties defaults to allowed


def test_hostile_schemas_are_bounded():
    loop = {"type": "object", "properties": {"a": {"$ref": "#/properties/a"}}}
    assert argument_errors({"a": {}}, loop)  # self-reference stops with an error, no hang
    # A catastrophic-backtracking pattern is enforced, and still answers at once (no backtracking engine).
    t0 = time.monotonic()
    assert argument_errors({"a": "a" * 5000 + "!"}, {"type": "object", "properties": {"a": {
        "type": "string", "pattern": "(a+)+$"}}}) == ["$.a: does not match the required pattern '(a+)+$'"]
    assert time.monotonic() - t0 < 2
    many = {"type": "object", "properties": {f"p{i}": {"type": "string"} for i in range(50)}}
    assert len(argument_errors({f"p{i}": 1 for i in range(50)}, many)) == 8  # capped


def make(client, llm, policy):
    srv = FakeMCP([tool("create", SCHEMA)])
    install(client, llm, srv)
    return srv, add(client, srv, default_policy=policy)


def test_invalid_arguments_never_reach_the_server_auto(client, provider, llm):
    srv, _ = make(client, llm, "auto")
    llm.responses = [tool_call("srv__create", {"title": 7, "extra": 1}), final("ok")]
    res = [e["content"] for e in events(client.post("/api/chat", json={"content": "go"})) if e["type"] == "tool_result"]
    assert "do not match the parameters" in res[0] and "$.title: expected string" in res[0] and srv.calls == []


def test_invalid_arguments_create_no_approval(client, provider, llm):
    srv, _ = make(client, llm, "ask")
    llm.responses = [tool_call("srv__create", {}), final("ok")]
    evs = events(client.post("/api/chat", json={"content": "go"}))
    assert not [e for e in evs if e["type"] == "approval"] and client.get("/api/approvals").json() == []


def test_valid_arguments_still_run(client, provider, llm):
    srv, _ = make(client, llm, "auto")
    llm.responses = [tool_call("srv__create", {"title": "ok", "tags": ["a"]}), final("ok")]
    events(client.post("/api/chat", json={"content": "go"}))
    assert srv.calls == [("create", {"title": "ok", "tags": ["a"]})]


def test_arguments_are_checked_again_against_the_current_schema(client, provider, llm):
    """Even if a stricter schema arrived without changing the fingerprint the request was made with, the
    arguments are validated again at execution time against what is cached now."""
    srv, c = make(client, llm, "ask")
    llm.responses = [tool_call("srv__create", {"title": "ok"}), final("waiting")]
    aid = [e for e in events(client.post("/api/chat", json={"content": "go"})) if e["type"] == "approval"][0]["id"]

    async def tighten():
        from app.modules.connectors.metadata import tool_hash
        async with client.ctx.sessionmaker() as db:
            row = await db.get(Connector, c["id"])
            t = dict(row.tools[0])
            t["input_schema"] = {**SCHEMA, "required": ["title", "count"]}
            row.tools = [t]
            ap = await db.get(Approval, aid)
            ap.payload = {**ap.payload, "tool_hash": tool_hash(t)}
            await db.commit()
    client.portal.call(tighten)
    r = client.post(f"/api/approvals/{aid}/approve").json()
    assert r["status"] == "invalidated" and "missing required property 'count'" in r["result"] and srv.calls == []
