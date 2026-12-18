import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

TOKEN = "test-admin-token"
H = {"Authorization": f"Bearer {TOKEN}"}


def sse(*events: dict, raw: bool = False) -> bytes:
    return "".join(f"data: {e if raw else json.dumps(e)}\n\n" for e in events).encode()


class FakeLLM:
    """Records requests; replies from a queue of canned SSE bodies keyed by call order."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.responses: list[bytes] = []
        self.status = 200

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if req.url.path.endswith("/models") or req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "m-b"}, {"id": "m-a"}]})
        body = self.responses.pop(0) if self.responses else sse({"choices": [{"delta": {"content": "ok"}}]})
        return httpx.Response(self.status, content=body, headers={"content-type": "text/event-stream"})

    def last_json(self) -> dict:
        return json.loads(self.requests[-1].content)


@pytest.fixture
def llm():
    return FakeLLM()


@pytest.fixture
def client(tmp_path, llm):
    app = create_app(Settings(data_dir=tmp_path, admin_token=TOKEN, cors_origins=[]))
    with TestClient(app) as c:
        app.state.ctx.http = httpx.AsyncClient(transport=httpx.MockTransport(llm))
        c.headers.update(H)
        c.ctx = app.state.ctx
        yield c


@pytest.fixture
def provider(client):
    r = client.post("/api/providers", json={"name": "local", "kind": "ollama", "default_model": "llama",
                                            "base_url": "http://llm.test/v1"})
    assert r.status_code == 201
    return r.json()
