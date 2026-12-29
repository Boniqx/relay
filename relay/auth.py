"""Local identity provisioning, Argon2id verification and opaque, revocable sessions."""

import hashlib
import secrets
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from typing import Annotated
from uuid import uuid4

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .db import connect, write

router = APIRouter(prefix="/api")
COOKIE = "relay_openai_session"
SESSION_SECONDS = 8 * 60 * 60
DEMO_EMAIL = "alex@relay.example"


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=1, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=256)


class Identity(BaseModel):
    name: str
    email: str
    csrf: str
    coordinator: str
    planner: str


def identity(request: Request, user: sqlite3.Row, csrf: str) -> Identity:
    return Identity(
        name=user["name"],
        email=user["email"],
        csrf=csrf,
        coordinator=getattr(request.app.state.coordinator, "name", "unavailable"),
        planner=getattr(request.app.state.planner, "name", "Rule-based simulation"),
    )


def hash_password(password: str) -> str:
    if not 12 <= len(password) <= 256:
        raise ValueError("Use a generated passphrase of 12–256 characters.")
    kdf = Argon2id(
        salt=secrets.token_bytes(16),
        length=32,
        iterations=3,
        lanes=1,
        memory_cost=32768,
    )
    return kdf.derive_phc_encoded(password.encode())


def provision(db: sqlite3.Connection, password: str) -> tuple[str, bool]:
    """Called under a write transaction during a single-process demo launch."""
    existing = db.execute(
        "SELECT id FROM users WHERE email=?", (DEMO_EMAIL,)
    ).fetchone()
    owner = existing["id"] if existing else str(uuid4())
    db.execute(
        """INSERT INTO users(id, name, email, password_hash) VALUES (?, ?, ?, ?)
           ON CONFLICT(email) DO UPDATE SET password_hash=excluded.password_hash""",
        (owner, "Alex Morgan", DEMO_EMAIL, hash_password(password)),
    )
    db.execute("DELETE FROM sessions")
    return owner, existing is None


def connection(request: Request) -> Iterator[sqlite3.Connection]:
    with closing(connect(request.app.state.db_path)) as db:
        yield db


Database = Annotated[sqlite3.Connection, Depends(connection)]


def cookie_name(request: Request) -> str:
    # Loopback ports share cookies. Each temporary desk gets its own name.
    return getattr(request.app.state, "temporary_cookie", COOKIE)


def session_digest(request: Request) -> str:
    token = request.cookies.get(cookie_name(request), "")
    return hashlib.sha256(token.encode()).hexdigest()


def current(request: Request, db: Database) -> str:
    row = db.execute(
        """SELECT owner_id, csrf, name, email FROM sessions JOIN users ON users.id=sessions.owner_id
           WHERE digest=? AND expires_at>?""",
        (session_digest(request), int(time.time())),
    ).fetchone()
    if not row:
        raise HTTPException(401, "Sign in to continue.")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        supplied = request.headers.get("X-CSRF-Token", "")
        if not secrets.compare_digest(supplied.encode(), row["csrf"].encode()):
            raise HTTPException(403, "Session check failed. Refresh and try again.")
    request.state.identity = identity(request, row, row["csrf"])
    return row["owner_id"]


Current = Annotated[str, Depends(current)]


def reserve_attempt(db: sqlite3.Connection, source: str) -> int:
    # Count in-flight attempts before allocating Argon2 memory, including unknown emails.
    now = int(time.time())
    with write(db):
        db.execute("DELETE FROM login_attempts WHERE occurred_at<=?", (now - 60,))
        count = db.execute(
            "SELECT count(*) FROM login_attempts WHERE source=?", (source,)
        ).fetchone()[0]
        if count >= 8:
            raise HTTPException(
                429,
                "Too many attempts. Try again in a minute.",
                headers={"Retry-After": "60"},
            )
        return db.execute(
            "INSERT INTO login_attempts(source, occurred_at) VALUES(?, ?)",
            (source, now),
        ).lastrowid


@router.post("/login")
def login(body: Login, request: Request, response: Response, db: Database) -> Identity:
    attempt = reserve_attempt(db, request.client.host if request.client else "local")
    user = db.execute(
        "SELECT * FROM users WHERE email=?", (body.email.strip(),)
    ).fetchone()
    # Match password work for unknown identities, without an additional usable account.
    encoded = user["password_hash"] if user else request.app.state.dummy_hash
    try:
        Argon2id.verify_phc_encoded(body.password.get_secret_value().encode(), encoded)
    except InvalidKey:
        user = None
    if not user:
        raise HTTPException(401, "Email or passphrase is incorrect.")
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    now = int(time.time())
    with write(db):
        db.execute("DELETE FROM login_attempts WHERE id=?", (attempt,))
        db.execute(
            "DELETE FROM sessions WHERE digest=? OR expires_at<=?",
            (session_digest(request), now),
        )
        db.execute(
            "INSERT INTO sessions(digest, owner_id, csrf, expires_at) VALUES (?, ?, ?, ?)",
            (
                hashlib.sha256(token.encode()).hexdigest(),
                user["id"],
                csrf,
                now + SESSION_SECONDS,
            ),
        )
    key = cookie_name(request)
    response.set_cookie(
        key,
        token,
        max_age=SESSION_SECONDS if key == COOKIE else None,
        path="/api",
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )
    return identity(request, user, csrf)


@router.get("/me")
def me(request: Request, owner: Current) -> Identity:
    return request.state.identity


@router.post("/logout", status_code=204)
def logout(request: Request, owner: Current, db: Database) -> Response:
    db.execute(
        "DELETE FROM sessions WHERE digest=? AND owner_id=?",
        (session_digest(request), owner),
    )
    response = Response(status_code=204)
    response.delete_cookie(
        cookie_name(request),
        path="/api",
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )
    return response
