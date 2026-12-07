#!/usr/bin/env bash
# Ingest ./runbooks into a real Atlas cluster (e.g. the one used by the deployed agent).
# The connection string is read from a hidden prompt (or $MONGODB_URI) and never echoed.
# Extra arguments are passed to ingest-runbooks (e.g. --force, --dry-run).
#
# Prerequisites: Docker; this machine's public IP in the Atlas IP access list.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ -z "${MONGODB_URI:-}" ]; then
  read -rsp "Atlas connection string (mongodb+srv://user:password@host/...) [hidden]: " MONGODB_URI
  echo
fi
[ -n "$MONGODB_URI" ] || { echo "No connection string given." >&2; exit 1; }
if [ -z "${VOYAGE_API_KEY:-}" ] && [ -f .env ]; then
  VOYAGE_API_KEY="$(grep '^VOYAGE_API_KEY=' .env | cut -d= -f2-)"
fi
[ -n "${VOYAGE_API_KEY:-}" ] || { echo "VOYAGE_API_KEY not set (env or .env)." >&2; exit 1; }
export MONGODB_URI VOYAGE_API_KEY

TTY=""; [ -t 1 ] && TTY="-t"
docker run --rm -i $TTY -v "$PWD":/src:ro -e MONGODB_URI -e VOYAGE_API_KEY \
  ghcr.io/astral-sh/uv:python3.11-bookworm-slim sh -c '
    mkdir /work && tar -C /src --exclude=./.venv --exclude=./.agentengine -cf - . | tar -C /work -xf -
    cd /work && uv run -q --no-dev ingest-runbooks "$@"' -- "$@"
