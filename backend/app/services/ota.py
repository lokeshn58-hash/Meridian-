"""Module 3 — OTA listings, manual-assisted only.

READ THIS BEFORE CHANGING ANYTHING IN THIS FILE.

Bulk-scraping Booking.com / Agoda / MakeMyTrip / Airbnb violates their terms of
service and gets the IP blocked, which takes the *entire* pipeline dark
mid-run. So there is no crawler here and there must never be one. What exists
instead:

  (a) PRESENCE CHECK via Google — booking partner links that Google itself
      returns on the Place record (see google_places.extract_booking_links).
      No request ever leaves for the OTA domain.
  (b) MANUAL-ASSISTED CAPTURE — the operator pastes ONE listing URL for ONE
      property; this module makes ONE lightweight request for that one public
      page, throttled per domain, with a User-Agent that says honestly what
      the tool is. Every fetch is gated by app.guardrails.authorize_ota_fetch,
      which refuses outright inside an automated run.
  (b') PASTE-HTML fallback — the operator can paste the page source instead,
      and no network request happens at all.
  (c) LICENSED DATASETS — app/services/ota_datasets.py is the pluggable seam
      for AirDNA/Airbtics-style official APIs if the operator subscribes.

Everything degrades gracefully: with no OTA data, the pricing checkpoints are
marked "not assessed" rather than blocking the audit.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any
from urllib.parse import urlparse

import httpx

from .. import config
from ..guardrails import HumanRequest, authorize_ota_fetch, domain_of, is_known_ota
from ..settings_env import get_env_settings

log = logging.getLogger(__name__)

PLATFORM_NAMES = {
    "booking.com": "Booking.com",
    "agoda.com": "Agoda",
    "makemytrip.com": "MakeMyTrip",
    "goibibo.com": "Goibibo",
    "airbnb.com": "Airbnb",
    "airbnb.co.in": "Airbnb",
    "expedia.com": "Expedia",
    "hotels.com": "Hotels.com",
    "cleartrip.com": "Cleartrip",
    "yatra.com": "Yatra",
    "oyorooms.com": "OYO",
    "tripadvisor.com": "Tripadvisor",
    "tripadvisor.in": "Tripadvisor",
}

LDJSON_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S
)
IMG_RE = re.compile(r"<img\b[^>]*>", re.I)
META_DESC_RE = re.compile(
    r'<meta[^>]+(?:name|property)=["\'](?:description|og:description)["\'][^>]+content=["\'](.*?)["\']',
    re.I | re.S,
)
TAG_RE = re.compile(r"<[^>]+>")
PRICE_RE = re.compile(r"(?:₹|Rs\.?|INR)\s?([0-9][0-9,]{2,7})", re.I)


def platform_for(url: str) -> str:
    host = domain_of(url)
    for domain, name in PLATFORM_NAMES.items():
        if host == domain or host.endswith("." + domain):
            return name
    return host or "unknown"


def _walk_ldjson(node: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if isinstance(node, dict):
        out.append(node)
        for value in node.values():
            out.extend(_walk_ldjson(value))
    elif isinstance(node, list):
        for item in node:
            out.extend(_walk_ldjson(item))
    return out


def extract_signals(html: str, url: str = "") -> dict[str, Any]:
    """Pull content-score signals out of one already-retrieved public page."""
    signals: dict[str, Any] = {
        "photo_count": None,
        "description_length": None,
        "rating": None,
        "review_count": None,
        "prices_seen": [],
        "amenities": [],
        "title": None,
    }

    blocks: list[dict[str, Any]] = []
    for raw in LDJSON_RE.findall(html or ""):
        try:
            blocks.extend(_walk_ldjson(json.loads(raw.strip())))
        except (json.JSONDecodeError, ValueError):
            continue

    images: set[str] = set()
    for block in blocks:
        btype = str(block.get("@type", "")).lower()
        if "rating" in btype or block.get("ratingValue") is not None:
            try:
                signals["rating"] = float(block.get("ratingValue"))
            except (TypeError, ValueError):
                pass
            for key in ("reviewCount", "ratingCount"):
                if block.get(key):
                    try:
                        signals["review_count"] = int(str(block[key]).replace(",", ""))
                    except ValueError:
                        pass
        if block.get("aggregateRating") and isinstance(block["aggregateRating"], dict):
            agg = block["aggregateRating"]
            try:
                signals["rating"] = float(agg.get("ratingValue", signals["rating"] or 0)) or signals["rating"]
            except (TypeError, ValueError):
                pass
        image = block.get("image")
        if isinstance(image, str):
            images.add(image)
        elif isinstance(image, list):
            images.update(str(i) for i in image if isinstance(i, (str,)))
        if block.get("name") and not signals["title"] and "hotel" in btype + str(block.get("name", "")).lower():
            signals["title"] = block["name"]
        for amenity in block.get("amenityFeature", []) or []:
            if isinstance(amenity, dict) and amenity.get("name"):
                signals["amenities"].append(str(amenity["name"]))
        if block.get("description") and not signals["description_length"]:
            signals["description_length"] = len(str(block["description"]))

    gallery_imgs = len(IMG_RE.findall(html or ""))
    signals["photo_count"] = max(len(images), gallery_imgs) or None

    if not signals["description_length"]:
        match = META_DESC_RE.search(html or "")
        if match:
            signals["description_length"] = len(match.group(1))
        else:
            text = TAG_RE.sub(" ", html or "")
            signals["description_length"] = len(re.sub(r"\s+", " ", text).strip()[:5000]) or None

    prices = []
    for match in PRICE_RE.findall(html or ""):
        try:
            value = float(match.replace(",", ""))
        except ValueError:
            continue
        if 300 <= value <= 200000:
            prices.append(value)
    signals["prices_seen"] = sorted(set(prices))[:12]
    if not signals["amenities"]:
        from .scoring.text_analysis import detect_amenities

        found = detect_amenities([TAG_RE.sub(" ", html or "")[:20000]])
        signals["amenities"] = [k for k, v in found.items() if v]
    return signals


async def fetch_listing(url: str, token: HumanRequest) -> dict[str, Any]:
    """ONE request for ONE operator-pasted URL. Guardrail-gated, throttled.

    Raises OtaScrapingBlocked (from guardrails) if anything about the call
    looks automated. There is no batch variant of this function by design; if
    you find yourself wanting one, use ota_datasets.py instead.
    """
    wait = authorize_ota_fetch(url, token)
    if wait > 0:
        log.info("throttling OTA fetch to %s for %.1fs", domain_of(url), wait)
        await asyncio.sleep(wait)

    env = get_env_settings()
    timeout = float(config.get("ota.request_timeout_seconds", 20))
    headers = {
        "User-Agent": env.resolved_user_agent,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-IN,en;q=0.9",
    }
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        response = await client.get(url, headers=headers)
    return {
        "status_code": response.status_code,
        "html": response.text if response.status_code < 400 else "",
        "final_url": str(response.url),
    }


def build_listing_record(
    url: str,
    signals: dict[str, Any],
    *,
    weekday_rate: float | None = None,
    weekend_rate: float | None = None,
    festival_rate: float | None = None,
    festival_note: str = "",
    room_count: int | None = None,
    notes: str = "",
    status: str = "ok",
) -> dict[str, Any]:
    """Merge extracted signals with operator-entered rates into one record."""
    prices = signals.get("prices_seen") or []
    return {
        "url": url,
        "domain": domain_of(url),
        "platform": platform_for(url),
        "is_known_ota": is_known_ota(url),
        "status": status,
        "photo_count": signals.get("photo_count"),
        "description_length": signals.get("description_length"),
        "rating": signals.get("rating"),
        "review_count": signals.get("review_count"),
        "amenities": signals.get("amenities", []),
        "weekday_rate": weekday_rate or (prices[len(prices) // 2] if prices else None),
        "weekend_rate": weekend_rate,
        "festival_rate": festival_rate,
        "festival_note": festival_note,
        "room_count": room_count,
        "currency": "INR",
        "notes": notes,
        "raw": {"signals": signals},
    }


def validate_capture_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Paste a full listing URL, e.g. https://www.booking.com/hotel/in/…")
    return url.strip()
