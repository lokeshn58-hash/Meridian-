"""Run lifecycle, results, exports."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import config
from ..db import get_session
from ..models import Property, PropertySnapshot, Run, RunEvent, SavedLocation, Score, utcnow
from ..schemas import BatchRunRequest, EventOut, RunRequest, RunSummary
from ..services import runner
from ..services.reporting import cluster_summary, csv_export, pdf

router = APIRouter(prefix="/api/runs", tags=["runs"])


def _create_run(session: Session, request: RunRequest, trigger: str = "manual") -> Run:
    location_id = None
    label = (request.label or request.query).strip()
    if request.save_location and request.mode == "location":
        existing = session.execute(
            select(SavedLocation).where(SavedLocation.label == label)
        ).scalar_one_or_none()
        if existing is None:
            existing = SavedLocation(
                label=label, query=request.query, lat=request.lat,
                lng=request.lng, radius_m=request.radius_m,
            )
            session.add(existing)
            session.flush()
        location_id = existing.id

    run = Run(
        label=label,
        query=request.query,
        mode=request.mode,
        location_id=location_id,
        trigger=trigger,
        params={
            "query": request.query,
            "lat": request.lat,
            "lng": request.lng,
            "radius_m": request.radius_m or config.get("discovery.default_radius_m", 8000),
            "mode": request.mode,
            "include_meta": request.include_meta,
            "use_fixtures": request.use_fixtures,
        },
        status="queued",
        message="Queued",
    )
    session.add(run)
    session.flush()
    return run


@router.post("", response_model=RunSummary)
async def start_run(request: RunRequest, session: Session = Depends(get_session)) -> Run:
    run = _create_run(session, request)
    session.commit()
    await runner.queue.submit(run.id)
    return run


@router.post("/batch", response_model=list[RunSummary])
async def start_batch(request: BatchRunRequest, session: Session = Depends(get_session)) -> list[Run]:
    if not request.runs:
        raise HTTPException(400, "batch needs at least one location")
    runs = [_create_run(session, item, trigger="batch") for item in request.runs]
    session.commit()
    for run in runs:
        await runner.queue.submit(run.id)
    return runs


@router.get("", response_model=list[RunSummary])
def list_runs(limit: int = Query(30, le=200), session: Session = Depends(get_session)) -> list[Run]:
    return list(
        session.execute(select(Run).order_by(Run.created_at.desc()).limit(limit)).scalars().all()
    )


@router.get("/queue")
def queue_status() -> dict[str, Any]:
    return {"pending": runner.queue.pending, "current_run_id": runner.queue.current_run_id}


@router.get("/{run_id}")
def get_run(run_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    return {
        "id": run.id,
        "label": run.label,
        "query": run.query,
        "mode": run.mode,
        "status": run.status,
        "phase": run.phase,
        "progress": run.progress,
        "message": run.message,
        "error": run.error,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "stats": run.stats,
        "cluster": run.cluster,
        "delta": run.delta,
        "params": run.params,
        "trigger": run.trigger,
        "previous_run_id": run.previous_run_id,
    }


@router.get("/{run_id}/events", response_model=list[EventOut])
def run_events(run_id: int, after_id: int = 0, session: Session = Depends(get_session)) -> list[RunEvent]:
    return list(
        session.execute(
            select(RunEvent)
            .where(RunEvent.run_id == run_id, RunEvent.id > after_id)
            .order_by(RunEvent.id)
        ).scalars().all()
    )


@router.get("/{run_id}/results")
def run_results(run_id: int, session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Score, Property, PropertySnapshot)
        .join(Property, Property.id == Score.property_id)
        .join(
            PropertySnapshot,
            (PropertySnapshot.run_id == Score.run_id)
            & (PropertySnapshot.property_id == Score.property_id),
        )
        .where(Score.run_id == run_id)
        .order_by(Score.priority_score.desc())
    ).all()
    return [
        {
            "property_id": prop.id,
            "place_id": prop.place_id,
            "name": prop.name,
            "address": prop.address,
            "phone": prop.phone,
            "website": prop.website,
            "maps": prop.google_maps_uri,
            "tier": score.tier,
            "priority_score": score.priority_score,
            "quality_score": score.quality_score,
            "pillars": {
                "pictures": score.pictures,
                "content": score.content,
                "communication": score.communication,
                "pricing": score.pricing,
            },
            "rating": snapshot.rating,
            "reviews": snapshot.review_count,
            "photos": snapshot.photo_count,
            "price_level": snapshot.price_level,
            "monthly_value_lost_low": score.monthly_value_lost_low,
            "top_finding": score.top_finding,
            "flag_risk": score.flag_risk,
            "flag_reasons": score.flag_reasons,
            "tier_rationale": (score.coverage or {}).get("tier_rationale", ""),
            "coverage": (score.coverage or {}).get("weight_assessed"),
            "delta": score.delta,
        }
        for score, prop, snapshot in rows
    ]


@router.get("/{run_id}/properties/{property_id}")
def property_detail(run_id: int, property_id: int, session: Session = Depends(get_session)) -> dict[str, Any]:
    row = session.execute(
        select(Score, Property, PropertySnapshot)
        .join(Property, Property.id == Score.property_id)
        .join(
            PropertySnapshot,
            (PropertySnapshot.run_id == Score.run_id)
            & (PropertySnapshot.property_id == Score.property_id),
        )
        .where(Score.run_id == run_id, Score.property_id == property_id)
    ).first()
    if row is None:
        raise HTTPException(404, "no score for this property in this run")
    score, prop, snapshot = row
    return {
        "property": {
            "id": prop.id,
            "name": prop.name,
            "address": prop.address,
            "phone": prop.phone,
            "website": prop.website,
            "maps": prop.google_maps_uri,
            "place_id": prop.place_id,
            "types": prop.types,
        },
        "snapshot": {
            "rating": snapshot.rating,
            "reviews": snapshot.review_count,
            "photos": snapshot.photo_count,
            "price_level": snapshot.price_level,
            "hero_analysis": snapshot.hero_analysis,
            "editorial_summary": snapshot.editorial_summary,
            "booking_links": snapshot.booking_links,
            "fetched_at": snapshot.fetched_at,
            "from_cache": snapshot.from_cache,
            "reviews_sample": (snapshot.raw or {}).get("reviews", [])[:5],
        },
        "score": {
            "quality_score": score.quality_score,
            "priority_score": score.priority_score,
            "tier": score.tier,
            "pillars": score.pillars,
            "pillar_scores": {
                "pictures": score.pictures,
                "content": score.content,
                "communication": score.communication,
                "pricing": score.pricing,
            },
            "leaks": score.leaks,
            "monthly_value_lost_low": score.monthly_value_lost_low,
            "monthly_value_lost_high": score.monthly_value_lost_high,
            "complaints": score.complaints,
            "coverage": score.coverage,
            "flag_risk": score.flag_risk,
            "flag_reasons": score.flag_reasons,
            "top_finding": score.top_finding,
        },
    }


@router.get("/{run_id}/properties/{property_id}/report.pdf")
def property_report(run_id: int, property_id: int) -> FileResponse:
    """4-page audit PDF, generated on demand."""
    try:
        path = pdf.build_property_report(run_id, property_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(path, media_type="application/pdf", filename=path.name)


@router.get("/{run_id}/export.csv")
def run_csv(run_id: int) -> FileResponse:
    path = csv_export.write_run_csv(run_id)
    return FileResponse(path, media_type="text/csv", filename=path.name)


@router.get("/{run_id}/cluster")
def run_cluster(run_id: int) -> dict[str, Any]:
    try:
        return cluster_summary.build(run_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/{run_id}/cluster.pdf")
def run_cluster_pdf(run_id: int) -> FileResponse:
    path = pdf.build_cluster_report(run_id)
    return FileResponse(path, media_type="application/pdf", filename=path.name)


@router.post("/{run_id}/rescore")
def rescore(run_id: int) -> dict[str, Any]:
    """Re-score from stored evidence — no external API calls."""
    try:
        return runner.rescore_run(run_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.delete("/{run_id}")
def delete_run(run_id: int, session: Session = Depends(get_session)) -> dict[str, str]:
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    session.delete(run)
    session.commit()
    return {"status": "deleted"}


@router.post("/{run_id}/cancel")
def cancel_run(run_id: int, session: Session = Depends(get_session)) -> dict[str, str]:
    run = session.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "run not found")
    if run.status in {"complete", "failed"}:
        raise HTTPException(400, f"run is already {run.status}")
    run.status = "cancelled"
    run.message = "Cancelled by operator"
    run.finished_at = utcnow().replace(tzinfo=None)
    session.commit()
    return {"status": "cancelled"}
