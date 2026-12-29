"""SQLite schema and short-lived connection helpers."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path


def connect(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


@contextmanager
def write(db: sqlite3.Connection):
    """Acquire the writer lock before reading versions or following references."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def schema(db: sqlite3.Connection):
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY NOT NULL,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            digest TEXT PRIMARY KEY NOT NULL,
            owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            csrf TEXT NOT NULL,
            expires_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS login_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            occurred_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS attempts_time ON login_attempts(occurred_at);
        CREATE TABLE IF NOT EXISTS customers (
            id TEXT PRIMARY KEY NOT NULL,
            owner_id TEXT NOT NULL REFERENCES users(id),
            name TEXT NOT NULL,
            contact TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            address TEXT NOT NULL,
            area TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
            UNIQUE(owner_id, id)
        );
        CREATE TABLE IF NOT EXISTS parts (
            id TEXT PRIMARY KEY NOT NULL,
            owner_id TEXT NOT NULL REFERENCES users(id),
            name TEXT NOT NULL,
            sku TEXT NOT NULL COLLATE NOCASE,
            stock INTEGER NOT NULL CHECK(stock BETWEEN 0 AND 999999),
            version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
            UNIQUE(owner_id, id),
            UNIQUE(owner_id, sku)
        );
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY NOT NULL,
            owner_id TEXT NOT NULL REFERENCES users(id),
            number INTEGER NOT NULL,
            title TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            technician TEXT NOT NULL DEFAULT '',
            scheduled_at TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('Scheduled','In progress','On hold','Completed')),
            priority TEXT NOT NULL CHECK(priority IN ('Low','Normal','High','Urgent')),
            part_id TEXT,
            quantity INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1 CHECK(version >= 1),
            CHECK((part_id IS NULL AND quantity = 0) OR
                  (part_id IS NOT NULL AND quantity BETWEEN 1 AND 999)),
            UNIQUE(owner_id, id),
            UNIQUE(owner_id, number),
            FOREIGN KEY(owner_id, customer_id) REFERENCES customers(owner_id, id),
            FOREIGN KEY(owner_id, part_id) REFERENCES parts(owner_id, id)
        );
        CREATE INDEX IF NOT EXISTS job_time ON jobs(owner_id, scheduled_at);
        CREATE INDEX IF NOT EXISTS job_customer ON jobs(owner_id, customer_id);
        CREATE INDEX IF NOT EXISTS job_part ON jobs(owner_id, part_id);
        -- Only seed() can register a disposable synthetic dispatch. Cascading
        -- deletion prevents a replacement job from inheriting this privilege.
        CREATE TABLE IF NOT EXISTS synthetic_dispatch (
            owner_id TEXT NOT NULL, job_id TEXT PRIMARY KEY, part_id TEXT NOT NULL,
            FOREIGN KEY(owner_id, job_id) REFERENCES jobs(owner_id, id) ON DELETE CASCADE,
            FOREIGN KEY(owner_id, part_id) REFERENCES parts(owner_id, id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS job_sequence (
            owner_id TEXT PRIMARY KEY NOT NULL REFERENCES users(id),
            last_number INTEGER NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS job_number AFTER INSERT ON jobs BEGIN
            INSERT INTO job_sequence(owner_id, last_number) VALUES(NEW.owner_id, NEW.number)
            ON CONFLICT(owner_id) DO UPDATE SET last_number=max(last_number, excluded.last_number);
        END;
    """)

    # Existing desks have no location data. Leave the area unset until an owner
    # chooses one, and preserve every existing address and record version.
    with write(db):
        area = db.execute(
            "SELECT 1 FROM pragma_table_info('customers') WHERE name='area'"
        ).fetchone()
        if area is None:
            db.execute("ALTER TABLE customers ADD COLUMN area TEXT NOT NULL DEFAULT ''")
