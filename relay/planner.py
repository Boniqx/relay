"""Read-only planning adapters. Only the controller can derive executable changes."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class Facts(BaseModel):
    """The complete information exposed to a planner. No notes, contact data or IDs."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    status: str
    priority: str
    quantity: int
    stock: int


class Proposal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    decision: Literal["dispatch", "hold"]
    summary: str = Field(min_length=1, max_length=280, pattern=r"^[^\x00-\x1f\x7f]+$")


class Planner(Protocol):
    name: str

    def propose(self, facts: Facts) -> Proposal:
        """Choose whether to dispatch or stop. Never execute a domain mutation."""
        ...


class DemoPlanner:
    name = "Rule-based simulation"

    def propose(self, facts: Facts) -> Proposal:
        if facts.stock < facts.quantity:
            return Proposal(
                decision="hold",
                summary=f"Need {facts.quantity}, only {facts.stock} in stock. Restock the part and retry.",
            )
        action = "Resume" if facts.status == "On hold" else "Start"
        remaining = facts.stock - facts.quantity
        return Proposal(
            decision="dispatch",
            summary=f"{action} the job and issue the required quantity. "
            + (
                f"{remaining} will remain in stock."
                if remaining
                else "This uses the last of this part."
            ),
        )
