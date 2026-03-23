#!/usr/bin/env bash
set -euo pipefail

HOST="${V4_HOST:-127.0.0.1}"
PORT="${V4_PORT:-7060}"
URL="http://${HOST}:${PORT}/api/v1/health"

if command -v curl >/dev/null 2>&1; then
  echo "Checking ${URL}"
  if ! curl --fail --silent --show-error "$URL"; then
    echo
    echo "v4 backend is not reachable"
    exit 1
  fi
  echo
else
  echo "curl is required for status check"
  exit 1
fi
