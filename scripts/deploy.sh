#!/usr/bin/env bash
# Update the running server: back up, pull, build, migrate, start, verify.
# Run on the server from the project folder: bash scripts/deploy.sh [--force]
set -euo pipefail

main() {
  cd "$(dirname "$0")/.."
  local compose=(docker compose -f docker-compose.yml)

  local branch
  branch=$(git rev-parse --abbrev-ref HEAD)
  if [ "$branch" != "main" ]; then
    echo "ERROR: on branch '$branch', expected main" >&2
    exit 1
  fi
  if [ -n "$(git status --porcelain)" ]; then
    echo "ERROR: uncommitted changes in the working tree:" >&2
    git status --short >&2
    exit 1
  fi

  local old
  old=$(git rev-parse --short HEAD)
  git fetch origin main
  if [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && [ "${1:-}" != "--force" ]; then
    echo "Already up to date ($old). Use --force to rebuild anyway."
    exit 0
  fi

  echo "==> Backup"
  bash scripts/backup.sh

  echo "==> Pull"
  git pull --ff-only origin main

  echo "==> Build"
  "${compose[@]}" build

  echo "==> Migrate"
  "${compose[@]}" run --rm \
    -v "$PWD/alembic.ini:/app/alembic.ini:ro" -v "$PWD/migrations:/app/migrations:ro" \
    worker sh -c "alembic upgrade head && alembic current"

  echo "==> Start"
  "${compose[@]}" up -d
  sleep 15

  "${compose[@]}" ps
  local total running
  total=$("${compose[@]}" config --services | wc -l)
  running=$("${compose[@]}" ps --status running --services | wc -l)
  echo "==> Errors in the logs since the start (review them):"
  "${compose[@]}" logs --since 2m api worker fast-worker bot | grep -E ' ERROR |Traceback' || echo "none"

  if [ "$running" -ne "$total" ]; then
    echo "ERROR: $running of $total services are running" >&2
    echo "Previous version: $old. Roll back: git switch --detach $old && ${compose[*]} up --build -d" >&2
    exit 1
  fi
  echo "Done: $old -> $(git rev-parse --short HEAD), $running of $total services running."
  echo "Now send the bot a test link. Rollback if needed: git switch --detach $old && ${compose[*]} up --build -d, then git switch main."
}

main "$@"