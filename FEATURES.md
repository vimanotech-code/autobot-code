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

## approvals - Human approval of actions

| Feature | Status | Notes |
|---|---|---|
| Sending email always needs a human decision | Done | The decision happens outside the model: web button or `/approve <id>` from an allow-listed sender. |
| Approve / reject in the web UI | Done | Pending card in the chat and the Settings → Approvals list. |
| Approval history | Done | Status (pending, approved, rejected, failed) and result per request. |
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
- WhatsApp uses the official Cloud API only (unofficial libraries risk number bans).
- Gmail `gmail.send` / `gmail.readonly` are restricted scopes: personal "Testing" mode works, public distribution needs Google verification.
- Voice uses the browser's built-in speech services: quality and language support depend on the browser, and Chrome sends audio to Google.
