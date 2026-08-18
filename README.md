# Backend — Multi-Tenant Chatbot SaaS Platform

FastAPI + SQLAlchemy 2.0 (async) + LangGraph + Groq. Lets registered owners
create AI chatbots with their own knowledge base, personality, and an
embeddable website widget.

## Stack

FastAPI · Uvicorn · SQLAlchemy 2.0 (async, `aiosqlite`) · Alembic · LangGraph
· Groq SDK · `sentence-transformers` (local embeddings) · ChromaDB (per-bot
collections) · `slowapi`/`limits` (rate limiting) · Pydantic v2 ·
`pytest` + `pytest-asyncio` + `httpx`.

## Setup

```bash
# from backend/, with the venv already created
.venv\Scripts\pip install -r requirements.txt

# .env already exists for local dev with generated dev secrets. To start
# from scratch instead: copy .env.example to .env and fill in real values.

.venv\Scripts\python -m alembic upgrade head

.venv\Scripts\python main.py
```

`main.py` reads `HOST`/`PORT`/`ENVIRONMENT` from `.env` and starts Uvicorn
accordingly (auto-reload on when `ENVIRONMENT=development`). It must be run
from `backend/` (not `python app/main.py` — that breaks the `app` package
import; see the docstring in `main.py`). Equivalent direct command, if
you'd rather set host/port on the command line instead of via `.env`:

```bash
.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Binds to `0.0.0.0:8000` so it's reachable from other machines on the LAN at
`http://192.168.0.174:8000`, not just `localhost`. `CORS_DASHBOARD_ORIGINS`
in `.env` must include whatever origin the Next.js frontend is actually
loaded from (localhost and/or the LAN IP).

Everything the app needs is read from `.env` via `pydantic-settings`
(`app/config.py`) — no configuration is expected to live at the OS/user
environment level. `.env.example` documents every key.

API docs: `http://localhost:8000/docs` (served by the dashboard app —
`/api/v1/public/*` is a separately-mounted app with no interactive docs of
its own, see **Architecture** below).

## Tests

```bash
.venv\Scripts\python -m pytest -q
```

34 tests covering auth, tenant-scoped bot CRUD, knowledge base ingestion
(success + failure paths), the public chat endpoint (SSE streaming, domain
allowlisting, dual rate limiting, conversation continuity), lead capture
(both trigger modes + field validation + CSV export), analytics, and API key
auth. LLM calls are stubbed via a `FakeLLMProvider` (see `tests/conftest.py`)
so the suite never needs a real Groq key or network access.

The full stack was also exercised live end-to-end (real `uvicorn` process,
real HTTP, real SSE over the wire, real ChromaDB/sentence-transformers
retrieval) against a small local OpenAI-compatible fake server
(`scripts/fake_llm_server.py`, dev-only utility, not part of the app) to
validate things a unit-test suite can't: 0.0.0.0 binding, the mounted-app
CORS isolation, and streaming actually working over a real socket.

## Architecture

```
app/main.py           top-level ASGI app: NO middleware of its own, just
                       mounts two independent FastAPI apps (see below)
app/config.py          pydantic-settings, reads .env
app/database.py        async engine/session, SQLite WAL mode (isolated,
                        documented as removable on Postgres migration)
app/models/            SQLAlchemy 2.0 declarative models (UUID PKs, UTC
                        DateTime, JSON columns, Python enums - see
                        app/models/common.py for the portability rules)
app/schemas/           Pydantic v2 request/response contracts
app/services/          business logic: auth, bots, knowledge base ingestion,
                        conversations, ChromaDB, CSV export, analytics,
                        encryption, API keys
app/llm/                LLMProvider interface + Groq/custom implementations
                        + the LangGraph chat-turn graph (see below)
app/api/v1/             route modules, one per resource
app/core/               rate limiting, global exception handlers
alembic/                migrations (`alembic upgrade head` on a fresh DB)
tests/                  pytest suite (FakeLLMProvider-based, no network)
```

### Two CORS zones, genuinely isolated

Section 8.3 requires the public widget API to allow any origin while the
dashboard/auth API stays locked to known frontend origins - and the two must
never bleed together. `app.mount()` alone does **not** achieve this:
Starlette middleware added to a parent FastAPI app still wraps every request
routed into a mounted sub-app, so a naive "mount a public app with its own
CORSMiddleware under a dashboard app that also has CORSMiddleware" leaks the
dashboard's `Access-Control-Allow-Credentials: true` onto public responses
alongside the public app's `Access-Control-Allow-Origin: *` — an invalid,
spec-violating combination. This was caught during live E2E testing (see
`git log` / commit history for the fix) and fixed by making the **top-level
app carry no middleware at all** — it only mounts two fully independent
FastAPI apps (`create_dashboard_app()`, `create_public_app()`), each owning
its own complete middleware stack.

### LangGraph chat orchestration (`app/llm/graph.py`)

Each chat turn runs through a two-node graph: `retrieve` (ChromaDB
similarity search against the bot's collection, skipped entirely if the bot
has no indexed documents) → `generate` (calls the resolved `LLMProvider`,
streamed token-by-token out of the graph via LangGraph's custom stream
writer, `get_stream_writer()`). The request handler drives the graph with
`astream(..., stream_mode=["custom", "updates"])`: `"custom"` events are the
live token deltas forwarded straight into the SSE response; `"updates"`
events carry each node's return value, accumulated into the final state
(`retrieved_chunks`, `tokens_used`, `latency_ms`) used for persistence and
the closing `done` SSE event. This is a real graph (not a plain function
chain) specifically so more nodes - moderation, tool calls, a smarter
lead-capture decision - can be added later without restructuring the
request-handling code that drives it.

**On "smart, not if/else":** every chat response is generated by the LLM
(Groq or the owner's own endpoint) against the conversation history and
retrieved knowledge-base context — the model does the actual understanding.
The only rule-based logic in the loop is product-level, not "intelligence"-
level, and is exactly what the spec calls for in Section 5.3: lead-capture
*triggers* (`before_chat` / `after_n_messages` / `manual`) are deliberately
deterministic so an owner can configure predictable behavior for their
bot. Retrieval is also deterministic (always attempted when the bot has an
indexed KB) rather than agentic — a full tool-calling ReAct loop (letting
the model itself decide *whether* to search the KB, *whether* to ask for
contact info) is a natural next step given the graph is already structured
for it, but adds real complexity (streaming + tool-calls together are
provider/model-dependent) that felt like scope creep for this pass. Flagging
this explicitly rather than silently deciding it — say the word and it's a
graph-node addition, not a rewrite.

### LLM provider abstraction (`app/llm/`)

`LLMProvider` (`base.py`) is the single interface both paths implement:
`GroqProvider` wraps the official SDK; `CustomAPIProvider` wraps
`httpx.AsyncClient` against an owner-supplied endpoint (OpenAI-compatible
request/response shape, or a best-effort dot-path extraction for arbitrary
JSON shapes). `app/llm/factory.py` is the only place that branches on
provider type and resolves the API key priority order (bot key → owner
default key → optional platform fallback key), so adding a third provider
later doesn't touch chat-handling code at all.

### Channel abstraction

Every `Bot` gets exactly one auto-created `website` `Channel` row.
`Conversation`/`Message` reference `channel_id`, never `bot_id` directly.
Phase 2 (WhatsApp) — **not built**, deliberately — would add: a `whatsapp`
value already sitting in the `ChannelType` enum, a new webhook route that
creates `Conversation`/`Message` rows against a new `whatsapp` Channel, and
a new `LLMProvider`-style adapter if needed. Nothing in conversation
storage, LLM routing, or KB retrieval needs to change.

### Before-chat lead capture (form shown on widget open, before any message)

`Bot.lead_capture_config.trigger = "before_chat"` means the widget shows a
form before the chat UI unlocks. Since a `Conversation` row didn't
previously exist until the first chat message, there was no `conversation_id`
for the widget to submit that form against — so `POST
/api/v1/public/bots/{bot_id}/conversations` was added: call it on widget
open (visitor_id + optional page_url) to get/resume a `conversation_id`
immediately, check `lead_capture_required_fields` to know whether to render
the form, then `POST /public/conversations/{id}/lead` before the first
`POST /public/chat`. `POST /chat` still lazily creates a conversation for
bots that don't use `before_chat`, and re-checks the required fields
server-side regardless (never trusts the frontend to have actually gated
the UI).

### Widget embedding contract (frontend deliverable, documented here)

Two embed modes per Section 8.1: an iframe pointed at a frontend-hosted chat
page, or a `<script src=".../widget.js" data-bot-id="...">` snippet (the
GHL/Intercom-style pattern) that injects a floating bubble via the parent
page's DOM — recommended to use Shadow DOM for style isolation on page
builders like GHL. Both fetch bot config from `GET
/api/v1/public/bots/{bot_id}/widget-config` on load. **`widget.js` itself is
served by the frontend app, not this backend** — the decision Section 8.1
asks for explicitly ("pick one, be consistent"), made this way so the JS
asset ships from the same build/deploy as the rest of the widget UI rather
than requiring backend redeploys to change it.

### Rate limiting

The public chat endpoint enforces two independent layers (`app/core/rate_limit.py`):
a per-bot ceiling (`Bot.rate_limit_per_minute`) and a stricter per-visitor
limit, both on a moving-window strategy from the `limits` package (the
engine `slowapi` itself wraps) so the per-bot limit can be dynamic —
`slowapi`'s static decorator syntax can't express a limit that varies by DB
row. `slowapi`'s `Limiter` is used directly via decorator for simpler,
static cases (e.g. login brute-force protection). In-memory by default;
point `RATE_LIMIT_STORAGE_URI` at Redis for multi-worker production
deployments where limits need to be shared across processes.

### Security notes

- Owner-supplied secrets (bot/owner Groq keys, custom endpoint auth header
  values) are Fernet-encrypted at rest (`app/services/encryption.py`) and
  never round-trip back to the client (`bot_to_read_dict` redacts them).
  Rotating `ENCRYPTION_KEY` invalidates every previously-encrypted secret —
  documented limitation, not a bug.
- Every bot-scoped query filters `WHERE owner_id = current_user.id` at the
  service layer, not just via a route decorator (`get_owned_bot`).
- Uploaded filenames are sanitized before being used in any path join
  (`kb_service._safe_filename`) to prevent path traversal.
- The public chat endpoint never distinguishes "bot doesn't exist" from
  "bot exists but is disabled" (`404` either way) and never leaks upstream
  LLM auth failures to anonymous visitors (logged + `Bot.last_error` set
  instead; visitor sees a generic fallback message).

## Deliverables checklist

- [x] SQLAlchemy models + Alembic migrations, applied cleanly on a fresh DB
- [x] Auth: register, login, JWT, protected route dependency (+ API keys on the same dependency)
- [x] Bot CRUD + duplicate, tenant-scoped at the query layer
- [x] Knowledge base ingestion (file/URL/text), async processing + status polling
- [x] ChromaDB, per-bot collections, retrieval verified end-to-end (including live semantic retrieval in the smoke test)
- [x] LLMProvider abstraction: Groq path + custom-endpoint path (OpenAI-compatible + dot-path extraction)
- [x] Public chat: SSE streaming via LangGraph, dual rate limiting, domain allowlisting, conversation persistence
- [x] Lead capture: both trigger modes, before-chat conversation bootstrap endpoint, field validation, CSV export
- [x] Widget-config public endpoint; CORS correctly isolated between public/dashboard (verified live, bug found and fixed)
- [x] Analytics via real SQL aggregation (no in-Python aggregation)
- [x] API key management, unified JWT-or-key auth dependency
- [x] `.env` + `.env.example` fully documented, binds to `0.0.0.0`, CORS includes the LAN origin
- [x] 34 pytest tests (auth, tenant isolation, KB ingestion incl. failure paths, chat happy/error/rate-limit paths, lead capture, analytics, API keys) + a live E2E smoke test against a real running server
- [x] This README, including where WhatsApp (Phase 2) plugs in
