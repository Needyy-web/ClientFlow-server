"""Request models for orders."""

from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

OrderTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class OrderCreate(BaseModel):
    client_company_id: int
    title: OrderTitle
    description: str | None = Field(default=None, max_length=20000)
    status: Literal["New", "In Progress", "Completed", "Cancelled"] = "New"
    due_date: date | None = None
    assignee_id: int | None = None


class OrderUpdate(BaseModel):
    title: OrderTitle | None = None
    description: str | None = Field(default=None, max_length=20000)
    status: Literal["New", "In Progress", "Completed", "Cancelled"] | None = None
    is_archived: bool | None = None
    client_company_id: int | None = None
    assignee_id: int | None = None
    due_date: date | None = None
