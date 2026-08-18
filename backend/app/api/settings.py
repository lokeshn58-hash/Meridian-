"""Settings screen backing API: weights, thresholds, keyword lists, exclusions,
demand calendar, report branding. Nothing here is hardcoded in Python.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .. import config
from ..schemas import SettingsPatch
from ..services import cache, ota_datasets
from ..settings_env import get_env_settings

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def read_settings() -> dict[str, Any]:
    env = get_env_settings()
    cfg = config.load_config()
    return {
        "config": cfg,
        "defaults": config.load_defaults(),
        "overrides": config.load_overrides(),
        "overrides_path": str(config.overrides_path()),
        "environment": {
            "google_api_key_configured": bool(env.google_maps_api_key),
            "meta_token_configured": bool(env.meta_access_token),
            "use_fixtures": env.use_fixtures,
            "user_agent": env.resolved_user_agent,
            "data_dir": str(env.data_dir),
        },
        "guardrails": {
            "villa_filter_enabled": cfg["exclusions"]["villa_filter_enabled"],
            "ota_manual_capture_only": True,
            "ota_bulk_scraping": "blocked in code (app/guardrails.py)",
            "licensed_datasets": ota_datasets.describe(),
        },
        "cache": cache.stats(),
    }


@router.put("")
def update_settings(patch: SettingsPatch) -> dict[str, Any]:
    try:
        merged = config.save_overrides(patch.patch)
    except config.ConfigError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"config": merged, "overrides": config.load_overrides()}


@router.post("/reset")
def reset_settings() -> dict[str, Any]:
    return {"config": config.reset_overrides(), "overrides": {}}


@router.get("/calendar")
def read_calendar() -> list[dict[str, Any]]:
    return config.get("demand_calendar", [])


@router.put("/calendar")
def update_calendar(entries: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        merged = config.save_overrides({"demand_calendar": entries})
    except config.ConfigError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"demand_calendar": merged["demand_calendar"]}


@router.post("/cache/purge")
def purge_cache() -> dict[str, int]:
    return {"purged": cache.purge_expired()}
