#!/usr/bin/env bash
# One-process production-style run: FastAPI serves the API and the built Angular app.
set -euo pipefail
cd "$(dirname "$0")"

# Port: use $PORT if given (and fail loudly if busy); otherwise take the first free one from 8181.
port_free() { python3 -c "import socket,sys; s=socket.socket(); sys.exit(1 if s.connect_ex(('127.0.0.1',int(sys.argv[1]))) == 0 else 0)" "$1"; }
if [ -n "${PORT:-}" ]; then
  port_free "$PORT" || { echo "Port $PORT is already in use. Pick another: PORT=<n> ./start.sh" >&2; exit 1; }
else
  PORT=8181
  while ! port_free "$PORT"; do PORT=$((PORT + 1)); done
  [ "$PORT" != 8181 ] && echo "Port 8181 is busy, using $PORT instead."
fi
export VRIK_PUBLIC_URL="${VRIK_PUBLIC_URL:-${AUTOBOT_PUBLIC_URL:-http://localhost:$PORT}}"  # AUTOBOT_*: old name

if [ ! -d backend/.venv ]; then
  python3 -m venv backend/.venv
  backend/.venv/bin/pip install -q -r backend/requirements.txt
fi
if [ ! -f frontend/dist/frontend/browser/index.html ]; then
  # Angular 22 needs a current Node (>=22). With nvm: `nvm use 26`.
  (cd frontend && npm install && npm run build)
fi
cd backend
exec .venv/bin/uvicorn app.main:create_app --factory --host "${HOST:-127.0.0.1}" --port "$PORT"
