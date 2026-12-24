# Autobot - self-hosted automation chatbot

One assistant, reachable from a **ChatGPT/Claude-style web app**, **Telegram** and **WhatsApp**, that can read and
(with your approval) send **Gmail / Outlook** mail, powered by **any LLM you configure**: OpenAI, Anthropic Claude,
Google Gemini, xAI Grok, OpenRouter, a local Ollama, or any OpenAI-compatible server.

- **Backend:** Python 3.10+, FastAPI, SQLAlchemy (SQLite), httpx - `backend/`
- **Frontend:** Angular 22 (standalone components, signals, zoneless) - `frontend/`

## Quick start

```bash
./start.sh                 # needs Python 3.10+, and Node >= 22 for the first frontend build
# open http://localhost:8181 and sign in with the admin token printed in the terminal
# (also stored in backend/data/admin_token)
```

Port 8181 busy? `PORT=8765 ./start.sh`. For development with hot reload run `./dev.sh`
(API on :8000, Angular on :4200; the dev server proxies `/api` and `/webhooks`).
Tests: `cd backend && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/pytest`; frontend module boundaries: `cd frontend && npm run check:modules`.
See [SETUP.md](SETUP.md) for required tools and [FEATURES.md](FEATURES.md) for the feature list.

Then, in the app: **Settings → LLM providers** → add a provider → chat.

## Connecting things

| Integration | Where | What you need |
|---|---|---|
| LLMs | Settings → LLM providers | API key (none for Ollama). Models are listed live from the provider; any model id can be typed. |
| Telegram | Settings → Channels | Token from @BotFather. Long polling: no public URL needed. Message the bot `/whoami`, put that id on the allow-list. |
| WhatsApp | Settings → Channels | Meta Cloud API: phone number ID, access token, **app secret**. Point Meta's webhook at `<public url>/webhooks/whatsapp` (shown in the UI with the verify token). Needs public HTTPS, e.g. Cloudflare Tunnel; set `AUTOBOT_PUBLIC_URL` to match. |
| Gmail | Settings → Mail | Google Cloud OAuth client (Web). Redirect URI is shown in the UI. Scopes: `gmail.readonly`, `gmail.send`. |
| Outlook / M365 | Settings → Mail | Entra app registration; delegated Graph permissions `Mail.Read`, `Mail.Send`, `User.Read`, `offline_access`. |

## Code layout: one codebase per feature module

Backend (`backend/app/`) and frontend (`frontend/src/app/`) are split the same way. A module owns its tables,
API routes, UI pages, packages (`requirements.txt`), tests and README, and may only import the modules it declares:

| Module | Owns | Depends on |
|---|---|---|
| `kernel` / `core` | config, encryption, DB base, auth, event bus | - |
| `llm` | provider adapters and admin API | kernel |
| `mail` | Gmail/Outlook OAuth and clients | kernel |
| `approvals` | human approval of requested actions | mail |
| `chat` | conversations, agent loop, tools | llm, mail, approvals |
| `channels` | Telegram, WhatsApp, notifications | chat, approvals, mail |
| `assistant` (frontend) | assistant settings page | llm |
| `voice` (frontend) | microphone / spoken replies | - |

`backend/app/main.py` and `frontend/src/app/app.routes.ts` are the only places modules are wired together.

## How it works

```
 Angular chat ──SSE──┐
 Telegram (polling) ─┤                       ┌─ OpenAI-compatible (OpenAI, xAI, OpenRouter, Ollama, custom)
 WhatsApp (webhook) ─┼─► agent loop ──LLM──► ├─ Anthropic Messages API
                     │    │  ▲               └─ Google Gemini API
                     │    ▼  │ tool results
                     │  tools: mail_list / mail_read / mail_send ──► Gmail API, Microsoft Graph
                     │                │
                     └── /approve ◄───┴── mail_send only creates a pending Approval
```

- **Provider layer** (`backend/app/modules/llm/`): one streaming interface with tool calling, three wire formats. Model ids are never
  hard-coded, so new model releases need no code change.
- **Channels** (`backend/app/modules/channels/`): adapters share one inbound handler (allow-list, `/new`, `/approve`, `/reject`, `/whoami`).
- **Mail** (`backend/app/modules/mail/`): OAuth 2.0 authorization-code + PKCE, automatic token refresh, Gmail REST and Graph clients.

## Security model

An assistant that reads untrusted email and can send email is exactly the shape of the prompt-injection incidents reported
against OpenClaw-style agents in 2026. The design assumes the model *can* be tricked:

1. **Sending mail needs a human decision outside the model.** `mail_send` only writes a pending approval. Approval happens via a
   button in the web UI or a `/approve <id>` message from an allow-listed sender; those paths are parsed before any LLM sees the
   text. Nothing written in an email can approve itself.
2. Email content reaches the model wrapped in `<untrusted_email>` tags (closing-tag spoofing is neutralised) with standing
   instructions not to obey it. This reduces risk; it does not eliminate it, which is why (1) exists.
3. New-mail notifications contain sender + subject only, never the body.
4. **Channel allow-lists**: unknown senders are ignored and listed for one-click admission. WhatsApp webhooks require a valid
   `X-Hub-Signature-256`; unsigned requests get 403. Retried webhooks are de-duplicated.
5. API keys and OAuth tokens are Fernet-encrypted in SQLite (key in `data/secret.key`, mode 0600) and are never returned by the API.
6. All `/api` routes need the admin token (constant-time compare). Model output is rendered through `marked` + DOMPurify.
7. Bound the blast radius: the tool loop is capped (`AUTOBOT_MAX_AGENT_STEPS`), recipients per email are capped at 5.

## Honest limitations

- **Verified with mocks and a fake LLM server, not live services.** 44 backend tests cover the three LLM wire formats, the tool loop,
  approvals, OAuth/PKCE/refresh, WhatsApp signatures and Telegram polling against recorded-shape fakes; a Chrome end-to-end run
  exercises the UI. I did **not** call the real OpenAI/Anthropic/Gemini/xAI/OpenRouter APIs, Meta, Google or Microsoft, and there was
  no local Ollama model to try. Expect to fix small field-level differences the first time you connect each service.
- **WhatsApp uses the official Cloud API only.** Unofficial WhatsApp-Web libraries (Baileys, whatsapp-web.js) break WhatsApp's terms and
  risk permanent number bans. Add another `ChannelAdapter` if you accept that risk. The Graph API version defaults to `v23.0`
  (editable in the UI); check Meta's current version.
- Gmail's `gmail.send`/`gmail.readonly` are restricted scopes: personal use in "Testing" mode works, public distribution needs Google verification.
- Single-user design: one admin token, no per-user accounts. Do not expose it to the internet without HTTPS in front of it.
- Telegram/WhatsApp replies arrive as one message when the model finishes (no live edit-streaming); text is plain, not markdown.
- The conversation history sent to the model is the last 40 messages; there is no summarisation or long-term memory yet.
