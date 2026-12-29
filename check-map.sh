#!/bin/sh
set -eu
cd "$(dirname "$0")"
# The live switch enables only the ordinary map page. Never inherit provider or API settings.
exec env -i HOME="$HOME" PATH="$PATH" TMPDIR="${TMPDIR:-/tmp}" \
  RELAY_PYTHON="${RELAY_PYTHON:-python3}" \
  NODE_PATH="${NODE_PATH:-$PWD/node_modules}" \
  RELAY_CHROMIUM="${RELAY_CHROMIUM:-}" \
  node tests/map.cjs "$@"
