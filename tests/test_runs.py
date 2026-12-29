"""Synthetic data, mocked model transport and opt-in Redis integration on task-local loopback."""

import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from relay import auth, db, runs
from relay.coordination import LocalCoordinator, RedisCoordinator
from relay.main import create_app
from relay.planner import DemoPlanner, Proposal


def login(client, password, email=auth.DEMO_EMAIL):
    response = client.post("/api/login", json={"email": email, "password": password})
    assert response.status_code == 200
    client.headers["X-CSRF-Token"] = response.json()["csrf"]


@pytest.fixture
def desk(tmp_path):
    password = secrets.token_urlsafe(32)
    with TestClient(
        create_app(tmp_path / "test.db", password, LocalCoordinator())
    ) as client:
        login(client, password)
        yield client


@pytest.fixture
def job(desk):
    customer = desk.post(
        "/api/customers", json={"name": "Test site", "address": "101 Example St"}
    ).json()
    part = desk.post(
        "/api/parts", json={"sku": "TEST-001", "name": "Test part", "stock": 5}
    ).json()
    response = desk.post(
        "/api/jobs",
        json={
            "customer_id": customer["id"],
            "title": "Service visit",
            "scheduled_at": "2031-01-01T12:00",
            "part_id": part["id"],
            "quantity": 3,
        },
    )
    assert response.is_success
    return response.json()


def part(desk, job):
    return desk.get("/api/parts/" + job["part_id"]).json()


def edit(desk, kind, row, **changes):
    payload = {k: v for k, v in row.items() if k not in {"id", "number"}}
    response = desk.put(f"/api/{kind}/{row['id']}", json={**payload, **changes})
    assert response.is_success
    return response.json()


def start(desk, job, key=None, expected=200):
    response = desk.post(
        "/api/runs",
        json={"job_id": job["id"]},
        headers={"Idempotency-Key": key or str(uuid4())},
    )
    assert response.status_code == expected, response.text
    return response.json()


def decide(desk, run, action="approve", expected=200):
    response = desk.post(
        f"/api/runs/{run['id']}/{action}", json={"attempt": run["attempt"]}
    )
    assert response.status_code == expected, response.text
    return response.json()


def test_pending_idempotent_start_approval_and_apply(desk, job):
    key = str(uuid4())
    run = start(desk, job, key)
    assert run["status"] == "pending"
    assert [step["tool"] for step in run["trace"]] == [
        "start",
        "read_job",
        "read_part",
        "propose_plan",
        "request_approval",
    ]
    assert run["plan"]["quantity"] == 3
    assert not {"owner_id", "request_key"}.intersection(run)
    assert start(desk, job, key) == run
    start(desk, {"id": str(uuid4())}, key, 409)
    start(desk, job, expected=409)
    assert part(desk, job)["stock"] == 5
    assert desk.get("/api/jobs/" + job["id"]).json() == job
    applied = decide(desk, run)
    assert applied["status"] == "applied"
    assert decide(desk, run) == start(desk, job, key) == applied
    decide(desk, run, "reject", 409)
    assert part(desk, job)["stock"] == 2
    assert part(desk, job)["version"] == 2
    assert desk.get("/api/jobs/" + job["id"]).json()["status"] == "In progress"
    start(desk, job, expected=409)


def test_reject_and_replay(desk, job):
    run = start(desk, job)
    rejected = decide(desk, run, "reject")
    assert rejected["status"] == "rejected"
    assert decide(desk, run, "reject") == rejected
    decide(desk, run, expected=409)
    assert part(desk, job)["stock"] == 5
    assert desk.get("/api/jobs/" + job["id"]).json() == job


@pytest.mark.parametrize("kind", ["jobs", "parts"])
def test_changed_record_requires_fresh_plan_and_fresh_approval(desk, job, kind):
    run = start(desk, job)
    if kind == "jobs":
        edit(desk, "jobs", job, quantity=2)
    else:
        edit(desk, "parts", part(desk, job), stock=6)
    decide(desk, run, expected=409)
    assert desk.get("/api/runs/" + run["id"]).json()["status"] == "failed"
    assert part(desk, job)["stock"] == (5 if kind == "jobs" else 6)
    revised = decide(desk, run, "retry")
    assert revised["attempt"] == 2 and revised["status"] == "pending"
    assert decide(desk, run, "retry") == revised
    decide(desk, run, expected=409)
    assert decide(desk, revised)["status"] == "applied"
    assert part(desk, job)["stock"] == 3


def test_missing_part_shortage_restock(desk, job):
    missing = edit(desk, "jobs", job, part_id=None, quantity=0, status="On hold")
    run = start(desk, missing)
    assert run["status"] == "failed" and run["plan"] is None
    edit(desk, "jobs", missing, part_id=job["part_id"], quantity=6)
    shortage = decide(desk, run, "retry")
    assert shortage["status"] == "failed" and "in stock" in shortage["error"]
    decide(desk, shortage, expected=409)
    edit(desk, "parts", part(desk, job), stock=6)
    revised = decide(desk, shortage, "retry")
    assert revised["attempt"] == 3 and revised["status"] == "pending"
    assert {s["attempt"] for s in revised["trace"]} == {1, 2, 3}
    assert decide(desk, revised)["status"] == "applied"
    assert part(desk, job)["stock"] == 0


class Down:
    name = "redis"

    @contextmanager
    def lease(self, key):
        raise OSError("private diagnostic")
        yield


def test_coordination_is_required_and_failure_is_auditable(desk, job):
    desk.app.state.coordinator = Down()
    run = start(desk, job)
    assert run["status"] == "failed" and "coordination" in run["error"]
    assert "private diagnostic" not in str(run)
    desk.app.state.coordinator = LocalCoordinator()
    pending = decide(desk, run, "retry")
    desk.app.state.coordinator = Down()
    decide(desk, pending, expected=503)
    assert part(desk, job)["stock"] == 5
    paused = desk.get("/api/runs/" + run["id"]).json()
    assert (
        paused["status"] == "pending"
        and paused["trace"][-1]["tool"] == "coordination_error"
    )
    desk.app.state.coordinator = LocalCoordinator()
    assert decide(desk, pending)["status"] == "applied"


def test_contention_and_three_attempt_limit(desk, job):
    key = "part:" + job["part_id"]
    with desk.app.state.coordinator.lease(key) as locked:
        assert locked
        run = start(desk, job)
        for attempt in (1, 2):
            assert run["attempt"] == attempt and run["status"] == "failed"
            run = decide(desk, run, "retry")
    assert run["attempt"] == 3
    decide(desk, run, "retry", 409)
    pending = start(desk, job)
    with desk.app.state.coordinator.lease(key):
        decide(desk, pending, expected=409)
    assert part(desk, job)["stock"] == 5


def test_owner_boundary_and_strict_inputs(desk, job):
    run = start(desk, job)
    path = "/api/runs/" + run["id"]
    password = secrets.token_urlsafe(24)
    email = "test-owner@relay.example"
    with closing(db.connect(desk.app.state.db_path)) as conn:
        conn.execute(
            "INSERT INTO users VALUES(?,?,?,?)",
            (str(uuid4()), "Test owner", email, auth.hash_password(password)),
        )
    with TestClient(desk.app) as other:
        assert other.get(path).status_code == 401
        login(other, password, email)
        assert other.get("/api/runs").json() == []
        assert other.get(path).status_code == 404
        start(other, job, expected=404)
        for action in ("approve", "reject", "retry"):
            decide(other, run, action, 404)
    assert (
        desk.post(path + "/approve", json={"attempt": 1, "quantity": 20}).status_code
        == 422
    )
    assert (
        desk.post(
            path + "/approve", json={"attempt": 1}, headers={"X-CSRF-Token": ""}
        ).status_code
        == 403
    )
    assert desk.post("/api/runs", json={"job_id": job["id"]}).status_code == 422


def test_parallel_duplicate_while_planner_busy(desk, job):
    entered, release = Event(), Event()

    class Delayed(DemoPlanner):
        def propose(self, facts):
            entered.set()
            assert release.wait(5)
            return super().propose(facts)

    desk.app.state.planner = Delayed()
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(start, desk, job, key)
        try:
            assert entered.wait(5)
            duplicate = start(desk, job, key)
            assert duplicate["status"] == "planning"
            decide(desk, duplicate, expected=409)
        finally:
            release.set()
    assert first.result()["id"] == duplicate["id"]
    assert first.result()["status"] == "pending"
    assert len(desk.get("/api/runs").json()) == 1


def test_db_error_rolls_back_both_updates_and_audit(desk, job):
    run = start(desk, job)
    with closing(db.connect(desk.app.state.db_path)) as conn:
        conn.execute(
            "CREATE TRIGGER stop BEFORE UPDATE ON jobs BEGIN SELECT RAISE(ABORT,'test'); END"
        )
        decide(desk, run, expected=409)
        assert part(desk, job)["stock"] == 5
        assert desk.get("/api/runs/" + run["id"]).json() == run
        conn.execute("DROP TRIGGER stop")
    assert decide(desk, run)["status"] == "applied"


def test_startup_recovers_interrupted_work(desk, job):
    run = start(desk, job)
    with closing(db.connect(desk.app.state.db_path)) as conn:
        conn.execute(
            "UPDATE runs SET status='planning',plan=NULL WHERE id=?", (run["id"],)
        )
        runs.schema(conn)
    interrupted = desk.get("/api/runs/" + run["id"]).json()
    assert interrupted["status"] == "failed" and "interrupted" in interrupted["error"]
    assert decide(desk, interrupted, "retry")["status"] == "pending"


def test_no_local_model_mode_or_implicit_provider(desk, job):
    assert desk.get("/api/runs/modes").json() == {"simulation": True, "openai": False}
    result = desk.post(
        "/api/runs",
        json={"job_id": job["id"], "mode": "local", "synthetic": True},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert result.status_code == 422
    assert desk.get("/api/runs").json() == []


def test_planner_cannot_overrule_stock_or_supply_payload(desk, job, monkeypatch):
    model = DemoPlanner()
    desk.app.state.planner = model
    monkeypatch.setattr(
        model,
        "propose",
        lambda facts: {"decision": "dispatch", "summary": "Fake", "quantity": 1},
    )
    failed = start(desk, job)
    assert failed["status"] == "failed" and failed["plan"] is None
    edit(desk, "parts", part(desk, job), stock=1)
    monkeypatch.setattr(
        model,
        "propose",
        lambda facts: Proposal(decision="dispatch", summary="Issue parts."),
    )
    retry = decide(desk, failed, "retry")
    assert retry["status"] == "failed" and "in stock" in retry["error"]
    decide(desk, retry, expected=409)
    assert part(desk, job)["stock"] == 1


def test_two_jobs_cannot_spend_the_same_stock(desk, job):
    payload = {k: v for k, v in job.items() if k not in {"id", "number", "version"}}
    second = desk.post(
        "/api/jobs", json={**payload, "title": "Second service visit"}
    ).json()
    pending = start(desk, job)
    other = start(desk, second)
    assert decide(desk, pending)["status"] == "applied"
    decide(desk, other, expected=409)
    assert part(desk, job)["stock"] == 2
    assert desk.get("/api/jobs/" + second["id"]).json() == second
    assert decide(desk, other, "retry")["status"] == "failed"


@pytest.fixture
def redis_pair():
    # Explicitly opt in to the verified test endpoint. Never discover other servers.
    port = os.getenv("RELAY_TEST_REDIS_PORT")
    if not port:
        pytest.skip("Set RELAY_TEST_REDIS_PORT for the isolated integration tests.")
    if port != "51892":
        pytest.fail("Use only the designated task-local Redis port 51892.")
    prefix = f"relay-test:{uuid4()}"
    first = RedisCoordinator(port=int(port), prefix=prefix)
    second = RedisCoordinator(port=int(port), prefix=prefix)
    return first, second, prefix


def test_redis_contention_retry_and_approval(desk, job, redis_pair):
    app_client, peer, prefix = redis_pair
    desk.app.state.coordinator = app_client
    key = "part:" + job["part_id"]
    request_key = str(uuid4())
    with peer.lease(key) as locked:
        assert locked
        assert app_client.command("EXISTS", f"{prefix}:{key}") == b":1"
        failed = start(desk, job, request_key)
        assert failed["status"] == "failed" and failed["coordinator"] == "redis"
        assert failed["trace"][-1]["tool"] == "failure"
        assert "Another run" in failed["error"]
        assert start(desk, job, request_key) == failed
        assert part(desk, job)["stock"] == 5
        with app_client.lease(key) as interrupted:
            assert (
                not interrupted
            )  # the failed request did not release the peer's lease

    pending = decide(desk, failed, "retry")
    assert pending["attempt"] == 2 and pending["status"] == "pending"
    assert pending["coordinator"] == "redis" and pending["error"] is None
    assert [step["tool"] for step in pending["trace"]][-5:] == [
        "retry",
        "read_job",
        "read_part",
        "propose_plan",
        "request_approval",
    ]
    assert decide(desk, failed, "retry") == start(desk, job, request_key) == pending
    with peer.lease(key) as locked:
        assert locked
        assert "busy" in decide(desk, pending, expected=409)["detail"]
        assert desk.get("/api/runs/" + pending["id"]).json() == pending
        assert part(desk, job)["stock"] == 5
        assert desk.get("/api/jobs/" + job["id"]).json() == job
    applied = decide(desk, pending)
    assert applied["status"] == "applied"
    assert decide(desk, pending) == start(desk, job, request_key) == applied
    assert part(desk, job)["stock"] == 2
    assert desk.get("/api/jobs/" + job["id"]).json()["status"] == "In progress"
    assert app_client.command("EXISTS", f"{prefix}:{key}") == b":0"


def test_redis_expired_holder_cannot_unlock_successor(redis_pair):
    first, second, prefix = redis_pair
    key = f"part:{uuid4()}"
    with ExitStack() as old:
        assert old.enter_context(first.lease(key, ttl=1))
        time.sleep(1.1)  # Allow Redis to expire this short lease on its own.
        with second.lease(key) as acquired:
            assert acquired
            old.close()  # Late compare-and-delete must preserve the new token.
            assert second.command("EXISTS", f"{prefix}:{key}") == b":1"
            with first.lease(key) as stolen:
                assert not stolen
    assert second.command("EXISTS", f"{prefix}:{key}") == b":0"


def test_redis_client_network_failure_and_recovery(desk, job, redis_pair, monkeypatch):
    """Inject transport loss on this client only. Do not disturb the actual server."""
    client, peer, prefix = redis_pair
    key = f"{prefix}:part:{job['part_id']}"
    desk.app.state.coordinator = client

    def timeout(*args, **kwargs):
        raise TimeoutError("Simulated transport timeout")

    with monkeypatch.context() as patch:
        patch.setattr(client, "command", timeout)
        failed = start(desk, job)
    assert failed["status"] == "failed" and "coordination" in failed["error"]
    assert peer.command("EXISTS", key) == b":0"
    assert part(desk, job)["stock"] == 5
    pending = decide(desk, failed, "retry")
    assert pending["status"] == "pending" and pending["attempt"] == 2
    with monkeypatch.context() as patch:
        patch.setattr(client, "command", timeout)
        decide(desk, pending, expected=503)
    paused = desk.get("/api/runs/" + pending["id"]).json()
    assert (
        paused["status"] == "pending"
        and paused["trace"][-1]["tool"] == "coordination_error"
    )
    assert part(desk, job)["stock"] == 5
    assert desk.get("/api/jobs/" + job["id"]).json() == job
    assert decide(desk, pending)["status"] == "applied"
    assert part(desk, job)["stock"] == 2
    assert peer.command("EXISTS", key) == b":0"


def test_redis_scope_is_checked_before_io(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("An invalid scope must not open a socket")

    monkeypatch.setattr("relay.coordination.socket.create_connection", forbidden)
    with pytest.raises(ValueError):
        RedisCoordinator(51892, "unscoped")
    scoped = RedisCoordinator(51892, f"relay-test:{uuid4()}")
    with pytest.raises(ValueError):
        scoped.command("EXISTS", "out-of-scope")
    with pytest.raises(ValueError):
        scoped.command("UNSUPPORTED")


def test_approval_records_actual_coordinator_after_mode_change(desk, job, redis_pair):
    run = start(desk, job)
    assert run["coordinator"] == "local"
    client, peer, prefix = redis_pair
    desk.app.state.coordinator = client
    applied = decide(desk, run)
    assert applied["status"] == "applied"
    assert next(step for step in applied["trace"] if step["tool"] == "approve")[
        "detail"
    ].endswith("redis")
    assert peer.command("EXISTS", f"{prefix}:part:{job['part_id']}") == b":0"
