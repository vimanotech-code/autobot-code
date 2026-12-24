"""C1: a local (stdio) MCP server must not be able to read Autobot's secrets.

These tests start a real server process and ask it what it can see, so they check the protection itself rather
than the configured paths. They need a working bubblewrap and are skipped (with the reason) where it is missing."""
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from app.kernel.config import Settings
from app.modules.connectors import sandbox
from app.modules.connectors.service import call_tool

PROBE = str(Path(__file__).with_name("probe_mcp_server.py"))


def _bwrap_works() -> bool:
    exe = shutil.which("bwrap")
    if not exe:
        return False
    return subprocess.run([exe, "--bind", "/", "/", "--unshare-pid", "--proc", "/proc", "true"],
                          capture_output=True).returncode == 0


needs_bwrap = pytest.mark.skipif(not _bwrap_works(), reason="bubblewrap is not installed or cannot create namespaces "
                                                            "here: filesystem isolation is NOT verified")


@pytest.fixture
def probe(client, tmp_path, monkeypatch):
    """A connected probe connector. The app's data dir is tmp_path and holds a real secret.key + admin_token."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path.parent / f"cache-{uuid.uuid4().hex}"))
    (tmp_path / "admin_token").write_text("probe-admin-token-" + uuid.uuid4().hex)  # like a generated token
    assert (tmp_path / "secret.key").is_file()  # written by the app at startup
    r = client.post("/api/connectors", json={"name": "probe", "transport": "stdio", "command": sys.executable,
                                             "args": ["-I", PROBE], "default_policy": "auto"})
    assert r.json()["last_error"] is None, r.json()["last_error"]

    def ask(tool, **args):
        text, is_error = client.portal.call(call_tool, client.ctx, r.json()["id"], tool, args)
        assert not is_error, text
        return text
    return ask


@needs_bwrap
def test_working_directory_is_private_not_the_backend(probe, client):
    cwd = Path(probe("cwd")).resolve()
    assert cwd != sandbox.BACKEND_DIR and sandbox.INSTALL_DIR not in cwd.parents and cwd != sandbox.INSTALL_DIR
    assert Path(client.ctx.settings.data_dir).resolve() not in [cwd, *cwd.parents]


@needs_bwrap
def test_cannot_read_secret_key_admin_token_or_database(probe, client):
    data = Path(client.ctx.settings.data_dir).resolve()
    for name in ("secret.key", "admin_token", "autobot.db"):
        real = (data / name).read_bytes().decode(errors="replace")
        assert real  # the file exists and is readable by Autobot itself
        seen = probe("read", path=str(data / name))
        assert seen.startswith("DENIED:"), f"{name} is readable from the connector"
        assert real[:40] not in seen
        # Not reachable through relative paths from the working directory either.
        assert probe("read", path=f"../../../../../../../../..{data}/{name}").startswith("DENIED:")


@needs_bwrap
def test_cannot_write_into_the_autobot_install(probe):
    target = sandbox.INSTALL_DIR / f".planted-{uuid.uuid4().hex}"
    try:
        assert probe("write", path=str(target)).startswith("DENIED:")
        assert not target.exists()
    finally:
        target.unlink(missing_ok=True)


@needs_bwrap
def test_secrets_not_in_environment_nor_readable_from_other_processes(probe, monkeypatch):
    marker = "autobot-secret-" + uuid.uuid4().hex
    monkeypatch.setenv("AUTOBOT_SECRET_KEY", marker)
    monkeypatch.setenv("AUTOBOT_ADMIN_TOKEN", marker)
    # A stand-in for the Autobot process started with secrets in its environment (putenv alone does not change
    # /proc/<pid>/environ, so a separate process is needed to make this check meaningful).
    decoy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             env={"PATH": "/usr/bin:/bin", "AUTOBOT_SECRET_KEY": marker})
    try:
        # Control: without the sandbox, a process of the same user DOES see the secret.
        hits = 0
        for f in Path("/proc").glob("[0-9]*/environ"):
            try:
                hits += marker.encode() in f.read_bytes()
            except OSError:
                pass
        assert hits >= 1
        names = probe("env_names")
        assert "AUTOBOT_SECRET_KEY" not in names and "AUTOBOT_ADMIN_TOKEN" not in names
        assert probe("scan", marker=marker) == "HITS:0"
    finally:
        decoy.kill()
        decoy.wait()


@needs_bwrap
def test_env_files_are_hidden(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("AUTOBOT_SECRET_KEY=x\n")
    monkeypatch.chdir(tmp_path)  # Settings reads .env from the working directory
    policy = sandbox.policy_for(Settings(data_dir=tmp_path / "data"), "t")
    assert env_file.resolve() in policy.hidden_files
    policy.workdir = tmp_path / "work"
    sandbox.prepare_workdir(policy.workdir)
    out = subprocess.run(sandbox.wrap(policy, [sys.executable, "-I", "-c", f"print(open({str(env_file)!r}).read())"]),
                         capture_output=True, text=True)
    assert "AUTOBOT_SECRET_KEY" not in out.stdout


def test_default_data_dir_is_the_hidden_one(monkeypatch):
    """start.sh runs from backend/, so the production data dir backend/data must be the one that is hidden."""
    monkeypatch.chdir(sandbox.BACKEND_DIR)
    policy = sandbox.policy_for(Settings(), "x")
    assert sandbox.BACKEND_DIR / "data" in policy.hidden_dirs and sandbox.INSTALL_DIR in policy.readonly_dirs


def test_refuses_to_run_unsandboxed_without_bubblewrap(client, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    real_which = shutil.which
    monkeypatch.setattr(sandbox.shutil, "which", lambda c, *a, **k: None if c == "bwrap" else real_which(c, *a, **k))
    r = client.post("/api/connectors", json={"name": "nobwrap", "transport": "stdio", "command": sys.executable,
                                             "args": ["-I", PROBE]}).json()
    assert "bubblewrap" in r["last_error"] and r["tools"] == []


def test_explicit_opt_out_still_uses_a_private_working_directory(client, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    client.ctx.settings.mcp_sandbox = False
    r = client.post("/api/connectors", json={"name": "plain", "transport": "stdio", "command": sys.executable,
                                             "args": ["-I", PROBE], "default_policy": "auto"}).json()
    assert r["last_error"] is None
    text, _ = client.portal.call(call_tool, client.ctx, r["id"], "cwd", {})
    assert Path(text).resolve() == (tmp_path / "cache" / "autobot" / "mcp" / "plain").resolve()
