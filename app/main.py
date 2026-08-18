import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.applications import Starlette
from starlette.routing import Mount

from app.api.v1 import analytics, api_keys, auth, bots, knowledge_base, llm, public
from app.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.rate_limit import limiter

logging.basicConfig(level=logging.INFO)

settings = get_settings()


def create_public_app() -> FastAPI:
    """Public, anonymous-visitor-facing endpoints (widget-config, chat,
    lead capture). CORS here is deliberately wide open (`allow_origins=["*"]`)
    since owners embed this on arbitrary domains we can't know in advance.
    """
    public_app = FastAPI(title=f"{settings.APP_NAME} - Public Widget API")
    public_app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )
    register_exception_handlers(public_app)
    public_app.include_router(public.router)
    return public_app


def create_dashboard_app() -> FastAPI:
    """Authenticated owner-facing API. CORS stays locked to known frontend
    origins from .env - never wide open, unlike the public widget app.
    """
    dashboard_app = FastAPI(title=settings.APP_NAME)

    dashboard_app.state.limiter = limiter
    dashboard_app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    register_exception_handlers(dashboard_app)

    dashboard_app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_dashboard_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    dashboard_app.include_router(auth.router, prefix="/api/v1")
    dashboard_app.include_router(bots.router, prefix="/api/v1")
    dashboard_app.include_router(knowledge_base.router, prefix="/api/v1")
    dashboard_app.include_router(analytics.router, prefix="/api/v1")
    dashboard_app.include_router(api_keys.router, prefix="/api/v1")
    dashboard_app.include_router(llm.router, prefix="/api/v1")

    @dashboard_app.get("/health")
    async def health():
        return {"status": "ok"}

    return dashboard_app


def create_app() -> Starlette:
    """The top-level ASGI app is a plain Starlette router, not a FastAPI
    instance - deliberately.

    Two reasons:

    1. Section 8.3 requires two CORS configurations that must never bleed
       into each other, but `app.mount()` does NOT give that isolation on
       its own: middleware added to a parent app still wraps every request
       routed into a mounted sub-app (mounting only delegates path routing,
       not the middleware stack). Adding CORSMiddleware to this top-level
       app - even just for the dashboard - would leak its
       `Access-Control-Allow-Credentials` header onto public widget
       responses alongside the public app's `Access-Control-Allow-Origin: *`,
       an invalid combination per the CORS spec.
    2. `FastAPI()` auto-registers its own `/docs`, `/redoc`, `/openapi.json`
       routes at construction time - before any `.mount()` calls are added -
       so if this were a FastAPI instance, those routes would shadow the
       dashboard sub-app's real (populated) docs at the same paths under the
       "/" mount, serving an empty top-level schema instead ("No operations
       defined in spec!"). A plain Starlette container has no such routes,
       so requests fall through to the mounted apps' own /docs correctly.

    Both zones are fully-formed FastAPI apps (with their own docs, OpenAPI
    schema, and middleware stack) mounted onto a parent that carries none of
    its own.
    """
    return Starlette(
        routes=[
            Mount("/api/v1/public", app=create_public_app()),
            Mount("/", app=create_dashboard_app()),
        ]
    )


app = create_app()
