"""In-app notifications for the current user."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text

from database import engine
from dependencies import require_organization

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("")
def get_notifications(
    limit: int = Query(default=20, ge=1, le=50),
    unread_only: bool = False,
    user=Depends(require_organization),
):
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT n.id, n.order_id, n.type, n.title, n.body, n.read_at, "
                "n.created_at, o.title AS order_title "
                "FROM notifications n "
                "LEFT JOIN orders o ON o.id = n.order_id "
                "LEFT JOIN client_companies c ON c.id = o.client_company_id "
                "WHERE n.user_id = :user_id AND n.organization_id = :organization_id "
                "AND (n.order_id IS NULL OR c.organization_id = n.organization_id) "
                "AND (NOT :unread_only OR n.read_at IS NULL) "
                "ORDER BY n.created_at DESC, n.id DESC "
                "LIMIT :limit"
            ),
            {
                "user_id": user["id"],
                "organization_id": user["organization_id"],
                "unread_only": unread_only,
                "limit": limit,
            },
        ).mappings().all()

    return [dict(row) for row in rows]


@router.get("/unread-count")
def get_unread_count(user=Depends(require_organization)):
    with engine.connect() as connection:
        count = connection.execute(
            text(
                "SELECT COUNT(*) FROM notifications "
                "WHERE user_id = :user_id AND organization_id = :organization_id AND read_at IS NULL"
            ),
            {"user_id": user["id"], "organization_id": user["organization_id"]},
        ).scalar_one()

    return {"count": count}


@router.post("/{notification_id}/read")
def mark_read(notification_id: int, user=Depends(require_organization)):
    with engine.begin() as connection:
        row = connection.execute(
            text(
                "UPDATE notifications SET read_at = COALESCE(read_at, NOW()) "
                "WHERE id = :notification_id AND user_id = :user_id AND organization_id = :organization_id "
                "RETURNING id, read_at"
            ),
            {
                "notification_id": notification_id,
                "user_id": user["id"],
                "organization_id": user["organization_id"],
            },
        ).mappings().one_or_none()

    if row is None:
        raise HTTPException(status_code=404, detail="Notification not found")

    return dict(row)


@router.post("/read-all")
def mark_all_read(user=Depends(require_organization)):
    with engine.begin() as connection:
        updated = connection.execute(
            text(
                "UPDATE notifications SET read_at = NOW() "
                "WHERE user_id = :user_id AND organization_id = :organization_id AND read_at IS NULL"
            ),
            {"user_id": user["id"], "organization_id": user["organization_id"]},
        ).rowcount

    return {"marked": updated}
