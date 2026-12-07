"""Organization-scoped client-company endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import ForeignKeyViolation
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database import engine
from dependencies import require_organization
from schemas.companies import ClientCompanyCreate, ClientCompanyUpdate

router = APIRouter(prefix="/client_companies", tags=["client_companies"])

COMPANY_COLUMNS = "id, organization_id, name, contact_name, email, phone, notes"
EDITABLE_FIELDS = ("name", "contact_name", "email", "phone", "notes")
COMPANY_SCOPE = "id = :id AND organization_id = :organization_id"


def _company_or_404(row):
    if row is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return dict(row)


@router.get("")
def get_client_companies(user=Depends(require_organization)):
    with engine.connect() as connection:
        companies = connection.execute(
            text(
                f"SELECT {COMPANY_COLUMNS} FROM client_companies "
                "WHERE organization_id = :organization_id ORDER BY lower(name), id"
            ),
            {"organization_id": user["organization_id"]},
        ).mappings().all()
    return [dict(company) for company in companies]


@router.get("/{company_id}")
def get_client_company(company_id: int, user=Depends(require_organization)):
    with engine.connect() as connection:
        company = connection.execute(
            text(f"SELECT {COMPANY_COLUMNS} FROM client_companies WHERE {COMPANY_SCOPE}"),
            {"id": company_id, "organization_id": user["organization_id"]},
        ).mappings().one_or_none()
    return _company_or_404(company)


@router.post("")
def create_client_companies(client_company: ClientCompanyCreate, user=Depends(require_organization)):
    with engine.begin() as connection:
        company = connection.execute(
            text(
                "INSERT INTO client_companies (name, organization_id, email, notes, phone, contact_name) "
                "VALUES (:name, :organization_id, :email, :notes, :phone, :contact_name) "
                f"RETURNING {COMPANY_COLUMNS}"
            ),
            {**client_company.model_dump(), "organization_id": user["organization_id"]},
        ).mappings().one()
    return dict(company)


@router.patch("/{company_id}")
def patch_client_company(
    company_id: int, update: ClientCompanyUpdate, user=Depends(require_organization),
):
    data = update.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(status_code=400, detail="No fields to update")

    assignments = ", ".join(f"{field} = :{field}" for field in EDITABLE_FIELDS if field in data)
    with engine.begin() as connection:
        company = connection.execute(
            text(
                f"UPDATE client_companies SET {assignments} WHERE {COMPANY_SCOPE} "
                f"RETURNING {COMPANY_COLUMNS}"
            ),
            {**data, "id": company_id, "organization_id": user["organization_id"]},
        ).mappings().one_or_none()
        return _company_or_404(company)


@router.delete("/{company_id}")
def delete_client_company(company_id: int, user=Depends(require_organization)):
    try:
        with engine.begin() as connection:
            company = connection.execute(
                text(
                    f"DELETE FROM client_companies WHERE {COMPANY_SCOPE} "
                    f"RETURNING {COMPANY_COLUMNS}"
                ),
                {"id": company_id, "organization_id": user["organization_id"]},
            ).mappings().one_or_none()
            return _company_or_404(company)
    except IntegrityError as exc:
        if isinstance(exc.orig, ForeignKeyViolation):
            raise HTTPException(status_code=409, detail="Company has linked orders") from None
        raise
