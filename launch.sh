#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
unset PYTHONPATH
for py in "${RELAY_PYTHON:-python3}"; do
  if "$py" -B -c 'import fastapi, uvicorn; from cryptography.hazmat.primitives.kdf.argon2 import Argon2id; assert hasattr(Argon2id, "verify_phc_encoded")' 2>/dev/null; then
    exec "$py" -B -m relay "$@"
  fi
done
echo "Set RELAY_PYTHON to an existing Python 3.12 environment with the packages in requirements.txt." >&2
exit 1
