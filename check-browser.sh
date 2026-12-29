#!/bin/sh
set -eu
unset RELAY_OPENAI_ENABLED OPENAI_API_KEY OPENAI_MODEL
cd "$(dirname "$0")"
export NODE_PATH="${NODE_PATH:-$PWD/node_modules}"
exec node tests/browser.cjs
