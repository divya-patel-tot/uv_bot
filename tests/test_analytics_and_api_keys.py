from httpx import AsyncClient

from tests.conftest import FakeLLMProvider


async def test_analytics_reflects_conversations_and_messages(client: AsyncClient, auth_headers, custom_bot, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())

    for visitor in ["a", "b"]:
        await client.post(
            "/api/v1/public/chat", json={"bot_id": custom_bot["id"], "visitor_id": visitor, "message": "hi"}
        )

    response = await client.get(f"/api/v1/bots/{custom_bot['id']}/analytics", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["total_conversations"] == 2
    assert body["total_messages"] == 4  # 2 user + 2 assistant
    assert body["avg_messages_per_conversation"] == 2.0
    assert body["conversations_by_status"].get("active") == 2
    assert len(body["conversations_by_day"]) >= 1


async def test_conversations_list_and_detail(client: AsyncClient, auth_headers, custom_bot, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())
    await client.post(
        "/api/v1/public/chat", json={"bot_id": custom_bot["id"], "visitor_id": "list-visitor", "message": "hi"}
    )

    listing = await client.get(f"/api/v1/bots/{custom_bot['id']}/conversations", headers=auth_headers)
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 1
    assert body["items"][0]["message_count"] == 2

    conversation_id = body["items"][0]["id"]
    detail = await client.get(
        f"/api/v1/bots/{custom_bot['id']}/conversations/{conversation_id}", headers=auth_headers
    )
    assert detail.status_code == 200
    assert len(detail.json()["messages"]) == 2


async def test_conversations_filter_by_lead(client: AsyncClient, auth_headers, custom_bot, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())
    await client.post(
        "/api/v1/public/chat", json={"bot_id": custom_bot["id"], "visitor_id": "no-lead", "message": "hi"}
    )
    started = await client.post(
        f"/api/v1/public/bots/{custom_bot['id']}/conversations",
        json={"visitor_id": "has-lead"},
    )
    conversation_id = started.json()["conversation_id"]
    await client.post(
        f"/api/v1/public/conversations/{conversation_id}/lead",
        json={"fields": {"email": "guest@example.com"}},
    )

    listing = await client.get(
        f"/api/v1/bots/{custom_bot['id']}/conversations?has_lead=true", headers=auth_headers
    )
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert len(items) == 1
    assert items[0]["visitor_id"] == "has-lead"


async def test_api_key_lifecycle(client: AsyncClient, auth_headers):
    create = await client.post("/api/v1/account/api-keys", json={"name": "CI key"}, headers=auth_headers)
    assert create.status_code == 201
    body = create.json()
    assert body["api_key"].startswith("sk_live_")
    plaintext_key = body["api_key"]

    listing = await client.get("/api/v1/account/api-keys", headers=auth_headers)
    assert listing.status_code == 200
    assert all("api_key" not in item for item in listing.json())  # never returned again

    # The API key itself authenticates like a JWT would, on the same routes.
    me_via_key = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {plaintext_key}"})
    assert me_via_key.status_code == 200

    revoke = await client.delete(f"/api/v1/account/api-keys/{body['id']}", headers=auth_headers)
    assert revoke.status_code == 204

    me_after_revoke = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {plaintext_key}"})
    assert me_after_revoke.status_code == 401


async def test_invalid_bearer_token_rejected(client: AsyncClient):
    response = await client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not-a-real-token"})
    assert response.status_code == 401
