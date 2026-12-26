"""The project was renamed from Autobot to Vrik: existing installations keep their data, settings and files."""
import sqlite3

from fastapi.testclient import TestClient

from app.kernel.config import Settings, migrate_db_file
from app.main import create_app
from app.modules.connectors.sandbox import workdir_for
from testing import H, TOKEN


def test_old_database_file_is_renamed_once_and_never_overwrites(tmp_path):
    old = tmp_path / "autobot.db"
    sqlite3.connect(old).execute("CREATE TABLE t (x)").connection.commit()
    (tmp_path / "autobot.db-wal").write_bytes(b"wal")
    assert migrate_db_file(tmp_path) is True
    assert not old.exists() and (tmp_path / "vrik.db").exists() and (tmp_path / "vrik.db-wal").read_bytes() == b"wal"
    old.write_bytes(b"stale")  # an old file appearing later must not replace the live database
    assert migrate_db_file(tmp_path) is False and (tmp_path / "vrik.db").read_bytes() != b"stale"


def test_existing_installation_keeps_its_data(tmp_path, llm):
    app = create_app(Settings(data_dir=tmp_path, admin_token=TOKEN, cors_origins=[]))
    with TestClient(app) as c:
        c.headers.update(H)
        assert c.post("/api/providers", json={"name": "keep", "kind": "ollama", "default_model": "m",
                                              "base_url": "http://llm.test/v1"}).status_code == 201
        s = c.get("/api/settings/agent").json()
        c.put("/api/settings/agent", json={**s, "system_prompt": "You are Autobot. Autobots roll out. Ask Autobot."})
    (tmp_path / "vrik.db").rename(tmp_path / "autobot.db")  # what an install from before the rename looks like
    app = create_app(Settings(data_dir=tmp_path, admin_token=TOKEN, cors_origins=[]))
    with TestClient(app) as c:
        c.headers.update(H)
        assert [p["name"] for p in c.get("/api/providers").json()] == ["keep"]
        assert c.get("/api/settings/agent").json()["system_prompt"] == "You are Vrik. Autobots roll out. Ask Vrik."
    assert (tmp_path / "vrik.db").exists() and not (tmp_path / "autobot.db").exists()


def test_new_install_uses_the_new_name_in_the_default_prompt(client):
    assert client.get("/api/settings/agent").json()["system_prompt"].startswith("You are Vrik")


def test_old_environment_variable_names_still_work(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOBOT_MAX_AGENT_STEPS", "5")
    monkeypatch.setenv("AUTOBOT_PUBLIC_URL", "https://old.example")
    monkeypatch.setenv("VRIK_PUBLIC_URL", "https://new.example")  # the new name wins
    s = Settings(data_dir=tmp_path)
    assert s.max_agent_steps == 5 and s.public_url == "https://new.example"


def test_old_secret_key_variable_still_decrypts(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    from app.kernel.security import Vault
    key = Fernet.generate_key().decode()
    monkeypatch.delenv("VRIK_SECRET_KEY", raising=False)
    monkeypatch.setenv("AUTOBOT_SECRET_KEY", key)
    token = Vault.from_settings(Settings(data_dir=tmp_path)).encrypt("x")
    monkeypatch.delenv("AUTOBOT_SECRET_KEY")
    monkeypatch.setenv("VRIK_SECRET_KEY", key)
    assert Vault.from_settings(Settings(data_dir=tmp_path)).decrypt(token) == "x"


def test_connector_cache_folder_moves_with_its_files(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    old = tmp_path / "autobot" / "mcp" / "memory"
    old.mkdir(parents=True)
    (old / "memory.json").write_text("{}")
    new = workdir_for("memory")
    assert new == tmp_path / "vrik" / "mcp" / "memory" and (new / "memory.json").read_text() == "{}"
    assert not (tmp_path / "autobot" / "mcp").exists()
