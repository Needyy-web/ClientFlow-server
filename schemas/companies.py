"""Request models for client companies."""

import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, StringConstraints, field_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
Contact = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=10000)]


class ClientCompanyFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Annotated[EmailStr, StringConstraints(max_length=255)] | None = None
    phone: Contact | None = None
    notes: Notes | None = None
    contact_name: Contact | None = None

    @field_validator("email", "phone", "notes", "contact_name", mode="before")
    @classmethod
    def blank_to_none(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value):
        if value is not None and not re.fullmatch(r"\+?(?=[\d ().-]*\d)[\d ().-]+(?:\s*(?:x|ext\.?|доб\.?)\s*\d+)?", value, re.IGNORECASE):
            raise ValueError("Enter a valid phone number")
        return value


class ClientCompanyCreate(ClientCompanyFields):
    name: Name


class ClientCompanyUpdate(ClientCompanyFields):
    name: Name | None = None

    @field_validator("name")
    @classmethod
    def name_must_not_be_null(cls, value):
        if value is None:
            raise ValueError("Name cannot be null")
        return value
