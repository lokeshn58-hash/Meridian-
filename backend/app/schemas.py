"""Request/response models for the API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class RunRequest(BaseModel):
    query: str = Field(..., description="City / corridor / pincode, or a property name for a one-off audit")
    label: str | None = None
    lat: float | None = None
    lng: float | None = None
    radius_m: int | None = None
    mode: str = Field("location", pattern="^(location|property)$")
    include_meta: bool = False
    save_location: bool = False
    use_fixtures: bool | None = None


class BatchRunRequest(BaseModel):
    runs: list[RunRequest]


class LocationRequest(BaseModel):
    label: str
    query: str
    lat: float | None = None
    lng: float | None = None
    radius_m: int | None = None
    notes: str | None = None


class OtaCaptureRequest(BaseModel):
    """One operator-initiated capture of ONE listing URL."""

    property_id: int
    url: str
    html: str | None = Field(
        None,
        description="Optional page source pasted by the operator. When present no network request is made at all.",
    )
    weekday_rate: float | None = None
    weekend_rate: float | None = None
    festival_rate: float | None = None
    festival_note: str | None = None
    room_count: int | None = None
    notes: str | None = None


class SettingsPatch(BaseModel):
    patch: dict[str, Any]


class RunSummary(BaseModel):
    id: int
    label: str
    query: str
    mode: str
    status: str
    phase: str
    progress: float
    message: str
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    stats: dict[str, Any] = {}
    trigger: str = "manual"
    previous_run_id: int | None = None

    model_config = {"from_attributes": True}


class EventOut(BaseModel):
    id: int
    ts: datetime
    level: str
    phase: str
    message: str
    data: dict[str, Any] | None = None

    model_config = {"from_attributes": True}
