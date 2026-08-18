"""Deduplication: by place_id, and by coordinate proximity + name similarity.

The same property routinely comes back under slightly different names across
query variants ("Sea Breeze Beach Resort" / "Seabreeze Resort ECR"), sometimes
with a second Google listing at nearly the same coordinates. Both cases have to
collapse to one row or the cluster medians get skewed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from .. import config
from .google_places import haversine_m

NOISE_TOKENS = {
    "hotel", "hotels", "the", "resort", "resorts", "inn", "lodge", "guest", "house",
    "guesthouse", "rooms", "residency", "residence", "stay", "stays", "by", "and",
    "pvt", "ltd", "private", "limited", "a", "an", "of", "at", "in", "&",
    "service", "apartment", "apartments", "beach", "grand", "palace",
}


def normalize_name(name: str) -> str:
    text = re.sub(r"[^a-z0-9 ]+", " ", (name or "").lower())
    return re.sub(r"\s+", " ", text).strip()


def name_tokens(name: str) -> set[str]:
    return {t for t in normalize_name(name).split() if t and t not in NOISE_TOKENS}


def compact_name(name: str) -> str:
    """Distinctive tokens only, spaces removed: 'Sea Breeze Beach Resort' → 'seabreeze'.

    This is what catches the common real-world pair where one listing spells the
    brand as two words and the other as one ('Sea Breeze' / 'Seabreeze').
    """
    return "".join(sorted(name_tokens(name), key=lambda t: normalize_name(name).find(t)))


def name_similarity(a: str, b: str) -> float:
    """Blend sequence, token-overlap and compacted-brand similarity (0..1)."""
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    scores = [SequenceMatcher(None, na, nb).ratio()]
    ta, tb = name_tokens(a), name_tokens(b)
    if ta and tb:
        # A full distinctive-token match is stronger evidence than raw string
        # similarity, so take the most confident of the signals.
        scores.append(len(ta & tb) / len(ta | tb))
    ca, cb = compact_name(a), compact_name(b)
    if ca and cb:
        scores.append(SequenceMatcher(None, ca, cb).ratio())
    return max(scores)


@dataclass
class DedupeResult:
    kept: list[dict[str, Any]] = field(default_factory=list)
    merged: list[dict[str, Any]] = field(default_factory=list)

    @property
    def merged_count(self) -> int:
        return len(self.merged)


def _completeness(record: dict[str, Any]) -> tuple[int, int]:
    """Sort key for choosing the survivor of a duplicate pair."""
    return (
        int(record.get("review_count") or 0),
        sum(1 for key in ("website", "phone", "address", "rating") if record.get(key)),
    )


def deduplicate(records: list[dict[str, Any]]) -> DedupeResult:
    coord_threshold = float(config.get("discovery.dedupe.coord_meters", 150))
    name_threshold = float(config.get("discovery.dedupe.name_similarity", 0.82))

    by_place_id: dict[str, dict[str, Any]] = {}
    result = DedupeResult()

    for record in records:
        place_id = record.get("place_id")
        if not place_id:
            continue
        existing = by_place_id.get(place_id)
        if existing is None:
            by_place_id[place_id] = record
        else:
            winner, loser = (
                (record, existing) if _completeness(record) > _completeness(existing) else (existing, record)
            )
            by_place_id[place_id] = winner
            result.merged.append(
                {"place_id": loser.get("place_id"), "name": loser.get("name"),
                 "merged_into": winner.get("place_id"), "reason": "duplicate place_id"}
            )

    candidates = sorted(by_place_id.values(), key=_completeness, reverse=True)
    for record in candidates:
        duplicate_of = None
        for kept in result.kept:
            if None in (record.get("lat"), record.get("lng"), kept.get("lat"), kept.get("lng")):
                continue
            distance = haversine_m(record["lat"], record["lng"], kept["lat"], kept["lng"])
            if distance > coord_threshold:
                continue
            similarity = name_similarity(record.get("name", ""), kept.get("name", ""))
            if similarity >= name_threshold:
                duplicate_of = (kept, distance, similarity)
                break
        if duplicate_of is None:
            result.kept.append(record)
        else:
            kept, distance, similarity = duplicate_of
            result.merged.append(
                {
                    "place_id": record.get("place_id"),
                    "name": record.get("name"),
                    "merged_into": kept.get("place_id"),
                    "reason": (
                        f"{distance:.0f}m from '{kept.get('name')}' with "
                        f"{similarity:.0%} name similarity"
                    ),
                }
            )
    return result
