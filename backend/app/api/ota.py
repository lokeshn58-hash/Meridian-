"""Manual-assisted OTA capture — the ONLY path to OTA page content.

This route is the single place allowed to mint a human-request token. It
handles one URL, for one property, per call. There is no batch endpoint, and
adding one would be blocked by app/guardrails.py at the fetch itself.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config, guardrails
from ..db import get_session
from ..models import OtaListing, Property
from ..schemas import OtaCaptureRequest
from ..services import ota
from ..settings_env import get_env_settings

router = APIRouter(prefix="/api/ota", tags=["ota"])


@router.get("/policy")
def policy() -> dict[str, Any]:
    return {
        "manual_capture_only": True,
        "explanation": (
            "Bulk-scraping OTA sites breaches their terms of service and gets the IP "
            "blocked, which takes the whole pipeline down mid-run. This app therefore "
            "never crawls an OTA. Presence data comes from booking links Google itself "
            "exposes; page-level signals come only from a single, operator-initiated "
            "fetch of one pasted URL (or from page source you paste in, which makes no "
            "request at all)."
        ),
        "per_domain_min_seconds": config.get("ota.min_seconds_between_requests_per_domain", 6),
        "hourly_cap_per_domain": config.get("ota.max_manual_fetches_per_hour", 20),
        "user_agent": get_env_settings().resolved_user_agent,
        "known_ota_domains": config.get("ota.known_ota_domains", []),
        "licensed_dataset_seam": "backend/app/services/ota_datasets.py",
    }


@router.get("/listings/{property_id}")
def listings(property_id: int, session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    rows = session.execute(
        select(OtaListing)
        .where(OtaListing.property_id == property_id)
        .order_by(OtaListing.captured_at.desc())
    ).scalars().all()
    return [
        {
            "id": row.id,
            "url": row.url,
            "platform": row.platform,
            "captured_at": row.captured_at,
            "status": row.status,
            "photo_count": row.photo_count,
            "weekday_rate": row.weekday_rate,
            "weekend_rate": row.weekend_rate,
            "festival_rate": row.festival_rate,
            "rating": row.rating,
            "review_count": row.review_count,
            "amenities": row.amenities,
            "description_length": row.description_length,
            "notes": row.notes,
            "capture_method": row.capture_method,
        }
        for row in rows
    ]


@router.post("/capture")
async def capture(request: OtaCaptureRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    prop = session.get(Property, request.property_id)
    if prop is None:
        raise HTTPException(404, "property not found")
    try:
        url = ota.validate_capture_url(request.url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    status = "ok"
    notes = request.notes or ""
    if request.html:
        # Paste-HTML path: zero network requests.
        signals = ota.extract_signals(request.html, url)
        method = "manual_paste"
    else:
        token = guardrails.mint_human_request(url)
        try:
            fetched = await ota.fetch_listing(url, token)
        except guardrails.GuardrailViolation as exc:
            raise HTTPException(429 if isinstance(exc, guardrails.RateLimitExceeded) else 403, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"fetch failed: {exc}") from exc
        if not fetched.get("html"):
            status = "failed"
            notes = (notes + f" · fetch returned HTTP {fetched.get('status_code')}").strip(" ·")
            signals = {}
        else:
            signals = ota.extract_signals(fetched["html"], url)
        method = "manual_single_fetch"

    record = ota.build_listing_record(
        url,
        signals,
        weekday_rate=request.weekday_rate,
        weekend_rate=request.weekend_rate,
        festival_rate=request.festival_rate,
        festival_note=request.festival_note or "",
        room_count=request.room_count,
        notes=notes,
        status=status,
    )
    listing = OtaListing(
        property_id=prop.id,
        url=record["url"],
        domain=record["domain"],
        platform=record["platform"],
        capture_method=method,
        status=status,
        photo_count=record["photo_count"],
        weekday_rate=record["weekday_rate"],
        weekend_rate=record["weekend_rate"],
        festival_rate=record["festival_rate"],
        currency=record["currency"],
        description_length=record["description_length"],
        amenities=record["amenities"],
        rating=record["rating"],
        review_count=record["review_count"],
        notes=record["notes"],
        raw={**record["raw"], "room_count": request.room_count, "festival_note": request.festival_note or ""},
    )
    session.add(listing)
    session.commit()
    return {
        "listing_id": listing.id,
        "captured": record,
        "capture_method": method,
        "next_step": (
            "Re-score the run (POST /api/runs/{run_id}/rescore) to fold this rate data "
            "into the Pricing & Positioning pillar — no API calls needed."
        ),
    }


@router.delete("/listings/{listing_id}")
def delete_listing(listing_id: int, session: Session = Depends(get_session)) -> dict[str, str]:
    listing = session.get(OtaListing, listing_id)
    if listing is None:
        raise HTTPException(404, "listing not found")
    session.delete(listing)
    session.commit()
    return {"status": "deleted"}
