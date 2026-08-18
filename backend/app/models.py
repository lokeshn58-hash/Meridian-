"""ORM models.

Design note: raw API responses are stored verbatim (`PropertySnapshot.raw`)
*separately* from computed scores (`Score`). That split is what makes
re-scoring possible without re-fetching, and it is what makes every score
traceable back to the evidence it came from (guardrail #3).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class SavedLocation(Base, TimestampMixin):
    """A recurring corridor, e.g. 'ECR Chennai' — re-runnable with one click."""

    __tablename__ = "saved_locations"

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(200), unique=True)
    query: Mapped[str] = mapped_column(String(400))
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    radius_m: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime)
    run_count: Mapped[int] = mapped_column(Integer, default=0)

    runs: Mapped[list["Run"]] = relationship(back_populates="location")


class Run(Base, TimestampMixin):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("saved_locations.id"))
    label: Mapped[str] = mapped_column(String(200))
    query: Mapped[str] = mapped_column(String(400))
    mode: Mapped[str] = mapped_column(String(20), default="location")  # location | property
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    status: Mapped[str] = mapped_column(String(20), default="queued")
    # queued | running | complete | failed | cancelled
    phase: Mapped[str] = mapped_column(String(40), default="queued")
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    message: Mapped[str] = mapped_column(String(400), default="")
    error: Mapped[str | None] = mapped_column(Text)

    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)

    previous_run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id"))
    stats: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    cluster: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    delta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    trigger: Mapped[str] = mapped_column(String(20), default="manual")  # manual | batch | schedule

    location: Mapped[SavedLocation | None] = relationship(back_populates="runs")
    events: Mapped[list["RunEvent"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    snapshots: Mapped[list["PropertySnapshot"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    scores: Mapped[list["Score"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class RunEvent(Base):
    __tablename__ = "run_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    level: Mapped[str] = mapped_column(String(10), default="info")  # info | warn | error
    phase: Mapped[str] = mapped_column(String(40), default="")
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    run: Mapped[Run] = relationship(back_populates="events")


class Property(Base, TimestampMixin):
    """Canonical property record, stable across runs."""

    __tablename__ = "properties"

    id: Mapped[int] = mapped_column(primary_key=True)
    place_id: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(300))
    normalized_name: Mapped[str] = mapped_column(String(300), index=True)
    address: Mapped[str | None] = mapped_column(Text)
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)
    primary_type: Mapped[str | None] = mapped_column(String(80))
    types: Mapped[list[str]] = mapped_column(JSON, default=list)
    website: Mapped[str | None] = mapped_column(String(500))
    phone: Mapped[str | None] = mapped_column(String(60))
    business_status: Mapped[str | None] = mapped_column(String(40))
    google_maps_uri: Mapped[str | None] = mapped_column(String(500))

    excluded: Mapped[bool] = mapped_column(Boolean, default=False)
    exclusion_reason: Mapped[str | None] = mapped_column(String(200))

    first_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    snapshots: Mapped[list["PropertySnapshot"]] = relationship(back_populates="property")
    scores: Mapped[list["Score"]] = relationship(back_populates="property")
    ota_listings: Mapped[list["OtaListing"]] = relationship(back_populates="property")
    meta_profiles: Mapped[list["MetaProfile"]] = relationship(back_populates="property")


Index("ix_properties_coords", Property.lat, Property.lng)


class PropertySnapshot(Base):
    """Raw evidence for one property in one run. Never mutated after write."""

    __tablename__ = "property_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id"), index=True)
    source: Mapped[str] = mapped_column(String(20), default="google")
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    from_cache: Mapped[bool] = mapped_column(Boolean, default=False)

    rating: Mapped[float | None] = mapped_column(Float)
    review_count: Mapped[int | None] = mapped_column(Integer)
    photo_count: Mapped[int | None] = mapped_column(Integer)
    price_level: Mapped[int | None] = mapped_column(Integer)
    hero_photo_name: Mapped[str | None] = mapped_column(String(500))
    hero_analysis: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    editorial_summary: Mapped[str | None] = mapped_column(Text)
    booking_links: Mapped[list[str]] = mapped_column(JSON, default=list)

    raw: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    run: Mapped[Run] = relationship(back_populates="snapshots")
    property: Mapped[Property] = relationship(back_populates="snapshots")

    __table_args__ = (UniqueConstraint("run_id", "property_id", "source", name="uq_snapshot"),)


class Score(Base):
    __tablename__ = "scores"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id"), index=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    quality_score: Mapped[float] = mapped_column(Float)      # 0-100, higher = better run property
    priority_score: Mapped[float] = mapped_column(Float)     # 0-100, higher = better prospect
    tier: Mapped[str] = mapped_column(String(2))             # A | B | C | D
    pictures: Mapped[float] = mapped_column(Float)
    content: Mapped[float] = mapped_column(Float)
    communication: Mapped[float] = mapped_column(Float)
    pricing: Mapped[float] = mapped_column(Float)

    pillars: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # checkpoints + evidence
    leaks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    monthly_value_lost_low: Mapped[float] = mapped_column(Float, default=0.0)
    monthly_value_lost_high: Mapped[float] = mapped_column(Float, default=0.0)
    complaints: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    flag_risk: Mapped[bool] = mapped_column(Boolean, default=False)
    flag_reasons: Mapped[list[str]] = mapped_column(JSON, default=list)
    coverage: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)  # what was / wasn't assessed
    delta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    top_finding: Mapped[str | None] = mapped_column(Text)

    run: Mapped[Run] = relationship(back_populates="scores")
    property: Mapped[Property] = relationship(back_populates="scores")

    __table_args__ = (UniqueConstraint("run_id", "property_id", name="uq_score"),)


class OtaListing(Base):
    """One human-pasted OTA listing URL and the single fetch made against it.

    There is deliberately no bulk path into this table — see app/guardrails.py.
    """

    __tablename__ = "ota_listings"

    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id"), index=True)
    url: Mapped[str] = mapped_column(String(1000))
    domain: Mapped[str] = mapped_column(String(120))
    platform: Mapped[str | None] = mapped_column(String(60))
    captured_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    capture_method: Mapped[str] = mapped_column(String(30), default="manual_single_fetch")
    status: Mapped[str] = mapped_column(String(20), default="ok")  # ok | failed | blocked

    photo_count: Mapped[int | None] = mapped_column(Integer)
    weekday_rate: Mapped[float | None] = mapped_column(Float)
    weekend_rate: Mapped[float | None] = mapped_column(Float)
    festival_rate: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(8))
    description_length: Mapped[int | None] = mapped_column(Integer)
    amenities: Mapped[list[str]] = mapped_column(JSON, default=list)
    rating: Mapped[float | None] = mapped_column(Float)
    review_count: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    property: Mapped[Property] = relationship(back_populates="ota_listings")


class MetaProfile(Base):
    __tablename__ = "meta_profiles"

    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[int] = mapped_column(ForeignKey("properties.id"), index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    facebook_url: Mapped[str | None] = mapped_column(String(500))
    page_id: Mapped[str | None] = mapped_column(String(80))
    page_category: Mapped[str | None] = mapped_column(String(120))
    followers: Mapped[int | None] = mapped_column(Integer)
    page_created: Mapped[str | None] = mapped_column(String(40))
    very_responsive: Mapped[bool | None] = mapped_column(Boolean)

    instagram_url: Mapped[str | None] = mapped_column(String(500))
    instagram_followers: Mapped[int | None] = mapped_column(Integer)

    running_ads: Mapped[bool | None] = mapped_column(Boolean)
    ad_count: Mapped[int | None] = mapped_column(Integer)
    ad_first_seen: Mapped[str | None] = mapped_column(String(40))
    ad_library_url: Mapped[str | None] = mapped_column(String(600))

    needs_manual_check: Mapped[list[str]] = mapped_column(JSON, default=list)
    raw: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    property: Mapped[Property] = relationship(back_populates="meta_profiles")


class CacheEntry(Base):
    """TTL cache for external API payloads (default 7 days for Places data)."""

    __tablename__ = "cache_entries"

    key: Mapped[str] = mapped_column(String(400), primary_key=True)
    namespace: Mapped[str] = mapped_column(String(60), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class ReportArtifact(Base):
    __tablename__ = "report_artifacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    property_id: Mapped[int | None] = mapped_column(ForeignKey("properties.id"))
    kind: Mapped[str] = mapped_column(String(30))  # property_pdf | run_csv | cluster_pdf
    path: Mapped[str] = mapped_column(String(700))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
