"""Entrypoint factory for Relay's single-process local desk."""

import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, db, maps, records, runs
from .seed import seed

BODY_LIMIT = 32 * 1024
STATIC = Path(__file__).with_name("static")
HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; "
        "script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; font-src 'self'"
    ),
}


def reject(status: int, detail: str):
    return JSONResponse({"detail": detail}, status_code=status, headers=HEADERS)


def create_app(
    db_path: str | Path, demo_password: str, coordinator, planner=None, *, openai=None
) -> FastAPI:
    provider, tile_origin = maps.configuration()
    page_headers = HEADERS.copy()
    if tile_origin:
        page_headers["Content-Security-Policy"] = HEADERS["Content-Security-Policy"].replace(
            "img-src 'self' data:;", f"img-src 'self' data: {tile_origin};"
        )
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.exists():
        path.touch(mode=0o600, exist_ok=False)
    with closing(db.connect(path)) as conn:
        db.schema(conn)
        runs.schema(conn)
        with db.write(conn):
            owner, fresh = auth.provision(conn, demo_password)
            if fresh:
                seed(conn, owner)

    app = FastAPI(
        title="Relay",
        debug=False,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.db_path = path
    app.state.coordinator = coordinator
    # The simulation seam is independent of the opt-in provider.
    app.state.planner = planner
    app.state.openai = openai
    app.state.dummy_hash = auth.hash_password(secrets.token_urlsafe(32))

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            headers = request.headers
            origin = headers.get("origin")
            if (
                origin is not None
                and origin != f"{request.url.scheme}://{request.url.netloc}"
            ) or (headers.get("sec-fetch-site", "same-origin") != "same-origin"):
                return reject(403, "Only requests from this desk are allowed.")
            has_body = (
                headers.get("content-length", "0") != "0"
                or "transfer-encoding" in headers
            )
            if (
                has_body
                and headers.get("content-type", "").partition(";")[0].lower()
                != "application/json"
            ):
                return reject(415, "Send a JSON request.")
        response = await call_next(request)
        if response.status_code == 413:
            return reject(413, "Request exceeds the 32 KiB limit.")
        response.headers.update(page_headers if request.url.path == "/" else HEADERS)
        return response

    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        # Never echo request bodies, particularly credentials or malformed JSON.
        first = exc.errors()[0]
        location = first["loc"]
        if request.url.path == "/api/login":
            return reject(422, "Enter an email and passphrase.")
        if first["type"] == "extra_forbidden":
            return reject(422, "Remove unexpected fields.")
        if first["type"] == "json_invalid":
            return reject(422, "Invalid JSON.")
        field = str(location[-1]).replace("_", " ") if len(location) > 1 else "record"
        if field == "record" and "quantity" in first["msg"]:
            return reject(
                422,
                "Select a part with a positive quantity or leave the quantity at zero.",
            )
        return reject(422, f"Check the {field} and try again.")

    @app.exception_handler(sqlite3.OperationalError)
    async def unavailable(request: Request, exc: sqlite3.OperationalError):
        return reject(503, "Database unavailable. Retry in a moment.")

    @app.exception_handler(sqlite3.IntegrityError)
    async def conflict(request: Request, exc: sqlite3.IntegrityError):
        return reject(
            409, "This change conflicts with another record. Refresh and try again."
        )

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/map", dependencies=[Depends(auth.current)])
    def map_settings() -> dict[str, str]:
        return provider

    app.include_router(auth.router, max_body_size=BODY_LIMIT)
    app.include_router(records.router, max_body_size=BODY_LIMIT)
    app.include_router(
        runs.router, max_body_size=BODY_LIMIT, dependencies=[Depends(auth.current)]
    )
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
