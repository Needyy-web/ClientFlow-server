def test_root(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.json()["message"] == "FastAPI server is running"


def test_database_is_reachable(client):
    from sqlalchemy import text

    from database import engine

    with engine.connect() as connection:
        assert connection.execute(text("SELECT 1")).scalar_one() == 1
