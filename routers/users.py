"""Users endpoints"""

from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy import text

from database import engine
from dependencies import get_current_user

router = APIRouter(prefix="/users", tags=["Users"])

@router.get('')
def get_users(user=Depends(get_current_user)):
    with engine.connect() as connection:
        query = text(
            "SELECT id, name, email, role "
            "FROM users "
            "WHERE organization_id = :organization_id"
        )
        results = connection.execute(query, {"organization_id": user["organization_id"]})
        users = results.mappings().all()


        return [dict(user) for user in users]
