# approvals module

Human approval for actions the model asks for: sending an email, or running a connector tool set to "ask". The model can only *request*;
approving happens outside it, from the web UI button or an allow-listed `/approve <id>` message.

| | |
|---|---|
| **Owns** | `approvals` table, `GET /api/approvals`, `POST /api/approvals/{id}/approve|reject` |
| **Code** | `service.py` → `decide_approval()` (the only place that executes an approved action) |
| **Depends on** | mail (to send the email), connectors (to run an approved tool) |
| **Used by** | chat (creates requests), channels (`/approve` command, Telegram buttons) |
| **Tests** | `tests/` |
| **Frontend** | `frontend/src/app/modules/approvals` |

Announces `approval.requested` on the kernel event bus; the channels module listens and pushes it to the owner's phone.
After every decision it announces `approval.decided` (chat records the outcome in the conversation).

Statuses: `pending` → `running` (claimed atomically: a second approve/reject gets "already …") → `approved`,
`failed`, `unknown` (a connector call may or may not have run; never retried) or `invalidated` (the connector, tool
or arguments changed since the request; nothing was run). Rejecting goes straight from `pending` to `rejected`.
