"""Ranked CSV/Excel-friendly export for pipeline tracking outside the app."""

from __future__ import annotations

import csv
from pathlib import Path

from sqlalchemy import select

from ...db import session_scope
from ...models import Property, PropertySnapshot, ReportArtifact, Run, Score
from ...settings_env import get_env_settings

COLUMNS = [
    "rank", "tier", "priority_score", "quality_score", "name", "rating", "reviews",
    "photos", "price_level", "pictures", "content", "communication", "pricing",
    "monthly_value_lost_low_inr", "top_finding", "flag_risk", "phone", "website",
    "address", "google_maps", "place_id", "coverage_assessed_weight", "tier_rationale",
]


def rows_for_run(run_id: int) -> list[dict[str, object]]:
    with session_scope() as session:
        records = session.execute(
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

    rows = []
    for index, (score, prop, snapshot) in enumerate(records, start=1):
        rows.append(
            {
                "rank": index,
                "tier": score.tier,
                "priority_score": score.priority_score,
                "quality_score": score.quality_score,
                "name": prop.name,
                "rating": snapshot.rating,
                "reviews": snapshot.review_count,
                "photos": snapshot.photo_count,
                "price_level": snapshot.price_level,
                "pictures": score.pictures,
                "content": score.content,
                "communication": score.communication,
                "pricing": score.pricing,
                "monthly_value_lost_low_inr": round(score.monthly_value_lost_low or 0),
                "top_finding": score.top_finding,
                "flag_risk": "YES" if score.flag_risk else "",
                "phone": prop.phone or "",
                "website": prop.website or "",
                "address": prop.address or "",
                "google_maps": prop.google_maps_uri or "",
                "place_id": prop.place_id,
                "coverage_assessed_weight": (score.coverage or {}).get("weight_assessed"),
                "tier_rationale": (score.coverage or {}).get("tier_rationale", ""),
            }
        )
    return rows


def write_run_csv(run_id: int) -> Path:
    env = get_env_settings()
    with session_scope() as session:
        run = session.get(Run, run_id)
        label = (run.label if run else f"run-{run_id}").replace("/", "-").replace(" ", "_")
    path = env.reports_dir / f"run-{run_id}-{label}-ranked.csv"
    rows = rows_for_run(run_id)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    with session_scope() as session:
        existing = session.execute(
            select(ReportArtifact).where(
                ReportArtifact.run_id == run_id, ReportArtifact.kind == "run_csv"
            )
        ).scalar_one_or_none()
        if existing:
            existing.path = str(path)
        else:
            session.add(ReportArtifact(run_id=run_id, kind="run_csv", path=str(path)))
    return path
