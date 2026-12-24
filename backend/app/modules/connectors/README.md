# connectors module

Tools from MCP (Model Context Protocol) servers: remote servers over Streamable HTTP, or local programs over stdio
(for example `npx -y @modelcontextprotocol/server-filesystem /some/folder`).

| | |
|---|---|
| **Owns** | `connectors` table, `/api/connectors*` |
| **Code** | `mcp.py` (JSON-RPC client: HTTP + stdio transports, result flattening), `sandbox.py` (bubblewrap isolation for stdio servers), `metadata.py` (sanitising tool names, descriptions and schemas; definition hashes), `validation.py` (bounded argument checks against a tool's input schema), `service.py` (session pool, tool naming, policies; the public API: `available_tools`, `find_tool`, `execute`, `call_tool`, `recheck_approval`, `refresh`), `router.py` (admin API) |
| **Depends on** | kernel only |
| **Used by** | chat (offers the tools to the model), approvals (runs a tool once the user approves it) |
| **Packages** | none beyond the kernel (`httpx`); stdio servers bring their own runtime (Node.js for `npx`, uv for `uvx`) |
| **Tests** | `tests/` (a real stdio fake server, a mocked Streamable HTTP server) |
| **Frontend** | `frontend/src/app/modules/connectors` (Settings → Connectors) |

The model sees each tool as `<connector>__<tool>`. Every tool has a policy: **auto** (runs when the model calls it),
**ask** (the default: the call becomes an approval request and only runs when the user approves it) or **off**
(hidden from the model). Tool output reaches the model wrapped in `<untrusted_tool>`.

**Names.** Connector names: `^[a-z0-9][a-z0-9_-]{0,29}$`, no `__`, no trailing `_`. A tool name that is not
provider-safe gets a sanitised name plus an 8-character hash. A model-facing name that two tools would share is
blocked for all of them; blocked tools are listed on the connector (`blocked`) and never offered or run.

**Metadata is data.** Descriptions, titles and schema text are length-limited, stripped of control/zero-width/bidi
characters and wrapped in `<untrusted_tool_description>`. Oversized or too deeply nested schemas block the tool. When
a tool's definition changes on refresh it is marked `needs_review`, and an "auto" tool falls back to "ask"
(`auto_revoked`) until the policy is saved again.

**Running a tool** (`execute`). Arguments are validated against the input schema first (`validation.py`). `pattern`
uses `safe_regex.py`, a linear-time ECMA-262 matcher; a schema with a pattern or keyword it cannot check blocks the
tool. `execute` validates again before every send. Errors are classified: never sent (retried once on a fresh session), answered by the server, or
uncertain (never retried; reported as "outcome unknown"). Calls carry `_meta["io.vrik/idempotency-key"]`.
Approved calls are re-checked first (`recheck_approval`: switches, connector uid and `config_version`, tool still
present, not blocked, not off, definition hash, arguments); a mismatch means the request is `invalidated`.

**Limits.** One reply: 4 MiB (HTTP body, SSE stream or stdio line). Timeouts: `AUTOBOT_MCP_INIT_TIMEOUT` (60 s) and
`AUTOBOT_MCP_CALL_TIMEOUT` (120 s); a timed-out or stopped call sends `notifications/cancelled`. Error text keeps at
most 300 bytes of an HTTP error body and the last 20 × 300-char stderr lines, with header and env values redacted.
Per message, chat offers at most `max_connector_tools` tools (default 40) and runs at most
`max_connector_calls_per_turn` calls (default 20); both are agent settings.

**Process lifecycle.** A stdio server leads its own process group. Closing it closes stdin, waits, then sends SIGTERM
and finally SIGKILL to that group (never to Autobot's own), so processes it started stop too. Inside the sandbox the
PID namespace also ends with the server, which catches processes that left the group.

Headers and environment variables are encrypted at rest and never returned by the API (only their names). A stdio
server inherits only `PATH`, `HOME`, locale and similar basics from Autobot, plus the variables set on the connector.

**Sandbox (Linux, bubblewrap).** Every stdio server starts inside `bwrap` with its own mount and PID namespaces:
Autobot's data directory (`secret.key`, `admin_token`, the database) is replaced by an empty read-only tmpfs, `.env`
files by `/dev/null`, the Autobot install directory is read-only, `/proc` only shows the sandbox's own processes (so
secrets in Autobot's environment cannot be read from `/proc/<pid>/environ`), and the working directory is a private
`~/.cache/autobot/mcp/<name>`. Without `bwrap` local connectors refuse to start; `AUTOBOT_MCP_SANDBOX=false` runs
them unsandboxed (only for trusted servers on systems without bubblewrap).

**Not isolated (by design, so servers stay useful):** the rest of the user's files (the home directory, including
for example `~/.ssh`, is readable and writable), the network, and CPU/memory use. Only add servers you trust.
