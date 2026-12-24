# connectors module

Tools from MCP (Model Context Protocol) servers: remote servers over Streamable HTTP, or local programs over stdio
(for example `npx -y @modelcontextprotocol/server-filesystem /some/folder`).

| | |
|---|---|
| **Owns** | `connectors` table, `/api/connectors*` |
| **Code** | `mcp.py` (JSON-RPC client: HTTP + stdio transports, result flattening), `service.py` (session pool, tool naming, policies; the public API: `available_tools`, `find_tool`, `call_tool`, `refresh`), `router.py` (admin API) |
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
Running a stdio connector runs that command on this machine as Autobot's user: only add servers you trust.
