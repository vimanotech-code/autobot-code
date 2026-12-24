# Change log

Every update to Autobot / Vrik, newest first: what changed, why, which files, how it was tested, and its commit.
Add an entry with every change. `git log -p CHANGELOG.md` shows how this log itself evolved.

---

## 2026-12-24 · Security fix C1: local MCP servers can no longer read Autobot's secrets
**Status:** committed on branch `security/c1-mcp-sandbox` (hash: `git log -1 -- CHANGELOG.md`).

**Problem.** A local (stdio) MCP server started in `backend/` as Autobot's own user, so it could read
`data/secret.key` (and with it decrypt every stored API key and token), `data/admin_token`, the database and `.env`.
It could also read secrets passed to Autobot as environment variables from `/proc/<pid>/environ`.

**Fix.** Local servers now start inside a bubblewrap (`bwrap`) sandbox:
- data directory hidden (empty read-only tmpfs), `.env` files replaced by `/dev/null`;
- the Autobot install directory is read-only (a server cannot plant code Autobot would run later);
- own PID namespace and `/proc` (Autobot's process and environment are invisible);
- private working directory `~/.cache/autobot/mcp/<name>`, never `backend/`; the sandbox dies with Autobot.
- No `bwrap` → local connectors refuse to start. `AUTOBOT_MCP_SANDBOX=false` runs them unsandboxed (opt-out).

**Files.** `backend/app/modules/connectors/sandbox.py` (new), `mcp.py`, `service.py`, `backend/app/kernel/config.py`
(`mcp_sandbox` setting), tests `test_sandbox.py` + `probe_mcp_server.py` (new), `test_connectors.py` (fixture moved
the server's note file out of the app's data directory, which the sandbox now hides), connectors `README.md`,
`FEATURES.md`, `SETUP.md`.

**Tests.** Backend 89 passed (8 new sandbox tests); architecture checks 4 passed; frontend module check ok. The
sandbox tests start a real server and ask it what it can see; with the sandbox switched off they fail (verified),
so they test the protection itself. Live: `@modelcontextprotocol/server-memory` via `npx` works inside the sandbox.

**Still open.** The user's home directory, network and CPU/memory are not restricted; Linux only; needs a restart of
a running Autobot to take effect.

---

## 2026-12-24 · MCP security review (no code changes)
Read-only architecture and security review of the MCP connectors for Vrik. Findings: C1 secret exposure (fixed
above), C2 tool-name collisions, C3 double execution of tools, C4 unwrapped tool descriptions, H1–H5; plus a design
for agent-specific connectors and a phased roadmap (P0–P4). Fixes are done one step at a time, each after approval.

---

## 2026-12-24 · MCP tool connectors · commit `c375494`
New `connectors` module: MCP servers over Streamable HTTP or local stdio; tools offered to the model as
`<connector>__<tool>`; per-tool policy (run automatically / ask me first / off); "ask" tools go through approvals
(web, Telegram, `/approve`); tool output wrapped as untrusted; headers and env encrypted. Frontend: Settings →
Connectors page with presets, shared approval card for email and tool requests, Assistant switch.
Tests: 81 backend passed; frontend build ok; live-tested with the MCP memory server.

---

## 2026-12-24 · Start script port message · commit `8180a3c`
`start.sh` printed "Port 8000 is busy" on every run after the default port moved to 8181; the message, the comment,
`SETUP.md` and `README.md` now say 8181.

---

## Earlier (from git history)
- 2026-12-23 `b9c31ea` Web search engine settings
- 2026-12-23 `0500154` Voice chat
- 2026-12-22 `f24674e` SETUP.md with required tools and run sequence
- 2026-12-18 `03f5af6` Sending email after approval through Telegram
- `f1d1635` First commit
