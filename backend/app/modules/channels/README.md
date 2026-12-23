# channels module

Telegram (long polling) and WhatsApp (Meta Cloud API webhook): inbound handling, allow-lists, outbound
notifications.

| | |
|---|---|
| **Owns** | `channel_configs` table, `/api/channels*`, `POST /api/approvals/{id}/notify`, `/webhooks/whatsapp` |
| **Code** | `telegram.py`, `whatsapp.py`, `manager.py` (starts/stops adapters), `handler.py` (allow-list, commands, agent run), `notify.py` (push approvals), `mail_alerts.py` (new-mail watcher) |
| **Depends on** | chat, approvals, mail |
| **Listens to** | kernel event `approval.requested` |
| **Packages** | `requirements.txt` |
| **Tests** | `tests/` |
| **Frontend** | `frontend/src/app/modules/channels` (Settings → Channels) |

WhatsApp webhooks require a valid `X-Hub-Signature-256`; unknown senders are ignored and listed for one-click admission.
`routers` order in `module.py` matters: this module's `/approvals/{id}/notify` must be registered before the approvals router.
