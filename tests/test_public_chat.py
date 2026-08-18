import json

from httpx import AsyncClient

from tests.conftest import FakeLLMProvider


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_type = "message"
        data = None
        for line in block.splitlines():
            if line.startswith("event:"):
                event_type = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data = json.loads(line[len("data:") :].strip())
        events.append((event_type, data))
    return events


async def test_widget_config_public_no_auth(client: AsyncClient, custom_bot):
    response = await client.get(f"/api/v1/public/bots/{custom_bot['id']}/widget-config")
    assert response.status_code == 200
    body = response.json()
    assert body["bot_id"] == custom_bot["id"]
    assert body["name"] == custom_bot["name"]


async def test_widget_config_hides_nonpublic_or_inactive_bots(client: AsyncClient, auth_headers):
    create = await client.post("/api/v1/bots", json={"name": "Draft Bot"}, headers=auth_headers)
    bot_id = create.json()["id"]  # stays in draft status - never activated

    response = await client.get(f"/api/v1/public/bots/{bot_id}/widget-config")
    assert response.status_code == 404


async def test_public_chat_streams_tokens_and_persists_messages(
    client: AsyncClient, auth_headers, custom_bot, monkeypatch
):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())

    response = await client.post(
        "/api/v1/public/chat",
        json={"bot_id": custom_bot["id"], "visitor_id": "visitor-1", "message": "What are your hours?"},
    )
    assert response.status_code == 200, response.text
    events = _parse_sse(response.text)

    token_events = [e for e in events if e[0] == "token"]
    done_events = [e for e in events if e[0] == "done"]
    assert len(token_events) == 5  # matches FakeLLMProvider's 5 chunks
    assert "".join(e[1]["delta"] for e in token_events) == "This is a fake response."
    assert len(done_events) == 1
    assert done_events[0][1]["tokens_used"] == 12

    conversation_id = done_events[0][1]["conversation_id"]
    conv_response = await client.get(
        f"/api/v1/bots/{custom_bot['id']}/conversations/{conversation_id}", headers=auth_headers
    )
    assert conv_response.status_code == 200
    messages = conv_response.json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["content"] == "This is a fake response."


async def test_public_chat_404_for_unknown_bot(client: AsyncClient):
    response = await client.post(
        "/api/v1/public/chat", json={"bot_id": "does-not-exist", "visitor_id": "v1", "message": "hi"}
    )
    assert response.status_code == 404


async def test_public_chat_rejects_disallowed_domain(client: AsyncClient, auth_headers, custom_bot):
    patch = await client.patch(
        f"/api/v1/bots/{custom_bot['id']}", json={"allowed_domains": ["allowed.example.com"]}, headers=auth_headers
    )
    assert patch.status_code == 200

    response = await client.post(
        "/api/v1/public/chat",
        json={"bot_id": custom_bot["id"], "visitor_id": "v2", "message": "hi"},
        headers={"Origin": "https://not-allowed.example.com"},
    )
    assert response.status_code == 403


async def test_public_chat_allows_normalized_www_domain(client: AsyncClient, auth_headers, custom_bot, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())
    await client.patch(
        f"/api/v1/bots/{custom_bot['id']}", json={"allowed_domains": ["example.com"]}, headers=auth_headers
    )

    response = await client.post(
        "/api/v1/public/chat",
        json={"bot_id": custom_bot["id"], "visitor_id": "v3", "message": "hi"},
        headers={"Origin": "https://www.example.com"},
    )
    assert response.status_code == 200


async def test_public_chat_dual_rate_limit(client: AsyncClient, auth_headers, custom_bot, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())
    await client.patch(f"/api/v1/bots/{custom_bot['id']}", json={"rate_limit_per_minute": 1}, headers=auth_headers)

    first = await client.post(
        "/api/v1/public/chat", json={"bot_id": custom_bot["id"], "visitor_id": "rl-visitor", "message": "one"}
    )
    assert first.status_code == 200

    second = await client.post(
        "/api/v1/public/chat", json={"bot_id": custom_bot["id"], "visitor_id": "rl-visitor", "message": "two"}
    )
    assert second.status_code == 429


async def test_conversation_reused_within_inactivity_window(client: AsyncClient, custom_bot, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())

    first = await client.post(
        "/api/v1/public/chat", json={"bot_id": custom_bot["id"], "visitor_id": "same-visitor", "message": "first"}
    )
    first_conversation_id = _parse_sse(first.text)[-1][1]["conversation_id"]

    second = await client.post(
        "/api/v1/public/chat", json={"bot_id": custom_bot["id"], "visitor_id": "same-visitor", "message": "second"}
    )
    second_conversation_id = _parse_sse(second.text)[-1][1]["conversation_id"]

    assert first_conversation_id == second_conversation_id
