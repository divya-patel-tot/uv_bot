from httpx import AsyncClient

from tests.conftest import FakeLLMProvider


async def test_create_and_get_bot(client: AsyncClient, auth_headers):
    response = await client.post(
        "/api/v1/bots",
        json={"name": "My Bot", "llm_provider": "groq", "groq_model": "openai/gpt-oss-120b"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    bot = response.json()
    assert bot["name"] == "My Bot"
    assert bot["status"] == "draft"
    assert bot["has_groq_api_key"] is False
    assert "groq_api_key" not in bot  # secret never round-trips

    get_response = await client.get(f"/api/v1/bots/{bot['id']}", headers=auth_headers)
    assert get_response.status_code == 200
    assert get_response.json()["id"] == bot["id"]


async def test_bot_secrets_never_leak_in_read(client: AsyncClient, auth_headers):
    response = await client.post(
        "/api/v1/bots",
        json={"name": "Secret Bot", "llm_provider": "groq", "groq_api_key": "gsk_super_secret_value"},
        headers=auth_headers,
    )
    bot = response.json()
    assert bot["has_groq_api_key"] is True
    assert "gsk_super_secret_value" not in response.text


async def test_list_bots_paginated(client: AsyncClient, auth_headers):
    for i in range(3):
        await client.post("/api/v1/bots", json={"name": f"Bot {i}"}, headers=auth_headers)

    response = await client.get("/api/v1/bots?page=1&page_size=2", headers=auth_headers)
    body = response.json()
    assert response.status_code == 200
    assert len(body["items"]) == 2
    assert body["total"] >= 3


async def test_update_bot(client: AsyncClient, auth_headers):
    create = await client.post("/api/v1/bots", json={"name": "Updatable"}, headers=auth_headers)
    bot_id = create.json()["id"]

    update = await client.patch(
        f"/api/v1/bots/{bot_id}", json={"welcome_message": "Hi there!", "temperature": 0.2}, headers=auth_headers
    )
    assert update.status_code == 200
    body = update.json()
    assert body["welcome_message"] == "Hi there!"
    assert body["temperature"] == 0.2


async def test_duplicate_bot(client: AsyncClient, auth_headers):
    create = await client.post(
        "/api/v1/bots", json={"name": "Original", "starter_questions": ["Q1", "Q2"]}, headers=auth_headers
    )
    bot_id = create.json()["id"]

    duplicate = await client.post(f"/api/v1/bots/{bot_id}/duplicate", headers=auth_headers)
    assert duplicate.status_code == 201
    clone = duplicate.json()
    assert clone["id"] != bot_id
    assert clone["name"] == "Original (copy)"
    assert clone["starter_questions"] == ["Q1", "Q2"]


async def test_delete_bot_cascades(client: AsyncClient, auth_headers):
    create = await client.post("/api/v1/bots", json={"name": "To Delete"}, headers=auth_headers)
    bot_id = create.json()["id"]

    delete = await client.delete(f"/api/v1/bots/{bot_id}", headers=auth_headers)
    assert delete.status_code == 204

    get_response = await client.get(f"/api/v1/bots/{bot_id}", headers=auth_headers)
    assert get_response.status_code == 404


async def test_tenant_isolation_between_owners(client: AsyncClient, auth_headers):
    create = await client.post("/api/v1/bots", json={"name": "Owner A Bot"}, headers=auth_headers)
    bot_id = create.json()["id"]

    other_register = await client.post(
        "/api/v1/auth/register",
        json={"email": "otherowner@example.com", "password": "password123", "full_name": "Other Owner"},
    )
    other_headers = {"Authorization": f"Bearer {other_register.json()['access_token']}"}

    # Owner B must not be able to read, edit, or delete Owner A's bot -
    # enforced at the query layer (WHERE owner_id = current_user.id), not
    # just a route decorator.
    get_response = await client.get(f"/api/v1/bots/{bot_id}", headers=other_headers)
    assert get_response.status_code == 404

    patch_response = await client.patch(f"/api/v1/bots/{bot_id}", json={"name": "Hijacked"}, headers=other_headers)
    assert patch_response.status_code == 404

    delete_response = await client.delete(f"/api/v1/bots/{bot_id}", headers=other_headers)
    assert delete_response.status_code == 404

    # Owner A can still see it untouched.
    still_there = await client.get(f"/api/v1/bots/{bot_id}", headers=auth_headers)
    assert still_there.status_code == 200
    assert still_there.json()["name"] == "Owner A Bot"


async def test_widget_theme_customization_persists(client: AsyncClient, auth_headers):
    create = await client.post("/api/v1/bots", json={"name": "Themed"}, headers=auth_headers)
    bot_id = create.json()["id"]
    theme = {
        "primary_color": "#8b2e1f",
        "header_title": "Host",
        "header_subtitle": "Reservations & specials",
        "font": "serif",
        "launcher_icon": "robot",
        "typing_indicator": "dots",
        "show_launcher_label": True,
        "bubble_text": "Ask the kitchen",
        "panel_bg": "#fffaf3",
        "messages_bg": "#f6efe4",
    }
    update = await client.patch(
        f"/api/v1/bots/{bot_id}", json={"widget_theme_config": theme}, headers=auth_headers
    )
    assert update.status_code == 200, update.text
    saved = update.json()["widget_theme_config"]
    assert saved["primary_color"] == "#8b2e1f"
    assert saved["header_title"] == "Host"
    assert saved["launcher_icon"] == "robot"
    assert saved["typing_indicator"] == "dots"
    assert saved["show_launcher_label"] is True
    assert saved["bubble_text"] == "Ask the kitchen"


async def test_test_message_endpoint(client: AsyncClient, auth_headers, custom_bot, monkeypatch):
    monkeypatch.setattr("app.api.v1.bots.get_llm_provider", lambda bot: FakeLLMProvider())

    response = await client.post(
        f"/api/v1/bots/{custom_bot['id']}/test-message", json={"message": "hello"}, headers=auth_headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["content"] == "This is a fake response."
    assert body["tokens_used"] == 12
