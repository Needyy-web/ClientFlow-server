from io import BytesIO

from PIL import Image

from tests.test_auth_registration import (
    create_organization,
    create_user,
    session_for,
)


def png_bytes(size: tuple[int, int] = (800, 600)) -> bytes:
    image = Image.new("RGB", size, (40, 80, 200))
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_profile_name_and_settings_summary(client):
    organization_id = create_organization()
    user_id = create_user(
        email="owner@example.com",
        organization_id=organization_id,
        role="Owner",
    )
    client.cookies.set("session_token", session_for(user_id))

    update = client.patch("/users/me", json={"name": "New Name"})
    assert update.status_code == 200
    assert update.json()["name"] == "New Name"

    settings = client.get("/settings")
    assert settings.status_code == 200
    payload = settings.json()
    assert payload["user"]["name"] == "New Name"
    assert payload["organization"]["id"] == organization_id
    assert payload["counts"]["employees"] == 1


def test_avatar_upload_and_delete(client):
    user_id = create_user(email="owner@example.com")
    client.cookies.set("session_token", session_for(user_id))

    upload = client.put(
        "/users/me/avatar",
        files={"file": ("avatar.png", png_bytes(), "image/png")},
    )
    assert upload.status_code == 200
    assert upload.json()["has_avatar"] is True

    avatar = client.get("/users/me/avatar")
    assert avatar.status_code == 200
    assert avatar.headers["content-type"] == "image/jpeg"
    assert len(avatar.content) > 0

    me = client.get("/auth/me")
    assert me.json()["has_avatar"] is True

    deleted = client.delete("/users/me/avatar")
    assert deleted.status_code == 200
    assert client.get("/users/me/avatar").status_code == 404


def test_avatar_rejects_wrong_type_and_oversized_file(client):
    user_id = create_user(email="owner@example.com")
    client.cookies.set("session_token", session_for(user_id))

    wrong_type = client.put(
        "/users/me/avatar",
        files={"file": ("avatar.gif", b"GIF89a", "image/gif")},
    )
    assert wrong_type.status_code == 400

    oversized = client.put(
        "/users/me/avatar",
        files={
            "file": ("avatar.png", b"x" * (2 * 1024 * 1024 + 1), "image/png")
        },
    )
    assert oversized.status_code == 400
