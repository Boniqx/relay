#!/bin/sh
set -eu
unset RELAY_OPENAI_ENABLED OPENAI_API_KEY OPENAI_MODEL
cd "$(dirname "$0")"
unset PYTHONPATH
export PYTHONDONTWRITEBYTECODE=1
for py in "${RELAY_PYTHON:-python3}"; do
  if "$py" -B -c 'import fastapi, pytest, cryptography; from cryptography.hazmat.primitives.kdf.argon2 import Argon2id' 2>/dev/null; then
    exec "$py" -B -m pytest -p no:cacheprovider -v -rs tests "$@"
  fi
done
echo 'Existing Python environment with requirements.txt packages required.' >&2
exit 1
