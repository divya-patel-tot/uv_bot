import asyncio

from httpx import AsyncClient


async def _create_bot(client: AsyncClient, auth_headers) -> str:
    response = await client.post("/api/v1/bots", json={"name": "KB Bot"}, headers=auth_headers)
    return response.json()["id"]


async def _wait_for_status(client: AsyncClient, bot_id: str, document_id: str, auth_headers, timeout=10.0) -> dict:
    elapsed = 0.0
    while elapsed < timeout:
        response = await client.get(
            f"/api/v1/bots/{bot_id}/knowledge-base/{document_id}/status", headers=auth_headers
        )
        body = response.json()
        if body["status"] in ("indexed", "failed"):
            return body
        await asyncio.sleep(0.2)
        elapsed += 0.2
    raise TimeoutError(f"document {document_id} never left pending/processing: {body}")


async def test_raw_text_ingestion_indexes_successfully(client: AsyncClient, auth_headers):
    bot_id = await _create_bot(client, auth_headers)

    create = await client.post(
        f"/api/v1/bots/{bot_id}/knowledge-base",
        json={
            "source_type": "raw_text",
            "source_name": "Pricing info",
            "raw_text": "Our Pro plan costs $49/month and includes unlimited bots. "
            "Our Enterprise plan is custom-priced and includes SSO.",
        },
        headers=auth_headers,
    )
    assert create.status_code == 201, create.text
    document = create.json()

    final = await _wait_for_status(client, bot_id, document["id"], auth_headers)
    assert final["status"] == "indexed", final
    assert final["chunk_count"] >= 1


async def test_url_ingestion_failure_sets_failed_status_gracefully(client: AsyncClient, auth_headers):
    bot_id = await _create_bot(client, auth_headers)

    create = await client.post(
        f"/api/v1/bots/{bot_id}/knowledge-base",
        json={"source_type": "url", "source_name": "Unreachable", "url": "http://this-domain-does-not-exist.invalid"},
        headers=auth_headers,
    )
    assert create.status_code == 201, create.text
    document = create.json()
    assert document["status"] == "failed"
    assert document["error_message"]


async def test_list_and_delete_document(client: AsyncClient, auth_headers):
    bot_id = await _create_bot(client, auth_headers)

    create = await client.post(
        f"/api/v1/bots/{bot_id}/knowledge-base",
        json={"source_type": "raw_text", "source_name": "Doc", "raw_text": "Some content here."},
        headers=auth_headers,
    )
    document_id = create.json()["id"]
    await _wait_for_status(client, bot_id, document_id, auth_headers)

    listing = await client.get(f"/api/v1/bots/{bot_id}/knowledge-base", headers=auth_headers)
    assert listing.status_code == 200
    assert any(d["id"] == document_id for d in listing.json())

    delete = await client.delete(f"/api/v1/bots/{bot_id}/knowledge-base/{document_id}", headers=auth_headers)
    assert delete.status_code == 204

    listing_after = await client.get(f"/api/v1/bots/{bot_id}/knowledge-base", headers=auth_headers)
    assert not any(d["id"] == document_id for d in listing_after.json())


async def test_kb_is_tenant_scoped(client: AsyncClient, auth_headers):
    bot_id = await _create_bot(client, auth_headers)

    other_register = await client.post(
        "/api/v1/auth/register",
        json={"email": "kbother@example.com", "password": "password123", "full_name": "KB Other"},
    )
    other_headers = {"Authorization": f"Bearer {other_register.json()['access_token']}"}

    response = await client.post(
        f"/api/v1/bots/{bot_id}/knowledge-base",
        json={"source_type": "raw_text", "source_name": "Doc", "raw_text": "content"},
        headers=other_headers,
    )
    assert response.status_code == 404


async def test_invalid_source_type_payload_rejected(client: AsyncClient, auth_headers):
    bot_id = await _create_bot(client, auth_headers)
    response = await client.post(
        f"/api/v1/bots/{bot_id}/knowledge-base",
        json={"source_type": "raw_text", "source_name": "Missing text"},
        headers=auth_headers,
    )
    assert response.status_code == 422
