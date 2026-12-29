"""Service areas are optional district labels, never geocoded locations."""

from contextlib import closing
from uuid import uuid4

import test_runs

from relay import db

desk = test_runs.desk  # Existing disposable, authenticated ASGI fixture.
SITE = {"name": "Lantern Press", "address": "Bronze Yard, Bay 3, Portland, OR"}


def test_seed_areas_and_job_search(desk):
    customers = desk.get("/api/customers").json()
    assert len(customers) == 10
    assert {row["area"] for row in customers} == {
        "Pearl District",
        "Old Town",
        "Downtown",
        "Goose Hollow",
        "South Waterfront",
        "Lloyd District",
        "Kerns",
        "Buckman",
        "Hosford-Abernethy",
        "Northwest District",
    }
    assert all(row["address"].endswith(", Portland, OR") for row in customers)
    [juniper] = desk.get("/api/customers", params={"q": "pEaRl DiSTrIcT"}).json()
    assert juniper["name"] == "Juniper House"
    jobs = desk.get("/api/jobs", params={"q": "pearl district"}).json()
    assert any(job["number"] == 1041 for job in jobs)
    assert all(job["customer_id"] == juniper["id"] for job in jobs)


def test_set_edit_clear_and_legacy_omission(desk):
    created = desk.post("/api/customers", json={**SITE, "area": "Buckman"})
    assert created.status_code == 201 and created.json()["area"] == "Buckman"
    url = "/api/customers/" + created.json()["id"]
    assert desk.get(url).json() == created.json()
    changed = desk.put(url, json={**SITE, "area": "Old Town", "version": 1})
    assert changed.json()["area"] == "Old Town"
    assert changed.json() in desk.get("/api/customers?q=old%20town").json()
    assert changed.json() not in desk.get("/api/customers?q=buckman").json()
    assert desk.put(url, json={**SITE, "area": "", "version": 1}).status_code == 409
    legacy = desk.put(url, json={**SITE, "version": 2})
    assert legacy.json()["area"] == "Old Town"
    cleared = desk.put(url, json={**SITE, "version": 3, "area": ""})
    assert cleared.json()["area"] == "" and desk.get(url).json() == cleared.json()


def test_unknown_areas_are_rejected_and_not_persisted(desk):
    row = desk.post("/api/customers", json=SITE).json()
    assert row["area"] == ""
    url = "/api/customers/" + row["id"]
    for value in (None, 5, {}, "old town", " Pearl District ", "Riverside"):
        fields = {**SITE, "area": value}
        assert desk.post("/api/customers", json=fields).status_code == 422
        assert desk.put(url, json={**fields, "version": 1}).status_code == 422
    assert desk.get(url).json() == row
    assert desk.get("/api/customers?q=Lantern").json() == [row]


def test_area_search_and_writes_exclude_other_owners(desk):
    other = str(uuid4())
    with closing(db.connect(desk.app.state.db_path)) as conn:
        # A second synthetic desk with the same area. No second login needed.
        conn.execute(
            "INSERT INTO users(id, name, email, password_hash) VALUES(?,?,?,?)",
            (other, "Other owner", "other@relay.example", "!"),
        )
        foreign = str(uuid4())
        conn.execute(
            """INSERT INTO customers(id, owner_id, name, address, area)
               VALUES(?,?,?,?,?)""",
            (foreign, other, SITE["name"], SITE["address"], "Kerns"),
        )
    [result] = desk.get("/api/customers?q=Kerns").json()
    assert result["id"] != foreign
    url = "/api/customers/" + foreign
    assert desk.get(url).status_code == 404
    update = {**SITE, "version": 1, "area": "Buckman"}
    assert desk.put(url, json=update).status_code == 404
    assert desk.delete(url + "?version=1").status_code == 404


def test_upgrade_preserves_existing_addresses_versions_and_future_selections(tmp_path):
    with closing(db.connect(tmp_path / "legacy.sqlite")) as conn:
        conn.executescript("""
            CREATE TABLE customers (
                id TEXT PRIMARY KEY, owner_id TEXT, name TEXT, contact TEXT,
                email TEXT, phone TEXT, address TEXT, version INTEGER,
                UNIQUE(owner_id, id)
            );
            INSERT INTO customers(id, owner_id, name, address, version)
            VALUES('legacy', 'owner', 'Lantern Press', 'Bronze Yard, Bay 3', 4);
        """)
        db.schema(conn)
        record = conn.execute("SELECT address, version, area FROM customers").fetchone()
        assert tuple(record) == ("Bronze Yard, Bay 3", 4, "")
        conn.execute("UPDATE customers SET area='Kerns' WHERE id='legacy'")
        db.schema(conn)
        assert conn.execute("SELECT area FROM customers").fetchone()[0] == "Kerns"
