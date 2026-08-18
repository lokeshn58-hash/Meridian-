"""One-page cluster intelligence: what the whole corridor looks like."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from ...db import session_scope
from ...models import Property, PropertySnapshot, Run, Score

PILLAR_LABELS = {
    "pictures": "Pictures",
    "content": "Content",
    "communication": "Communication",
    "pricing": "Pricing & Positioning",
}


def build(run_id: int) -> dict[str, Any]:
    with session_scope() as session:
        run = session.get(Run, run_id)
        if run is None:
            raise ValueError(f"run {run_id} not found")
        records = session.execute(
            select(Score, Property, PropertySnapshot)
            .join(Property, Property.id == Score.property_id)
            .join(
                PropertySnapshot,
                (PropertySnapshot.run_id == Score.run_id)
                & (PropertySnapshot.property_id == Score.property_id),
            )
            .where(Score.run_id == run_id)
        ).all()
        excluded = session.execute(
            select(Property.name, Property.exclusion_reason).where(Property.excluded.is_(True))
        ).all()
        run_label, cluster, stats, delta = run.label, run.cluster or {}, run.stats or {}, run.delta or {}

    if not records:
        return {
            "run_id": run_id,
            "label": run_label,
            "empty": True,
            "note": "No qualifying properties were scored in this run.",
        }

    scored = [(score, prop, snap) for score, prop, snap in records]
    benchmark = max(scored, key=lambda row: row[0].quality_score)
    worst = min(scored, key=lambda row: row[0].quality_score)

    pillar_means = {
        key: round(sum(getattr(score, key) for score, _, _ in scored) / len(scored), 1)
        for key in PILLAR_LABELS
    }
    common_gaps = sorted(pillar_means.items(), key=lambda kv: kv[1])

    complaint_totals: dict[str, int] = {}
    for score, _, _ in scored:
        for category, count in ((score.complaints or {}).get("by_category") or {}).items():
            complaint_totals[category] = complaint_totals.get(category, 0) + count

    tiers: dict[str, int] = {}
    for score, _, _ in scored:
        tiers[score.tier] = tiers.get(score.tier, 0) + 1

    return {
        "run_id": run_id,
        "label": run_label,
        "empty": False,
        "properties_scored": len(scored),
        "tiers": tiers,
        "medians": cluster.get("medians", {}),
        "p25": cluster.get("p25", {}),
        "p75": cluster.get("p75", {}),
        "pillar_means": pillar_means,
        "common_gaps": [
            {"pillar": PILLAR_LABELS[key], "mean_score": value} for key, value in common_gaps
        ],
        "benchmark_property": {
            "name": benchmark[1].name,
            "quality_score": benchmark[0].quality_score,
            "rating": benchmark[2].rating,
            "reviews": benchmark[2].review_count,
            "photos": benchmark[2].photo_count,
        },
        "weakest_property": {"name": worst[1].name, "quality_score": worst[0].quality_score},
        "complaint_themes": dict(sorted(complaint_totals.items(), key=lambda kv: kv[1], reverse=True)),
        "total_monthly_value_lost_low": round(
            sum(score.monthly_value_lost_low or 0 for score, _, _ in scored)
        ),
        "flag_risk": [prop.name for score, prop, _ in scored if score.flag_risk],
        "excluded": [{"name": name, "reason": reason} for name, reason in excluded][:50],
        "stats": stats,
        "delta": delta,
    }
