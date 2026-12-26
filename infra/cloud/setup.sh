#!/bin/bash
# Setup script of the cloud environment for Claude Code on the web.
#
# Paste this file into the environment's "Setup script" at claude.ai/code. It runs once, before
# Claude starts, and the files it leaves are kept for later sessions. Programs are not kept:
# infra/cloud/start.sh starts PostgreSQL and Redis in each session. After a change here, paste
# it again.
#
# Network access: "Limited" with the package managers, and cdn.playwright.dev for the browser of
# the end-to-end tests.
#
# It always ends with 0 and in less than five minutes. Otherwise the session may not start, or
# nothing is kept. What is missing, start.sh gets later.

if [ "$(uname -s)" != "Linux" ]; then
  echo "This script is only for the cloud machine."
  exit 0
fi

export PATH="/opt/node24/bin:$PATH"
LIMIT=240
LOGS=$(mktemp -d)

# The folder of the clone is not documented, so look for it.
REPO=""
for folder in "$PWD" "$HOME"/* /home/user/* /workspace /workspace/*; do
  if [ -f "$folder/infra/cloud/start.sh" ] && [ -f "$folder/backend/uv.lock" ]; then
    REPO=$folder
    break
  fi
done
echo "Repository: ${REPO:-not found, only the images are downloaded}"

names=()
pids=()
run() { # run <name> <command...>
  local name=$1
  shift
  timeout "$LIMIT" "$@" >"$LOGS/$name" 2>&1 &
  names+=("$name")
  pids+=("$!")
}

# shellcheck disable=SC2016  # the inner shell expands these
run images bash -c '
  if ! docker info >/dev/null 2>&1; then
    dockerd >/tmp/dockerd-setup.log 2>&1 &
    daemon=$!
    for _ in $(seq 30); do docker info >/dev/null 2>&1 && break; sleep 1; done
  fi
  docker pull pgvector/pgvector:pg17 && docker pull redis:7.4-alpine
  result=$?
  # Stopped properly, so that the images are complete in the copy that is kept.
  if [ -n "${daemon:-}" ]; then kill "$daemon"; wait "$daemon"; fi
  exit $result
'
if [ -n "$REPO" ]; then
  run backend uv sync --locked --directory "$REPO/backend"
  run frontend bash -c 'cd "$1/frontend" && npm ci && npx playwright install --with-deps chromium' _ "$REPO"
  run api-types npm ci --prefix "$REPO/frontend/api-types"
fi

for i in "${!pids[@]}"; do
  if wait "${pids[$i]}"; then
    echo "ok      ${names[$i]}"
  else
    echo "FAILED  ${names[$i]}"
    tail -n 15 "$LOGS/${names[$i]}"
  fi
done
exit 0
