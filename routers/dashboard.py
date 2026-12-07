"""Workspace dashboard summary."""

from fastapi import APIRouter, Depends
from sqlalchemy import text

from database import engine
from dependencies import require_organization

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])

OPEN_ORDERS = "NOT o.is_archived AND o.status IN ('New', 'In Progress')"
ORDER_SUMMARY = """
    SELECT o.id, o.title, o.status, o.due_date, o.created_at,
           c.name AS client_company_name, u.name AS assignee_name
    FROM orders o
    JOIN client_companies c ON c.id = o.client_company_id
    LEFT JOIN users u ON u.id = o.assignee_id AND u.organization_id = c.organization_id
    WHERE c.organization_id = :organization_id
"""


@router.get("")
def get_dashboard(user=Depends(require_organization)):
    params = {"organization_id": user["organization_id"], "user_id": user["id"]}

    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        counts = connection.execute(
            text(f"""
                SELECT
                    (SELECT COUNT(*) FROM client_companies
                     WHERE organization_id = :organization_id) AS clients,
                    COUNT(*) FILTER (WHERE {OPEN_ORDERS}) AS active_orders,
                    COUNT(*) FILTER (WHERE NOT o.is_archived AND o.status = 'In Progress') AS in_progress_orders,
                    COUNT(*) FILTER (WHERE NOT o.is_archived AND o.status = 'Completed') AS completed_orders,
                    COUNT(*) FILTER (WHERE {OPEN_ORDERS}
                        AND o.due_date < (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date) AS overdue_orders,
                    COUNT(*) FILTER (WHERE o.is_archived) AS archived_orders,
                    (SELECT COUNT(*) FROM users
                     WHERE organization_id = :organization_id) AS employees
                FROM orders o
                JOIN client_companies c ON c.id = o.client_company_id
                WHERE c.organization_id = :organization_id
            """),
            params,
        ).mappings().one()

        recent_orders = connection.execute(
            text(ORDER_SUMMARY + """
                AND NOT o.is_archived
                ORDER BY o.created_at DESC, o.id DESC
                LIMIT 5
            """),
            params,
        ).mappings().all()
        assigned_orders = connection.execute(
            text(ORDER_SUMMARY + f"""
                AND {OPEN_ORDERS} AND o.assignee_id = :user_id
                ORDER BY o.due_date NULLS LAST, o.id DESC
                LIMIT 5
            """),
            params,
        ).mappings().all()

        organization = connection.execute(
            text(
                "SELECT id, name, created_at, deletion_requested_at "
                "FROM organizations WHERE id = :organization_id"
            ),
            params,
        ).mappings().one()

    return {
        "organization": dict(organization),
        "counts": dict(counts),
        "recent_orders": [dict(order) for order in recent_orders],
        "assigned_orders": [dict(order) for order in assigned_orders],
    }
