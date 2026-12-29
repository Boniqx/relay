"""One bounded attempt = two read tools, one proposal and a mandatory human gate."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .auth import Current, Database
from .db import write
from .openai import OpenAIPlanner, RateLimited
from .planner import DemoPlanner, Facts, Planner, Proposal

router = APIRouter(prefix="/api/runs")
MAX_ATTEMPTS = 3
READY = {"Scheduled", "On hold"}


Mode = Literal["simulation", "openai"]


class Start(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: UUID
    mode: Mode = "simulation"
    synthetic: bool = Field(False, strict=True)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attempt: int = Field(strict=True, ge=1, le=MAX_ATTEMPTS)


class Retry(Decision):
    synthetic: bool = Field(False, strict=True)


class Plan(BaseModel):
    summary: str
    from_status: str
    job_version: int
    part_id: str
    part_name: str
    sku: str
    part_version: int
    quantity: int
    stock: int


class Step(BaseModel):
    at: str
    attempt: int
    tool: str
    detail: str


class Run(BaseModel):
    id: str
    job_id: str
    job_title: str
    number: int
    status: Literal["planning", "pending", "failed", "applied", "rejected"]
    attempt: int
    created_at: str
    planner: str
    mode: Mode
    inference: Literal["none", "fixture", "live"]
    live_inference: bool
    coordinator: str
    error: str | None
    plan: Plan | None
    trace: list[Step]


def schema(db: sqlite3.Connection):
    # The snapshot deliberately survives job/part deletion. Only an extant, same-owner,
    # version-matched pair can be acted on.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id),
            request_key TEXT NOT NULL, job_id TEXT NOT NULL, job_title TEXT NOT NULL,
            number INTEGER NOT NULL, created_at TEXT NOT NULL, planner TEXT NOT NULL,
            coordinator TEXT NOT NULL, attempt INTEGER NOT NULL CHECK(attempt BETWEEN 1 AND 3),
            status TEXT NOT NULL CHECK(status IN ('planning','pending','failed','applied','rejected')),
            plan TEXT, error TEXT,
            UNIQUE(owner_id, request_key)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS active_job ON runs(owner_id,job_id)
            WHERE status IN ('planning','pending');
        CREATE TABLE IF NOT EXISTS run_events (
            id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id),
            at TEXT NOT NULL, attempt INTEGER NOT NULL, tool TEXT NOT NULL, detail TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS event_history ON run_events(run_id,id);
    """)
    columns = {row["name"] for row in db.execute("PRAGMA table_info(runs)")}
    if "mode" not in columns:
        db.execute(
            "ALTER TABLE runs ADD COLUMN mode TEXT NOT NULL DEFAULT 'simulation'"
        )
    if "inference" not in columns:
        db.execute("ALTER TABLE runs ADD COLUMN inference TEXT NOT NULL DEFAULT 'none'")
    # Single-process desk. A crash can strand tool work, but cannot partly apply a plan.
    with write(db):
        for row in db.execute("SELECT * FROM runs WHERE status='planning'").fetchall():
            fail(db, row, "Planning was interrupted. No changes made.")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def event(db, run, tool: str, detail: str):
    db.execute(
        "INSERT INTO run_events(run_id, at, attempt, tool, detail) VALUES(?,?,?,?,?)",
        (run["id"], now(), run["attempt"], tool, detail),
    )


def fail(db, run, reason: str):
    db.execute(
        "UPDATE runs SET status='failed', error=? WHERE id=?", (reason, run["id"])
    )
    event(db, run, "failure", reason)


def owned(db, owner: str, run_id: str) -> sqlite3.Row:
    run = db.execute(
        "SELECT * FROM runs WHERE owner_id=? AND id=?", (owner, run_id)
    ).fetchone()
    if not run:
        raise HTTPException(404, "Run not found.")
    return run


def result(db, run) -> Run:
    steps = db.execute(
        "SELECT * FROM run_events WHERE run_id=? ORDER BY id", (run["id"],)
    )
    fields = dict(run)
    fields["live_inference"] = fields["inference"] == "live"
    fields["trace"] = [dict(row) for row in steps]
    fields["plan"] = json.loads(run["plan"]) if run["plan"] else None
    return Run.model_validate(fields)


def read_job(db, owner, job_id):
    return db.execute(
        """SELECT id, number, title, status, priority, quantity, part_id, version
           FROM jobs WHERE owner_id=? AND id=?""",
        (owner, job_id),
    ).fetchone()


def read_part(db, owner, part_id):
    return db.execute(
        "SELECT id, name, sku, stock, version FROM parts WHERE owner_id=? AND id=?",
        (owner, part_id),
    ).fetchone()


def check_eligible(db, owner, job_id):
    job = read_job(db, owner, job_id)
    if not job:
        raise HTTPException(404, "Job not found.")
    if job["status"] not in READY:
        raise HTTPException(409, "Choose a scheduled or on-hold job.")
    if db.execute(
        "SELECT 1 FROM runs WHERE owner_id=? AND job_id=? AND status IN ('planning','pending')",
        (owner, job_id),
    ).fetchone():
        raise HTTPException(
            409, "This job already has an active plan. Review it in Runs."
        )
    return job


def approved_fixture(db, owner, job, part):
    # The marker binds random seed IDs to this owner. Also pin the exact
    # outbound projection, independent of any editable text in these records.
    if not part or job["version"] != 1 or part["version"] != 1:
        return False
    expected = {
        1041: ("Scheduled", "Urgent", 1, "CAP-045", 12),
        1044: ("On hold", "High", 1, "RLY-024", 0),
    }
    fields = (
        job["status"],
        job["priority"],
        job["quantity"],
        part["sku"],
        part["stock"],
    )
    return expected.get(job["number"]) == fields and bool(
        db.execute(
            "SELECT 1 FROM synthetic_dispatch WHERE owner_id=? AND job_id=? AND part_id=?",
            (owner, job["id"], part["id"]),
        ).fetchone()
    )


def same_attempt(db, run):
    current = owned(db, run["owner_id"], run["id"])
    return current["status"] == "planning" and all(
        current[key] == run[key]
        for key in ("job_id", "attempt", "request_key", "mode", "created_at")
    )


def openai_proposal(db, run, planner, job, part):
    # Bind both reads to the authorized seed. No model argument enters a query.
    def checked_pair():
        current = read_job(db, run["owner_id"], run["job_id"])
        inventory = read_part(db, run["owner_id"], part["id"])
        if (
            current != job
            or inventory != part
            or not approved_fixture(db, run["owner_id"], current, inventory)
        ):
            raise ValueError
        return current, inventory

    @contextmanager
    def handoff():
        # Preflight and queuing are distinct. Revalidate under the writer lock at
        # worker launch. No database lock is held while waiting for a reply.
        with write(db):
            if not same_attempt(db, run):
                raise ValueError
            checked_pair()
            yield
            event(db, run, "openai_request", "Request handed to the transport worker.")

    def job_data():
        current, _ = checked_pair()
        return {key: current[key] for key in ("status", "priority", "quantity")}

    def inventory_data():
        _, inventory = checked_pair()
        return {"stock": inventory["stock"]}

    def record(tool, detail):
        with write(db):
            if not same_attempt(db, run):
                raise ValueError
            if tool in ("openai_preflight", "openai_result"):
                checked_pair()
            if tool == "openai_call":
                db.execute(
                    "UPDATE runs SET inference=? WHERE id=?",
                    (planner.source, run["id"]),
                )
            event(db, run, tool, detail)

    return planner.review(
        {"read_job": job_data, "read_part": inventory_data}, record, handoff
    )


def plan_under_lease(db, run, part_id, planner: Planner | OpenAIPlanner):
    openai = run["mode"] == "openai"
    with write(db):
        job = read_job(db, run["owner_id"], run["job_id"])
        if not job or job["status"] not in READY or job["part_id"] != part_id:
            fail(db, run, "The job changed. Review it before retrying.")
            return
        if not openai:
            event(
                db,
                run,
                "read_job",
                f"#{job['number']} · {job['title']} · {job['status']} · quantity {job['quantity']} · v{job['version']}",
            )
        part = read_part(db, run["owner_id"], part_id)
        if not part:
            fail(db, run, "Add a required part to the job and retry.")
            return
        if run["mode"] != "simulation" and not approved_fixture(
            db, run["owner_id"], job, part
        ):
            fail(
                db,
                run,
                "Choose the untouched synthetic job #1041 or #1044 in a fresh desk.",
            )
            return
        if not openai:
            event(
                db,
                run,
                "read_part",
                f"{part['sku']} · {part['stock']} in stock · v{part['version']}",
            )

    # Never hold a SQLite writer lock while waiting for a model.
    try:
        facts = Facts(
            status=job["status"],
            priority=job["priority"],
            quantity=job["quantity"],
            stock=part["stock"],
        )
        proposal = Proposal.model_validate(
            openai_proposal(db, run, planner, job, part)
            if openai
            else planner.propose(facts)
        )
    except Exception as error:  # noqa: BLE001 — Never expose raw provider or validation diagnostics.
        reason = "Planner unavailable or invalid response. No changes made."
        if isinstance(error, RateLimited):
            reason = "OpenAI quota or rate limit reached (429). No retry."
        elif isinstance(error, TimeoutError):
            reason = "Planner timed out. No changes made."
        with write(db):
            if same_attempt(db, run):
                fail(db, run, reason)
        return

    with write(db):
        if not same_attempt(db, run):
            return
        if openai and (
            not approved_fixture(db, run["owner_id"], job, part)
            or read_job(db, run["owner_id"], run["job_id"]) != job
            or read_part(db, run["owner_id"], part_id) != part
        ):
            fail(db, run, "Job or stock changed. No changes made.")
            return
        event(db, run, "propose_plan", proposal.summary)
        # A model cannot override the inventory constraint, choose IDs or specify writes.
        if facts.stock < facts.quantity:
            fail(
                db,
                run,
                f"Need {facts.quantity} × {part['sku']}, only {facts.stock} in stock. Restock and retry.",
            )
            return
        if proposal.decision != "dispatch":
            fail(
                db,
                run,
                "Planner advised holding this job. Review the trace.",
            )
            return
        plan = Plan(
            summary=proposal.summary,
            from_status=facts.status,
            job_version=job["version"],
            part_id=part_id,
            part_name=part["name"],
            sku=part["sku"],
            part_version=part["version"],
            quantity=facts.quantity,
            stock=facts.stock,
        )
        db.execute(
            "UPDATE runs SET status='pending', plan=?, job_title=? WHERE id=?",
            (plan.model_dump_json(), job["title"], run["id"]),
        )
        event(
            db,
            run,
            "request_approval",
            f"Issue {plan.quantity} × {plan.sku} and change {plan.from_status} to In progress.",
        )


def execute(
    db, run, part_id: str | None, planner: Planner | OpenAIPlanner, coordinator
) -> Run:
    # Different jobs sharing inventory contend on the same lease. If Redis was
    # selected, an outage fails closed. No implicit local fallback.
    key = f"part:{part_id}" if part_id else f"job:{run['job_id']}"
    try:
        with coordinator.lease(key) as acquired:
            if not acquired:
                with write(db):
                    fail(db, run, "Another run is checking this part. Retry shortly.")
            else:
                plan_under_lease(db, run, part_id, planner)
    except OSError:
        with write(db):
            # An unlock error after a committed result must not undo a decision.
            current = owned(db, run["owner_id"], run["id"])
            if current["status"] == "planning" and current["attempt"] == run["attempt"]:
                fail(
                    db,
                    current,
                    "Run coordination unavailable. Check the service and retry.",
                )
    return result(db, owned(db, run["owner_id"], run["id"]))


@router.get("/modes")
def modes(request: Request, owner: Current) -> dict[str, bool]:
    state = request.app.state
    return {
        "simulation": True,
        "openai": state.openai is not None,
    }


def select_planner(request: Request, mode: Mode, synthetic: bool):
    state = request.app.state
    if synthetic != (mode != "simulation"):
        raise HTTPException(422, "Confirm synthetic data for each model attempt.")
    if mode == "simulation":
        return state.planner or DemoPlanner()
    planner = state.openai
    if planner is None:
        raise HTTPException(503, "This planner is disabled on the server.")
    return planner


@router.post("")
def start(
    body: Start,
    request: Request,
    owner: Current,
    db: Database,
    idempotency_key: Annotated[UUID, Header()],
) -> Run:
    key, job_id = str(idempotency_key), str(body.job_id)
    coordinator = request.app.state.coordinator
    with write(db):
        existing = db.execute(
            "SELECT * FROM runs WHERE owner_id=? AND request_key=?", (owner, key)
        ).fetchone()
        if existing:
            if existing["job_id"] != job_id or existing["mode"] != body.mode:
                raise HTTPException(
                    409, "This request key is already bound to another job or mode."
                )
            return result(db, existing)
        planner = select_planner(request, body.mode, body.synthetic)
        job = check_eligible(db, owner, job_id)
        run_id = str(uuid4())
        db.execute(
            """INSERT INTO runs(id,owner_id,request_key,job_id,job_title,number,created_at,
               planner,coordinator,mode,attempt,status) VALUES (?,?,?,?,?,?,?,?,?,?,1,'planning')""",
            (
                run_id,
                owner,
                key,
                job_id,
                job["title"],
                job["number"],
                now(),
                planner.name,
                coordinator.name,
                body.mode,
            ),
        )
        run = owned(db, owner, run_id)
        event(db, run, "start", f"{planner.name} · {coordinator.name}")
    return execute(db, run, job["part_id"], planner, coordinator)


@router.get("")
def list_runs(owner: Current, db: Database) -> list[Run]:
    with db:
        db.execute("BEGIN")
        rows = db.execute(
            "SELECT * FROM runs WHERE owner_id=? ORDER BY rowid DESC", (owner,)
        )
        return [result(db, row) for row in rows]


@router.get("/{run_id}")
def get_run(run_id: UUID, owner: Current, db: Database) -> Run:
    with db:
        db.execute("BEGIN")
        return result(db, owned(db, owner, str(run_id)))


@router.post("/{run_id}/retry")
def retry(
    run_id: UUID, body: Retry, request: Request, owner: Current, db: Database
) -> Run:
    coordinator = request.app.state.coordinator
    with write(db):
        run = owned(db, owner, str(run_id))
        if run["mode"] == "openai":
            raise HTTPException(
                409, "OpenAI has a single attempt. Confirm a new run to try again."
            )
        if body.attempt < run["attempt"]:
            return result(db, run)  # replay of a previously accepted retry
        if (
            body.attempt != run["attempt"]
            or run["status"] != "failed"
            or run["attempt"] >= MAX_ATTEMPTS
        ):
            raise HTTPException(
                409,
                "Only a current failed attempt below the retry limit can be retried.",
            )
        planner = select_planner(request, run["mode"], body.synthetic)
        job = check_eligible(db, owner, run["job_id"])
        db.execute(
            """UPDATE runs SET status='planning',attempt=attempt+1,error=NULL,plan=NULL,
               planner=?,coordinator=?,job_title=?,inference='none' WHERE id=?""",
            (planner.name, coordinator.name, job["title"], run["id"]),
        )
        run = owned(db, owner, str(run_id))
        event(db, run, "retry", f"{planner.name} · {coordinator.name}")
    return execute(db, run, job["part_id"], planner, coordinator)


def check_review(run, body: Decision, final_state: str):
    if run["attempt"] != body.attempt or run["status"] not in ("pending", final_state):
        raise HTTPException(
            409, "This plan is no longer awaiting that decision. Refresh the run."
        )


@router.post("/{run_id}/reject")
def reject(run_id: UUID, body: Decision, owner: Current, db: Database) -> Run:
    with write(db):
        run = owned(db, owner, str(run_id))
        check_review(run, body, "rejected")
        if run["status"] == "pending":
            db.execute("UPDATE runs SET status='rejected' WHERE id=?", (run["id"],))
            event(db, run, "reject", "Owner declined the plan. No changes made.")
        return result(db, owned(db, owner, str(run_id)))


def apply(db, run, plan: Plan, coordinator: str) -> bool:
    """Called under BEGIN IMMEDIATE. Audit and both domain writes commit together."""
    owner = run["owner_id"]
    job = read_job(db, owner, run["job_id"])
    part = read_part(db, owner, plan.part_id)
    if (
        not job
        or not part
        or job["status"] not in READY
        or job["version"] != plan.job_version
        or part["version"] != plan.part_version
        or job["part_id"] != plan.part_id
        or job["quantity"] != plan.quantity
        or part["stock"] < plan.quantity
    ):
        fail(db, run, "Job or stock changed. Retry to build a fresh plan.")
        return False

    event(db, run, "approve", f"Owner approved this attempt · {coordinator}")
    db.execute(
        "UPDATE parts SET stock=stock-?, version=version+1 WHERE owner_id=? AND id=?",
        (plan.quantity, owner, plan.part_id),
    )
    event(
        db,
        run,
        "issue_part",
        f"{plan.sku} · {plan.stock} → {plan.stock - plan.quantity} in stock",
    )
    db.execute(
        "UPDATE jobs SET status='In progress', version=version+1 WHERE owner_id=? AND id=?",
        (owner, job["id"]),
    )
    event(db, run, "start_job", f"#{job['number']} · {job['status']} → In progress")
    db.execute("UPDATE runs SET status='applied' WHERE id=?", (run["id"],))
    return True


@router.post("/{run_id}/approve")
def approve(
    run_id: UUID, body: Decision, request: Request, owner: Current, db: Database
) -> Run:
    run = owned(db, owner, str(run_id))
    check_review(run, body, "applied")
    if run["status"] == "applied":
        return result(db, run)
    plan = Plan.model_validate_json(run["plan"])
    try:
        with request.app.state.coordinator.lease(f"part:{plan.part_id}") as acquired:
            if not acquired:
                raise HTTPException(409, "This part is busy. Refresh and try again.")
            with write(db):
                # Re-check identity, attempt and state after waiting for both locks.
                run = owned(db, owner, str(run_id))
                check_review(run, body, "applied")
                if run["status"] == "applied":
                    return result(db, run)
                applied = apply(db, run, plan, request.app.state.coordinator.name)
    except OSError:
        with write(db):
            run = owned(db, owner, str(run_id))
            if run["status"] == "applied" and run["attempt"] == body.attempt:
                return result(db, run)
            if run["status"] == "pending" and run["attempt"] == body.attempt:
                event(
                    db, run, "coordination_error", "Approval paused. No changes made."
                )
        raise HTTPException(
            503, "Run coordination unavailable. Refresh and try again."
        ) from None
    updated = owned(db, owner, str(run_id))
    if not applied:
        raise HTTPException(409, updated["error"])
    return result(db, updated)
