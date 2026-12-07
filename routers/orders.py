"""Order endpoints, including archived-order filtering."""

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import ForeignKeyViolation
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from database import engine
from dependencies import require_admin, require_organization
from notifications_service import deliver_notification_email, queue_order_assigned
from schemas.orders import OrderCreate, OrderUpdate

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("")
def get_orders(archived: bool = False, user=Depends(require_organization)):
    with engine.connect() as connection:
        query = text(
            "SELECT "
            "orders.id, "
            "orders.client_company_id, "
            "orders.title, "
            "orders.description, "
            "orders.assignee_id, "
            "orders.due_date, "
            "orders.status, "
            "orders.is_archived, "
            "orders.created_at, "
            "users.name AS assignee_name, "
            "client_companies.name AS client_company_name "
            "FROM orders "
            "JOIN client_companies "
            "ON orders.client_company_id = client_companies.id "
            "LEFT JOIN users "
            "ON assignee_id = users.id "
            "AND users.organization_id = client_companies.organization_id "
            "WHERE orders.is_archived = :archived "
            "AND client_companies.organization_id = :organization_id "
            "ORDER BY orders.created_at DESC, orders.id DESC;"
        )
        result = connection.execute(
            query,
            {"archived": archived, "organization_id": user["organization_id"]},
        )
        orders = result.mappings().all()
        return [dict(order) for order in orders]


@router.get("/{order_id}")
def get_order(order_id: int, user=Depends(require_organization)):
    with engine.connect() as connection:
        query = text(
            "SELECT "
            "orders.id, "
            "orders.client_company_id, "
            "orders.title, "
            "orders.description, "
            "orders.assignee_id, "
            "orders.due_date, "
            "orders.status, "
            "orders.is_archived,"
            "orders.created_at,"
            "users.name AS assignee_name, "
            "client_companies.name AS client_company_name "
            "FROM orders "
            "JOIN client_companies "
            "ON orders.client_company_id = client_companies.id "
            "LEFT JOIN users "
            "ON orders.assignee_id = users.id "
            "AND users.organization_id = client_companies.organization_id "
            "WHERE orders.id = :id "
            "AND client_companies.organization_id = :organization_id "
        )
        result = connection.execute(
            query,
            {"id": order_id, "organization_id": user["organization_id"]},
        )
        order = result.mappings().one_or_none()
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        return dict(order)


@router.post("")
def create_order(order: OrderCreate, user=Depends(require_organization)):
    pending_email = None

    with engine.begin() as connection:
        check_query = text(
            "SELECT id FROM client_companies "
            "WHERE id = :client_company_id "
            "AND organization_id = :organization_id FOR KEY SHARE"
        )

        check_result = connection.execute(
            check_query,
            {
                "client_company_id": order.client_company_id,
                "organization_id": user["organization_id"],
            },
        )

        company = check_result.mappings().one_or_none()

        if company is None:
            raise HTTPException(status_code=404, detail="Company not found")

        if order.assignee_id is not None:
            check_assignee_query = text(
                "SELECT users.id, users.organization_id "
                "FROM users "
                "WHERE users.id = :id "
                "AND users.organization_id = :organization_id FOR SHARE"
            )
            check_assignee_result = connection.execute(
                check_assignee_query,
                {
                    "id": order.assignee_id,
                    "organization_id": user["organization_id"],
                },
            )
            check_assignee = check_assignee_result.mappings().one_or_none()
            if check_assignee is None:
                raise HTTPException(status_code=404, detail="Assignee not found")

        query = text(
            "INSERT INTO orders (client_company_id, title, description, status, due_date, assignee_id) "
            "VALUES (:client_company_id, :title, :description, :status, :due_date, :assignee_id) "
            "RETURNING id, title, description, status, due_date, assignee_id "
        )

        result = connection.execute(query, order.model_dump())
        posted_order = result.mappings().one()

        if (
            posted_order["assignee_id"] is not None
            and posted_order["assignee_id"] != user["id"]
        ):
            pending_email = queue_order_assigned(
                connection,
                assignee_id=posted_order["assignee_id"],
                organization_id=user["organization_id"],
                order_id=posted_order["id"],
                order_title=posted_order["title"],
            )

        created_order = dict(posted_order)

    deliver_notification_email(pending_email)
    return created_order


@router.patch("/{order_id}")
def patch_order(order_id: int, update: OrderUpdate, user=Depends(require_organization)):
    pending_email = None

    with engine.begin() as connection:
        data = update.model_dump(exclude_unset=True)

        if not data:
            raise HTTPException(status_code=400, detail="No fields to update")

        if any(
            field in data and data[field] is None
            for field in ("title", "status", "is_archived", "client_company_id")
        ):
            raise HTTPException(
                status_code=422,
                detail="Title, status and is_archived cannot be null",
            )

        allowed_fields = {
            "title",
            "description",
            "status",
            "is_archived",
            "due_date",
            "client_company_id",
            "assignee_id",
        }

        if not data.keys() <= allowed_fields:
            raise HTTPException(status_code=400, detail="Invalid fields")

        if "client_company_id" in data:
            query = text(
                "SELECT id "
                "FROM client_companies "
                "WHERE id = :client_company_id "
                "AND organization_id = :organization_id FOR KEY SHARE"
            )

            result = connection.execute(
                query,
                {
                    "client_company_id": data["client_company_id"],
                    "organization_id": user["organization_id"],
                },
            )

            company = result.mappings().one_or_none()

            if company is None:
                raise HTTPException(
                    status_code=404,
                    detail="Client Company not found",
                )

        if "assignee_id" in data and data["assignee_id"] is not None:
            query = text(
                "SELECT id "
                "FROM users "
                "WHERE id = :assignee_id "
                "AND organization_id = :organization_id FOR SHARE"
            )

            result = connection.execute(
                query,
                {
                    "assignee_id": data["assignee_id"],
                    "organization_id": user["organization_id"],
                },
            )

            users = result.mappings().one_or_none()

            if users is None:
                raise HTTPException(status_code=404, detail="User not found")

        previous_assignee = None
        if "assignee_id" in data:
            previous_assignee = connection.execute(
                text(
                    "SELECT orders.assignee_id FROM orders "
                    "WHERE orders.id = :id "
                    "AND EXISTS ("
                    "SELECT 1 FROM client_companies "
                    "WHERE client_companies.id = orders.client_company_id "
                    "AND client_companies.organization_id = :organization_id"
                    ") FOR UPDATE"
                ),
                {
                    "id": order_id,
                    "organization_id": user["organization_id"],
                },
            ).scalar_one_or_none()

        set_parts = []

        for field in data:
            set_parts.append(f"{field} = :{field}")

        set_clause = ", ".join(set_parts)

        query = text(
            f"UPDATE orders SET {set_clause} "
            "WHERE orders.id = :id "
            "AND EXISTS ("
            "SELECT 1 FROM client_companies "
            "WHERE client_companies.id = orders.client_company_id "
            "AND client_companies.organization_id = :organization_id"
            ") "
            "RETURNING id, title, description, status, is_archived, client_company_id, assignee_id, due_date"
        )

        result = connection.execute(
            query,
            {
                **data,
                "id": order_id,
                "organization_id": user["organization_id"],
            },
        )

        patched_order = result.mappings().one_or_none()

        if patched_order is None:
            raise HTTPException(status_code=404, detail="Order not found")

        if (
            "assignee_id" in data
            and patched_order["assignee_id"] is not None
            and patched_order["assignee_id"] != previous_assignee
            and patched_order["assignee_id"] != user["id"]
        ):
            pending_email = queue_order_assigned(
                connection,
                assignee_id=patched_order["assignee_id"],
                organization_id=user["organization_id"],
                order_id=patched_order["id"],
                order_title=patched_order["title"],
            )

        updated_order = dict(patched_order)

    deliver_notification_email(pending_email)
    return updated_order


@router.delete("/{order_id}")
def delete_order(order_id: int, user=Depends(require_admin)):
    try:
        with engine.begin() as connection:
            order = connection.execute(
                text(
                    "SELECT o.id, o.is_archived FROM orders o "
                    "JOIN client_companies c ON c.id = o.client_company_id "
                    "WHERE o.id = :id AND c.organization_id = :organization_id "
                    "FOR UPDATE OF o"
                ),
                {"id": order_id, "organization_id": user["organization_id"]},
            ).mappings().one_or_none()
            if order is None:
                raise HTTPException(status_code=404, detail="Order not found")
            if not order["is_archived"]:
                raise HTTPException(status_code=409, detail="Archive the order before deleting it")
            deleted = connection.execute(
                text(
                    "DELETE FROM orders WHERE id = :id "
                    "RETURNING id, title, description, status, is_archived"
                ),
                {"id": order_id},
            ).mappings().one()
            return dict(deleted)
    except IntegrityError as exc:
        if isinstance(exc.orig, ForeignKeyViolation):
            raise HTTPException(status_code=409, detail="Order has linked records") from None
        raise
