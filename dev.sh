#!/usr/bin/env bash
# Start Project Change Desk locally: backend on :8000 and frontend on :5173.
#
#   bash dev.sh
#
# Safe to run every time. It sets up whatever is missing, then starts both servers.
# Press Ctrl+C once to stop both.

set -e
cd "$(dirname "$0")"
FRONTEND_DIR="${FRONTEND_DIR:-../project-desk-frontend}"

echo "==> Backend: virtual environment and packages"
# A virtual environment breaks if its folder is moved, so rebuild it when it does not run.
if [ ! -x venv/bin/python ] || ! venv/bin/python -c "import sys" >/dev/null 2>&1; then
  rm -rf venv
  python3 -m venv venv
fi
source venv/bin/activate
pip install -q -r requirements.txt

[ -f .env ] || cp .env.example .env

echo "==> Backend: database"
if ! python manage.py migrate --noinput; then
  # An old local database from before the current models cannot be upgraded. Keep a copy and start fresh.
  if [ -f db.sqlite3 ]; then
    backup="db.sqlite3.old.$(date +%s)"
    mv db.sqlite3 "$backup"
    echo "    Old local database moved to $backup; creating a new one."
    python manage.py migrate --noinput
  else
    exit 1
  fi
fi

if [ -z "$SEED_PASSWORD" ]; then
  read -r -s -p "Password for the demo accounts (press Enter to skip seeding): " SEED_PASSWORD
  echo
fi
if [ -n "$SEED_PASSWORD" ]; then
  python manage.py seed_demo --password "$SEED_PASSWORD"
fi

FRONTEND_PID=""
if [ -d "$FRONTEND_DIR" ]; then
  echo "==> Frontend: packages"
  (
    cd "$FRONTEND_DIR"
    [ -d node_modules ] || npm install
    [ -f .env ] || { [ -f .env.example ] && cp .env.example .env; }
  )
  echo "==> Starting frontend on http://localhost:5173"
  (cd "$FRONTEND_DIR" && npm run dev) &
  FRONTEND_PID=$!
else
  echo "    Frontend folder not found at $FRONTEND_DIR; starting the backend only."
fi

stop_all() {
  [ -n "$FRONTEND_PID" ] && kill "$FRONTEND_PID" 2>/dev/null || true
}
trap stop_all EXIT

echo "==> Starting backend on http://127.0.0.1:8000  (app: http://localhost:5173)"
python manage.py runserver
