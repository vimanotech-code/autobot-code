"""H5: MCP server processes are stopped with everything they started, replies and stderr are bounded, calls time
out and are cancelled on the server, and each message has a bounded number of connector calls."""
import asyncio
import glob
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

from app.modules.connectors import service
from app.modules.connectors.mcp import MAX_MESSAGE_BYTES, STDERR_LINE_CHARS, STDERR_LINES
from app.modules.connectors.service import call_tool
from app.modules.connectors.tests.mcp_fakes import FakeMCP, add, install, tool
from app.modules.connectors.tests.test_sandbox import needs_bwrap
from testing import events, final, tool_call

SERVER = str(Path(__file__).with_name("lifecycle_mcp_server.py"))


def running(marker: str) -> list[int]:
    """Pids of live (not zombie) processes whose command line contains `marker`."""
    pids = []
    for f in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            if marker.encode() in Path(f).read_bytes():
                pid = int(f.split("/")[2])
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
                if state != "Z":
                    pids.append(pid)
        except (OSError, ValueError, IndexError):
            pass
    return pids


def gone(marker: str, wait: float = 10) -> bool:
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if not running(marker):
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def stdio(client, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path.parent / f"cache-{uuid.uuid4().hex}"))

    def make(sandbox=True, **body):
        client.ctx.settings.mcp_sandbox = sandbox
        r = client.post("/api/connectors", json={"name": f"life{uuid.uuid4().hex[:6]}", "transport": "stdio",
                                                 "command": sys.executable, "args": ["-I", SERVER],
                                                 "default_policy": "auto", **body})
        assert r.status_code == 201 and r.json()["last_error"] is None, r.text
        return r.json()["id"]
    return make


def call(client, cid, name, **args):
    return client.portal.call(call_tool, client.ctx, cid, name, args)


def _spawn_and_close(client, cid, detach=False):
    marker = f"vrik-grandchild-{uuid.uuid4().hex}"
    text, err = call(client, cid, "spawn", marker=marker, detach=detach)
    assert not err, text
    assert running(marker), "the grandchild should be running while the server is"
    client.portal.call(service.drop, client.ctx, cid)
    return marker


@needs_bwrap
def test_closing_a_sandboxed_server_stops_its_children_even_detached_ones(client, stdio):
    cid = stdio(sandbox=True)
    assert gone(_spawn_and_close(client, cid))
    cid = stdio(sandbox=True)
    assert gone(_spawn_and_close(client, cid, detach=True))  # setsid inside the sandbox: the pid namespace ends


def test_closing_an_unsandboxed_server_stops_its_process_group(client, stdio):
    cid = stdio(sandbox=False)
    assert gone(_spawn_and_close(client, cid))


def test_unrelated_processes_survive_cleanup(client, stdio):
    decoy_marker = f"vrik-decoy-{uuid.uuid4().hex}"
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)", decoy_marker])
    try:
        cid = stdio(sandbox=False)
        assert gone(_spawn_and_close(client, cid))
        client.portal.call(service.close_all, client.ctx)
        time.sleep(0.3)
        assert decoy.poll() is None and running(decoy_marker)
    finally:
        decoy.kill()
        decoy.wait()


def test_app_shutdown_stops_server_processes(tmp_path, llm, monkeypatch):
    from fastapi.testclient import TestClient
    from app.kernel.config import Settings
    from app.main import create_app
    from testing import H, TOKEN
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    app = create_app(Settings(data_dir=tmp_path / "data", admin_token=TOKEN, cors_origins=[], mcp_sandbox=False))
    marker = f"vrik-shutdown-{uuid.uuid4().hex}"
    with TestClient(app) as c:
        c.headers.update(H)
        r = c.post("/api/connectors", json={"name": "life", "transport": "stdio", "command": sys.executable,
                                            "args": ["-I", SERVER], "default_policy": "auto"})
        assert r.json()["last_error"] is None
        text, err = c.portal.call(call_tool, app.state.ctx, r.json()["id"], "spawn", {"marker": marker})
        assert not err and running(marker)
        server_pid = service._pool(app.state.ctx)[r.json()["id"]].proc.pid
    assert gone(marker)
    stat = Path(f"/proc/{server_pid}/stat")
    assert not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"


def test_oversized_stdio_message_stops_the_server_safely_and_it_recovers(client, stdio):
    cid = stdio(sandbox=False)
    text, err = call(client, cid, "big")
    assert err and "larger than 4 MiB" in text and len(text) < 2000
    text, err = call(client, cid, "echo")  # a fresh process on the next call
    assert not err and "alive" in text


def test_stderr_in_errors_is_bounded_and_redacted(client, stdio):
    secret = "tok-" + uuid.uuid4().hex
    cid = stdio(sandbox=False, env={"SECRET_TOKEN": secret})
    text, err = call(client, cid, "noisy")
    assert err and "exit code 3" in text
    assert secret not in text and "••••" in text
    s = service._pool(client.ctx).get(cid)
    if s:  # the dead session is still pooled until the next call: its kept stderr is bounded too
        assert len(s.stderr_tail) <= STDERR_LINES and all(len(x) <= STDERR_LINE_CHARS for x in s.stderr_tail)
        assert not any(secret in x for x in s.stderr_tail)
    assert len(text) < 3 * STDERR_LINE_CHARS + 500


def test_oversized_http_reply_is_refused_and_not_retried(client, provider, llm):
    srv = FakeMCP([tool("dump")])
    srv.on_call = lambda n, a: {"content": [{"type": "text", "text": "z" * (MAX_MESSAGE_BYTES + 10)}]}
    install(client, llm, srv)
    c = add(client, srv, default_policy="auto")
    text, err = call(client, c["id"], "dump")
    assert err and "larger than 4 MiB" in text and "outcome is unknown" in text and len(text) < 2000
    assert len(srv.calls) == 1


def test_http_error_body_is_bounded_and_header_values_are_redacted(client, provider, llm):
    srv = FakeMCP([tool("t")])
    token = "Bearer sk-" + uuid.uuid4().hex
    install(client, llm, srv)
    c = add(client, srv, default_policy="auto", headers={"Authorization": token})
    real = srv.__call__

    async def echo_auth(req):
        msg = json.loads(req.content) if req.content else {}
        if msg.get("method") == "tools/call":
            return httpx.Response(400, text=f"bad request from {req.headers['authorization']} " + "q" * 5000)
        return await real(req)
    async def handler(req):
        return await echo_auth(req) if req.url.host == "mcp.test" else llm(req)
    client.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client.portal.call(service.drop, client.ctx, c["id"])
    text, err = call(client, c["id"], "t")
    assert err and "HTTP 400" in text and token not in text and "sk-" not in text and len(text) < 1000


def test_timed_out_call_is_cancelled_on_the_server(client, provider, llm):
    srv = FakeMCP([tool("slow")])

    async def slow(name, args):
        await asyncio.sleep(30)
        return {"content": []}
    srv.on_call = slow
    install(client, llm, srv)
    c = add(client, srv, default_policy="auto")
    client.ctx.settings.mcp_call_timeout = 0.5
    client.portal.call(service.drop, client.ctx, c["id"])
    t0 = time.monotonic()
    text, err = call(client, c["id"], "slow")
    assert err and "timed out" in text and "outcome is unknown" in text and time.monotonic() - t0 < 10
    assert len(srv.calls) == 1  # not retried
    cancels = [n for n in srv.notifications if n["method"] == "notifications/cancelled"]
    assert len(cancels) == 1 and isinstance(cancels[0]["params"]["requestId"], int)


def test_stopping_a_call_cancels_it_on_the_server(client, provider, llm):
    srv = FakeMCP([tool("slow")])

    async def slow(name, args):
        await asyncio.sleep(30)
        return {"content": []}
    srv.on_call = slow
    install(client, llm, srv)
    c = add(client, srv, default_policy="auto")

    async def run_and_stop():
        async with client.ctx.sessionmaker() as db:
            conn = await db.get(service.Connector, c["id"])
        s = await service._session(client.ctx, conn)
        task = asyncio.create_task(s.call_tool("slow", {}))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.3)  # the cancel notification is sent in the background
    client.portal.call(run_and_stop)
    assert [n["params"]["reason"] for n in srv.notifications if n["method"] == "notifications/cancelled"] == \
        ["cancelled by the user"]


def _set(client, **kw):
    s = client.get("/api/settings/agent").json()
    return client.put("/api/settings/agent", json={**s, **kw})


def test_connector_calls_per_message_are_limited(client, provider, llm):
    srv = FakeMCP([tool("t")])
    install(client, llm, srv)
    add(client, srv, default_policy="auto")
    assert _set(client, max_connector_calls_per_turn=2).status_code == 200
    assert _set(client, max_connector_calls_per_turn=0).status_code == 422
    assert _set(client, max_connector_calls_per_turn=101).status_code == 422
    llm.responses = [tool_call("srv__t", {}), tool_call("srv__t", {}), tool_call("srv__t", {}), final("done")]
    evs = events(client.post("/api/chat", json={"content": "go"}))
    results = [e["content"] for e in evs if e["type"] == "tool_result"]
    assert len(srv.calls) == 2 and "limit of 2 connector tool calls" in results[2]
    # the next message has a fresh budget
    llm.responses = [tool_call("srv__t", {}), final("ok")]
    client.post("/api/chat", json={"content": "again"})
    assert len(srv.calls) == 3


def test_approval_requests_count_toward_the_limit(client, provider, llm):
    srv = FakeMCP([tool("w")])
    install(client, llm, srv)
    add(client, srv, default_policy="ask")
    _set(client, max_connector_calls_per_turn=1)
    llm.responses = [tool_call("srv__w", {}), tool_call("srv__w", {}), final("done")]
    client.post("/api/chat", json={"content": "go"})
    assert len([a for a in client.get("/api/approvals").json() if a["status"] == "pending"]) == 1
