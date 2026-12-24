# chat module

Conversations and the agent loop: stream the model, run tools, persist everything.

| | |
|---|---|
| **Owns** | `conversations` and `messages` tables, `/api/chat` (SSE), `/api/conversations*`, `/api/settings/agent`, `/api/settings/web` (+ `/test`) |
| **Code** | `agent.py` (loop, provider/model choice, live tool progress), `tools.py` (`mail_list`, `mail_read`, `mail_send`, `web_search`, `web_open`, `web_action`, plus connector tools + safety prompts), `browser.py` (Playwright browser sessions, guardrails), `web_settings.py` (search engines, SafeSearch, fallback: Settings → Web search) |
| **Depends on** | llm, mail, approvals, connectors |
| **Used by** | channels (Telegram/WhatsApp messages run the same agent) |
| **Packages** | `requirements.txt` (Playwright; uses installed Google Chrome, or `playwright install chromium`) |
| **Tests** | `tests/` (streaming, tool loop, untrusted-email wrapping, approval gate, web tools and browser guardrails) |
| **Frontend** | `frontend/src/app/modules/chat` (chat page) and `modules/assistant` (assistant settings) |

Web tools are offered only in chats whose `web_enabled` switch is on (and the global `web_tools_enabled`). The browser
refuses login/payment/purchase/form-submission steps and private addresses; the model guides the user instead.

`mail_send` only creates a pending approval; it never sends. Email text reaches the model wrapped in
`<untrusted_email>` tags.
