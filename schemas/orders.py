"""Request models for orders."""

from typing import Literal

from pydantic import BaseModel
from datetime import date


class OrderCreate(BaseModel):
    client_company_id: int
    title: str
    description: str | None = None
    status: Literal["New", "In Progress", "Completed", "Cancelled"] | None = None
    due_date: date | None = None
    assignee_id: int | None = None

class OrderUpdate(BaseModel):
    title: str | None = None
    description: str | None = None
    status: Literal["New", "In Progress", "Completed", "Cancelled"] | None = None
    is_archived: bool | None = None
    client_company_id: int | None = None
    assignee_id: int | None = None
    due_date: date | None = None

