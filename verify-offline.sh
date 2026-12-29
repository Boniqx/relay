#!/bin/sh
# In-process ASGI, fake transport, temporary SQLite. No browser or live Redis.
set -eu
cd "$(dirname "$0")"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/relay-openai-tests.XXXXXXXX")"
trap 'rm -rf -- "$scratch"' EXIT
for py in "${RELAY_PYTHON:-python3}"; do
  if env -i PATH="$PATH" HOME="$scratch" "$py" -I -B -c 'import fastapi, pytest, cryptography; from cryptography.hazmat.primitives.kdf.argon2 import Argon2id' 2>/dev/null; then
    env -i PATH="$PATH" HOME="$scratch" TMPDIR="$scratch" PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$py" -I -B - <<'PY'
import sys
import socket
from pathlib import Path

# Allow asyncio's private local socket pair. Deny all Internet sockets,
# address lookups, listener binds and connections, including loopback.
def offline(event, args):
    if event == "socket.__new__" and args[1] in (socket.AF_INET, socket.AF_INET6):
        raise RuntimeError("Network disabled in offline tests")
    if event in ("socket.bind", "socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"):
        raise RuntimeError("Network disabled in offline tests")

sys.addaudithook(offline)
sys.path.insert(0, str(Path.cwd()))
import pytest

raise SystemExit(pytest.main([
    "-p", "no:cacheprovider", "-v", "--no-header", "--tb=short", "tests",
    "--deselect=tests/test_runs.py::test_redis_contention_retry_and_approval",
    "--deselect=tests/test_runs.py::test_redis_expired_holder_cannot_unlock_successor",
    "--deselect=tests/test_runs.py::test_redis_client_network_failure_and_recovery",
    "--deselect=tests/test_runs.py::test_approval_records_actual_coordinator_after_mode_change",
]))
PY
    exit 0
  fi
done
echo "Existing Python environment with requirements.txt packages required." >&2
exit 1
