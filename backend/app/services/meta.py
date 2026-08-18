"""Module 2 — Meta (Facebook / Instagram) public presence + ad intelligence.

Strictly public-surface only:

  * Facebook Page — public fields via the Graph API when an app token is
    configured. We never authenticate *as* the business and never touch an
    owner-only endpoint.
  * Meta Ad Library — a public transparency tool. Where the ads_archive API is
    available for the country/category, we read it; otherwise we record the
    deep link to the public Ad Library search and mark the field
    "requires manual check" rather than guessing.
  * Instagram — public profile LINK only. Follower counts are recorded only if
    a public source hands them over. No login wall is ever bypassed; anything
    behind one stays null with a manual-check note.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import quote_plus

import httpx

from .. import config
from ..guardrails import RateLimiter
from ..settings_env import get_env_settings
from . import cache

log = logging.getLogger(__name__)

FB_URL_RE = re.compile(r"https?://(?:www\.|m\.)?facebook\.com/([A-Za-z0-9_.\-/]+)", re.I)
IG_URL_RE = re.compile(r"https?://(?:www\.)?instagram\.com/([A-Za-z0-9_.]+)", re.I)

GRAPH_ROOT = "https://graph.facebook.com"
MANUAL = "requires manual check"


def ad_library_url(name: str, country: str | None = None) -> str:
    country = country or config.get("meta.ad_library_country", "IN")
    base = config.get("meta.ad_library_search_url", "https://www.facebook.com/ads/library/")
    return (
        f"{base}?active_status=all&ad_type=all&country={country}"
        f"&q={quote_plus(name)}&search_type=keyword_unordered"
    )


def discover_profiles(place: dict[str, Any]) -> dict[str, str | None]:
    """Find Facebook/Instagram links already present in the Google Place record."""
    blob = " ".join(
        str(part)
        for part in (
            place.get("website"),
            place.get("editorial_summary"),
            " ".join(place.get("booking_links", []) or []),
            str(place.get("raw", {}))[:20000],
        )
        if part
    )
    fb = FB_URL_RE.search(blob)
    ig = IG_URL_RE.search(blob)
    return {
        "facebook_url": f"https://www.facebook.com/{fb.group(1).strip('/')}" if fb else None,
        "instagram_url": f"https://www.instagram.com/{ig.group(1)}" if ig else None,
    }


class MetaClient:
    def __init__(self, access_token: str | None = None) -> None:
        env = get_env_settings()
        self.token = access_token if access_token is not None else env.meta_access_token
        self.version = config.get("meta.graph_api_version", "v21.0")
        gap = float(config.get("meta.min_seconds_between_requests", 4))
        self.limiter = RateLimiter(1.0 / gap if gap > 0 else 0)
        self.user_agent = env.resolved_user_agent

    @property
    def configured(self) -> bool:
        return bool(self.token)

    async def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any] | None:
        wait = self.limiter.reserve()
        if wait:
            await asyncio.sleep(wait)
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.get(
                    url, params=params, headers={"User-Agent": self.user_agent}
                )
        except httpx.HTTPError as exc:
            log.warning("meta request failed: %s", exc)
            return None
        if response.status_code >= 400:
            log.info("meta endpoint returned %s: %s", response.status_code, response.text[:200])
            return None
        try:
            return response.json()
        except ValueError:
            return None

    async def public_page(self, page_ref: str) -> dict[str, Any]:
        """Public Page fields. Returns what is public; nulls what is not."""
        result: dict[str, Any] = {"needs_manual_check": [], "raw": {}}
        if not self.configured:
            result["needs_manual_check"] = ["page category", "follower count", "page created", "responsiveness badge"]
            result["note"] = (
                "No Meta app token configured — public Page fields not queried. "
                f"{MANUAL}: open the Page and read category, followers and the "
                "'Very responsive to messages' badge."
            )
            return result

        key = cache.make_key("meta_page", page_ref)
        cached = cache.get(key)
        if cached is not None:
            return cached

        data = await self._get(
            f"{GRAPH_ROOT}/{self.version}/{page_ref}",
            {
                "fields": "id,name,category,fan_count,followers_count,link,about,is_verified",
                "access_token": self.token,
            },
        )
        if not data:
            result["needs_manual_check"] = ["page category", "follower count", "responsiveness badge"]
            result["note"] = (
                f"Page fields not returned for this Page (most likely not publicly "
                f"queryable with an app token). {MANUAL}."
            )
            return result

        result.update(
            {
                "page_id": data.get("id"),
                "page_category": data.get("category"),
                "followers": data.get("followers_count") or data.get("fan_count"),
                "raw": data,
            }
        )
        # The responsiveness badge is not exposed on any public endpoint.
        result["needs_manual_check"] = ["'Very responsive to messages' badge", "page creation date"]
        cache.set(key, "meta_page", result, float(config.get("discovery.cache_ttl_days", 7)))
        return result

    async def ads(self, name: str) -> dict[str, Any]:
        """Meta Ad Library check — public transparency data."""
        url = ad_library_url(name)
        result: dict[str, Any] = {"ad_library_url": url, "needs_manual_check": [], "raw": {}}
        if not self.configured:
            result["running_ads"] = None
            result["needs_manual_check"] = ["currently running ads", "ad count", "first seen"]
            result["note"] = (
                "Ad Library API needs a Meta access token. The public Ad Library page is "
                f"linked for a manual look — {MANUAL}."
            )
            return result

        key = cache.make_key("meta_ads", name)
        cached = cache.get(key)
        if cached is not None:
            return cached

        data = await self._get(
            f"{GRAPH_ROOT}/{self.version}/ads_archive",
            {
                "search_terms": name,
                "ad_reached_countries": f"['{config.get('meta.ad_library_country', 'IN')}']",
                "ad_active_status": "ALL",
                "fields": "id,ad_delivery_start_time,page_name",
                "limit": 50,
                "access_token": self.token,
            },
        )
        if data is None:
            result["running_ads"] = None
            result["needs_manual_check"] = ["currently running ads", "ad count", "first seen"]
            result["note"] = (
                "Ad Library API did not return data for this query (the archive API is "
                "restricted by country and ad category in many markets). Use the linked "
                f"public Ad Library page — {MANUAL}."
            )
            return result

        ads = data.get("data", []) or []
        starts = sorted(a.get("ad_delivery_start_time") for a in ads if a.get("ad_delivery_start_time"))
        result.update(
            {
                "running_ads": bool(ads),
                "ad_count": len(ads),
                "ad_first_seen": starts[0] if starts else None,
                "raw": {"sample": ads[:5]},
            }
        )
        cache.set(key, "meta_ads", result, 1.0)
        return result


async def enrich(place: dict[str, Any], client: MetaClient | None = None,
                 facebook_url: str | None = None) -> dict[str, Any]:
    """Build the Meta profile record for one property."""
    client = client or MetaClient()
    profiles = discover_profiles(place)
    if facebook_url:
        profiles["facebook_url"] = facebook_url

    record: dict[str, Any] = {
        "facebook_url": profiles["facebook_url"],
        "instagram_url": profiles["instagram_url"],
        "instagram_followers": None,  # never scraped; public profile link only
        "needs_manual_check": [],
        "raw": {},
    }
    if profiles["instagram_url"]:
        record["needs_manual_check"].append(
            "Instagram follower count (recorded only if publicly visible; not scraped)"
        )

    if profiles["facebook_url"]:
        page_ref = profiles["facebook_url"].rstrip("/").split("/")[-1]
        page = await client.public_page(page_ref)
        record.update({k: v for k, v in page.items() if k not in {"needs_manual_check", "raw", "note"}})
        record["needs_manual_check"].extend(page.get("needs_manual_check", []))
        record["raw"]["page"] = page.get("raw", {})
        if page.get("note"):
            record["raw"]["page_note"] = page["note"]
    else:
        record["needs_manual_check"].append("Facebook Page (no page link found on the Google listing)")

    ads = await client.ads(place.get("name", ""))
    record.update(
        {
            "running_ads": ads.get("running_ads"),
            "ad_count": ads.get("ad_count"),
            "ad_first_seen": ads.get("ad_first_seen"),
            "ad_library_url": ads.get("ad_library_url"),
        }
    )
    record["needs_manual_check"].extend(ads.get("needs_manual_check", []))
    record["raw"]["ads"] = ads.get("raw", {})
    if ads.get("note"):
        record["raw"]["ads_note"] = ads["note"]
    return record
