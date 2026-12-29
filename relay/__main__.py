"""Run the private, single-process demo. No external services are required."""

import argparse
import fcntl
import os
import secrets
import signal
import socket
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from .auth import DEMO_EMAIL
from .coordination import LocalCoordinator, RedisCoordinator
from .main import create_app
from .openai import OpenAIPlanner, enabled


def serve():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--port", type=int, default=0, help="0 selects a free loopback port"
    )
    cli.add_argument("--coordination", choices=["local", "redis"], default="local")
    cli.add_argument(
        "--redis-port",
        type=int,
        help="Use an authorized loopback Redis, never started by Relay",
    )
    cli.add_argument("--prefix", help="Unique relay-test namespace for this database")
    cli.add_argument("--data", type=Path)
    cli.add_argument(
        "--temporary",
        action="store_true",
        help="Disposable local simulation. Show sign-in details only in this terminal.",
    )
    args = cli.parse_args()
    if args.temporary:
        if (
            args.data is not None
            or args.coordination == "redis"
            or args.redis_port is not None
            or args.prefix is not None
        ):
            cli.error(
                "--temporary cannot use a persistent data folder or Redis options."
            )
        if not sys.stdout.isatty():
            cli.error(
                "--temporary requires an interactive terminal for private sign-in."
            )
    old_mask = os.umask(0o077)
    try:
        if args.temporary:
            # Uvicorn re-raises SIGTERM after its graceful shutdown. Translate
            # it to an interrupt so the temporary directory also gets removed.
            previous = signal.signal(signal.SIGTERM, signal.default_int_handler)
            try:
                with TemporaryDirectory(prefix="relay-dispatch-") as folder:
                    launch(cli, args, Path(folder))
            except KeyboardInterrupt:
                pass
            finally:
                signal.signal(signal.SIGTERM, previous)
        else:
            data = args.data or Path(__file__).resolve().parents[1] / ".local"
            launch(cli, args, data.resolve())
    finally:
        os.umask(old_mask)


def launch(cli, args, folder: Path):
    folder.mkdir(exist_ok=True, mode=0o700, parents=True)
    if folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        cli.error("Use a private data directory (permissions 0700).")
    if args.coordination == "redis" and not args.redis_port:
        cli.error("Redis mode requires an explicit --redis-port")
    if args.redis_port:
        prefix = args.prefix or "relay-test:demo-" + secrets.token_hex(16)
        coordinator = RedisCoordinator(args.redis_port, prefix)
        try:
            with coordinator.lease("startup") as ready:
                if not ready:
                    cli.error("Startup lock is busy.")
            if coordinator.command("EXISTS", prefix + ":startup") != b":0":
                cli.error("Redis failed the release check.")
        except OSError:
            cli.error("Local Redis unavailable. No automatic fallback.")
    else:
        coordinator = LocalCoordinator()
    with (folder / "desk.lock").open("a") as lock, socket.socket() as sock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            cli.error("A desk already uses this data folder. See its url file.")
        sock.bind(("127.0.0.1", args.port))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
        password = secrets.token_urlsafe(18)
        app = create_app(
            folder / "relay.sqlite3",
            password,
            coordinator,
            openai=OpenAIPlanner() if not args.temporary and enabled() else None,
        )
        invite = folder / "demo-passphrase"
        link = folder / "url"
        try:
            if args.temporary:
                app.state.temporary_cookie = "relay_temp_" + secrets.token_hex(16)
                signin = (
                    f"Synthetic email: {DEMO_EMAIL}\nTemporary passphrase: {password}"
                )
            else:
                invite.write_text(password + "\n")
                link.write_text(url + "\n")
                signin = f"Local synthetic passphrase file: {invite}"
            print(
                f"Relay at {url}\nCoordination: {coordinator.name}\n"
                f"Default planner: Rule-based simulation\n"
                f"{signin}",
                flush=True,
            )
            config = uvicorn.Config(
                app, proxy_headers=False, access_log=False, server_header=False
            )
            uvicorn.Server(config).run(sockets=[sock])
        finally:
            if not args.temporary:
                invite.unlink(missing_ok=True)
                link.unlink(missing_ok=True)


if __name__ == "__main__":
    serve()
