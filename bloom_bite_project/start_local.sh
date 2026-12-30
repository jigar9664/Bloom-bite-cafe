#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV_PY="/Users/nikeshprajapati/Desktop/project/.venv/bin/python"
PORT="${1:-8000}"

if [ ! -x "$VENV_PY" ]; then
  if [ -x "$PROJECT_DIR/venv/bin/python" ]; then
    VENV_PY="$PROJECT_DIR/venv/bin/python"
  else
    echo "[ERROR] Python virtual environment not found at $VENV_PY or $PROJECT_DIR/venv/bin/python"
    exit 1
  fi
fi

echo "[1/4] Checking MySQL on 127.0.0.1:3306..."
if ! mysqladmin -h 127.0.0.1 -P 3306 ping --silent >/dev/null 2>&1; then
  echo "[ERROR] MySQL is not responding on 127.0.0.1:3306. Start it with: brew services start mysql"
  exit 1
fi
echo "      MySQL is running."

echo "[2/4] Running Django system check..."
cd "$PROJECT_DIR"
"$VENV_PY" manage.py check

echo "[3/4] Checking pending Django migrations..."
if ! "$VENV_PY" manage.py migrate --check >/dev/null 2>&1; then
  echo "[WARN] Pending migrations detected. Run '$VENV_PY manage.py migrate' before starting."
  exit 1
fi
echo "      All migrations applied."

echo "[4/4] Checking port $PORT availability..."
if lsof -iTCP:"$PORT" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
  echo "[ERROR] Port $PORT is already in use:"
  lsof -iTCP:"$PORT" -sTCP:LISTEN -n -P
  echo "        Stop the existing process or pass another port: ./start_local.sh 8010"
  exit 1
fi

echo "Starting Bloom & Bite Cafe on http://127.0.0.1:$PORT/ ..."
exec "$VENV_PY" manage.py runserver "127.0.0.1:$PORT"
