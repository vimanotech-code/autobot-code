# mail module

Connected mailboxes (Gmail via Google OAuth, Outlook via Microsoft Graph).

| | |
|---|---|
| **Owns** | `mail_accounts` table, `/api/mail*`, the OAuth redirect `/api/oauth/{kind}/callback` |
| **Code** | `oauth.py` (authorization code + PKCE, token refresh), `gmail.py`, `outlook.py`, `factory.py` (client per account), `accounts.py` |
| **Depends on** | kernel only |
| **Used by** | approvals (sends the approved email), chat (read/list tools), channels (new-mail alerts) |
| **Packages** | `requirements.txt` |
| **Tests** | `tests/` (OAuth flow, refresh) |
| **Frontend** | `frontend/src/app/modules/mail` (Settings → Mail) |

OAuth tokens are Fernet-encrypted at rest (kernel `Vault`) and never returned by the API.
