"""C3: an approved tool call runs at most once - concurrent approvals, repeats, and lost replies included."""
import asyncio

import httpx
from sqlalchemy import update

from app.modules.approvals.models import Approval
from app.modules.approvals.service import decide_approval
from app.modules.connectors.tests.mcp_fakes import FakeMCP, add, install, tool
from testing import events, final, tool_call


def pending_approval(client, llm, srv, name="do", args=None):
    llm.responses = [tool_call(f"{srv.name}__{name}", args or {}), final("waiting")]
    evs = events(client.post("/api/chat", json={"content": "go"}))
    return [e for e in evs if e["type"] == "approval"][0]["id"]


def decide_many(client, aid, *decisions):
    async def run():
        return await asyncio.gather(*(decide_approval(client.ctx, aid, d) for d in decisions), return_exceptions=True)
    return client.portal.call(run)


def slow(seconds=0.3):
    async def on_call(name, args):
        await asyncio.sleep(seconds)
        return {"content": [{"type": "text", "text": "done"}]}
    return on_call


def test_concurrent_approvals_execute_exactly_once(client, provider, llm):
    srv = FakeMCP([tool("do")])
    srv.on_call = slow()
    install(client, llm, srv)
    add(client, srv)
    aid = pending_approval(client, llm, srv)
    out = decide_many(client, aid, True, True, True)
    winners = [o for o in out if isinstance(o, Approval)]
    losers = [o for o in out if isinstance(o, ValueError)]
    assert len(winners) == 1 and len(losers) == 2 and winners[0].status == "approved"
    assert len(srv.calls) == 1
    assert srv.metas[0] == {"io.vrik/idempotency-key": f"vrik-approval-{aid}"}


def test_repeated_approval_does_not_run_again(client, provider, llm):
    srv = FakeMCP([tool("do")])
    install(client, llm, srv)
    add(client, srv)
    aid = pending_approval(client, llm, srv)
    assert client.post(f"/api/approvals/{aid}/approve").json()["status"] == "approved"
    for _ in range(3):
        r = client.post(f"/api/approvals/{aid}/approve")
        assert r.status_code == 409 and "already approved" in r.json()["detail"]
    assert client.post(f"/api/approvals/{aid}/reject").status_code == 409
    assert len(srv.calls) == 1


def test_running_approval_cannot_be_claimed_again(client, provider, llm):
    srv = FakeMCP([tool("do")])
    install(client, llm, srv)
    add(client, srv)
    aid = pending_approval(client, llm, srv)

    async def mark_running():
        async with client.ctx.sessionmaker() as db:
            await db.execute(update(Approval).where(Approval.id == aid).values(status="running"))
            await db.commit()
    client.portal.call(mark_running)
    r = client.post(f"/api/approvals/{aid}/approve")
    assert r.status_code == 409 and "already running" in r.json()["detail"]
    assert srv.calls == []


def test_lost_reply_after_execution_is_not_retried(client, provider, llm):
    srv = FakeMCP([tool("do")])

    def drop_after_running(name, args):
        raise httpx.ReadError("connection reset")  # the server did the work, the reply never arrived
    srv.on_call = drop_after_running
    install(client, llm, srv)
    add(client, srv)
    aid = pending_approval(client, llm, srv)
    r = client.post(f"/api/approvals/{aid}/approve").json()
    assert r["status"] == "unknown" and "outcome is unknown" in r["result"]
    assert len(srv.calls) == 1  # never sent twice
    assert client.post(f"/api/approvals/{aid}/approve").status_code == 409


def test_lost_reply_on_auto_tool_is_not_retried(client, provider, llm):
    srv = FakeMCP([tool("do")])
    srv.on_call = lambda name, args: (_ for _ in ()).throw(httpx.RemoteProtocolError("closed"))
    install(client, llm, srv)
    add(client, srv, default_policy="auto")
    llm.responses = [tool_call("srv__do", {}), final("ok")]
    res = [e["content"] for e in events(client.post("/api/chat", json={"content": "go"})) if e["type"] == "tool_result"]
    assert "outcome is unknown" in res[0] and len(srv.calls) == 1


def test_request_that_never_reached_the_server_is_retried_once(client, provider, llm):
    srv = FakeMCP([tool("do")])
    install(client, llm, srv)
    add(client, srv)
    aid = pending_approval(client, llm, srv)
    srv.expire_session_once = True  # 404: the server did not process it; reconnect and send again
    assert client.post(f"/api/approvals/{aid}/approve").json()["status"] == "approved"
    assert len(srv.calls) == 1 and srv.sessions == 2


def test_server_error_reply_fails_without_retry(client, provider, llm):
    srv = FakeMCP([tool("do")])
    srv.on_call = lambda name, args: {"content": [{"type": "text", "text": "nope"}], "isError": True}
    install(client, llm, srv)
    add(client, srv)
    aid = pending_approval(client, llm, srv)
    r = client.post(f"/api/approvals/{aid}/approve").json()
    assert r["status"] == "failed" and "nope" in r["result"] and len(srv.calls) == 1


def test_reject_racing_approve_runs_at_most_once_and_rejected_never_runs(client, provider, llm):
    srv = FakeMCP([tool("do")])
    srv.on_call = slow(0.1)
    install(client, llm, srv)
    add(client, srv)
    aid = pending_approval(client, llm, srv)
    out = decide_many(client, aid, False, True)
    won = [o for o in out if isinstance(o, Approval)]
    assert len(won) == 1
    assert len(srv.calls) == (1 if won[0].status == "approved" else 0)
    aid2 = pending_approval(client, llm, srv)
    calls = len(srv.calls)
    assert client.post(f"/api/approvals/{aid2}/reject").json()["status"] == "rejected"
    assert len(srv.calls) == calls


def test_telegram_and_web_racing_on_one_request_run_once(client, provider, llm):
    """The Telegram button and /approve call the same decide_approval as the web button."""
    from app.modules.channels import handler
    srv = FakeMCP([tool("do")])
    srv.on_call = slow()
    install(client, llm, srv)
    add(client, srv)
    aid = pending_approval(client, llm, srv)

    class Adapter:
        kind = "telegram"
        answers, edits = [], []
        async def answer_callback(self, cb_id, text): self.answers.append(text)
        async def edit_text(self, chat_id, mid, text): self.edits.append(text)

    async def allow():
        from app.modules.channels.models import ChannelConfig
        async with client.ctx.sessionmaker() as db:
            db.add(ChannelConfig(kind="telegram", enabled=False, allow_list=["42"]))
            await db.commit()
    client.portal.call(allow)
    a = Adapter()

    async def race():
        await asyncio.gather(handler.handle_callback(client.ctx, a, "42", "42", f"ap:{aid}:y", "cb", 1),
                             decide_approval(client.ctx, aid, True), return_exceptions=True)
    client.portal.call(race)
    assert len(srv.calls) == 1
