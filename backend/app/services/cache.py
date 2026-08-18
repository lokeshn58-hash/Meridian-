"""TTL cache for external API payloads, backed by the SQLite `cache_entries` table.

Re-running a location within the TTL (7 days by default) skips the network
entirely, which is what makes weekly re-runs cheap and what keeps us well
inside API quotas.
"""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select

from ..db import session_scope
from ..models import CacheEntry, utcnow


def make_key(namespace: str, *parts: Any) -> str:
    blob = json.dumps(parts, sort_keys=True, default=str)
    digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:40]
    return f"{namespace}:{digest}"


def get(key: str) -> dict[str, Any] | None:
    with session_scope() as session:
        entry = session.get(CacheEntry, key)
        if entry is None:
            return None
        if entry.expires_at <= utcnow().replace(tzinfo=None):
            session.delete(entry)
            return None
        return entry.payload


def set(key: str, namespace: str, payload: dict[str, Any], ttl_days: float) -> None:
    expires = utcnow().replace(tzinfo=None) + timedelta(days=ttl_days)
    with session_scope() as session:
        entry = session.get(CacheEntry, key)
        if entry is None:
            entry = CacheEntry(key=key, namespace=namespace, payload=payload, expires_at=expires)
            session.add(entry)
        else:
            entry.payload = payload
            entry.expires_at = expires
            entry.created_at = utcnow().replace(tzinfo=None)


def purge_expired() -> int:
    with session_scope() as session:
        result = session.execute(
            delete(CacheEntry).where(CacheEntry.expires_at <= utcnow().replace(tzinfo=None))
        )
        return result.rowcount or 0


def stats() -> dict[str, int]:
    with session_scope() as session:
        rows = session.execute(select(CacheEntry.namespace)).scalars().all()
    out: dict[str, int] = {}
    for namespace in rows:
        out[namespace] = out.get(namespace, 0) + 1
    return out
