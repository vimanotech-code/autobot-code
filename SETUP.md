# Autobot - required tools and run sequence

## 1. Required tools

| Tool | Version | Needed for |
|---|---|---|
| Python | 3.10+ | Backend (FastAPI) |
| pip + venv | bundled with Python | Backend dependencies |
| Node.js | **>= 22** | Building / developing the Angular frontend (not needed to run an already built `frontend/dist`); also runs `npx …` MCP connectors. Start Autobot from a shell where `node`/`npx` is the new version (`nvm use 26`), or give the connector the full path to `npx`. |
| npm | 11.x (`packageManager: npm@11.21.3`) | Frontend dependencies |
| bash, curl | any | `start.sh` / `dev.sh` |
| Google Chrome (or Playwright Chromium) | any current | Web search/browsing in chat. Without Chrome run `backend/.venv/bin/playwright install chromium` once. |
| bubblewrap (`bwrap`) | any | Sandbox for local (stdio) MCP connectors; Linux only. `sudo apt install bubblewrap`. Without it local connectors refuse to start (or set `AUTOBOT_MCP_SANDBOX=false`, not recommended). |

Check what you have:

```bash
python3 --version      # 3.10 or newer
node --version         # v22 or newer (nvm: `nvm install 22 && nvm use 22`)
npm --version
```

## 2. Backend packages (`backend/requirements.txt`)

| Package | Version |
|---|---|
| fastapi | 0.162.5 |
| uvicorn[standard] | 0.54.0 |
| httpx | 0.29.0 |
| sqlalchemy[asyncio] | 2.0.59 |
| aiosqlite | 0.22.1 |
| cryptography | 51.0.1 |
| pydantic-settings | 2.15.0 |

Test-only (`backend/requirements-dev.txt`): pytest 9.2.0, pytest-asyncio 1.5.0.

## 3. Frontend packages (`frontend/package.json`)

- Runtime: @angular/common, compiler, core, forms, platform-browser, router (^22.3.0), rxjs ~7.8.0, tslib ^2.3.0, marked ^18.4.2, dompurify ^3.5.1
- Dev: @angular/cli and @angular/build (^22.3.2), @angular/compiler-cli ^22.3.0, typescript ~6.0.2, prettier ^3.8.1

## 4. Accounts / keys (only for the features you use)

| Feature | You need |
|---|---|
| LLM chat | API key for OpenAI / Anthropic / Gemini / xAI / OpenRouter, or a local Ollama (no key) |
| MCP connectors | Whatever the server needs (often an API token header or env variable); Node.js for `npx` servers, uv for `uvx` servers |
| Telegram | Bot token from @BotFather |
| WhatsApp | Meta Cloud API phone number ID, access token, app secret; public HTTPS URL (e.g. Cloudflare Tunnel) |
| Gmail | Google Cloud OAuth client (Web) |
| Outlook | Entra app registration (Mail.Read, Mail.Send, User.Read, offline_access) |

## 5. Step-by-step run sequence

### A. One command (production-style)

```bash
cd "automation"
./start.sh
```

`start.sh` does, in order:

1. Picks a free port (8181 if free, otherwise the next free one; or set `PORT=<n>`).
2. Creates `backend/.venv` and runs `pip install -r backend/requirements.txt` (first run only).
3. Builds the frontend with `npm install && npm run build` if `frontend/dist` is missing (first run only, needs Node >= 22).
4. Starts `uvicorn app.main:create_app --factory` from `backend/`; FastAPI serves both the API and the built Angular app.

### B. Manual steps

```bash
# 1. Backend environment
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. Frontend build (needs Node >= 22)
cd ../frontend
npm install
npm run build

# 3. Start the server
cd ../backend
.venv/bin/uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

### C. After it starts

1. Open `http://localhost:<port>` (the port is printed in the terminal).
2. Sign in with the admin token from `backend/data/admin_token`.
3. Go to **Settings -> LLM providers**, add a provider, then chat.
4. Optional: **Settings -> Channels** (Telegram / WhatsApp) and **Settings -> Mail** (Gmail / Outlook).

### D. Development with hot reload

```bash
./dev.sh     # API on :8000 (reload) + Angular dev server on :4200
```

### E. Tests

```bash
cd backend
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
```

## 6. Optional environment variables (`backend/.env`, see `.env.example`)

`AUTOBOT_ADMIN_TOKEN`, `AUTOBOT_PUBLIC_URL`, `AUTOBOT_DATA_DIR`, `AUTOBOT_SECRET_KEY`,
`AUTOBOT_MAIL_POLL_SECONDS`, `AUTOBOT_MAX_AGENT_STEPS`. All are optional.
