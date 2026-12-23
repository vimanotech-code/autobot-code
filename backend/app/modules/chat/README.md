# chat module

Conversations and the agent loop: stream the model, run tools, persist everything.

| | |
|---|---|
| **Owns** | `conversations` and `messages` tables, `/api/chat` (SSE), `/api/conversations*`, `/api/settings/agent` |
| **Code** | `agent.py` (loop, provider/model choice), `tools.py` (`mail_list`, `mail_read`, `mail_send` + safety prompt) |
| **Depends on** | llm, mail, approvals |
| **Used by** | channels (Telegram/WhatsApp messages run the same agent) |
| **Tests** | `tests/` (streaming, tool loop, untrusted-email wrapping, approval gate) |
| **Frontend** | `frontend/src/app/modules/chat` (chat page) and `modules/assistant` (assistant settings) |

`mail_send` only creates a pending approval; it never sends. Email text reaches the model wrapped in
`<untrusted_email>` tags.
