"""Editable configuration store.

Two layers:

  1. `app/data/default_config.json` — shipped defaults, never written to.
  2. `<data_dir>/config.json`       — the operator's overrides, written by the
                                     settings screen or edited by hand.

The merged view is what the rest of the app reads. Nothing tunable is
hardcoded in Python: weights, thresholds, complaint keywords, exclusion lists,
benchmark economics and the demand calendar all live here so they can be
adjusted after the first few real runs without a code change.
"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

from .settings_env import BACKEND_ROOT, get_env_settings

DEFAULTS_PATH = BACKEND_ROOT / "app" / "data" / "default_config.json"

_lock = threading.Lock()
_cache: dict[str, Any] | None = None
_cache_stamp: tuple[float, float] | None = None


class ConfigError(ValueError):
    """Raised when a config patch would put the app in an invalid state."""


def overrides_path() -> Path:
    env = get_env_settings()
    env.data_dir.mkdir(parents=True, exist_ok=True)
    return env.data_dir / "config.json"


def load_defaults() -> dict[str, Any]:
    return json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))


def load_overrides() -> dict[str, Any]:
    path = overrides_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # pragma: no cover - operator typo path
        raise ConfigError(f"{path} is not valid JSON: {exc}") from exc


def deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge `patch` into `base`. Lists replace wholesale."""
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _stamp() -> tuple[float, float]:
    path = overrides_path()
    return (
        DEFAULTS_PATH.stat().st_mtime,
        path.stat().st_mtime if path.exists() else 0.0,
    )


def load_config(force: bool = False) -> dict[str, Any]:
    """Return the merged config, re-reading whenever a file changed on disk."""
    global _cache, _cache_stamp
    with _lock:
        stamp = _stamp()
        if force or _cache is None or _cache_stamp != stamp:
            _cache = deep_merge(load_defaults(), load_overrides())
            _cache_stamp = stamp
        return copy.deepcopy(_cache)


def get(path: str, default: Any = None) -> Any:
    """Dotted lookup, e.g. get("scoring.weights.pricing")."""
    node: Any = load_config()
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def validate(cfg: dict[str, Any]) -> None:
    weights = cfg.get("scoring", {}).get("weights", {})
    expected = {"pictures", "content", "communication", "pricing"}
    if set(weights) != expected:
        raise ConfigError(f"scoring.weights must have exactly the keys {sorted(expected)}")
    total = sum(float(v) for v in weights.values())
    if abs(total - 1.0) > 0.001:
        raise ConfigError(f"scoring.weights must sum to 1.0 (got {total:.3f})")
    if any(float(v) < 0 for v in weights.values()):
        raise ConfigError("scoring.weights may not be negative")

    tiers = cfg.get("scoring", {}).get("tier_thresholds", {})
    if not (tiers.get("A", 0) > tiers.get("B", 0) > tiers.get("C", 0)):
        raise ConfigError("scoring.tier_thresholds must satisfy A > B > C")

    exclusions = cfg.get("exclusions", {})
    if not isinstance(exclusions.get("villa_filter_enabled"), bool):
        raise ConfigError("exclusions.villa_filter_enabled must be true or false")

    for entry in cfg.get("demand_calendar", []):
        for field in ("name", "start", "end"):
            if not entry.get(field):
                raise ConfigError(f"demand_calendar entries need a '{field}'")
        if entry["end"] < entry["start"]:
            raise ConfigError(
                f"demand_calendar entry '{entry['name']}' ends before it starts"
            )


def save_overrides(patch: dict[str, Any]) -> dict[str, Any]:
    """Deep-merge `patch` into the override file and return the merged config."""
    with _lock:
        current = load_overrides()
        new_overrides = deep_merge(current, patch)
        merged = deep_merge(load_defaults(), new_overrides)
        validate(merged)
        overrides_path().write_text(
            json.dumps(new_overrides, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return load_config(force=True)


def reset_overrides() -> dict[str, Any]:
    with _lock:
        path = overrides_path()
        if path.exists():
            path.unlink()
    return load_config(force=True)
