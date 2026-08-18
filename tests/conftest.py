"""Test env vars must be set before `app.*` is imported anywhere, since
app.config.get_settings() is @lru_cache'd and several modules (app.database,
app.services.chroma_service) read settings at import time.
"""

import os
import shutil
from pathlib import Path
from uuid import uuid4

_TEST_DATA_DIR = Path(__file__).parent / "_test_data"
if _TEST_DATA_DIR.exists():
    shutil.rmtree(_TEST_DATA_DIR)
_TEST_DATA_DIR.mkdir(parents=True)

os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{(_TEST_DATA_DIR / 'test.db').as_posix()}"
os.environ["CHROMA_PERSIST_DIR"] = str(_TEST_DATA_DIR / "chroma")
os.environ["UPLOAD_DIR"] = str(_TEST_DATA_DIR / "uploads")
os.environ["ENCRYPTION_KEY"] = "YVXEsmDp9cgk37PdQJWp-Ugd7xLPqET0nkxnOFZEHxo="
os.environ["JWT_SECRET_KEY"] = "test-secret-key"
os.environ["RATE_LIMIT_STORAGE_URI"] = "memory://"
os.environ["CORS_DASHBOARD_ORIGINS"] = "http://localhost:3000"

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.database import Base, engine
from app.llm.base import LLMChunk, LLMProvider, LLMResponse
from app.main import app


class FakeLLMProvider(LLMProvider):
    """Deterministic stand-in for Groq/custom providers so tests never hit
    the network and don't require a real API key.
    """

    async def generate(self, messages: list[dict], config: dict) -> LLMResponse:
        return LLMResponse(content="This is a fake response.", tokens_used=12, latency_ms=5)

    async def stream(self, messages: list[dict], config: dict):
        for word in ["This ", "is ", "a ", "fake ", "response."]:
            yield LLMChunk(delta=word)
        yield LLMChunk(delta="", tokens_used=12)


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _setup_database():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture
async def registered_user(client: AsyncClient):
    # The test DB persists for the whole session (see _setup_database), so
    # each test needs its own email to avoid 409s from prior tests' users.
    payload = {
        "email": f"owner-{uuid4().hex[:12]}@example.com",
        "password": "supersecret123",
        "full_name": "Test Owner",
        "company_name": "Acme Inc",
    }
    response = await client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    return {"user": body["user"], "token": body["access_token"], "password": payload["password"]}


@pytest_asyncio.fixture
async def auth_headers(registered_user):
    return {"Authorization": f"Bearer {registered_user['token']}"}


@pytest_asyncio.fixture
async def custom_bot(client: AsyncClient, auth_headers: dict):
    """A bot configured with the `custom` LLM provider (no real Groq key
    needed) - tests that need to exercise chat generation monkeypatch
    app.api.v1.public.get_llm_provider / app.api.v1.bots.get_llm_provider
    with FakeLLMProvider so this endpoint_url is never actually called.
    """
    payload = {
        "name": "Support Bot",
        "llm_provider": "custom",
        "custom_api_config": {
            "endpoint_url": "http://fake-llm.invalid/v1/chat/completions",
            "request_format": "openai_compatible",
        },
    }
    response = await client.post("/api/v1/bots", json=payload, headers=auth_headers)
    assert response.status_code == 201, response.text
    bot = response.json()

    activate = await client.patch(f"/api/v1/bots/{bot['id']}", json={"status": "active"}, headers=auth_headers)
    assert activate.status_code == 200, activate.text
    return activate.json()
