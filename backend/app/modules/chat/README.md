# chat module

Conversations and the agent loop: stream the model, run tools, persist everything.

| | |
|---|---|
| **Owns** | `conversations` and `messages` tables, `/api/chat` (SSE), `/api/conversations*` (incl. `POST /api/conversations/{id}/continue`, SSE), `/api/settings/agent`, `/api/settings/web` (+ `/test`) |
| **Code** | `agent.py` (loop, provider/model choice, live tool progress), `tools.py` (`mail_list`, `mail_read`, `mail_send`, `web_search`, `web_open`, `web_action`, plus connector tools + safety prompts), `browser.py` (Playwright browser sessions, guardrails), `web_settings.py` (search engines, SafeSearch, fallback: Settings → Web search) |
| **Depends on** | llm, mail, approvals, connectors |
| **Used by** | channels (Telegram/WhatsApp messages run the same agent) |
| **Packages** | `requirements.txt` (Playwright; uses installed Google Chrome, or `playwright install chromium`) |
| **Tests** | `tests/` (streaming, tool loop, untrusted-email wrapping, approval gate, web tools and browser guardrails) |
| **Frontend** | `frontend/src/app/modules/chat` (chat page) and `modules/assistant` (assistant settings) |

Web tools are offered only in chats whose `web_enabled` switch is on (and the global `web_tools_enabled`). The browser
refuses login/payment/purchase/form-submission steps and private addresses; the model guides the user instead.

`mail_send` only creates a pending approval; it never sends. When an approval is decided, `outcomes.py` saves the
outcome as one automated notice in the conversation (`messages.kind = "event"`, sent to the model as a user message
marked "not written by the user"); once nothing is pending it announces `chat.resumable`. The web chat then calls
`/continue`; Telegram/WhatsApp chats continue only with the agent setting `resume_channel_chats`. Per message the
agent offers at most `max_connector_tools` connector tools and runs at most `max_connector_calls_per_turn` calls.

Email text reaches the model wrapped in `<untrusted_email>` tags.
