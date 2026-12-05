"""Workspace dashboard summary."""

from fastapi import APIRouter, Depends
from sqlalchemy import text

from database import engine
from dependencies import require_organization

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


@router.get("")
def get_dashboard(user=Depends(require_organization)):
    organization_id = user["organization_id"]

    with engine.connect() as connection:
        counts = connection.execute(
            text(
                "SELECT "
                "(SELECT COUNT(*) FROM client_companies "
                " WHERE organization_id = :organization_id) AS clients, "
                "(SELECT COUNT(*) FROM orders o "
                " JOIN client_companies c ON c.id = o.client_company_id "
                " WHERE c.organization_id = :organization_id "
                " AND o.is_archived = FALSE) AS active_orders, "
                "(SELECT COUNT(*) FROM orders o "
                " JOIN client_companies c ON c.id = o.client_company_id "
                " WHERE c.organization_id = :organization_id "
                " AND o.is_archived = TRUE) AS archived_orders, "
                "(SELECT COUNT(*) FROM users "
                " WHERE organization_id = :organization_id) AS employees"
            ),
            {"organization_id": organization_id},
        ).mappings().one()

        recent_orders = connection.execute(
            text(
                "SELECT o.id, o.title, o.status, o.due_date, o.created_at, "
                "c.name AS client_company_name, u.name AS assignee_name "
                "FROM orders o "
                "JOIN client_companies c ON c.id = o.client_company_id "
                "LEFT JOIN users u ON u.id = o.assignee_id "
                "WHERE c.organization_id = :organization_id "
                "AND o.is_archived = FALSE "
                "ORDER BY o.created_at DESC, o.id DESC "
                "LIMIT 5"
            ),
            {"organization_id": organization_id},
        ).mappings().all()

        organization = connection.execute(
            text(
                "SELECT id, name, created_at, deletion_requested_at "
                "FROM organizations WHERE id = :organization_id"
            ),
            {"organization_id": organization_id},
        ).mappings().one()

    return {
        "organization": dict(organization),
        "counts": dict(counts),
        "recent_orders": [dict(order) for order in recent_orders],
    }
