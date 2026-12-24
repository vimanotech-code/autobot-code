"""JSON Schema `pattern` is enforced with a linear-time matcher; schemas it cannot check block the tool."""
import time

import pytest

from app.modules.approvals.models import Approval
from app.modules.connectors.models import Connector
from app.modules.connectors.safe_regex import PatternError, TooExpensive, compile_pattern
from app.modules.connectors.service import call_tool
from app.modules.connectors.tests.mcp_fakes import FakeMCP, add, install, tool
from app.modules.connectors.validation import argument_errors, schema_support_problem
from testing import events, final, tool_call

SLUG = {"type": "string", "pattern": "^[a-z0-9-]+$"}
SCHEMA = {
    "type": "object",
    "properties": {
        "slug": SLUG,
        "code": {"type": "string", "pattern": "^[A-Z]{3}$"},
        "owner": {"type": "object", "properties": {"email": {"type": "string", "pattern": "^[^@\\s]+@[^@\\s]+$"}}},
        "tags": {"type": "array", "items": SLUG},
        "note": {"type": "string", "pattern": "^.*$"},
    },
    "required": ["slug"],
}


def errs(args, schema=SCHEMA):
    return argument_errors(args, schema)


def test_matching_strings_pass():
    assert errs({"slug": "my-page-2", "code": "ABC", "owner": {"email": "a@b.io"}, "tags": ["x", "y-1"]}) == []


def test_non_matching_string_is_rejected_with_a_clear_message():
    assert errs({"slug": "My Page"}) == ["$.slug: does not match the required pattern '^[a-z0-9-]+$'"]
    assert errs({"slug": "ok", "code": "ABCD"}) == ["$.code: does not match the required pattern '^[A-Z]{3}$'"]


def test_required_string_with_a_pattern():
    assert errs({}) == ["$: missing required property 'slug'"]  # missing: the required rule, not the pattern
    assert errs({"slug": 5}) == ["$.slug: expected string"]  # wrong type is reported once, not as a pattern error
    assert errs({"slug": "UPPER"}) == ["$.slug: does not match the required pattern '^[a-z0-9-]+$'"]


def test_nested_property_and_array_items():
    assert errs({"slug": "a", "owner": {"email": "not an email"}}) == \
        ["$.owner.email: does not match the required pattern '^[^@\\\\s]+@[^@\\\\s]+$'"]
    assert errs({"slug": "a", "tags": ["fine", "Not Fine", "ok"]}) == \
        ["$.tags[1]: does not match the required pattern '^[a-z0-9-]+$'"]


def test_empty_string_behaviour():
    assert errs({"slug": ""}) == ["$.slug: does not match the required pattern '^[a-z0-9-]+$'"]  # + needs one
    assert errs({"slug": "a", "note": ""}) == []  # ^.*$ accepts the empty string
    assert argument_errors({"a": ""}, {"properties": {"a": {"pattern": ""}}}) == []  # empty pattern matches all
    assert argument_errors({"a": "x"}, {"properties": {"a": {"pattern": "^$"}}}) != []


def test_ecma_semantics_search_anywhere_unless_anchored():
    p = {"properties": {"a": {"type": "string", "pattern": "[0-9]"}}}
    assert argument_errors({"a": "abc1def"}, p) == []  # unanchored: matches anywhere
    assert argument_errors({"a": "abc"}, p) != []
    assert argument_errors({"a": 12}, {"properties": {"a": {"pattern": "^x$"}}}) == []  # pattern applies to strings only
    for pat, text, want in [("^\\d{4}-\\d{2}-\\d{2}$", "2026-12-24", True), ("^\\d{4}-\\d{2}-\\d{2}$", "26-12-24", False),
                            ("^(foo|bar)+$", "foobarfoo", True), ("\\bcat\\b", "concat", False),
                            ("^\\p{Lu}\\p{Ll}+$", "Ünïcode", True), ("^[^\\s]+$", "a b", False),
                            ("^a{2,3}?$", "aaa", True), ("^(?:x|y)*z$", "xyxz", True), ("^.$", "\n", False)]:
        assert compile_pattern(pat).search(text) is want, (pat, text)


@pytest.mark.parametrize("pattern", ["(abc", "a)", "*a", "a**", "[z-a]", "a{3,2}", "\\q", "(?P<x>a)"])
def test_invalid_regular_expressions_are_reported_not_ignored(pattern):
    with pytest.raises(PatternError):
        compile_pattern(pattern)
    schema = {"type": "object", "properties": {"a": {"type": "string", "pattern": pattern}}}
    assert "cannot check safely" in schema_support_problem(schema)
    res = argument_errors({"a": "anything"}, schema)  # fail closed: nothing may run unchecked
    assert len(res) == 1 and "the tool cannot be used" in res[0]


@pytest.mark.parametrize("pattern", ["(?=a)a", "(?!a)b", "(?<=a)b", "(a)\\1", "(?<n>a)\\k<n>", "(?i)abc",
                                     "\\p{Script=Greek}"])
def test_features_that_need_backtracking_are_refused(pattern):
    with pytest.raises(PatternError):
        compile_pattern(pattern)


@pytest.mark.parametrize("pattern,text", [
    ("(a+)+$", "a" * 20000 + "!"),  # classic exponential backtracking in Python's re
    ("(a|a)*b", "a" * 20000),
    ("(a|aa)*c", "a" * 20000),
    ("^(\\w+\\s?)*$", "word " * 4000 + "!"),
    ("(.*a){12}", "a" * 3000),
])
def test_catastrophic_patterns_finish_fast(pattern, text):
    t0 = time.monotonic()
    try:
        assert isinstance(compile_pattern(pattern).search(text), bool)
    except TooExpensive:
        pass  # refusing within the budget is also bounded
    assert time.monotonic() - t0 < 3


def test_step_budget_and_size_limits():
    with pytest.raises(PatternError, match="too complex"):
        compile_pattern("((a{1000}){1000}){1000}")  # would expand to a billion states
    with pytest.raises(PatternError, match="larger than"):
        compile_pattern("a{5000}")
    with pytest.raises(PatternError, match="longer than"):
        compile_pattern("a" * 1001)
    with pytest.raises(PatternError, match="nested"):
        compile_pattern("(" * 60 + "a" + ")" * 60)
    budget = [1000]
    with pytest.raises(TooExpensive):
        compile_pattern("^[a-z]+$").search("a" * 5000, budget)
    # In argument validation an over-budget check is an error (fail closed), never a pass.
    heavy = {"properties": {"a": {"type": "string", "pattern": "(a|aa|aaa|aaaa){1,200}$"}}}
    t0 = time.monotonic()
    assert argument_errors({"a": "a" * 50000 + "!"}, heavy) == [
        "$.a: is too long to check against its pattern; send a shorter value"]
    assert time.monotonic() - t0 < 3


def test_pattern_properties_and_a_property_named_pattern():
    schema = {"type": "object", "properties": {"pattern": {"type": "string"}},
              "patternProperties": {"^x-[a-z]+$": {"type": "integer"}}, "additionalProperties": False}
    assert schema_support_problem(schema) is None  # the property called "pattern" is not the keyword
    assert argument_errors({"pattern": "((", "x-count": 3}, schema) == []
    assert argument_errors({"x-count": "3"}, schema) == ["$.x-count: expected integer"]
    assert argument_errors({"y": 1}, schema) == ["$: unexpected property 'y'"]
    bad = {"type": "object", "patternProperties": {"(?=x)": {}}}
    assert "patternProperties" in schema_support_problem(bad)


def test_other_keywords_are_enforced_not_skipped():
    def e(value, schema):
        return argument_errors({"v": value}, {"properties": {"v": schema}})
    assert e([1, 1.0], {"uniqueItems": True}) and not e([1, True], {"uniqueItems": True})
    assert e(7, {"multipleOf": 2}) and not e(0.3, {"multipleOf": 0.1})
    assert e({"a": 1}, {"dependentRequired": {"a": ["b"]}}) and not e({"a": 1, "b": 2}, {"dependentRequired": {"a": ["b"]}})
    assert e({}, {"minProperties": 1}) and e({"k": 1}, {"propertyNames": {"pattern": "^[A-Z]"}})
    assert e(["x", 2], {"prefixItems": [{"type": "string"}, {"type": "string"}]})
    assert e(["x", "y"], {"items": [{"type": "string"}], "additionalItems": False})
    assert e([1, 2], {"contains": {"type": "string"}}) and not e([1, "a"], {"contains": {"type": "string"}})
    cond = {"if": {"properties": {"kind": {"const": "url"}}}, "then": {"required": ["href"]}}
    assert e({"kind": "url"}, cond) and not e({"kind": "text"}, cond)


@pytest.mark.parametrize("keyword", ["unevaluatedProperties", "unevaluatedItems", "$dynamicRef", "$recursiveRef"])
def test_unsupported_assertion_keywords_block_the_tool(keyword):
    schema = {"type": "object", "properties": {"a": {keyword: False}}}
    assert keyword in schema_support_problem(schema)
    assert "the tool cannot be used" in argument_errors({"a": 1}, schema)[0]
    assert "external" in schema_support_problem({"type": "object", "properties": {"a": {"$ref": "https://x/y"}}})


# ---------------- end to end: invalid arguments never reach the server ----------------
def make(client, llm, policy, schema=SCHEMA, name="srv"):
    srv = FakeMCP([tool("save", schema), tool("other")], name=name)
    install(client, llm, srv)
    return srv, add(client, srv, default_policy=policy)


def tool_results(evs):
    return [e["content"] for e in evs if e["type"] == "tool_result"]


def test_auto_call_with_a_non_matching_value_never_runs(client, provider, llm):
    srv, _ = make(client, llm, "auto")
    llm.responses = [tool_call("srv__save", {"slug": "Bad Slug"}), final("ok")]
    res = tool_results(events(client.post("/api/chat", json={"content": "go"})))
    assert "does not match the required pattern" in res[0] and "Nothing was run" in res[0] and srv.calls == []
    llm.responses = [tool_call("srv__save", {"slug": "good-slug"}), final("ok")]
    events(client.post("/api/chat", json={"content": "go"}))
    assert srv.calls == [("save", {"slug": "good-slug"})]


def test_ask_call_with_a_non_matching_value_creates_no_approval(client, provider, llm):
    srv, _ = make(client, llm, "ask")
    llm.responses = [tool_call("srv__save", {"slug": "a", "tags": ["NO"]}), final("ok")]
    evs = events(client.post("/api/chat", json={"content": "go"}))
    assert not [e for e in evs if e["type"] == "approval"] and client.get("/api/approvals").json() == []


def test_approved_call_is_checked_against_the_current_pattern(client, provider, llm):
    srv, c = make(client, llm, "ask")
    llm.responses = [tool_call("srv__save", {"slug": "abc"}), final("waiting")]
    aid = [e for e in events(client.post("/api/chat", json={"content": "go"})) if e["type"] == "approval"][0]["id"]

    async def tighten():  # stricter pattern cached, fingerprint kept: only the argument check can catch it
        from app.modules.connectors.metadata import tool_hash
        async with client.ctx.sessionmaker() as db:
            row = await db.get(Connector, c["id"])
            tools = [dict(t) for t in row.tools]
            tools[0]["input_schema"] = {**SCHEMA, "properties": {**SCHEMA["properties"],
                                                                 "slug": {"type": "string", "pattern": "^[0-9]+$"}}}
            row.tools = tools
            ap = await db.get(Approval, aid)
            ap.payload = {**ap.payload, "tool_hash": tool_hash(tools[0])}
            await db.commit()
    client.portal.call(tighten)
    r = client.post(f"/api/approvals/{aid}/approve").json()
    assert r["status"] == "invalidated" and "does not match the required pattern" in r["result"]
    assert srv.calls == []


def test_direct_execution_validates_too(client, provider, llm):
    srv, c = make(client, llm, "auto")
    text, err = client.portal.call(call_tool, client.ctx, c["id"], "save", {"slug": "NOPE"})
    assert err and "does not match the required pattern" in text and "Nothing was run" in text and srv.calls == []
    text, err = client.portal.call(call_tool, client.ctx, c["id"], "missing", {})
    assert err and "not in the tool list" in text and srv.calls == []


def test_tool_with_an_unsafe_pattern_is_blocked_and_other_tools_still_work(client, provider, llm):
    schema = {"type": "object", "properties": {"a": {"type": "string", "pattern": "(a)\\1"}}}
    srv, c = make(client, llm, "auto", schema)
    listed = [x for x in client.get("/api/connectors").json() if x["id"] == c["id"]][0]
    by_name = {t["name"]: t for t in listed["tools"]}
    assert "cannot check safely" in by_name["save"]["blocked"] and by_name["other"]["blocked"] is None
    llm.responses = [final("hi")]
    client.post("/api/chat", json={"content": "hi"})
    import json as _json
    offered = [t["function"]["name"] for t in _json.loads(llm.requests[-1].content).get("tools", [])]
    assert "srv__save" not in offered and "srv__other" in offered
    llm.responses = [tool_call("srv__save", {"a": "aa"}), final("ok")]
    res = tool_results(events(client.post("/api/chat", json={"content": "go"})))
    assert srv.calls == [] and res
