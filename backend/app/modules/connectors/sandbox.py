"""Isolation for local (stdio) MCP servers.

A stdio server runs as Vrik's own OS user, so without isolation it can read everything Vrik can: the
encryption key and admin token in the data directory, `.env` files, and (through /proc/<pid>/environ) secrets
passed to Vrik as environment variables. Changing the working directory alone does not stop any of that.

On Linux the server is started inside bubblewrap (`bwrap`) with:
- its own mount namespace: the data directory is replaced by an empty tmpfs, `.env` files by /dev/null, and the
  Vrik install directory is read-only (so a server cannot plant code that Vrik would later run);
- its own PID namespace and /proc: Vrik's process and its environment are not visible;
- a private working directory outside the Vrik tree; it dies with Vrik.

If bubblewrap is missing or sandboxing is turned off (VRIK_MCP_SANDBOX=false), local servers are refused, or
run unsandboxed when explicitly turned off. Still not isolated, by design: the rest of the user's files (the home
directory is readable and writable) and the network. See README.md."""
from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

# backend/app/modules/connectors/sandbox.py -> the Vrik checkout (holds backend/ and frontend/)
INSTALL_DIR = Path(__file__).resolve().parents[4]
BACKEND_DIR = Path(__file__).resolve().parents[3]

INSTALL_HINT = ("Local connectors run inside a bubblewrap sandbox so they cannot read Vrik's secrets, but "
                "`bwrap` was not found. Install it (Ubuntu/Debian: sudo apt install bubblewrap), or set "
                "VRIK_MCP_SANDBOX=false to run local connectors without isolation (not recommended).")


class SandboxError(Exception):
    pass


@dataclass
class SandboxPolicy:
    enabled: bool
    workdir: Path
    hidden_dirs: list[Path] = field(default_factory=list)  # replaced by an empty tmpfs
    hidden_files: list[Path] = field(default_factory=list)  # replaced by /dev/null
    readonly_dirs: list[Path] = field(default_factory=list)


def workdir_for(name: str) -> Path:
    """A private working directory per connector, outside the Vrik tree and the data directory."""
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    base, legacy = cache / "vrik" / "mcp", cache / "autobot" / "mcp"  # "autobot": the project's old name
    if legacy.is_dir() and not base.exists():  # keep files local servers stored there (e.g. a memory server)
        base.parent.mkdir(parents=True, exist_ok=True)
        legacy.rename(base)
    return base / (re.sub(r"[^a-z0-9_-]", "_", name.lower()) or "connector")


def policy_for(settings, connector_name: str) -> SandboxPolicy:
    data_dir = Path(settings.data_dir).resolve()
    env_files = {INSTALL_DIR / ".env", BACKEND_DIR / ".env", Path.cwd().resolve() / ".env"}
    return SandboxPolicy(
        enabled=bool(getattr(settings, "mcp_sandbox", True)),
        workdir=workdir_for(connector_name),
        hidden_dirs=[data_dir],
        hidden_files=sorted(p for p in env_files if p.is_file()),
        readonly_dirs=[INSTALL_DIR],
    )


def prepare_workdir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.getuid():
        raise SandboxError(f"unsafe connector working directory: {path}")


def wrap(policy: SandboxPolicy, argv: list[str]) -> list[str]:
    """The argv that starts `argv` under the policy. Unsandboxed only when the policy says so."""
    if not policy.enabled:
        return argv
    if not sys.platform.startswith("linux"):
        raise SandboxError("Local connectors can only be sandboxed on Linux. Set VRIK_MCP_SANDBOX=false to run "
                           "them without isolation (not recommended).")
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise SandboxError(INSTALL_HINT)
    cmd = [bwrap, "--die-with-parent", "--new-session", "--unshare-pid", "--unshare-ipc",
           "--bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    for d in policy.readonly_dirs:
        if d.is_dir():
            cmd += ["--ro-bind", str(d), str(d)]
    for d in policy.hidden_dirs:  # after the read-only binds, so they cover anything inside them
        if d.is_dir():
            cmd += ["--tmpfs", str(d), "--remount-ro", str(d)]
    for f in policy.hidden_files:
        cmd += ["--ro-bind", "/dev/null", str(f)]
    cmd += ["--chdir", str(policy.workdir), "--"]
    return cmd + argv
