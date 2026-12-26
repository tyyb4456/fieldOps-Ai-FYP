#!/bin/bash
# Makes a cloud session of Claude Code ready for work: PostgreSQL, Redis and the packages.
# Safe to repeat. See "In a cloud session" in CLAUDE.md.
set -euo pipefail

if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  echo "This script is only for cloud sessions. Here, use: docker compose up -d" >&2
  exit 1
fi

cd "$(dirname "$0")/../.."
export PATH="/opt/node24/bin:$PATH"

if ! docker info >/dev/null 2>&1; then
  echo "Starting Docker"
  nohup dockerd >/tmp/dockerd.log 2>&1 &
  for _ in $(seq 30); do
    docker info >/dev/null 2>&1 && break
    sleep 1
  done
  if ! docker info >/dev/null 2>&1; then
    echo "Docker did not start:" >&2
    tail -n 20 /tmp/dockerd.log >&2
    exit 1
  fi
fi
docker compose up -d --wait

# Only the local addresses of the example. It has no keys.
[ -f backend/.env ] || cp backend/.env.example backend/.env

uv sync --locked --directory backend

# npm ci deletes and installs everything, so only after a change.
install() { # install <folder>
  local stamp="$1/node_modules/.lock.sha256"
  if ! sha256sum --check --status "$stamp" 2>/dev/null; then
    npm ci --prefix "$1"
    sha256sum "$1/package-lock.json" >"$stamp"
  fi
}
install frontend
install frontend/api-types

# The browser of the end-to-end tests. The other work goes on without it.
(cd frontend && npx playwright install chromium) ||
  echo "No browser for the end-to-end tests. Is cdn.playwright.dev allowed in the network settings?" >&2

echo "Ready: $(node --version), $(uv --version), PostgreSQL and Redis are running."
