"""Request models for account preferences."""

from typing import Literal

from pydantic import BaseModel, model_validator

Theme = Literal["light", "dark"]
Language = Literal["ru", "en"]
DateFormat = Literal["DD.MM.YYYY", "MM/DD/YYYY", "YYYY-MM-DD"]


class PreferencesUpdate(BaseModel):
    theme: Theme | None = None
    language: Language | None = None
    date_format: DateFormat | None = None
    notify_email: bool | None = None
    notify_in_app: bool | None = None

    @model_validator(mode="after")
    def validate_payload(self) -> "PreferencesUpdate":
        provided = self.model_fields_set

        if not provided:
            raise ValueError("At least one preference is required")

        for field in provided:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")

        return self
