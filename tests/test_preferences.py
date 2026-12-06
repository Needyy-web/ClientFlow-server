from tests.test_auth_registration import create_user, session_for


def test_new_user_gets_default_preferences(client):
    user_id = create_user(email="owner@example.com")
    client.cookies.set("session_token", session_for(user_id))

    response = client.get("/users/me/preferences")
    assert response.status_code == 200
    assert response.json() == {
        "theme": "light",
        "language": "ru",
        "date_format": "DD.MM.YYYY",
        "notify_email": True,
        "notify_in_app": True,
    }

    me = client.get("/auth/me").json()
    assert me["theme"] == "light"
    assert me["language"] == "ru"
    assert me["date_format"] == "DD.MM.YYYY"


def test_preferences_update_is_persisted(client):
    user_id = create_user(email="owner@example.com")
    client.cookies.set("session_token", session_for(user_id))

    update = client.patch(
        "/users/me/preferences",
        json={
            "theme": "dark",
            "language": "en",
            "date_format": "YYYY-MM-DD",
        },
    )
    assert update.status_code == 200
    assert update.json() == {
        "theme": "dark",
        "language": "en",
        "date_format": "YYYY-MM-DD",
        "notify_email": True,
        "notify_in_app": True,
    }

    assert client.get("/users/me/preferences").json() == update.json()

    me = client.get("/auth/me").json()
    assert me["theme"] == "dark"
    assert me["language"] == "en"
    assert me["date_format"] == "YYYY-MM-DD"


def test_partial_preferences_update_keeps_other_fields(client):
    user_id = create_user(email="owner@example.com")
    client.cookies.set("session_token", session_for(user_id))

    response = client.patch(
        "/users/me/preferences",
        json={"theme": "dark"},
    )
    assert response.status_code == 200
    assert response.json() == {
        "theme": "dark",
        "language": "ru",
        "date_format": "DD.MM.YYYY",
        "notify_email": True,
        "notify_in_app": True,
    }


def test_preferences_reject_invalid_values(client):
    user_id = create_user(email="owner@example.com")
    client.cookies.set("session_token", session_for(user_id))

    assert (
        client.patch(
            "/users/me/preferences",
            json={"theme": "blue"},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/users/me/preferences",
            json={"language": "de"},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            "/users/me/preferences",
            json={"date_format": "DD/MM/YY"},
        ).status_code
        == 422
    )


def test_preferences_reject_empty_and_null_payloads(client):
    user_id = create_user(email="owner@example.com")
    client.cookies.set("session_token", session_for(user_id))

    assert client.patch("/users/me/preferences", json={}).status_code == 422
    assert (
        client.patch(
            "/users/me/preferences",
            json={"theme": None},
        ).status_code
        == 422
    )


def test_preferences_require_authentication(client):
    assert client.get("/users/me/preferences").status_code == 401
    assert (
        client.patch(
            "/users/me/preferences",
            json={"theme": "dark"},
        ).status_code
        == 401
    )
