from httpx import AsyncClient


async def test_register_then_duplicate_conflict(client: AsyncClient):
    payload = {"email": "dup@example.com", "password": "password123", "full_name": "Dup User"}
    first = await client.post("/api/v1/auth/register", json=payload)
    assert first.status_code == 201

    second = await client.post("/api/v1/auth/register", json=payload)
    assert second.status_code == 409


async def test_login_wrong_password(client: AsyncClient, registered_user):
    response = await client.post(
        "/api/v1/auth/login", json={"email": registered_user["user"]["email"], "password": "wrong-password"}
    )
    assert response.status_code == 401


async def test_login_success(client: AsyncClient, registered_user):
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": registered_user["user"]["email"], "password": registered_user["password"]},
    )
    assert response.status_code == 200
    assert "access_token" in response.json()


async def test_me_requires_token(client: AsyncClient):
    response = await client.get("/api/v1/auth/me")
    assert response.status_code == 401


async def test_me_with_token(client: AsyncClient, auth_headers, registered_user):
    response = await client.get("/api/v1/auth/me", headers=auth_headers)
    assert response.status_code == 200
    assert response.json()["email"] == registered_user["user"]["email"]
