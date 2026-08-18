"""Cluster statistics.

Every benchmark in this product is *local and run-derived*: the median is
computed from the properties actually discovered in this location on this run,
never from a fixed national number. That is what makes "observed | cluster
median | gap" meaningful on a corridor the operator has never audited before.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ClusterStats:
    size: int = 0
    values: dict[str, list[float]] = field(default_factory=dict)
    label: str = ""

    @classmethod
    def build(cls, observations: list[dict[str, Any]], label: str = "") -> "ClusterStats":
        stats = cls(size=len(observations), label=label)
        for obs in observations:
            for key, value in obs.items():
                if isinstance(value, bool):
                    value = 1.0 if value else 0.0
                if isinstance(value, (int, float)):
                    stats.values.setdefault(key, []).append(float(value))
        return stats

    # -- accessors ---------------------------------------------------------

    def sample(self, key: str) -> list[float]:
        return self.values.get(key, [])

    def count(self, key: str) -> int:
        return len(self.sample(key))

    def median(self, key: str) -> float | None:
        data = self.sample(key)
        return round(statistics.median(data), 3) if data else None

    def mean(self, key: str) -> float | None:
        data = self.sample(key)
        return round(statistics.fmean(data), 3) if data else None

    def quantile(self, key: str, q: float) -> float | None:
        data = sorted(self.sample(key))
        if not data:
            return None
        if len(data) == 1:
            return data[0]
        position = q * (len(data) - 1)
        low = int(position)
        high = min(low + 1, len(data) - 1)
        frac = position - low
        return round(data[low] * (1 - frac) + data[high] * frac, 3)

    def percentile_of(self, key: str, value: float | None) -> float | None:
        """Where a value sits within the cluster, 0..1."""
        data = self.sample(key)
        if value is None or not data:
            return None
        below = sum(1 for v in data if v < value)
        equal = sum(1 for v in data if v == value)
        return round((below + 0.5 * equal) / len(data), 3)

    def has(self, key: str, minimum: int = 3) -> bool:
        """Is there enough of this signal in the cluster to benchmark against?"""
        return self.count(key) >= minimum

    def summary(self) -> dict[str, Any]:
        keys = [
            "rating", "review_count", "photo_count", "price_level", "amenity_count",
            "description_chars", "response_rate", "platform_count", "adr",
            "complaint_density", "quality_score",
        ]
        return {
            "size": self.size,
            "label": self.label,
            "medians": {k: self.median(k) for k in keys if self.has(k, 1)},
            "counts": {k: self.count(k) for k in keys if self.has(k, 1)},
            "p25": {k: self.quantile(k, 0.25) for k in keys if self.has(k, 2)},
            "p75": {k: self.quantile(k, 0.75) for k in keys if self.has(k, 2)},
        }
