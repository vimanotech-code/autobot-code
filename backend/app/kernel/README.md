# kernel

What every module shares and nothing more. It must not import any feature module (enforced by
`backend/tests/test_architecture.py`).

- `config.py` settings (`AUTOBOT_*` env vars), admin token
- `security.py` `Vault` (encryption at rest) and `AdminDep` (admin-token check)
- `db.py` SQLAlchemy `Base`, `utcnow`, the key/value `Setting` table
- `context.py` `Ctx` (settings, vault, sessionmaker, HTTP client, event bus, channel manager)
- `events.py` in-process event bus used instead of modules importing each other
- `router.py` `/api/auth/check`
- `requirements.txt` shared third-party packages
