"""Request models for orders."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class OrderCreate(BaseModel):
    client_company_id: int
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    status: Literal["New", "In Progress", "Completed", "Cancelled"] = "New"
    due_date: date | None = None
    assignee_id: int | None = None


class OrderUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    status: Literal["New", "In Progress", "Completed", "Cancelled"] | None = None
    is_archived: bool | None = None
    client_company_id: int | None = None
    assignee_id: int | None = None
    due_date: date | None = None
