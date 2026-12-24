# Autobot - feature log

Every feature of the project, grouped by the module that owns it (see each module's `README.md`).
Status: **Done** = implemented and covered by an automated test or a build check. **Done (not live-tested)** =
implemented, but only verified against fakes/mocks or by compiling; it has not been run against the real service
or hardware. Add a row here whenever you add a feature.

## Platform (kernel)

| Feature | Status | Notes |
|---|---|---|
| Single admin token login | Done | Generated on first start into `backend/data/admin_token`, or `AUTOBOT_ADMIN_TOKEN`. Constant-time compare on every `/api` route. |
| Encryption at rest | Done | API keys and OAuth tokens are Fernet-encrypted in SQLite; key in `data/secret.key` (mode 0600) or `AUTOBOT_SECRET_KEY`. Secrets are never returned by the API. |
| Settings via environment | Done | `AUTOBOT_*` variables / `.env` (public URL, data dir, poll interval, max agent steps, history size, CORS). |
| SQLite storage | Done | Tables created on startup; one file under `data/`. |
| In-process event bus | Done | Modules announce events (e.g. `approval.requested`) instead of importing each other. |
| Single-process run | Done | `./start.sh`: FastAPI serves the API and the built Angular app; free-port fallback from 8000. |
| Dev mode with hot reload | Done | `./dev.sh`: API on :8000, Angular dev server on :4200 with proxy. |
| Health endpoint | Done | `GET /api/health`. |
| Module boundary checks | Done | Backend `tests/test_architecture.py` and frontend `npm run check:modules` fail the build if a module imports one it may not. |

## llm - LLM providers

| Feature | Status | Notes |
|---|---|---|
| Multiple providers at once | Done | OpenAI, Anthropic Claude, Google Gemini, xAI Grok, OpenRouter, local Ollama, any OpenAI-compatible server. |
| Streaming replies with tool calling | Done | Three wire formats (OpenAI-compatible, Anthropic Messages, Gemini); tested against recorded-shape fakes. |
| Live model lists | Done | Per provider, from the provider's own API; any model id can also be typed. No model ids are hard-coded. |
| Add / edit / delete / enable / disable providers | Done | Settings → LLM providers. |
| Test connection | Done | One-click check that lists the available models. |
| Probe models before saving | Done | The add/edit form fetches models from unsaved settings (reuses the stored key when editing). |
| Refresh all models | Done | Fetches every enabled provider at once; one failure does not break the rest; flags a default model that is not in the live list. |
| Helpful "model not found" errors | Done | The error lists the models the provider does have. |

## chat - Conversations and the agent

| Feature | Status | Notes |
|---|---|---|
| Web chat with live streaming | Done | Server-Sent Events; Stop button cancels and keeps what was generated. |
| Markdown answers, sanitised | Done | Rendered with `marked` + DOMPurify; copy button on messages and code blocks. |
| Conversation history | Done | Stored in SQLite; last 40 messages are sent to the model. |
| Sidebar: search, rename, delete, grouped by date | Done | Channel badge shows chats that came from Telegram/WhatsApp. |
| Per-chat provider and model picker | Done | Choice is remembered per browser and per conversation. |
| Starter suggestions | Done | Shown on an empty chat. |
| Agent tool loop | Done | Bounded by `AUTOBOT_MAX_AGENT_STEPS`; tool calls are shown inline and are expandable. |
| Mail tools: list, read, send-request | Done | `mail_list`, `mail_read`, `mail_send` (send only creates an approval request). |
| Prompt-injection hardening | Done | Email text is wrapped in `<untrusted_email>` (closing-tag spoofing neutralised) with standing instructions not to obey it. |
| Assistant settings | Done | System prompt, default provider/model, temperature, max tokens, mail tools on/off, new-mail notification options. Settings → Assistant. |
| Theme: light / dark / system | Done | Cycle button in the sidebar. |
| Responsive layout | Done | Collapsible sidebar on small screens. |

## chat - Web search and browsing (Playwright)

| Feature | Status | Notes |
|---|---|---|
| Per-chat Web switch | Done | 🌐 Web button in the chat box, off by default; browsing tools are offered to the LLM only in chats that turn it on. Telegram/WhatsApp: `/web on`, `/web off`. Master switch in Settings → Assistant. |
| `web_search` tool | Done | The selected LLM (local Ollama or any provider) searches Bing (DuckDuckGo as fallback) in a real Chrome, reads the top pages and answers with source links. Live-tested against Bing and real sites. |
| `web_open` / `web_action` tools | Done | Open a page, then click, type, press Enter, scroll or go back, one step at a time, using numbered elements from the page. Live-tested on docs.python.org. |
| Live browser view in the chat | Done | Address bar, Live/Done badge, latest screenshot (click to enlarge), step list with result links. Live views are not kept after a reload; the tool result text is. |
| Guide instead of act on sensitive steps | Done | Logins, passwords, card fields, payments, purchases, deleting and form submissions are refused by the browser; the element is highlighted and the model is told to guide you through it. |
| Public web only | Done | Never opens localhost, LAN/cloud-metadata addresses or files; checked again after redirects. |
| Untrusted page text | Done | Page text reaches the model wrapped in `<untrusted_web>` with rules not to obey it. |
| Search engine settings | Done | Settings → Web search: Bing, DuckDuckGo, Google, Startpage, Yahoo or a custom `https://…{q}` URL; fallback to the other engines when one returns nothing; SafeSearch (strict/moderate/off); language/region; pages to read (0-5); show the browser window. Live-tested with every built-in engine. |
| Test search button | Done | Runs a real search with the form's settings (saved or not) and lists the results, timing and any engine that failed. |
| One browser per chat | Done | Kept between steps, closed after 5 idle minutes; at most 3 at once. `AUTOBOT_BROWSER_HEADED` and `AUTOBOT_WEB_SEARCH_PAGES` only set the defaults for Settings → Web search. |

## voice - Voice agent (frontend only)

| Feature | Status | Notes |
|---|---|---|
| Microphone button in the chat box | Done (not live-tested) | Click to start a hands-free voice loop. Built and compiled; not yet exercised with a real microphone. |
| Speech to text | Done (not live-tested) | Browser speech recognition; live transcript appears in the message box; auto-sends when you pause. Chrome, Edge, Safari. |
| Spoken answers | Done (not live-tested) | Browser speech synthesis reads the reply; code blocks and links are replaced by short spoken stand-ins. |
| Continuous conversation | Done (not live-tested) | Listen → send → speak → listen again; stops after 3 silent rounds or when the mic is clicked. |
| Clear errors | Done (not live-tested) | Blocked microphone, no microphone, offline, unsupported browser. The mic button is hidden where recognition is unsupported (e.g. Firefox). |
| No voice approvals | Done | Sending email still needs a click on the approval card; voice cannot approve. |

## mail - Mailboxes

| Feature | Status | Notes |
|---|---|---|
| Connect Gmail | Done (not live-tested) | Google OAuth (web client), scopes `gmail.readonly` + `gmail.send`; tested against fakes. |
| Connect Outlook / Microsoft 365 | Done (not live-tested) | Entra app, delegated Graph `Mail.Read`, `Mail.Send`, `User.Read`, `offline_access`. |
| OAuth 2.0 with PKCE and signed state | Done | Authorization-code flow; state expires. |
| Automatic token refresh | Done | Refresh token used when the access token has expired. |
| Several mailboxes | Done | The model must name the account when more than one is connected. |
| Test and disconnect an account | Done | Settings → Mail. |
| OAuth app credentials in the UI | Done | Client id/secret/tenant saved encrypted; the redirect URI is shown for copying. |

## connectors - MCP tool connectors

| Feature | Status | Notes |
|---|---|---|
| Remote MCP servers (Streamable HTTP) | Done (not live-tested) | JSON and SSE replies, `Mcp-Session-Id`, protocol 2025-06-18; custom headers (e.g. `Authorization`) stored encrypted. Tested against a mocked server. |
| Local MCP servers (stdio) | Done | Any command (`npx`, `uvx`, `python` …) with arguments and its own environment variables (encrypted). Live-tested with `@modelcontextprotocol/server-memory`. |
| Tools offered to every LLM provider | Done | Named `<connector>__<tool>`; schemas trimmed to what OpenAI, Claude and Gemini all accept. Master switch in Settings → Assistant. |
| Per-tool policy | Done | Run automatically / Ask me first (default) / Off. "Auto-run read-only tools" uses the server's `readOnlyHint`. |
| Approval gate for connector tools | Done | An "ask" tool call becomes an approval request (web card, Approvals page, Telegram buttons, `/approve`); the result is shown on the request. |
| Untrusted tool output | Done | Results wrapped in `<untrusted_tool>` (closing-tag spoofing neutralised) with standing instructions not to obey them. |
| Private environment | Done | A stdio server inherits only `PATH`, `HOME`, locale and similar, never Autobot's own secrets. |
| Sandboxed local servers | Done | bubblewrap: data dir (secret key, admin token, database) and `.env` hidden, install dir read-only, own `/proc`, private working dir. Refuses to start without `bwrap` unless `AUTOBOT_MCP_SANDBOX=false`. Linux only. |
| Connection status and recovery | Done | Errors shown on the card; a crashed local server restarts on the next call; sessions close on edit, delete and shutdown. |
| Unambiguous tool names | Done | Safe connector names; unsafe tool names get a hash suffix; colliding names are blocked, never "first wins". |
| Tool descriptions treated as data | Done | Length limits, hidden-character stripping, `<untrusted_tool_description>` wrapping; changed tools flagged for review and auto-run revoked. |
| Argument validation | Done | Checked against the tool's input schema before running and before creating an approval. |
| No double execution | Done | Uncertain failures are never retried; idempotency key sent in `_meta`. |
| Limits | Done | 4 MiB per reply, configurable timeouts with server-side cancellation, bounded/redacted stderr, max tools and max calls per message (Settings → Assistant). |
| Process cleanup | Done | Each local server runs in its own process group; closing it stops everything it started. |
| Presets | Done | Files, Memory, Fetch, GitHub (remote) fill the form as a starting point. |

## approvals - Human approval of actions

| Feature | Status | Notes |
|---|---|---|
| Connector tools on "ask" need a human decision | Done | The tool runs only from the approve path; its output becomes the request's result. |
| Exactly-once decision | Done | Approving claims the request atomically; web and Telegram racing run the tool once. |
| Re-checked before running | Done | Connector changed, deleted, disabled, tool changed or arguments now invalid → `invalidated`, not run. |
| Outcome back to the model | Done | The result is saved in the chat as an automated notice; web chats continue on their own, phone chats if "resume_channel_chats" is on. |
| Sending email always needs a human decision | Done | The decision happens outside the model: web button or `/approve <id>` from an allow-listed sender. |
| Approve / reject in the web UI | Done | Pending card in the chat and the Settings → Approvals list. |
| Approval history | Done | Status (pending, running, approved, rejected, failed, unknown, invalidated) and result per request. |
| Recipient limits and validation | Done | 1-5 valid addresses per email. |
| Safe failure | Done | Approving with a disconnected mailbox marks the request failed; a request cannot be decided twice. |

## channels - Telegram and WhatsApp

| Feature | Status | Notes |
|---|---|---|
| Telegram bot via long polling | Done (not live-tested) | No public URL needed. Tested against a fake Telegram API. |
| WhatsApp via Meta Cloud API | Done (not live-tested) | Webhook at `/webhooks/whatsapp`; needs public HTTPS. |
| Webhook signature check | Done | Unsigned or forged requests get 403; retried webhooks are de-duplicated. |
| Sender allow-list | Done | Unknown senders are ignored and listed for one-click admission. |
| Chat commands | Done | `/new`, `/approve <id>`, `/reject <id>`, `/whoami`, `/help`. |
| Approval buttons on Telegram | Done (not live-tested) | Web-chat approval requests are pushed to your phone with Approve / Reject buttons. |
| Re-send a pending approval to the phone | Done | `POST /api/approvals/{id}/notify`. |
| New-mail alerts | Done | Optional; sender and subject only, never the body. |
| Telegram broadcast channels | Done | Post to channels from the UI; "can the bot post here?" check. |
| Send a message from the UI | Done | Only to allow-listed chats or saved broadcast channels. |
| Long replies split to fit limits | Done | `chunk_text`, no characters lost. |

## Known limitations

- Single-user design: one admin token, no per-user accounts. Put HTTPS in front of it before exposing it.
- Telegram/WhatsApp replies arrive as one plain-text message when the model finishes (no live edit-streaming).
- No long-term memory or summarisation beyond the last 40 messages.
- Unsandboxed local MCP servers (`AUTOBOT_MCP_SANDBOX=false`) can leave processes behind by starting them in a new session; no CPU/memory limits for MCP servers.
- Connectors: tools only (no MCP resources, prompts or sampling); no OAuth sign-in flow for remote servers (use a token header); legacy HTTP+SSE servers are not supported.
- WhatsApp uses the official Cloud API only (unofficial libraries risk number bans).
- Gmail `gmail.send` / `gmail.readonly` are restricted scopes: personal "Testing" mode works, public distribution needs Google verification.
- Web search reads result pages the way a person would (headings that link to pages), so an engine redesign or a bot check can make it come back empty; the fallback then tries the other engines. Google results are fewer because some of its links cannot be resolved; Brave Search is not offered because its links only resolve in the browser. Engines may rate-limit rapid repeated searches. The LLM must support tool calling (for Ollama: e.g. llama3.1+, qwen2.5+).
- Voice uses the browser's built-in speech services: quality and language support depend on the browser, and Chrome sends audio to Google.
