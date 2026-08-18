#!/usr/bin/env bash
# One-command setup for a native (non-Docker) deployment.
#
#   ./deploy/install.sh
#
# Idempotent: safe to re-run after a git pull to pick up new dependencies.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
echo "PropertyAudit installer — $ROOT"

command -v python3 >/dev/null || { echo "python3 is required"; exit 1; }
command -v npm >/dev/null || { echo "npm is required (Node 20+) to build the UI"; exit 1; }

echo "→ python environment"
[ -d .venv ] || python3 -m venv .venv
./.venv/bin/pip install --quiet --upgrade pip
./.venv/bin/pip install --quiet -r backend/requirements.txt

echo "→ frontend bundle"
(cd frontend && npm ci --no-audit --no-fund --silent && npm run build --silent)

if [ ! -f .env ]; then
    echo "→ creating .env with a generated access token"
    TOKEN="$(./.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
    cp .env.example .env
    printf '\nPROPERTYAUDIT_ACCESS_TOKEN=%s\n' "$TOKEN" >> .env
    echo "   access token: $TOKEN"
    echo "   (sign in with ANY username and that token as the password)"
else
    echo "→ .env already exists, leaving it alone"
fi

mkdir -p backend/var
echo
echo "Done. Start it with:   ./deploy/start.sh"
echo "Add your Google Places key to .env first, or run on demo data:"
echo "   PROPERTYAUDIT_USE_FIXTURES=1 ./deploy/start.sh"
