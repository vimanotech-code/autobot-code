#!/usr/bin/env bash
# Development: API on :8000 with reload, Angular dev server on :4200 (proxies /api and /webhooks).
set -euo pipefail
cd "$(dirname "$0")"
export AUTOBOT_PUBLIC_URL="http://localhost:4200"
(cd backend && .venv/bin/uvicorn app.main:create_app --factory --reload --port 8000) &
BACK=$!
trap 'kill $BACK 2>/dev/null' EXIT
cd frontend && npm start
