"""Exercise Relay through ASGI against a fresh on-disk SQLite database per test."""

import secrets
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

import pytest
from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from fastapi.testclient import TestClient

from relay.auth import COOKIE, DEMO_EMAIL, hash_password
from relay.coordination import LocalCoordinator
from relay.db import connect
from relay.main import create_app

SITE = {"name": "Lark Hall", "address": "5 Slate Way"}
PART = {"name": "Fixture", "sku": "w-9", "stock": 2}
WHEN = "2026-11-20T12:30"


@pytest.fixture
def desk(tmp_path):
    password = secrets.token_urlsafe(24)
    app = create_app(tmp_path / "core.sqlite", password, LocalCoordinator())
    with TestClient(app) as client:
        yield client, password


def signin(client, password, email=DEMO_EMAIL):
    r = client.post("/api/login", json={"email": email, "password": password})
    assert r.status_code == 200
    identity = r.json()
    client.headers["X-CSRF-Token"] = identity["csrf"]
    return identity


@pytest.fixture
def signed_in(desk):
    client, password = desk
    signin(client, password)
    return client


def create(client, table, fields):
    r = client.post("/api/" + table, json=fields)
    assert r.status_code == 201, r.text
    assert "owner_id" not in r.json() and r.json()["version"] == 1
    return r.json()


def fixtures(client):
    customer = create(client, "customers", SITE)
    part = create(client, "parts", PART)
    fields = {
        "title": "Repair faucet",
        "scheduled_at": WHEN,
        "customer_id": customer["id"],
        "part_id": part["id"],
        "quantity": 2,
        "priority": "High",
    }
    return customer, part, create(client, "jobs", fields), fields


def test_argon2id_verification_and_per_hash_salt():
    password = secrets.token_urlsafe(24)
    first = hash_password(password)
    assert first.startswith("$argon2id$") and hash_password(password) != first
    Argon2id.verify_phc_encoded(password.encode(), first)
    with pytest.raises(InvalidKey):
        Argon2id.verify_phc_encoded(secrets.token_bytes(32), first)
    with pytest.raises(ValueError):
        hash_password("short")


def test_deny_by_default_and_browser_headers(desk):
    client, password = desk
    for path in ("me", "jobs", "customers", "parts", "runs"):
        assert client.get(f"/api/{path}").status_code == 401
    for path in ("jobs", "customers", "parts", "runs", "logout"):
        assert client.post(f"/api/{path}", json={}).status_code == 401
    assert client.get("/openapi.json").status_code == 404
    assert (
        client.get("/api/me", headers={"Host": "elsewhere.example"}).status_code == 400
    )
    login = {"email": DEMO_EMAIL, "password": password}
    for head in (
        {"Origin": "https://foreign.example"},
        {"Sec-Fetch-Site": "cross-site"},
    ):
        assert client.post("/api/login", json=login, headers=head).status_code == 403
    assert client.post("/api/login", content=b"{}").status_code == 415
    r = client.post("/api/login", json=login)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert "default-src 'none'" in r.headers["content-security-policy"]
    assert (
        "HttpOnly" in r.headers["set-cookie"]
        and "SameSite=strict" in r.headers["set-cookie"]
    )
    assert "Secure" not in r.headers["set-cookie"]
    assert (
        r.json()["coordinator"] == "local"
        and r.json()["planner"] == "Rule-based simulation"
    )
    assert set(r.json()) == {"email", "name", "csrf", "coordinator", "planner"}
    assert client.get("/api/me").json() == r.json()
    assert client.post("/api/customers", json=SITE).status_code == 403
    assert (
        client.post("/api/logout", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    )
    with TestClient(client.app, base_url="https://localhost") as tls:
        assert "Secure" in tls.post("/api/login", json=login).headers["set-cookie"]


def test_login_throttle_and_no_credential_echo(desk):
    client, password = desk
    r = client.post(
        "/api/login", json={"email": DEMO_EMAIL, "password": password, "role": "admin"}
    )
    assert r.status_code == 422 and password not in r.text
    unknown = {"email": "unknown@relay.example", "password": password}
    wrong = {"email": DEMO_EMAIL, "password": secrets.token_urlsafe(16)}
    errors = [client.post("/api/login", json=body) for body in (unknown, wrong) * 4]
    assert all(
        r.status_code == 401 and r.json() == errors[0].json() and password not in r.text
        for r in errors
    )
    denied = client.post("/api/login", json={"email": DEMO_EMAIL, "password": password})
    assert denied.status_code == 429 and int(denied.headers["Retry-After"]) == 60
    with closing(connect(client.app.state.db_path)) as db:
        db.execute("UPDATE login_attempts SET occurred_at=0")
    signin(client, password)


def test_cookie_rotation_expiry_and_logout(desk):
    client, password = desk
    identity = signin(client, password)
    first = client.cookies[COOKIE]
    updated = signin(client, password)
    second = client.cookies[COOKIE]
    assert second != first and identity["csrf"] != updated["csrf"]
    with closing(connect(client.app.state.db_path)) as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 1
        assert db.execute("SELECT digest FROM sessions").fetchone()[0] != second
        assert db.execute("SELECT password_hash FROM users").fetchone()[0] != password
    with TestClient(client.app) as stale:
        stale.cookies.set(COOKIE, first)
        assert stale.get("/api/me").status_code == 401
        assert client.post("/api/logout").status_code == 204
        assert COOKIE not in client.cookies
        stale.cookies.set(COOKIE, second)
        assert stale.get("/api/me").status_code == 401
    signin(client, password)
    with closing(connect(client.app.state.db_path)) as db:
        db.execute("UPDATE sessions SET expires_at=0")
    assert client.get("/api/jobs").status_code == 401


def test_request_limits_and_bad_json(signed_in):
    client = signed_in
    for data in (b"x" * 32769, iter([b"x" * 16384, b"x" * 16385])):
        r = client.post(
            "/api/customers", content=data, headers={"Content-Type": "application/json"}
        )
        assert r.status_code == 413 and "32 KiB" in r.json()["detail"]
    r = client.post(
        "/api/parts",
        content=b'{"sku":"test"',
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


def test_full_crud_search_conflicts_and_references(signed_in):
    client = signed_in
    customer, part, job, fields = fixtures(client)
    assert part["sku"] == "W-9"
    assert client.post("/api/parts", json={**PART, "sku": "W-9"}).status_code == 409
    assert client.get("/api/customers", params={"q": "sLatE"}).json() == [customer]
    assert client.get("/api/customers", params={"q": "%' OR 1=1 --"}).json() == []
    assert client.get("/api/parts", params={"q": "w-9"}).json() == [part]
    assert client.get(
        "/api/jobs", params={"q": "LARK", "status": "Scheduled", "priority": "High"}
    ).json() == [job]
    assert (
        client.get("/api/jobs", params={"q": "LARK", "status": "Completed"}).json()
        == []
    )
    assert client.get("/api/jobs?priority=unknown").status_code == 422
    items = (
        ("customers", customer, {**SITE, "contact": "Nico"}),
        ("parts", part, {**PART, "stock": 4}),
        ("jobs", job, {**fields, "status": "On hold"}),
    )
    for table, row, body in items:
        url = f"/api/{table}/{row['id']}"
        assert client.get(url).json() == row
        if table != "jobs":
            assert client.delete(url + "?version=1").status_code == 409
        changed = client.put(url, json={**body, "version": 1}).json()
        assert changed["version"] == 2 and changed["id"] == row["id"]
        assert client.get(url).json() == changed
        assert client.put(url, json={**body, "version": 1}).status_code == 409
        assert client.delete(url + "?version=1").status_code == 409
        assert client.delete(url).status_code == 422
    for table, row, _ in reversed(items):
        url = f"/api/{table}/{row['id']}"
        assert client.delete(url + "?version=2").status_code == 204
        assert client.get(url).status_code == 404
    next_job = fixtures(client)[2]
    assert next_job["number"] == job["number"] + 1


def test_input_boundaries(signed_in):
    client = signed_in
    _, _, job, fields = fixtures(client)
    for table, base, bad in (
        (
            "customers",
            SITE,
            [
                {"name": " "},
                {"email": "invalid"},
                {"address": ""},
                {"phone": "-----.-"},
            ],
        ),
        (
            "parts",
            PART,
            [
                {"stock": -1},
                {"sku": "a b"},
                {"stock": 2.1},
                {"stock": "4"},
                {"stock": True},
            ],
        ),
        (
            "jobs",
            fields,
            [
                {"status": "invalid"},
                {"priority": "invalid"},
                {"quantity": 0},
                {"part_id": None},
                {"scheduled_at": "2026-02-31T18:00"},
                {"scheduled_at": WHEN + "Z"},
                {"notes": "x" * 2001},
            ],
        ),
    ):
        for invalid in [
            *bad,
            {"owner_id": str(uuid4())},
            {"version": 2},
            {"id": str(uuid4())},
        ]:
            r = client.post(f"/api/{table}", json={**base, **invalid})
            assert r.status_code == 422, (table, invalid)
            assert isinstance(r.json()["detail"], str)
    assert client.put(f"/api/jobs/{job['id']}", json=fields).status_code == 422
    assert (
        client.post(
            "/api/jobs", json={**fields, "customer_id": str(uuid4())}
        ).status_code
        == 404
    )
    no_part = create(client, "jobs", {**fields, "part_id": None, "quantity": 0})
    assert no_part["part_id"] is None


def test_cross_owner_objects_links_and_database_guards(signed_in):
    client = signed_in
    customer, part, job, fields = fixtures(client)
    owner, email, password = (
        str(uuid4()),
        "tess@relay.example",
        secrets.token_urlsafe(24),
    )
    with closing(connect(client.app.state.db_path)) as db:
        db.execute(
            "INSERT INTO users(id,name,email,password_hash) VALUES(?,?,?,?)",
            (owner, "Tess", email, hash_password(password)),
        )
    with TestClient(client.app) as other:
        signin(other, password, email)
        for table, row, body in (
            ("customers", customer, SITE),
            ("parts", part, PART),
            ("jobs", job, fields),
        ):
            url = f"/api/{table}/{row['id']}"
            assert other.get("/api/" + table).json() == []
            assert other.get(url).status_code == 404
            assert other.put(url, json={**body, "version": 1}).status_code == 404
            assert other.delete(url + "?version=1").status_code == 404
            assert client.get(url).json() == row
        local_site = create(other, "customers", SITE)
        local_part = create(other, "parts", PART)
        local_fields = {
            **fields,
            "customer_id": local_site["id"],
            "part_id": local_part["id"],
        }
        local_job = create(other, "jobs", local_fields)
        for key in ("customer_id", "part_id"):
            foreign = {**local_fields, key: fields[key]}
            assert other.post("/api/jobs", json=foreign).status_code == 404
            assert (
                other.put(
                    f"/api/jobs/{local_job['id']}", json={**foreign, "version": 1}
                ).status_code
                == 404
            )
        with (
            closing(connect(client.app.state.db_path)) as db,
            pytest.raises(sqlite3.IntegrityError),
        ):
            db.execute(
                "UPDATE jobs SET part_id=? WHERE id=?", (part["id"], local_job["id"])
            )


def test_concurrent_edits_detect_lost_update(signed_in):
    client = signed_in
    part = create(client, "parts", PART)
    url = f"/api/parts/{part['id']}"

    def edit(stock):
        return client.put(url, json={**PART, "stock": stock, "version": 1}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(edit, [6, 7])) == [200, 409]
    saved = client.get(url).json()
    assert saved["version"] == 2 and saved["stock"] in {6, 7}


def test_restart_persists_records_rotates_password_and_revokes_sessions(desk):
    client, password = desk
    signin(client, password)
    customer = create(client, "customers", SITE)
    records = client.get("/api/customers").json()
    new_password = secrets.token_urlsafe(24)
    restarted = create_app(client.app.state.db_path, new_password, LocalCoordinator())
    assert client.get("/api/me").status_code == 401
    with TestClient(restarted) as fresh:
        assert (
            fresh.post(
                "/api/login", json={"email": DEMO_EMAIL, "password": password}
            ).status_code
            == 401
        )
        signin(fresh, new_password)
        assert fresh.get("/api/customers").json() == records
        assert fresh.get(f"/api/customers/{customer['id']}").json() == customer
