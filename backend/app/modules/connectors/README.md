# connectors module

Tools from MCP (Model Context Protocol) servers: remote servers over Streamable HTTP, or local programs over stdio
(for example `npx -y @modelcontextprotocol/server-filesystem /some/folder`).

| | |
|---|---|
| **Owns** | `connectors` table, `/api/connectors*` |
| **Code** | `mcp.py` (JSON-RPC client: HTTP + stdio transports, result flattening), `sandbox.py` (bubblewrap isolation for stdio servers), `service.py` (session pool, tool naming, policies; the public API: `available_tools`, `find_tool`, `call_tool`, `refresh`), `router.py` (admin API) |
| **Depends on** | kernel only |
| **Used by** | chat (offers the tools to the model), approvals (runs a tool once the user approves it) |
| **Packages** | none beyond the kernel (`httpx`); stdio servers bring their own runtime (Node.js for `npx`, uv for `uvx`) |
| **Tests** | `tests/` (a real stdio fake server, a mocked Streamable HTTP server) |
| **Frontend** | `frontend/src/app/modules/connectors` (Settings → Connectors) |

The model sees each tool as `<connector>__<tool>`. Every tool has a policy: **auto** (runs when the model calls it),
**ask** (the default: the call becomes an approval request and only runs when the user approves it) or **off**
(hidden from the model). Tool output reaches the model wrapped in `<untrusted_tool>`.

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
