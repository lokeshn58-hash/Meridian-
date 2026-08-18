"""Module 1 — Google Places API (New).

The primary and most reliable data source: discovery via Text Search across
auto-generated query variants, then Place Details for ratings, review
snippets, photos, hours, price level, website and phone.

Everything here is Google's own aggregated public data, fetched through
Google's official API with a key — no scraping of any third-party site.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
import random
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx

from .. import config
from ..guardrails import RateLimiter
from ..settings_env import BACKEND_ROOT, get_env_settings
from . import cache

log = logging.getLogger(__name__)

PLACES_ROOT = "https://places.googleapis.com/v1"

SEARCH_FIELDS = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.location",
        "places.types",
        "places.primaryType",
        "places.rating",
        "places.userRatingCount",
        "places.priceLevel",
        "places.businessStatus",
        "nextPageToken",
    ]
)

DETAIL_FIELDS = ",".join(
    [
        "id",
        "displayName",
        "formattedAddress",
        "shortFormattedAddress",
        "location",
        "types",
        "primaryType",
        "primaryTypeDisplayName",
        "rating",
        "userRatingCount",
        "priceLevel",
        "businessStatus",
        "websiteUri",
        "googleMapsUri",
        "nationalPhoneNumber",
        "internationalPhoneNumber",
        "regularOpeningHours",
        "photos",
        "reviews",
        "editorialSummary",
        "reservable",
        "servesBreakfast",
        "goodForChildren",
        "restroom",
        "parkingOptions",
        "accessibilityOptions",
        "paymentOptions",
    ]
)


class PlacesError(RuntimeError):
    pass


class MissingApiKey(PlacesError):
    pass


# --------------------------------------------------------------------------
# query variant generation
# --------------------------------------------------------------------------


def build_query_variants(location: str) -> list[str]:
    """Generate 8-12 property-type × locality query variants for one location."""
    disco = config.get("discovery", {})
    templates: list[str] = list(disco.get("query_templates", []))
    lo = int(disco.get("min_query_variants", 8))
    hi = int(disco.get("max_query_variants", 12))

    variants: list[str] = []
    for template in templates:
        text = template.format(location=location).strip()
        if text and text.lower() not in {v.lower() for v in variants}:
            variants.append(text)
        if len(variants) >= hi:
            break
    # Guarantee the floor even if the operator trimmed the template list.
    fallbacks = [
        f"hotels in {location}",
        f"resorts in {location}",
        f"guest house in {location}",
        f"service apartments in {location}",
        f"lodge in {location}",
        f"budget hotels {location}",
        f"boutique hotel {location}",
        f"homestay {location}",
    ]
    for text in fallbacks:
        if len(variants) >= lo:
            break
        if text.lower() not in {v.lower() for v in variants}:
            variants.append(text)
    return variants[:hi]


# --------------------------------------------------------------------------
# normalisation helpers
# --------------------------------------------------------------------------

PRICE_LEVEL_MAP = {
    "PRICE_LEVEL_FREE": 0,
    "PRICE_LEVEL_INEXPENSIVE": 1,
    "PRICE_LEVEL_MODERATE": 2,
    "PRICE_LEVEL_EXPENSIVE": 3,
    "PRICE_LEVEL_VERY_EXPENSIVE": 4,
}

URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)


def price_level_to_int(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return PRICE_LEVEL_MAP.get(value.upper())
    return None


def extract_booking_links(details: dict[str, Any]) -> list[str]:
    """Collect OTA/booking URLs *Google itself* returned in the Place record.

    Compliant by construction: these are read out of Google's API response.
    No request is ever made to the OTA domain from here.
    """
    known = config.get("ota.known_ota_domains", [])
    found: list[str] = []
    for url in URL_RE.findall(str(details)):
        host = url.split("/")[2].lower() if "://" in url else ""
        host = host[4:] if host.startswith("www.") else host
        if any(host == d or host.endswith("." + d) for d in known):
            clean = url.rstrip(").,'\"")
            if clean not in found:
                found.append(clean)
    return found


def normalize_place(details: dict[str, Any]) -> dict[str, Any]:
    """Flatten a Places (New) resource into the shape the pipeline consumes."""
    location = details.get("location") or {}
    reviews = []
    for review in details.get("reviews", []) or []:
        text = (review.get("originalText") or review.get("text") or {}).get("text", "")
        reviews.append(
            {
                "text": text,
                "rating": review.get("rating"),
                "publish_time": review.get("publishTime"),
                "relative_time": review.get("relativePublishTimeDescription"),
                "author": (review.get("authorAttribution") or {}).get("displayName"),
            }
        )
    photos = details.get("photos", []) or []
    return {
        "place_id": details.get("id"),
        "name": (details.get("displayName") or {}).get("text") or details.get("name") or "",
        "address": details.get("formattedAddress") or details.get("shortFormattedAddress"),
        "lat": location.get("latitude"),
        "lng": location.get("longitude"),
        "types": details.get("types", []) or [],
        "primary_type": details.get("primaryType"),
        "rating": details.get("rating"),
        "review_count": details.get("userRatingCount"),
        "price_level": price_level_to_int(details.get("priceLevel")),
        "business_status": details.get("businessStatus"),
        "website": details.get("websiteUri"),
        "phone": details.get("nationalPhoneNumber") or details.get("internationalPhoneNumber"),
        "google_maps_uri": details.get("googleMapsUri"),
        "opening_hours": (details.get("regularOpeningHours") or {}).get("weekdayDescriptions"),
        "photo_count": len(photos),
        "photos": [{"name": p.get("name"), "width": p.get("widthPx"), "height": p.get("heightPx")} for p in photos],
        "reviews": reviews,
        "editorial_summary": (details.get("editorialSummary") or {}).get("text"),
        "booking_links": extract_booking_links(details),
        "raw": details,
    }


# --------------------------------------------------------------------------
# providers
# --------------------------------------------------------------------------


class PlacesProvider(Protocol):
    async def text_search(
        self, query: str, lat: float | None, lng: float | None, radius_m: int | None
    ) -> list[dict[str, Any]]: ...

    async def place_details(self, place_id: str) -> dict[str, Any]: ...

    async def photo_bytes(self, photo_name: str, max_px: int = 1600) -> bytes | None: ...

    @property
    def source_label(self) -> str: ...


@dataclass
class GooglePlacesProvider:
    """Live Places API (New) client: rate limited, retried, cached."""

    api_key: str = ""
    ttl_days: float = 7.0
    client: httpx.AsyncClient | None = None
    limiter: RateLimiter = field(init=False)
    calls: dict[str, int] = field(default_factory=lambda: {"search": 0, "details": 0, "photo": 0, "cached": 0})

    def __post_init__(self) -> None:
        disco = config.get("discovery", {})
        self.api_key = self.api_key or get_env_settings().google_maps_api_key
        self.ttl_days = float(disco.get("cache_ttl_days", 7))
        self.limiter = RateLimiter(float(disco.get("requests_per_second", 4)))
        self.max_retries = int(disco.get("max_retries", 4))
        if not self.api_key:
            raise MissingApiKey(
                "No Google Maps API key configured. Set PROPERTYAUDIT_GOOGLE_MAPS_API_KEY "
                "in .env, or run with fixtures (PROPERTYAUDIT_USE_FIXTURES=1) to exercise "
                "the pipeline without live data."
            )

    @property
    def source_label(self) -> str:
        return "google_places_api"

    async def _client(self) -> httpx.AsyncClient:
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=30.0)
        return self.client

    async def aclose(self) -> None:
        if self.client is not None:
            await self.client.aclose()
            self.client = None

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """One rate-limited request with exponential backoff on 429/5xx."""
        client = await self._client()
        delay = 1.0
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            wait = self.limiter.reserve()
            if wait:
                await asyncio.sleep(wait)
            try:
                response = await client.request(method, url, **kwargs)
            except httpx.HTTPError as exc:  # network flake
                last_exc = exc
            else:
                if response.status_code < 400:
                    return response
                if response.status_code in (408, 429) or response.status_code >= 500:
                    last_exc = PlacesError(f"{response.status_code}: {response.text[:300]}")
                else:
                    raise PlacesError(
                        f"Places API {response.status_code}: {response.text[:500]}"
                    )
            if attempt < self.max_retries:
                sleep_for = delay * (2**attempt) + random.uniform(0, 0.4)
                log.warning("Places request failed (%s), retrying in %.1fs", last_exc, sleep_for)
                await asyncio.sleep(sleep_for)
        raise PlacesError(f"Places request failed after {self.max_retries} retries: {last_exc}")

    async def text_search(
        self, query: str, lat: float | None, lng: float | None, radius_m: int | None
    ) -> list[dict[str, Any]]:
        key = cache.make_key("places_search", query, lat, lng, radius_m)
        cached = cache.get(key)
        if cached is not None:
            self.calls["cached"] += 1
            return cached.get("places", [])

        body: dict[str, Any] = {"textQuery": query, "languageCode": "en", "regionCode": "IN"}
        if lat is not None and lng is not None:
            body["locationBias"] = {
                "circle": {
                    "center": {"latitude": lat, "longitude": lng},
                    "radius": float(radius_m or config.get("discovery.default_radius_m", 8000)),
                }
            }
        headers = {
            "X-Goog-Api-Key": self.api_key,
            "X-Goog-FieldMask": SEARCH_FIELDS,
            "Content-Type": "application/json",
        }

        results: list[dict[str, Any]] = []
        page_token: str | None = None
        max_pages = int(config.get("discovery.max_pages_per_query", 3))
        for _ in range(max_pages):
            payload = dict(body)
            if page_token:
                payload["pageToken"] = page_token
            response = await self._request(
                "POST", f"{PLACES_ROOT}/places:searchText", json=payload, headers=headers
            )
            self.calls["search"] += 1
            data = response.json()
            results.extend(data.get("places", []) or [])
            page_token = data.get("nextPageToken")
            if not page_token:
                break

        cache.set(key, "places_search", {"places": results}, self.ttl_days)
        return results

    async def place_details(self, place_id: str) -> dict[str, Any]:
        key = cache.make_key("places_details", place_id, DETAIL_FIELDS)
        cached = cache.get(key)
        if cached is not None:
            self.calls["cached"] += 1
            cached["_from_cache"] = True
            return cached

        headers = {"X-Goog-Api-Key": self.api_key, "X-Goog-FieldMask": DETAIL_FIELDS}
        response = await self._request("GET", f"{PLACES_ROOT}/places/{place_id}", headers=headers)
        self.calls["details"] += 1
        data = response.json()
        cache.set(key, "places_details", data, self.ttl_days)
        data["_from_cache"] = False
        return data

    async def photo_bytes(self, photo_name: str, max_px: int = 1600) -> bytes | None:
        try:
            response = await self._request(
                "GET",
                f"{PLACES_ROOT}/{photo_name}/media",
                params={"maxWidthPx": max_px, "key": self.api_key},
                follow_redirects=True,
            )
        except PlacesError as exc:
            log.warning("photo fetch failed for %s: %s", photo_name, exc)
            return None
        self.calls["photo"] += 1
        return response.content


class FixtureProvider:
    """Offline provider backed by synthetic fixtures.

    Exists so the whole pipeline (discovery → scoring → report) can be run and
    tested without a billable API key. Fixture data is clearly synthetic and is
    never presented as real market data — runs served this way are tagged
    `source: fixtures` on the run record and in every report footer.
    """

    def __init__(self, fixtures_dir: Path | None = None) -> None:
        import json

        self.dir = fixtures_dir or (BACKEND_ROOT / "app" / "data" / "fixtures")
        payload = json.loads((self.dir / "places_fixture.json").read_text(encoding="utf-8"))
        self.places: list[dict[str, Any]] = payload["places"]
        self.by_id = {p["id"]: p for p in self.places}
        self.calls = {"search": 0, "details": 0, "photo": 0, "cached": 0}

    @property
    def source_label(self) -> str:
        return "fixtures"

    @staticmethod
    def _matches(place: dict[str, Any], query: str) -> bool:
        q = query.lower()
        tokens = [t for t in re.split(r"[^a-z0-9]+", q) if len(t) > 2]
        name = (place.get("displayName") or {}).get("text", "").lower()
        types = " ".join(place.get("types", [])).lower()
        address = (place.get("formattedAddress") or "").lower()
        hay = f"{name} {types} {address} {' '.join(place.get('_fixture_tags', []))}"
        # Emulate Google's fuzzy behaviour: a variant matches when the property
        # type token or the locality token appears.
        return any(token in hay for token in tokens)

    async def text_search(
        self, query: str, lat: float | None, lng: float | None, radius_m: int | None
    ) -> list[dict[str, Any]]:
        await asyncio.sleep(0)
        self.calls["search"] += 1
        return [
            {k: v for k, v in place.items() if k not in {"reviews", "photos", "_fixture_tags"}}
            for place in self.places
            if self._matches(place, query)
        ]

    async def place_details(self, place_id: str) -> dict[str, Any]:
        await asyncio.sleep(0)
        self.calls["details"] += 1
        data = dict(self.by_id[place_id])
        data.pop("_fixture_tags", None)
        data["_from_cache"] = False
        return data

    async def photo_bytes(self, photo_name: str, max_px: int = 1600) -> bytes | None:
        return None


def get_provider(force_fixtures: bool | None = None) -> PlacesProvider:
    env = get_env_settings()
    use_fixtures = env.use_fixtures if force_fixtures is None else force_fixtures
    if use_fixtures:
        return FixtureProvider()
    return GooglePlacesProvider()


# --------------------------------------------------------------------------
# hero image analysis (Pillar 1 support)
# --------------------------------------------------------------------------


def analyse_image(data: bytes) -> dict[str, Any] | None:
    """Basic quality read on the hero photo: resolution + mean brightness."""
    try:
        from PIL import Image, ImageStat
    except ImportError:  # pragma: no cover
        return None
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as exc:  # pragma: no cover - corrupt payload
        log.warning("hero image analysis failed: %s", exc)
        return None
    grey = image.convert("L")
    stat = ImageStat.Stat(grey)
    brightness = stat.mean[0]
    variance = stat.stddev[0]
    cfg = config.get("pictures", {})
    issues = []
    if image.width < int(cfg.get("hero_min_width", 1200)):
        issues.append(f"low resolution ({image.width}px wide)")
    if brightness < float(cfg.get("hero_min_brightness", 60)):
        issues.append(f"dark image (mean brightness {brightness:.0f}/255)")
    if brightness > float(cfg.get("hero_max_brightness", 205)):
        issues.append(f"blown-out image (mean brightness {brightness:.0f}/255)")
    if variance < 25:
        issues.append("very low contrast")
    return {
        "width": image.width,
        "height": image.height,
        "brightness": round(brightness, 1),
        "contrast": round(variance, 1),
        "issues": issues,
        "ok": not issues,
    }


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))
