"""Saved locations — recurring corridors, re-runnable with one click."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..models import Run, SavedLocation
from ..schemas import LocationRequest, RunRequest
from ..services import runner
from .runs import _create_run

router = APIRouter(prefix="/api/locations", tags=["locations"])


def _serialize(location: SavedLocation, last_run: Run | None) -> dict[str, Any]:
    return {
        "id": location.id,
        "label": location.label,
        "query": location.query,
        "lat": location.lat,
        "lng": location.lng,
        "radius_m": location.radius_m,
        "notes": location.notes,
        "run_count": location.run_count,
        "last_run_at": location.last_run_at,
        "last_run": (
            {
                "id": last_run.id,
                "status": last_run.status,
                "finished_at": last_run.finished_at,
                "stats": last_run.stats,
            }
            if last_run
            else None
        ),
    }


@router.get("")
def list_locations(session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    locations = session.execute(select(SavedLocation).order_by(SavedLocation.label)).scalars().all()
    out = []
    for location in locations:
        last_run = session.execute(
            select(Run).where(Run.location_id == location.id).order_by(Run.created_at.desc())
        ).scalars().first()
        out.append(_serialize(location, last_run))
    return out


@router.post("")
def create_location(request: LocationRequest, session: Session = Depends(get_session)) -> dict[str, Any]:
    existing = session.execute(
        select(SavedLocation).where(SavedLocation.label == request.label)
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(409, f"a saved location called “{request.label}” already exists")
    location = SavedLocation(**request.model_dump())
    session.add(location)
    session.commit()
    return _serialize(location, None)


@router.delete("/{location_id}")
def delete_location(location_id: int, session: Session = Depends(get_session)) -> dict[str, str]:
    location = session.get(SavedLocation, location_id)
    if location is None:
        raise HTTPException(404, "saved location not found")
    session.delete(location)
    session.commit()
    return {"status": "deleted"}


@router.post("/{location_id}/run")
async def run_location(
    location_id: int, include_meta: bool = False, session: Session = Depends(get_session)
) -> dict[str, Any]:
    location = session.get(SavedLocation, location_id)
    if location is None:
        raise HTTPException(404, "saved location not found")
    run = _create_run(
        session,
        RunRequest(
            query=location.query,
            label=location.label,
            lat=location.lat,
            lng=location.lng,
            radius_m=location.radius_m,
            include_meta=include_meta,
        ),
    )
    run.location_id = location.id
    session.commit()
    await runner.queue.submit(run.id)
    return {"run_id": run.id, "status": run.status}


@router.post("/run-all")
async def run_all(include_meta: bool = False, session: Session = Depends(get_session)) -> dict[str, Any]:
    """Queue every saved location — the weekly batch."""
    locations = session.execute(select(SavedLocation).order_by(SavedLocation.label)).scalars().all()
    if not locations:
        raise HTTPException(400, "no saved locations yet")
    run_ids = []
    for location in locations:
        run = _create_run(
            session,
            RunRequest(
                query=location.query, label=location.label, lat=location.lat,
                lng=location.lng, radius_m=location.radius_m, include_meta=include_meta,
            ),
            trigger="batch",
        )
        run.location_id = location.id
        run_ids.append(run)
    session.commit()
    ids = [run.id for run in run_ids]
    for run_id in ids:
        await runner.queue.submit(run_id)
    return {"queued": ids}
