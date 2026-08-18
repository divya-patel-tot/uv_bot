import json

from httpx import AsyncClient

from tests.conftest import FakeLLMProvider


def _last_event(text: str, event_type: str) -> dict:
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        lines = block.splitlines()
        if any(line.strip() == f"event: {event_type}" for line in lines):
            data_line = next(line for line in lines if line.startswith("data:"))
            return json.loads(data_line[len("data:") :].strip())
    raise AssertionError(f"no '{event_type}' event found in stream")


async def _bot_with_before_chat_lead_capture(client: AsyncClient, auth_headers) -> dict:
    payload = {
        "name": "Lead Bot",
        "llm_provider": "custom",
        "custom_api_config": {"endpoint_url": "http://fake-llm.invalid", "request_format": "openai_compatible"},
        "lead_capture_config": {
            "enabled": True,
            "trigger": "before_chat",
            "fields": [{"key": "email", "label": "Your email", "type": "email", "required": True}],
        },
    }
    create = await client.post("/api/v1/bots", json=payload, headers=auth_headers)
    bot = create.json()
    activate = await client.patch(f"/api/v1/bots/{bot['id']}", json={"status": "active"}, headers=auth_headers)
    return activate.json()


async def test_before_chat_lead_capture_blocks_chat_until_submitted(client: AsyncClient, auth_headers, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())
    bot = await _bot_with_before_chat_lead_capture(client, auth_headers)

    start = await client.post(
        f"/api/v1/public/bots/{bot['id']}/conversations", json={"visitor_id": "lead-visitor"}
    )
    assert start.status_code == 201, start.text
    started = start.json()
    assert started["lead_capture_required_fields"] == ["email"]
    conversation_id = started["conversation_id"]

    blocked = await client.post(
        "/api/v1/public/chat",
        json={"bot_id": bot["id"], "visitor_id": "lead-visitor", "message": "hi before submitting"},
    )
    assert blocked.status_code == 428

    submit = await client.post(
        f"/api/v1/public/conversations/{conversation_id}/lead", json={"fields": {"email": "visitor@example.com"}}
    )
    assert submit.status_code == 200
    assert submit.json()["visitor_metadata"]["email"] == "visitor@example.com"

    allowed = await client.post(
        "/api/v1/public/chat",
        json={"bot_id": bot["id"], "visitor_id": "lead-visitor", "message": "hi after submitting"},
    )
    assert allowed.status_code == 200


async def test_new_conversation_inherits_visitor_lead(client: AsyncClient, auth_headers, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())
    monkeypatch.setattr("app.services.conversation_service.settings.CONVERSATION_INACTIVITY_MINUTES", -1)
    bot = await _bot_with_before_chat_lead_capture(client, auth_headers)

    start = await client.post(
        f"/api/v1/public/bots/{bot['id']}/conversations", json={"visitor_id": "returning-visitor"}
    )
    conversation_id = start.json()["conversation_id"]
    await client.post(
        f"/api/v1/public/conversations/{conversation_id}/lead",
        json={"fields": {"email": "returning@example.com"}},
    )

    again = await client.post(
        f"/api/v1/public/bots/{bot['id']}/conversations", json={"visitor_id": "returning-visitor"}
    )
    body = again.json()
    assert body["conversation_id"] != conversation_id
    assert body["visitor_metadata"]["email"] == "returning@example.com"
    assert body["lead_capture_required_fields"] == []

    allowed = await client.post(
        "/api/v1/public/chat",
        json={"bot_id": bot["id"], "visitor_id": "returning-visitor", "message": "it's me again"},
    )
    assert allowed.status_code == 200


async def test_lead_field_validation_rejects_bad_email(client: AsyncClient, auth_headers):
    bot = await _bot_with_before_chat_lead_capture(client, auth_headers)
    start = await client.post(f"/api/v1/public/bots/{bot['id']}/conversations", json={"visitor_id": "bad-email"})
    conversation_id = start.json()["conversation_id"]

    response = await client.post(
        f"/api/v1/public/conversations/{conversation_id}/lead", json={"fields": {"email": "not-an-email"}}
    )
    assert response.status_code == 422


async def test_after_n_messages_lead_prompt_fires(client: AsyncClient, auth_headers, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())
    payload = {
        "name": "Followup Lead Bot",
        "llm_provider": "custom",
        "custom_api_config": {"endpoint_url": "http://fake-llm.invalid", "request_format": "openai_compatible"},
        "lead_capture_config": {
            "enabled": True,
            "trigger": "after_n_messages",
            "trigger_value": 2,
            "fields": [{"key": "email", "label": "Email", "type": "email", "required": True}],
        },
    }
    create = await client.post("/api/v1/bots", json=payload, headers=auth_headers)
    bot = create.json()
    await client.patch(f"/api/v1/bots/{bot['id']}", json={"status": "active"}, headers=auth_headers)

    r1 = await client.post(
        "/api/v1/public/chat", json={"bot_id": bot["id"], "visitor_id": "followup-visitor", "message": "msg1"}
    )
    assert _last_event(r1.text, "done")["lead_capture_prompt"] is None

    r2 = await client.post(
        "/api/v1/public/chat", json={"bot_id": bot["id"], "visitor_id": "followup-visitor", "message": "msg2"}
    )
    prompt = _last_event(r2.text, "done")["lead_capture_prompt"]
    assert prompt is not None
    assert prompt[0]["key"] == "email"


async def test_leads_csv_export(client: AsyncClient, auth_headers, monkeypatch):
    monkeypatch.setattr("app.api.v1.public.get_llm_provider", lambda bot: FakeLLMProvider())
    bot = await _bot_with_before_chat_lead_capture(client, auth_headers)

    start = await client.post(f"/api/v1/public/bots/{bot['id']}/conversations", json={"visitor_id": "csv-visitor"})
    conversation_id = start.json()["conversation_id"]
    await client.post(
        f"/api/v1/public/conversations/{conversation_id}/lead", json={"fields": {"email": "csv@example.com"}}
    )

    response = await client.get(f"/api/v1/bots/{bot['id']}/leads/export", headers=auth_headers)
    assert response.status_code == 200
    assert "csv@example.com" in response.text
    assert response.headers["content-type"].startswith("text/csv")
