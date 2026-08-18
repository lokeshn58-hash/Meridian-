"""Scoring orchestration: contexts → cluster → pillars → leaks → tier.

Direction of the two scores (this is the part the spec asks to be explicit
about, because they point opposite ways):

  quality_score   0-100, higher = the property is running well.
  priority_score  0-100, higher = better ACQUISITION target for the operator.

A property that is excellent has a high quality score and therefore a LOW
priority score — Tier C/D, upsell only. A struggling property with real review
volume has a low quality score and high volume, so it earns a HIGH priority
score — Tier A, audit first. Tiers are cut on priority, never on quality.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from ... import config
from .cluster import ClusterStats
from .leaks import build_leaks
from .pillars import ALL_PILLARS, PropertyContext
from .types import Leak, Pillar
from . import text_analysis as ta


def build_context(place: dict[str, Any], ota: dict[str, Any] | None = None,
                  meta: dict[str, Any] | None = None) -> PropertyContext:
    """Turn a normalised Places record (+ optional OTA/Meta data) into a context."""
    reviews = place.get("reviews", []) or []
    ctx = PropertyContext(
        name=place.get("name", ""),
        rating=place.get("rating"),
        review_count=place.get("review_count"),
        photo_count=int(place.get("photo_count") or 0),
        photo_widths=[p.get("width") for p in place.get("photos", []) if p.get("width")],
        hero_analysis=place.get("hero_analysis"),
        price_level=place.get("price_level"),
        description=place.get("editorial_summary"),
        website=place.get("website"),
        phone=place.get("phone"),
        opening_hours=place.get("opening_hours"),
        types=place.get("types", []) or [],
        booking_links=place.get("booking_links", []) or [],
        reviews=reviews,
        ota=ota,
        meta=meta,
    )
    review_blobs = [ta.review_text(r) for r in reviews]
    ctx.complaints = ta.detect_complaints(reviews)
    ctx.responses = ta.detect_owner_responses(reviews)
    ctx.fraud = ta.detect_fraud_signals(reviews)
    ctx.amenities = ta.detect_amenities([ctx.description or "", *review_blobs, *(ota or {}).get("amenities", [])])
    ctx.richness = ta.content_richness(ctx.description, ctx.website, reviews)
    ctx.velocity = ta.review_velocity(reviews)
    return ctx


@dataclass
class PropertyScore:
    context: PropertyContext
    pillars: dict[str, Pillar]
    quality_score: float
    priority_score: float
    tier: str
    leaks: list[Leak] = field(default_factory=list)
    leak_summary: dict[str, Any] = field(default_factory=dict)
    flag_risk: bool = False
    flag_reasons: list[str] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    top_finding: str = ""
    tier_rationale: str = ""

    def pillar_scores(self) -> dict[str, float]:
        return {key: pillar.score for key, pillar in self.pillars.items()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.context.name,
            "quality_score": self.quality_score,
            "priority_score": self.priority_score,
            "tier": self.tier,
            "tier_rationale": self.tier_rationale,
            "pillars": {key: pillar.to_dict() for key, pillar in self.pillars.items()},
            "pillar_scores": self.pillar_scores(),
            "leaks": [leak.to_dict() for leak in self.leaks],
            "leak_summary": self.leak_summary,
            "flag_risk": self.flag_risk,
            "flag_reasons": self.flag_reasons,
            "coverage": self.coverage,
            "top_finding": self.top_finding,
            "complaints": self.context.complaints,
        }


def _volume_index(review_count: int | None) -> float:
    saturation = float(config.get("scoring.priority.volume_saturation_reviews", 400))
    if not review_count:
        return 0.0
    return 100.0 * min(1.0, math.log1p(review_count) / math.log1p(saturation))


def _tier_for(priority: float, review_count: int | None) -> tuple[str, str]:
    thresholds = config.get("scoring.tier_thresholds", {})
    low_signal_max = int(config.get("scoring.low_signal.max_reviews", 8))
    if (review_count or 0) <= low_signal_max:
        return "D", (
            f"forced to Tier D: {review_count or 0} reviews is at or below the "
            f"low-signal floor of {low_signal_max}"
        )
    if priority >= float(thresholds.get("A", 70)):
        return "A", f"priority {priority:.0f} ≥ {thresholds.get('A', 70)} — large gap on real volume"
    if priority >= float(thresholds.get("B", 50)):
        return "B", f"priority {priority:.0f} ≥ {thresholds.get('B', 50)} — moderate gaps at scale"
    if priority >= float(thresholds.get("C", 30)):
        return "C", f"priority {priority:.0f} ≥ {thresholds.get('C', 30)} — healthy, upsell only"
    return "D", f"priority {priority:.0f} below {thresholds.get('C', 30)} — not a priority target"


def _flag_risk(ctx: PropertyContext) -> tuple[bool, list[str]]:
    cfg = config.get("scoring.flag_risk", {})
    reasons: list[str] = []
    low_reviews = (ctx.review_count or 0) <= int(cfg.get("max_reviews", 15))
    low_rating = (ctx.rating or 5.0) <= float(cfg.get("max_rating", 3.2))
    fraud = ctx.fraud.get("detected", False)
    if low_reviews and low_rating and (fraud or not cfg.get("requires_fraud_keyword", True)):
        reasons.append(f"only {ctx.review_count or 0} reviews at {ctx.rating}★")
        if fraud:
            for hit in ctx.fraud.get("hits", [])[:2]:
                reasons.append(f"fraud/scam keyword ({hit['keywords']}): “{hit['quote'][:120]}”")
        return True, reasons
    if fraud and low_rating:
        reasons.append("fraud/scam keywords present alongside a below-threshold rating")
        return True, reasons
    return False, reasons


def _quality_score(pillars: dict[str, Pillar]) -> tuple[float, dict[str, Any]]:
    total_weight = 0.0
    weighted = 0.0
    coverage: dict[str, Any] = {"pillars": {}, "not_assessed": []}
    for key, pillar in pillars.items():
        assessed = pillar.assessed_checkpoints
        coverage["pillars"][key] = {
            "coverage": pillar.coverage,
            "assessed_checkpoints": len(assessed),
            "total_checkpoints": len(pillar.checkpoints),
        }
        coverage["not_assessed"].extend(
            {"pillar": key, "checkpoint": c.key, "label": c.label, "reason": c.note}
            for c in pillar.checkpoints if not c.assessed
        )
        if not assessed:
            continue
        total_weight += pillar.weight
        weighted += pillar.weight * pillar.score
    score = round(weighted / total_weight, 1) if total_weight else 0.0
    coverage["weight_assessed"] = round(total_weight, 3)
    return score, coverage


def _top_finding(score: PropertyScore) -> str:
    if score.leaks:
        leak = score.leaks[0]
        return f"{leak.title} — ₹{leak.monthly_low:,.0f}/mo ({leak.basis.lower()})"
    worst = None
    for pillar in score.pillars.values():
        for checkpoint in pillar.assessed_checkpoints:
            if checkpoint.max_points <= 0:
                continue
            ratio = checkpoint.points / checkpoint.max_points
            if worst is None or ratio < worst[0]:
                worst = (ratio, checkpoint)
    if worst is None:
        return "No assessable signal on this property"
    return f"{worst[1].label}: {worst[1].working}"


def score_property(ctx: PropertyContext, cluster: ClusterStats) -> PropertyScore:
    pillars = {}
    for builder in ALL_PILLARS:
        pillar = builder(ctx, cluster)
        pillars[pillar.key] = pillar

    quality, coverage = _quality_score(pillars)
    priority_cfg = config.get("scoring.priority", {})
    gap_weight = float(priority_cfg.get("gap_weight", 0.65))
    volume_weight = float(priority_cfg.get("volume_weight", 0.35))
    gap = 100.0 - quality
    volume = _volume_index(ctx.review_count)
    priority = round(gap_weight * gap + volume_weight * volume, 1)
    tier, rationale = _tier_for(priority, ctx.review_count)

    leaks, leak_summary = build_leaks(ctx, cluster, pillars)
    flagged, reasons = _flag_risk(ctx)

    result = PropertyScore(
        context=ctx,
        pillars=pillars,
        quality_score=quality,
        priority_score=priority,
        tier="FLAG" if flagged else tier,
        leaks=leaks,
        leak_summary=leak_summary,
        flag_risk=flagged,
        flag_reasons=reasons,
        coverage=coverage,
        tier_rationale=(
            "FLAG-RISK: surfaced as a warning, not a standard priority target — " + "; ".join(reasons)
            if flagged else rationale
        ),
    )
    result.coverage["priority_working"] = (
        f"priority {priority:.0f} = {gap_weight:.0%} × gap-from-potential {gap:.0f} "
        f"+ {volume_weight:.0%} × volume index {volume:.0f} "
        f"(quality {quality:.0f}, {ctx.review_count or 0} reviews)"
    )
    result.top_finding = _top_finding(result)
    return result


def score_cluster(contexts: list[PropertyContext], label: str = "") -> tuple[list[PropertyScore], ClusterStats]:
    """Two passes: build the local medians, then score every property against them."""
    cluster = ClusterStats.build([ctx.observation() for ctx in contexts], label=label)
    scores = [score_property(ctx, cluster) for ctx in contexts]
    # Feed quality scores back so the cluster summary can report the local benchmark.
    cluster.values["quality_score"] = [s.quality_score for s in scores]
    return scores, cluster
