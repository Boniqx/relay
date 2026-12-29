"""Exercise temporary sign-in in memory, without opening any listener."""

import io
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from relay import __main__ as cli
from relay import auth


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.mark.parametrize(
    "extra",
    [
        ["--data", "unused"],
        ["--coordination", "redis"],
        ["--redis-port", "0"],
        ["--prefix", "unused"],
    ],
)
def test_temporary_rejects_storage_or_redis(monkeypatch, extra):
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdout=Terminal()))
    monkeypatch.setattr("sys.argv", ["relay", "--temporary", *extra])
    monkeypatch.setattr(cli, "launch", lambda *_: pytest.fail("unexpected launch"))
    with pytest.raises(SystemExit) as error:
        cli.serve()
    assert error.value.code == 2


def test_temporary_rejects_redirected_output(monkeypatch):
    output = io.StringIO()
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdout=output))
    monkeypatch.setattr("sys.argv", ["relay", "--temporary"])
    with pytest.raises(SystemExit) as error:
        cli.serve()
    assert error.value.code == 2
    assert not output.getvalue()


def test_temporary_is_private_disposable_and_offline(monkeypatch):
    sock = Mock()
    sock.getsockname.return_value = ("127.0.0.1", 8888)
    monkeypatch.setattr(
        cli, "socket", SimpleNamespace(socket=lambda: nullcontext(sock))
    )
    monkeypatch.setattr(
        cli, "enabled", lambda: pytest.fail("provider environment accessed")
    )
    monkeypatch.setattr(cli, "OpenAIPlanner", lambda: pytest.fail("provider created"))
    monkeypatch.setattr(
        cli, "RedisCoordinator", lambda *_: pytest.fail("Redis selected")
    )
    monkeypatch.setattr("sys.argv", ["relay", "--temporary"])
    folders, cookie_names = [], set()

    def simulated_server(server, sockets):
        assert sockets == [sock]
        sock.bind.assert_called_with(("127.0.0.1", 0))
        app = server.config.app
        folder = app.state.db_path.parent
        folders.append(folder)
        assert app.state.db_path.is_file() and folder.stat().st_mode & 0o077 == 0
        assert (
            not (folder / "demo-passphrase").exists() and not (folder / "url").exists()
        )
        assert app.state.openai is None and app.state.coordinator.name == "local"
        lines = terminal.getvalue().splitlines()
        assert lines[0] == "Relay at http://127.0.0.1:8888/"
        assert f"Synthetic email: {auth.DEMO_EMAIL}" in lines
        password = lines[-1].removeprefix("Temporary passphrase: ")
        with TestClient(app) as client:
            response = client.post(
                "/api/login", json={"email": auth.DEMO_EMAIL, "password": password}
            )
            assert response.status_code == 200
            client.headers["X-CSRF-Token"] = response.json()["csrf"]
            key = app.state.temporary_cookie
            assert key != auth.COOKIE and key in client.cookies
            assert "max-age" not in response.headers["set-cookie"].lower()
            cookie_names.add(key)
            assert client.get("/api/runs/modes").json() == {
                "simulation": True,
                "openai": False,
            }
            blocked = client.post(
                "/api/runs",
                headers={"Idempotency-Key": str(uuid4())},
                json={"job_id": str(uuid4()), "mode": "openai", "synthetic": True},
            )
            assert blocked.status_code == 503
            assert client.post("/api/logout").status_code == 204
            assert (
                key not in client.cookies and client.get("/api/me").status_code == 401
            )
        if len(folders) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.uvicorn.Server, "run", simulated_server)
    for _ in range(2):
        terminal = Terminal()
        monkeypatch.setattr("sys.stdout", terminal)
        cli.serve()
        assert not folders[-1].exists()
    assert len(set(folders)) == len(cookie_names) == 2
