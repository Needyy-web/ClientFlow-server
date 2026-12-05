"""Request models for organization users."""

from typing import Literal

from pydantic import BaseModel


class UserRoleUpdate(BaseModel):
    role: Literal["Admin", "Employee"]
