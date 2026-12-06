"""Account appearance and localization preferences."""

from fastapi import APIRouter, Depends
from sqlalchemy import text

from database import engine
from dependencies import get_current_user
from schemas.preferences import PreferencesUpdate

router = APIRouter(prefix="/users/me/preferences", tags=["Preferences"])

COLUMN_BY_FIELD = {
    "theme": "theme",
    "language": "language",
    "date_format": "date_format",
    "notify_email": "notify_email",
    "notify_in_app": "notify_in_app",
}
PREFERENCE_COLUMNS = (
    "theme, language, date_format, notify_email, notify_in_app"
)


@router.get("")
def get_preferences(user=Depends(get_current_user)):
    with engine.connect() as connection:
        preferences = connection.execute(
            text(
                f"SELECT {PREFERENCE_COLUMNS} FROM users "  # noqa: S608
                "WHERE id = :user_id"
            ),
            {"user_id": user["id"]},
        ).mappings().one()
    return dict(preferences)


@router.patch("")
def update_preferences(
    payload: PreferencesUpdate,
    user=Depends(get_current_user),
):
    field_names = [
        field for field in payload.model_fields_set if field in COLUMN_BY_FIELD
    ]
    assignments = ", ".join(
        f"{COLUMN_BY_FIELD[field]} = :{field}" for field in field_names
    )
    parameters = {field: getattr(payload, field) for field in field_names}
    parameters["user_id"] = user["id"]

    with engine.begin() as connection:
        updated = connection.execute(
            text(
                f"UPDATE users SET {assignments} "  # noqa: S608
                "WHERE id = :user_id "
                f"RETURNING {PREFERENCE_COLUMNS}"
            ),
            parameters,
        ).mappings().one()

    return dict(updated)
