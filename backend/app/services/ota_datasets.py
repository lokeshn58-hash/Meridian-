"""Pluggable seam for LICENSED bulk STR/OTA datasets (AirDNA, Airbtics, …).

This is the compliant route to bulk OTA-grade data: an official API the
operator pays for, not a crawler. Nothing here is wired up by default —
implement `OtaDatasetProvider` for whichever service gets subscribed to and
register it, and the pricing pillar will start receiving rate data for every
property instead of only the manually captured ones.

Deliberately NOT provided here: any implementation that fetches OTA pages
directly. `app.guardrails` will block that path regardless of where it is
called from.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class MarketRate:
    """One property's rate picture, however the licensed source expresses it."""

    place_key: str
    adr: float | None = None
    weekday_rate: float | None = None
    weekend_rate: float | None = None
    festival_rate: float | None = None
    occupancy: float | None = None
    room_count: int | None = None
    channels: list[str] | None = None
    source: str = ""
    as_of: str | None = None

    def to_ota_record(self, url: str = "") -> dict[str, Any]:
        return {
            "url": url,
            "domain": self.source,
            "platform": self.source,
            "status": "ok",
            "weekday_rate": self.weekday_rate or self.adr,
            "weekend_rate": self.weekend_rate,
            "festival_rate": self.festival_rate,
            "room_count": self.room_count,
            "amenities": [],
            "notes": f"licensed dataset: {self.source} (as of {self.as_of or 'unknown'})",
            "raw": {"licensed_dataset": True, "as_of": self.as_of},
        }


class OtaDatasetProvider(Protocol):
    name: str

    def available(self) -> bool: ...

    async def rates_for_location(
        self, label: str, lat: float | None, lng: float | None, radius_m: int | None
    ) -> dict[str, MarketRate]:
        """Return {place_key: MarketRate} for a location, via the licensed API."""
        ...


_registry: dict[str, OtaDatasetProvider] = {}


def register(provider: OtaDatasetProvider) -> None:
    _registry[provider.name] = provider


def active_providers() -> list[OtaDatasetProvider]:
    return [p for p in _registry.values() if p.available()]


def describe() -> dict[str, Any]:
    return {
        "registered": list(_registry),
        "active": [p.name for p in active_providers()],
        "note": (
            "No licensed dataset is configured. Pricing checkpoints that need rate "
            "data will be marked 'not assessed' unless an OTA listing URL is captured "
            "manually for the property."
        )
        if not active_providers()
        else "",
    }
