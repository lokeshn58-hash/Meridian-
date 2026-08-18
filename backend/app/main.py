"""FastAPI application entry point.

    uvicorn app.main:app --reload --port 8000    (from the backend/ directory)

Serves the API and, when the frontend has been built, the React bundle from
frontend/dist so the whole tool runs from one process.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, config
from .api import locations, ota, runs, settings
from .db import init_db
from .security import AccessTokenMiddleware, assert_safe_binding
from .services import cache, runner
from .settings_env import REPO_ROOT, get_env_settings

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s"
)
log = logging.getLogger("propertyaudit")

FRONTEND_DIST = REPO_ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    env = get_env_settings()
    assert_safe_binding(env.bind_host, env.access_token)
    init_db()
    stale = runner.purge_stale_runs()
    if stale:
        log.warning("marked %s interrupted run(s) as failed", stale)
    purged = cache.purge_expired()
    if purged:
        log.info("purged %s expired cache entries", purged)
    runner.queue.ensure_worker()
    log.info(
        "PropertyAudit %s ready on %s — access token %s",
        __version__,
        env.bind_host,
        "required" if env.access_token else "NOT set (loopback only)",
    )
    if not env.google_maps_api_key and not env.use_fixtures:
        log.warning(
            "No Google Maps API key configured. Set PROPERTYAUDIT_GOOGLE_MAPS_API_KEY in .env, "
            "or set PROPERTYAUDIT_USE_FIXTURES=1 to explore the app on synthetic demo data."
        )
    yield


app = FastAPI(
    title="PropertyAudit",
    version=__version__,
    description="Hospitality revenue & visibility audits for independent properties.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_env_settings().cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

_access_token = get_env_settings().access_token
if _access_token:
    app.add_middleware(AccessTokenMiddleware, token=_access_token)

app.include_router(runs.router)
app.include_router(locations.router)
app.include_router(settings.router)
app.include_router(ota.router)


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict[str, str]:
    """Unauthenticated liveness probe for container/orchestrator health checks."""
    return {"status": "ok", "version": __version__}


@app.get("/api/health")
def health() -> dict[str, Any]:
    env = get_env_settings()
    return {
        "status": "ok",
        "version": __version__,
        "data_source": "fixtures" if env.use_fixtures else "google_places_api",
        "google_api_key_configured": bool(env.google_maps_api_key),
        "meta_token_configured": bool(env.meta_access_token),
        "villa_filter_enabled": config.get("exclusions.villa_filter_enabled", True),
        "queue_pending": runner.queue.pending,
        "current_run_id": runner.queue.current_run_id,
    }


if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")
