from collections import Counter
from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.routing import APIRoute

from fastapi import Depends, FastAPI, HTTPException

from sqlalchemy import text
from db.database import engine

from fastapi.middleware.cors import CORSMiddleware

from api.auth import router as auth_router
from api.users import router as users_router
from api.validate import router as validate_router
from api.generate import router as generate_router
from api.identifier_database import router as identifiers_router
from api.database_management import (
    router as database_management_router,
)
from api.projects import router as projects_router
from core.authorization import authorize

#Allows imports from env
import os

#Logging import
import logging

DEFAULT_CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

cors_origins_env = os.getenv("CORS_ORIGINS")

if cors_origins_env:
    CORS_ORIGINS = [
        origin.strip()
        for origin in cors_origins_env.split(",")
        if origin.strip()
    ]
else:
    CORS_ORIGINS = DEFAULT_CORS_ORIGINS

FRONTEND_DIST_DIR = (
    Path(__file__).resolve().parents[2]
    / "frontend-vite"
    / "dist"
)

FRONTEND_ASSETS_DIR = FRONTEND_DIST_DIR / "assets"

# FastAPI serves /docs and /openapi.json outside the app's dependencies, so
# they would skip ``authorize()``. Off unless explicitly enabled (local dev).
API_DOCS_ENABLED = (
    os.getenv("API_DOCS_ENABLED", "false").strip().lower() == "true"
)

logger = logging.getLogger(__name__)


# Every route below, and every route of every included router, runs
# ``authorize()`` first: identity from oauth2-proxy's headers, decision from
# OPA. Deny by default; see ``core/authorization.py``.
app = FastAPI(
    title="UUID Toolkit API",
    description="API for validating, generating, and managing UUID identifiers.",
    version="0.1.0",
    dependencies=[Depends(authorize)],
    openapi_url="/openapi.json" if API_DOCS_ENABLED else None,
)


# Behind oauth2-proxy the frontend and API share one origin, so CORS only
# matters for the Vite dev server.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health_check() -> dict:
    """
    Basic endpoint to check whether the API is running.
    """
    return {
        "status": "ok",
        "message": "UUID Toolkit API is running.",
    }
#Checking that the database is available and ready to accept connections.
@app.get("/api/ready")
def readiness_check():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Database readiness check failed.")

        raise HTTPException(
            status_code=503,
            detail="Database is unavailable.",
        )

    return {
        "status": "ready",
        "message": "UUID Toolkit API is ready.",
    }


# Register endpoint groups.
# These create:
# POST /api/validate
# POST /api/generate
# POST /api/identifiers
app.include_router(validate_router, prefix="/api")
app.include_router(generate_router, prefix="/api")
app.include_router(identifiers_router,prefix="/api")
app.include_router(database_management_router,prefix="/api")
app.include_router(projects_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(users_router, prefix="/api")


def _serve_index_html() -> FileResponse:
    """
    Return the built React app, or a 404 when it hasn't been built.

    Only called after ``authorize()`` has let the request through, so a
    missing frontend build (for example, the backend-only CI job) never
    skips authorization.
    """
    index_path = FRONTEND_DIST_DIR / "index.html"

    if not index_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Frontend build not found.",
        )

    return FileResponse(index_path)


# The built JS/CSS is served by a route rather than a ``StaticFiles`` mount,
# because mounts bypass the app's dependencies and so would bypass
# ``authorize()``.
@app.get("/assets/{asset_path:path}", include_in_schema=False)
def serve_frontend_asset(
    asset_path: str,
) -> FileResponse:
    assets_dir = FRONTEND_ASSETS_DIR.resolve()
    asset = (assets_dir / asset_path).resolve()

    if not asset.is_relative_to(assets_dir) or not asset.is_file():
        raise HTTPException(
            status_code=404,
            detail="Asset not found.",
        )

    return FileResponse(asset)


@app.get("/", include_in_schema=False)
def serve_frontend_root():
    return _serve_index_html()


@app.get("/{full_path:path}", include_in_schema=False)
def serve_frontend(
    full_path: str,
):
    if full_path == "api" or full_path.startswith("api/"):
        raise HTTPException(
            status_code=404,
            detail="API endpoint not found.",
        )

    return _serve_index_html()


# OPA decides by route name (``endpoint`` in its input), so two routes
# sharing a name would share their rules. Refuse to start instead.
_duplicate_route_names = [
    name
    for name, count in Counter(
        route.name
        for route in app.routes
        if isinstance(route, APIRoute)
    ).items()
    if count > 1
]

if _duplicate_route_names:
    raise RuntimeError(
        "Route names must be unique, OPA's policy keys on them: "
        f"{sorted(_duplicate_route_names)}."
    )
