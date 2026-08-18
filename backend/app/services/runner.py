"""Run orchestration: discover → enrich → score → export, with live progress.

One failed property lookup must never take down a batch: every per-property
step is isolated, logged as a run event, and the run continues.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from .. import config, guardrails
from ..db import session_scope
from ..models import (
    MetaProfile,
    OtaListing,
    Property,
    PropertySnapshot,
    Run,
    RunEvent,
    SavedLocation,
    Score,
    utcnow,
)
from . import dedupe as dedupe_service
from . import meta as meta_service
from .google_places import (
    PlacesProvider,
    analyse_image,
    build_query_variants,
    get_provider,
    normalize_place,
)
from .reporting import csv_export
from .scoring import build_context, score_cluster
from .scoring.engine import PropertyScore

log = logging.getLogger(__name__)

PHASES = {
    "queued": (0.0, "Queued"),
    "discovering": (0.05, "Discovering properties"),
    "deduplicating": (0.35, "Removing duplicates and excluded property types"),
    "enriching": (0.40, "Fetching listing details"),
    "meta": (0.72, "Checking public Meta presence"),
    "scoring": (0.80, "Scoring against the local cluster"),
    "reporting": (0.92, "Building exports"),
    "complete": (1.0, "Complete"),
}


class RunCancelled(Exception):
    """Raised at the next checkpoint after an operator cancels a run."""


def log_event(run_id: int, message: str, phase: str = "", level: str = "info",
              data: dict[str, Any] | None = None) -> None:
    with session_scope() as session:
        session.add(RunEvent(run_id=run_id, message=message, phase=phase, level=level, data=data))


def set_phase(run_id: int, phase: str, message: str | None = None, progress: float | None = None) -> None:
    base_progress, default_message = PHASES.get(phase, (None, phase))
    with session_scope() as session:
        run = session.get(Run, run_id)
        if run is None:
            return
        if run.status == "cancelled":
            raise RunCancelled(f"run {run_id} cancelled by operator")
        run.phase = phase
        run.progress = progress if progress is not None else (base_progress or run.progress)
        run.message = message or default_message
        if phase == "discovering" and run.started_at is None:
            run.started_at = utcnow().replace(tzinfo=None)
            run.status = "running"
    log_event(run_id, message or default_message, phase=phase)


# --------------------------------------------------------------------------
# persistence helpers
# --------------------------------------------------------------------------


def upsert_property(session, place: dict[str, Any], exclusion: str | None) -> Property:
    prop = session.execute(
        select(Property).where(Property.place_id == place["place_id"])
    ).scalar_one_or_none()
    now = utcnow().replace(tzinfo=None)
    if prop is None:
        prop = Property(place_id=place["place_id"], first_seen_at=now)
        session.add(prop)
    prop.name = place.get("name") or prop.name
    prop.normalized_name = dedupe_service.normalize_name(place.get("name", ""))
    prop.address = place.get("address")
    prop.lat, prop.lng = place.get("lat"), place.get("lng")
    prop.primary_type = place.get("primary_type")
    prop.types = place.get("types", [])
    prop.website = place.get("website")
    prop.phone = place.get("phone")
    prop.business_status = place.get("business_status")
    prop.google_maps_uri = place.get("google_maps_uri")
    prop.excluded = bool(exclusion)
    prop.exclusion_reason = exclusion
    prop.last_seen_at = now
    session.flush()
    return prop


def latest_ota_for(session, property_id: int) -> dict[str, Any] | None:
    listing = session.execute(
        select(OtaListing)
        .where(OtaListing.property_id == property_id, OtaListing.status == "ok")
        .order_by(OtaListing.captured_at.desc())
    ).scalars().first()
    if listing is None:
        return None
    return {
        "url": listing.url,
        "domain": listing.domain,
        "platform": listing.platform,
        "weekday_rate": listing.weekday_rate,
        "weekend_rate": listing.weekend_rate,
        "festival_rate": listing.festival_rate,
        "room_count": (listing.raw or {}).get("room_count"),
        "festival_note": (listing.raw or {}).get("festival_note", ""),
        "photo_count": listing.photo_count,
        "description_length": listing.description_length,
        "amenities": listing.amenities or [],
        "captured_at": listing.captured_at.isoformat(),
    }


# --------------------------------------------------------------------------
# delta vs the previous run of the same location
# --------------------------------------------------------------------------


def compute_delta(session, run: Run, previous_run_id: int | None) -> dict[str, Any]:
    if not previous_run_id:
        return {"first_run": True, "note": "First run for this location — nothing to compare against yet."}

    thresholds = config.get("scoring.delta_thresholds", {})
    rating_threshold = float(thresholds.get("rating", 0.2))
    review_pct = float(thresholds.get("review_count_pct", 0.15))

    def index(run_id: int) -> dict[int, dict[str, Any]]:
        rows = session.execute(
            select(Score, PropertySnapshot, Property)
            .join(PropertySnapshot, (PropertySnapshot.run_id == Score.run_id)
                  & (PropertySnapshot.property_id == Score.property_id))
            .join(Property, Property.id == Score.property_id)
            .where(Score.run_id == run_id)
        ).all()
        return {
            prop.id: {
                "name": prop.name,
                "tier": score.tier,
                "priority": score.priority_score,
                "quality": score.quality_score,
                "rating": snapshot.rating,
                "reviews": snapshot.review_count,
            }
            for score, snapshot, prop in rows
        }

    current, previous = index(run.id), index(previous_run_id)
    new_properties = [v["name"] for k, v in current.items() if k not in previous]
    gone = [v["name"] for k, v in previous.items() if k not in current]
    rating_changes, tier_changes, review_jumps = [], [], []

    for pid, now in current.items():
        before = previous.get(pid)
        if not before:
            continue
        if now["rating"] is not None and before["rating"] is not None:
            diff = now["rating"] - before["rating"]
            if abs(diff) >= rating_threshold:
                rating_changes.append(
                    {"name": now["name"], "from": before["rating"], "to": now["rating"], "change": round(diff, 2)}
                )
        if now["tier"] != before["tier"]:
            tier_changes.append({"name": now["name"], "from": before["tier"], "to": now["tier"]})
        if now["reviews"] and before["reviews"]:
            growth = (now["reviews"] - before["reviews"]) / max(before["reviews"], 1)
            if abs(growth) >= review_pct:
                review_jumps.append(
                    {
                        "name": now["name"],
                        "from": before["reviews"],
                        "to": now["reviews"],
                        "change_pct": round(growth * 100, 1),
                    }
                )
    return {
        "first_run": False,
        "previous_run_id": previous_run_id,
        "new_properties": new_properties,
        "disappeared_properties": gone,
        "rating_changes": rating_changes,
        "tier_changes": tier_changes,
        "review_jumps": review_jumps,
        "thresholds": {"rating": rating_threshold, "review_count_pct": review_pct},
    }


# --------------------------------------------------------------------------
# the pipeline
# --------------------------------------------------------------------------


async def discover(run_id: int, provider: PlacesProvider, params: dict[str, Any]) -> list[dict[str, Any]]:
    label = params["query"]
    variants = build_query_variants(label)
    set_phase(run_id, "discovering", f"Searching {len(variants)} query variants for “{label}”")
    collected: dict[str, dict[str, Any]] = {}
    for index, variant in enumerate(variants, start=1):
        try:
            places = await provider.text_search(
                variant, params.get("lat"), params.get("lng"), params.get("radius_m")
            )
        except Exception as exc:  # one bad variant must not kill the run
            log_event(run_id, f"query variant failed: {variant} ({exc})", "discovering", "warn")
            continue
        for place in places:
            place_id = place.get("id")
            if place_id and place_id not in collected:
                collected[place_id] = place
        set_phase(
            run_id,
            "discovering",
            f"“{variant}” → {len(places)} results ({len(collected)} unique so far)",
            progress=0.05 + 0.30 * index / max(len(variants), 1),
        )
    log_event(
        run_id,
        f"discovery complete: {len(collected)} unique place_ids from {len(variants)} query variants",
        "discovering",
        data={"variants": variants},
    )
    return list(collected.values())


async def enrich_one(provider: PlacesProvider, place_id: str, analyse_hero: bool) -> dict[str, Any]:
    details = await provider.place_details(place_id)
    from_cache = bool(details.pop("_from_cache", False))
    place = normalize_place(details)
    place["from_cache"] = from_cache
    if analyse_hero and place.get("photos"):
        photo_name = place["photos"][0].get("name")
        if photo_name:
            data = await provider.photo_bytes(photo_name)
            if data:
                place["hero_analysis"] = analyse_image(data)
    return place


async def execute_run(run_id: int, provider: PlacesProvider | None = None) -> dict[str, Any]:
    """Run the full pipeline for one saved run row. Returns the run summary."""
    with session_scope() as session:
        run = session.get(Run, run_id)
        if run is None:
            raise ValueError(f"run {run_id} not found")
        params = dict(run.params or {})
        params.setdefault("query", run.query)
        label = run.label
        run.config_snapshot = config.load_config()
        run.status = "running"

    owns_provider = provider is None
    summary: dict[str, Any] = {}
    try:
        with guardrails.automated_run():
            provider = provider or get_provider(params.get("use_fixtures"))

            if params.get("mode") == "property":
                # One-off audit: resolve the subject, then still build the local
                # cluster around it — a score without a cluster to compare
                # against would be a bare number, which this product never emits.
                subject = await resolve_subject(provider, params["query"])
                if subject is None:
                    raise ValueError(f"No property matched “{params['query']}”")
                location = subject.get("location") or {}
                params["subject_place_id"] = subject.get("id")
                params["lat"] = params.get("lat") or location.get("latitude")
                params["lng"] = params.get("lng") or location.get("longitude")
                params["radius_m"] = params.get("radius_m") or 5000
                address_parts = [p.strip() for p in (subject.get("formattedAddress") or "").split(",")]
                locality = address_parts[-3] if len(address_parts) >= 3 else params["query"]
                params["query"] = locality or params["query"]
                with session_scope() as session:
                    row = session.get(Run, run_id)
                    row.params = params
                    row.message = f"Auditing {(subject.get('displayName') or {}).get('text', '')} against {locality}"
                log_event(
                    run_id,
                    f"resolved subject property → cluster locality “{locality}”",
                    "discovering",
                    data={"subject_place_id": subject.get("id")},
                )

            raw_places = await discover(run_id, provider, params)

            # --- exclusions + dedupe -------------------------------------
            set_phase(run_id, "deduplicating")
            candidates, excluded = [], []
            for place in raw_places:
                name = (place.get("displayName") or {}).get("text", "") or place.get("name", "")
                reason = guardrails.exclusion_reason(name, place.get("types", []))
                record = {
                    "place_id": place.get("id"),
                    "name": name,
                    "lat": (place.get("location") or {}).get("latitude"),
                    "lng": (place.get("location") or {}).get("longitude"),
                    "rating": place.get("rating"),
                    "review_count": place.get("userRatingCount"),
                    "address": place.get("formattedAddress"),
                    "types": place.get("types", []),
                }
                (excluded if reason else candidates).append(
                    {**record, "exclusion_reason": reason} if reason else record
                )
            dedupe_result = dedupe_service.deduplicate(candidates)
            log_event(
                run_id,
                f"{len(dedupe_result.kept)} properties qualify "
                f"({dedupe_result.merged_count} duplicates merged, {len(excluded)} excluded)",
                "deduplicating",
                data={"excluded": excluded[:50], "merged": dedupe_result.merged[:50]},
            )

            # --- enrichment ----------------------------------------------
            set_phase(run_id, "enriching", f"Fetching details for {len(dedupe_result.kept)} properties")
            analyse_hero = bool(config.get("pictures.analyse_hero_image", True))
            enriched: list[dict[str, Any]] = []
            failures = 0
            total = max(len(dedupe_result.kept), 1)
            for index, candidate in enumerate(dedupe_result.kept, start=1):
                try:
                    place = await enrich_one(provider, candidate["place_id"], analyse_hero)
                    enriched.append(place)
                except Exception as exc:
                    failures += 1
                    log_event(
                        run_id,
                        f"details failed for {candidate.get('name')} ({candidate['place_id']}): {exc}",
                        "enriching",
                        "warn",
                    )
                set_phase(
                    run_id,
                    "enriching",
                    f"Enriched {index}/{total} properties",
                    progress=0.40 + 0.32 * index / total,
                )

            # --- optional Meta module -------------------------------------
            meta_records: dict[str, dict[str, Any]] = {}
            if params.get("include_meta") and config.get("meta.enabled", True):
                set_phase(run_id, "meta", f"Checking public Meta presence for {len(enriched)} properties")
                client = meta_service.MetaClient()
                for index, place in enumerate(enriched, start=1):
                    try:
                        meta_records[place["place_id"]] = await meta_service.enrich(place, client)
                    except Exception as exc:
                        log_event(run_id, f"meta lookup failed for {place['name']}: {exc}", "meta", "warn")
                    set_phase(
                        run_id, "meta", f"Meta presence {index}/{len(enriched)}",
                        progress=0.72 + 0.08 * index / max(len(enriched), 1),
                    )

            # --- persist raw evidence -------------------------------------
            set_phase(run_id, "scoring", "Storing evidence and computing cluster medians")
            property_ids: dict[str, int] = {}
            with session_scope() as session:
                for place in enriched:
                    prop = upsert_property(session, place, None)
                    property_ids[place["place_id"]] = prop.id
                    existing = session.execute(
                        select(PropertySnapshot).where(
                            PropertySnapshot.run_id == run_id,
                            PropertySnapshot.property_id == prop.id,
                            PropertySnapshot.source == "google",
                        )
                    ).scalar_one_or_none()
                    snapshot = existing or PropertySnapshot(run_id=run_id, property_id=prop.id)
                    snapshot.rating = place.get("rating")
                    snapshot.review_count = place.get("review_count")
                    snapshot.photo_count = place.get("photo_count")
                    snapshot.price_level = place.get("price_level")
                    snapshot.hero_photo_name = (place.get("photos") or [{}])[0].get("name")
                    snapshot.hero_analysis = place.get("hero_analysis")
                    snapshot.editorial_summary = place.get("editorial_summary")
                    snapshot.booking_links = place.get("booking_links", [])
                    snapshot.from_cache = bool(place.get("from_cache"))
                    snapshot.raw = place
                    if existing is None:
                        session.add(snapshot)
                for candidate in excluded:
                    if candidate.get("place_id"):
                        upsert_property(session, candidate, candidate["exclusion_reason"])
                for place_id, record in meta_records.items():
                    pid = property_ids.get(place_id)
                    if pid is None:
                        continue
                    session.add(
                        MetaProfile(
                            property_id=pid,
                            facebook_url=record.get("facebook_url"),
                            page_id=record.get("page_id"),
                            page_category=record.get("page_category"),
                            followers=record.get("followers"),
                            instagram_url=record.get("instagram_url"),
                            instagram_followers=record.get("instagram_followers"),
                            running_ads=record.get("running_ads"),
                            ad_count=record.get("ad_count"),
                            ad_first_seen=record.get("ad_first_seen"),
                            ad_library_url=record.get("ad_library_url"),
                            needs_manual_check=record.get("needs_manual_check", []),
                            raw=record.get("raw", {}),
                        )
                    )

            # --- scoring ---------------------------------------------------
            with session_scope() as session:
                contexts = []
                order: list[int] = []
                for place in enriched:
                    pid = property_ids[place["place_id"]]
                    contexts.append(
                        build_context(
                            place,
                            ota=latest_ota_for(session, pid),
                            meta=meta_records.get(place["place_id"]),
                        )
                    )
                    order.append(pid)
                scores, cluster = score_cluster(contexts, label=label)

                for pid, score in zip(order, scores):
                    _persist_score(session, run_id, pid, score)
                # The session is autoflush=False, so the delta query below would
                # not see these rows without an explicit flush.
                session.flush()

                run = session.get(Run, run_id)
                run.cluster = cluster.summary()
                previous_id = _find_previous_run(session, run)
                run.previous_run_id = previous_id
                run.delta = compute_delta(session, run, previous_id)
                tiers: dict[str, int] = {}
                for score in scores:
                    tiers[score.tier] = tiers.get(score.tier, 0) + 1
                run.stats = {
                    "discovered": len(raw_places),
                    "qualified": len(enriched),
                    "excluded": len(excluded),
                    "duplicates_merged": dedupe_result.merged_count,
                    "detail_failures": failures,
                    "tiers": tiers,
                    "source": provider.source_label,
                    "total_monthly_value_lost_low": round(
                        sum(s.leak_summary.get("monthly_low", 0) for s in scores), 0
                    ),
                    "meta_checked": len(meta_records),
                }
                summary = dict(run.stats)

            # --- exports ----------------------------------------------------
            set_phase(run_id, "reporting", "Writing ranked CSV export")
            csv_path = csv_export.write_run_csv(run_id)
            log_event(run_id, f"CSV export written to {csv_path}", "reporting", data={"path": str(csv_path)})

            with session_scope() as session:
                run = session.get(Run, run_id)
                run.status = "complete"
                run.phase = "complete"
                run.progress = 1.0
                run.message = (
                    f"Complete — {summary.get('qualified', 0)} properties scored, "
                    f"{summary.get('tiers', {}).get('A', 0)} Tier A"
                )
                run.finished_at = utcnow().replace(tzinfo=None)
                if run.location_id:
                    location = session.get(SavedLocation, run.location_id)
                    if location:
                        location.last_run_at = run.finished_at
                        location.run_count = (location.run_count or 0) + 1
            log_event(run_id, "run complete", "complete", data=summary)
    except RunCancelled:
        log_event(run_id, "run cancelled by operator", "cancelled", "warn")
        with session_scope() as session:
            run = session.get(Run, run_id)
            if run:
                run.finished_at = utcnow().replace(tzinfo=None)
        return {"cancelled": True}
    except Exception as exc:  # pragma: no cover - surfaced to the UI
        log.exception("run %s failed", run_id)
        with session_scope() as session:
            run = session.get(Run, run_id)
            if run:
                run.status = "failed"
                run.error = f"{type(exc).__name__}: {exc}"
                run.finished_at = utcnow().replace(tzinfo=None)
                run.message = "Run failed"
        log_event(run_id, f"run failed: {exc}", "failed", "error")
        raise
    finally:
        if owns_provider and hasattr(provider, "aclose"):
            await provider.aclose()  # type: ignore[union-attr]
    return summary


def _persist_score(session, run_id: int, property_id: int, score: PropertyScore) -> None:
    existing = session.execute(
        select(Score).where(Score.run_id == run_id, Score.property_id == property_id)
    ).scalar_one_or_none()
    row = existing or Score(run_id=run_id, property_id=property_id)
    row.quality_score = score.quality_score
    row.priority_score = score.priority_score
    row.tier = score.tier
    pillar_scores = score.pillar_scores()
    row.pictures = pillar_scores.get("pictures", 0.0)
    row.content = pillar_scores.get("content", 0.0)
    row.communication = pillar_scores.get("communication", 0.0)
    row.pricing = pillar_scores.get("pricing", 0.0)
    row.pillars = {key: pillar.to_dict() for key, pillar in score.pillars.items()}
    row.leaks = [leak.to_dict() for leak in score.leaks]
    row.monthly_value_lost_low = score.leak_summary.get("monthly_low", 0.0)
    row.monthly_value_lost_high = score.leak_summary.get("monthly_high", 0.0)
    row.complaints = score.context.complaints
    row.flag_risk = score.flag_risk
    row.flag_reasons = score.flag_reasons
    row.coverage = {**score.coverage, "leak_summary": score.leak_summary,
                    "tier_rationale": score.tier_rationale}
    row.top_finding = score.top_finding
    if existing is None:
        session.add(row)


def _find_previous_run(session, run: Run) -> int | None:
    query = select(Run).where(
        Run.id != run.id,
        Run.status == "complete",
        Run.label == run.label,
    ).order_by(Run.created_at.desc())
    previous = session.execute(query).scalars().first()
    return previous.id if previous else None


# --------------------------------------------------------------------------
# queue: sequential batch execution
# --------------------------------------------------------------------------


class RunQueue:
    """Sequential background execution so the UI never blocks on a run."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        self._worker: asyncio.Task | None = None
        self.current_run_id: int | None = None

    def ensure_worker(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._loop())

    async def submit(self, run_id: int) -> None:
        self.ensure_worker()
        await self._queue.put(run_id)

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    async def _loop(self) -> None:
        while True:
            run_id = await self._queue.get()
            self.current_run_id = run_id
            try:
                await execute_run(run_id)
            except Exception:
                log.exception("queued run %s failed", run_id)
            finally:
                self.current_run_id = None
                self._queue.task_done()


queue = RunQueue()


def rescore_run(run_id: int) -> dict[str, Any]:
    """Re-score a completed run from stored raw evidence — no network calls.

    This is what the separation of `PropertySnapshot.raw` from `Score` buys:
    tune the weights, add a complaint keyword, or capture an OTA listing, then
    re-score last week's run instantly and for free.
    """
    with session_scope() as session:
        run = session.get(Run, run_id)
        if run is None:
            raise ValueError(f"run {run_id} not found")
        snapshots = session.execute(
            select(PropertySnapshot).where(
                PropertySnapshot.run_id == run_id, PropertySnapshot.source == "google"
            )
        ).scalars().all()
        if not snapshots:
            raise ValueError("this run has no stored snapshots to re-score")

        contexts, order = [], []
        for snapshot in snapshots:
            contexts.append(
                build_context(snapshot.raw or {}, ota=latest_ota_for(session, snapshot.property_id))
            )
            order.append(snapshot.property_id)
        scores, cluster = score_cluster(contexts, label=run.label)
        for pid, score in zip(order, scores):
            _persist_score(session, run_id, pid, score)

        run.cluster = cluster.summary()
        tiers: dict[str, int] = {}
        for score in scores:
            tiers[score.tier] = tiers.get(score.tier, 0) + 1
        stats = dict(run.stats or {})
        stats.update(
            {
                "tiers": tiers,
                "qualified": len(scores),
                "total_monthly_value_lost_low": round(
                    sum(s.leak_summary.get("monthly_low", 0) for s in scores), 0
                ),
                "rescored_at": utcnow().replace(tzinfo=None).isoformat(),
            }
        )
        run.stats = stats
        run.config_snapshot = config.load_config()
    csv_export.write_run_csv(run_id)
    log_event(run_id, "run re-scored from stored evidence (no API calls)", "scoring")
    return stats


async def resolve_subject(provider: PlacesProvider, query: str) -> dict[str, Any] | None:
    """Resolve a single property name / Maps URL to a Place for one-off audits."""
    text = query.strip()
    if text.startswith("http"):
        from urllib.parse import unquote

        parts = [p for p in unquote(text).split("/") if p]
        for index, part in enumerate(parts):
            if part == "place" and index + 1 < len(parts):
                text = parts[index + 1].replace("+", " ")
                break
        else:
            text = parts[-1].replace("+", " ") if parts else text
    results = await provider.text_search(text, None, None, None)
    return results[0] if results else None


def purge_stale_runs(max_age_hours: int = 6) -> int:
    """Mark runs left 'running' by a crash/restart as failed, so the UI is honest."""
    cutoff = utcnow().replace(tzinfo=None) - timedelta(hours=max_age_hours)
    count = 0
    with session_scope() as session:
        stale = session.execute(
            select(Run).where(Run.status.in_(["running", "queued"]), Run.created_at < cutoff)
        ).scalars().all()
        for run in stale:
            run.status = "failed"
            run.error = "Interrupted — the server restarted while this run was in flight."
            run.message = "Interrupted"
            count += 1
    return count
