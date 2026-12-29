"""Short, single-instance leases. SQLite is the final authority for every write."""

import logging
import re
import secrets
import socket
import threading
from contextlib import contextmanager

_RELEASE = """if redis.call('get',KEYS[1]) == ARGV[1] then
return redis.call('del',KEYS[1]) else return 0 end"""


class LocalCoordinator:
    """Single-process demo when Redis is absent. Never used as a failover."""

    name = "local"

    def __init__(self):
        self.guard = threading.Lock()
        self.busy = set()

    @contextmanager
    def lease(self, key: str, ttl: int = 30):
        with self.guard:
            acquired = key not in self.busy
            if acquired:
                self.busy.add(key)
        try:
            yield acquired
        finally:
            if acquired:
                with self.guard:
                    self.busy.remove(key)


class RedisCoordinator:
    """Minimal RESP2 client for short leases on an explicitly selected local Redis."""

    name = "redis"

    def __init__(self, port: int, prefix: str):
        if not 1024 <= port <= 65535 or not re.fullmatch(
            r"relay-test:[a-zA-Z0-9-]{16,64}", prefix
        ):
            raise ValueError(
                "Choose an unprivileged port and unique relay-test namespace."
            )
        self.port = port
        self.prefix = prefix

    def command(self, *args):
        # Only our own scoped SET, compare-and-release and key existence checks.
        if args[:3] == ("EVAL", _RELEASE, 1) and len(args) == 5:
            key = args[3]
        elif (
            args[:1] == ("SET",) and len(args) == 6 and args[3:5] == ("NX", "EX")
        ) or (args[:1] == ("EXISTS",) and len(args) == 2):
            key = args[1]
        else:
            raise ValueError("Unknown coordination operation")
        if not key.startswith(self.prefix + ":"):
            raise ValueError("Outside coordination namespace")
        values = [str(arg).encode("utf-8") for arg in args]
        packet = b"*%d\r\n" % len(values)
        for value in values:
            packet += b"$%d\r\n" % len(value) + value + b"\r\n"
        with socket.create_connection(("127.0.0.1", self.port), timeout=1.0) as client:
            client.sendall(packet)
            with client.makefile("rb") as stream:
                response = stream.readline(256)
        if response not in (b"+OK\r\n", b"$-1\r\n", b":0\r\n", b":1\r\n"):
            raise OSError("Redis command failed")
        return response[:-2]

    @contextmanager
    def lease(self, key: str, ttl: int = 30):
        token = secrets.token_hex(24)
        name = f"{self.prefix}:{key}"
        response = self.command("SET", name, token, "NX", "EX", ttl)
        if response not in (b"+OK", b"$-1"):
            raise OSError("Redis lease failed")
        acquired = response == b"+OK"
        try:
            yield acquired
        finally:
            if acquired:
                # A timed-out owner cannot remove a successor's lease.
                try:
                    self.command("EVAL", _RELEASE, 1, name, token)
                except OSError:
                    logging.getLogger(__name__).warning(
                        "Lease release unconfirmed. Waiting for expiry."
                    )
