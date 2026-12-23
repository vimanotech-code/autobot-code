"""Shared fixtures. Each module keeps its own tests in app/modules/<name>/tests/."""
import httpx
import pytest
from fastapi.testclient import TestClient

from app.kernel.config import Settings
from app.main import create_app
from app.modules.mail.models import MailAccount
from testing import FakeLLM, FakeMail, H, TOKEN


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


@pytest.fixture
def mail(client, monkeypatch):
    """A connected fake mailbox. Patched where the clients are used: reading (chat tools) and sending (approvals)."""
    fake = FakeMail()
    for target in ("app.modules.chat.tools.mail_client", "app.modules.approvals.service.mail_client"):
        monkeypatch.setattr(target, lambda ctx, acc: fake)

    async def add():
        async with client.ctx.sessionmaker() as db:
            db.add(MailAccount(kind="gmail", email="me@x.com", tokens_enc=client.ctx.vault.encrypt_json({})))
            await db.commit()
    client.portal.call(add)
    return fake
