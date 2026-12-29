"""Owner-scoped dispatch records. All SQL identifiers originate in these declarations."""

import re
import sqlite3
from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .auth import Current, Database, current
from .db import write

router = APIRouter(prefix="/api", dependencies=[Depends(current)])
Status = Literal["Scheduled", "In progress", "On hold", "Completed"]
Priority = Literal["Low", "Normal", "High", "Urgent"]
ServiceArea = Literal[
    "",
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
]
Name = Annotated[str, Field(min_length=1, max_length=120)]
Version = Annotated[int, Field(ge=1, le=2**63 - 1)]
Search = Annotated[str, Query(max_length=120)]
Identifier = Annotated[
    str, Field(pattern=r"^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$")
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)

    @field_validator("*", mode="before")
    @classmethod
    def printable(cls, value):
        if isinstance(value, str) and re.search(
            r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", value
        ):
            raise ValueError("Remove control characters.")
        return value


class Customer(Input):
    name: Name
    contact: str = Field(default="", max_length=80)
    email: str = Field(
        default="", max_length=254, pattern=r"^(|[^\s@]+@[^\s@.]+(\.[^\s@.]+)+)$"
    )
    phone: str = Field(default="", max_length=30, pattern=r"^(|[+0-9 ().-]{7,30})$")
    address: str = Field(min_length=1, max_length=200)
    area: ServiceArea = ""

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, value: str) -> str:
        if value and sum(ch.isdigit() for ch in value) < 7:
            raise ValueError("Enter at least seven digits.")
        return value


class CustomerUpdate(Customer):
    version: Version


class CustomerOut(CustomerUpdate):
    id: str


class Part(Input):
    name: Name
    sku: str = Field(
        min_length=1, max_length=40, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._/-]*$"
    )
    stock: int = Field(ge=0, le=999999)

    @field_validator("sku")
    @classmethod
    def normalize_sku(cls, value: str) -> str:
        return value.upper()


class PartUpdate(Part):
    version: Version


class PartOut(PartUpdate):
    id: str


class Job(Input):
    title: Name
    customer_id: Identifier
    technician: str = Field(default="", max_length=80)
    scheduled_at: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}$")
    status: Status = "Scheduled"
    priority: Priority = "Normal"
    part_id: Identifier | None = None
    quantity: int = Field(default=0, ge=0, le=999)
    notes: str = Field(default="", max_length=2000)

    @field_validator("scheduled_at")
    @classmethod
    def valid_time(cls, value: str) -> str:
        datetime.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def valid_quantity(self) -> Self:
        if (self.part_id is None) != (self.quantity == 0):
            raise ValueError(
                "Choose a part with a positive quantity or set the quantity to zero."
            )
        return self


class JobUpdate(Job):
    version: Version


class JobOut(JobUpdate):
    id: str
    number: int


def lookup(db: sqlite3.Connection, owner: str, table: str, record_id: str) -> dict:
    row = db.execute(
        f"SELECT * FROM {table} WHERE owner_id=? AND id=?", (owner, record_id)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Record not found.")
    record = dict(row)
    del record["owner_id"]
    return record


def check_version(record: dict, version: int):
    if record["version"] != version:
        raise HTTPException(409, "This record changed. Refresh before trying again.")


def save(
    db: sqlite3.Connection,
    owner: str,
    table: str,
    body: Input,
    record_id: str | None = None,
) -> dict:
    # Only validated model fields can form an SQL column name. Values remain bound.
    fields = body.model_dump()
    with write(db):
        if record_id:
            check_version(lookup(db, owner, table, record_id), fields.pop("version"))
            # Older clients omit this field. Clearing an area is explicit.
            if isinstance(body, Customer) and "area" not in body.model_fields_set:
                fields.pop("area")
        if isinstance(body, Job):
            lookup(db, owner, "customers", body.customer_id)
            if body.part_id:
                lookup(db, owner, "parts", body.part_id)
            if not record_id:
                last = db.execute(
                    "SELECT last_number FROM job_sequence WHERE owner_id=?", (owner,)
                ).fetchone()
                fields["number"] = last[0] + 1 if last else 1041
        try:
            if record_id:
                setters = ", ".join(f"{name}=?" for name in fields)
                db.execute(
                    f"UPDATE {table} SET {setters}, version=version+1 WHERE owner_id=? AND id=?",
                    (*fields.values(), owner, record_id),
                )
            else:
                record_id = str(uuid4())
                columns = ", ".join(fields)
                params = ", ".join("?" for _ in fields)
                db.execute(
                    f"INSERT INTO {table} (id, owner_id, {columns}) VALUES (?, ?, {params})",
                    (record_id, owner, *fields.values()),
                )
        except sqlite3.IntegrityError as exc:
            if table == "parts" and exc.sqlite_errorname == "SQLITE_CONSTRAINT_UNIQUE":
                raise HTTPException(409, "That SKU is already in use.") from exc
            raise
        return lookup(db, owner, table, record_id)


def resource(
    table: str,
    create_model: type[Input],
    update_model: type[Input],
    output: type[Input],
):
    """Register the common write and single-record routes with concrete request/response models."""
    path = "/" + table
    item = path + "/{record_id}"

    @router.get(item, response_model=output)
    def get_record(record_id: UUID, owner: Current, db: Database):
        return lookup(db, owner, table, str(record_id))

    @router.post(path, response_model=output, status_code=201)
    def create_record(body: create_model, owner: Current, db: Database):
        return save(db, owner, table, body)

    @router.put(item, response_model=output)
    def update_record(
        record_id: UUID, body: update_model, owner: Current, db: Database
    ):
        return save(db, owner, table, body, str(record_id))

    @router.delete(item, status_code=204)
    def delete_record(
        record_id: UUID, version: Version, owner: Current, db: Database
    ) -> Response:
        key = str(record_id)
        with write(db):
            check_version(lookup(db, owner, table, key), version)
            try:
                db.execute(
                    f"DELETE FROM {table} WHERE owner_id=? AND id=?", (owner, key)
                )
            except sqlite3.IntegrityError as exc:
                raise HTTPException(
                    409, "This record is still in use. Update linked jobs first."
                ) from exc
        return Response(status_code=204)


resource("customers", Customer, CustomerUpdate, CustomerOut)
resource("parts", Part, PartUpdate, PartOut)
resource("jobs", Job, JobUpdate, JobOut)


@router.get("/customers")
def customers(owner: Current, db: Database, q: Search = "") -> list[CustomerOut]:
    rows = db.execute(
        """SELECT id,name,contact,email,phone,address,area,version FROM customers
           WHERE owner_id=? AND instr(lower(name||' '||contact||' '||email||' '||phone||' '||address||' '||area),lower(?))
           ORDER BY name COLLATE NOCASE, id""",
        (owner, q.strip()),
    )
    return [CustomerOut(**row) for row in rows]


@router.get("/parts")
def parts(owner: Current, db: Database, q: Search = "") -> list[PartOut]:
    rows = db.execute(
        """SELECT id,name,sku,stock,version FROM parts
           WHERE owner_id=? AND instr(lower(name||' '||sku),lower(?))
           ORDER BY name COLLATE NOCASE, id""",
        (owner, q.strip()),
    )
    return [PartOut(**row) for row in rows]


@router.get("/jobs")
def jobs(
    owner: Current,
    db: Database,
    q: Search = "",
    status: Status | None = None,
    priority: Priority | None = None,
) -> list[JobOut]:
    rows = db.execute(
        """SELECT j.id, j.number, j.title, j.customer_id, j.technician, j.scheduled_at,
                  j.status, j.priority, j.part_id, j.quantity, j.notes, j.version
           FROM jobs j JOIN customers c ON c.owner_id=j.owner_id AND c.id=j.customer_id
           WHERE j.owner_id=? AND (? IS NULL OR j.status=?) AND (? IS NULL OR j.priority=?)
             AND instr(lower(j.title||' #'||j.number||' '||j.technician||' '||c.name||' '||c.area||' '||j.notes),lower(?))
           ORDER BY j.scheduled_at,j.number""",
        (owner, status, status, priority, priority, q.strip()),
    )
    return [JobOut(**row) for row in rows]
