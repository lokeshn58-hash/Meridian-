"""The four PCCP pillars.

Pictures 20% · Content 20% · Communication 25% · Pricing & Positioning 35%
(weights are config, not code — see scoring.weights).

Each pillar returns checkpoints scored out of a local maximum. Checkpoints that
cannot be assessed with the data we legitimately have (typically the OTA-fed
pricing checks when no listing URL has been captured) are marked
`not_assessed` and drop out of both numerator and denominator, so a missing
data source lowers *coverage*, never the score.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ... import config
from .cluster import ClusterStats
from .types import (
    CONF_HIGH,
    CONF_LOW,
    CONF_MEDIUM,
    SOURCE_CLUSTER,
    SOURCE_GOOGLE,
    SOURCE_OTA,
    Checkpoint,
    Pillar,
)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def fmt(value: Any, suffix: str = "", digits: int = 1) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return ("yes" if value else "no") + suffix
    if isinstance(value, (int, float)):
        if float(value).is_integer() and abs(value) < 10000:
            return f"{int(value)}{suffix}"
        return f"{value:,.{digits}f}{suffix}"
    return f"{value}{suffix}"


def gap_str(observed: float | None, median: float | None, suffix: str = "", digits: int = 1) -> str:
    if observed is None or median is None:
        return "—"
    diff = observed - median
    sign = "+" if diff >= 0 else "−"
    return f"{sign}{abs(diff):,.{digits}f}{suffix}"


@dataclass
class PropertyContext:
    """Everything the pillars need about one property, already extracted."""

    name: str
    rating: float | None = None
    review_count: int | None = None
    photo_count: int = 0
    photo_widths: list[int] = field(default_factory=list)
    hero_analysis: dict[str, Any] | None = None
    price_level: int | None = None
    description: str | None = None
    website: str | None = None
    phone: str | None = None
    opening_hours: list[str] | None = None
    types: list[str] = field(default_factory=list)
    booking_links: list[str] = field(default_factory=list)
    reviews: list[dict[str, Any]] = field(default_factory=list)

    # derived text signals
    complaints: dict[str, Any] = field(default_factory=dict)
    responses: dict[str, Any] = field(default_factory=dict)
    amenities: dict[str, bool] = field(default_factory=dict)
    richness: dict[str, Any] = field(default_factory=dict)
    velocity: dict[str, Any] = field(default_factory=dict)
    fraud: dict[str, Any] = field(default_factory=dict)

    # optional modules
    ota: dict[str, Any] | None = None
    meta: dict[str, Any] | None = None

    @property
    def amenity_count(self) -> int:
        return sum(1 for present in self.amenities.values() if present)

    @property
    def platform_count(self) -> int:
        hosts = set()
        for url in self.booking_links:
            host = url.split("/")[2].lower() if "://" in url else url.lower()
            hosts.add(host[4:] if host.startswith("www.") else host)
        if self.ota and self.ota.get("domain"):
            hosts.add(self.ota["domain"])
        return len(hosts)

    def observation(self) -> dict[str, Any]:
        """The numbers this property contributes to the cluster medians."""
        obs: dict[str, Any] = {
            "rating": self.rating,
            "review_count": self.review_count,
            "photo_count": self.photo_count,
            "price_level": self.price_level,
            "amenity_count": self.amenity_count,
            "description_chars": self.richness.get("description_chars"),
            "platform_count": self.platform_count,
        }
        if self.responses.get("rate") is not None:
            obs["response_rate"] = self.responses["rate"]
        if self.complaints.get("density") is not None:
            obs["complaint_density"] = self.complaints["density"]
        if self.ota and self.ota.get("weekday_rate"):
            obs["adr"] = self.ota["weekday_rate"]
        return {k: v for k, v in obs.items() if v is not None}


# --------------------------------------------------------------------------
# Pillar 1 — Pictures
# --------------------------------------------------------------------------


def pictures(ctx: PropertyContext, cluster: ClusterStats) -> Pillar:
    cfg = config.get("pictures", {})
    weights = config.get("scoring.weights", {})
    pillar = Pillar("pictures", "Pictures", float(weights.get("pictures", 0.20)))

    median_photos = cluster.median("photo_count")
    if median_photos is None or median_photos <= 0:
        median_photos = float(cfg.get("min_expected_photos", 12))
        median_source = "starter benchmark (cluster had no photo data)"
    else:
        median_source = f"median of {cluster.count('photo_count')} properties in this cluster"
    ratio = ctx.photo_count / median_photos if median_photos else 0.0
    pillar.checkpoints.append(
        Checkpoint(
            key="photo_count",
            label="Photo count vs local cluster",
            observed=ctx.photo_count,
            observed_display=fmt(ctx.photo_count, " photos"),
            cluster_median=median_photos,
            cluster_display=fmt(median_photos, " photos"),
            gap=ctx.photo_count - median_photos,
            gap_display=gap_str(ctx.photo_count, median_photos, " photos", 0),
            points=round(50 * clamp(ratio / 1.2), 1),
            max_points=50,
            confidence=CONF_HIGH,
            source=SOURCE_GOOGLE,
            note=median_source,
            evidence=[f"Google Places returned {ctx.photo_count} photos for this listing"],
        )
    )

    if ctx.hero_analysis:
        issues = ctx.hero_analysis.get("issues", [])
        pillar.checkpoints.append(
            Checkpoint(
                key="hero_image",
                label="Hero image quality",
                observed=ctx.hero_analysis,
                observed_display=(
                    f"{ctx.hero_analysis.get('width')}×{ctx.hero_analysis.get('height')}, "
                    f"brightness {ctx.hero_analysis.get('brightness')}"
                ),
                cluster_display=f"≥{cfg.get('hero_min_width', 1200)}px, brightness 60–205",
                gap_display="pass" if not issues else "; ".join(issues),
                points=round(max(0.0, 25 - 9 * len(issues)), 1),
                max_points=25,
                confidence=CONF_HIGH,
                source=SOURCE_GOOGLE,
                evidence=issues or ["hero image passed resolution, brightness and contrast checks"],
            )
        )
    elif ctx.photo_widths:
        widest = max(ctx.photo_widths)
        min_width = int(cfg.get("hero_min_width", 1200))
        pillar.checkpoints.append(
            Checkpoint(
                key="hero_image",
                label="Hero image quality (resolution only)",
                observed=widest,
                observed_display=f"{widest}px widest photo",
                cluster_display=f"≥{min_width}px",
                gap=widest - min_width,
                gap_display=gap_str(widest, min_width, "px", 0),
                points=25.0 if widest >= min_width else round(25 * clamp(widest / min_width), 1),
                max_points=25,
                confidence=CONF_MEDIUM,
                source=SOURCE_GOOGLE,
                note="brightness/contrast not analysed (image bytes not fetched on this run)",
                evidence=[f"photo metadata reports a widest edge of {widest}px"],
            )
        )
    else:
        pillar.checkpoints.append(
            Checkpoint.not_assessed(
                "hero_image", "Hero image quality", 25,
                "no photo metadata returned for this listing", SOURCE_GOOGLE,
            )
        )

    categories = list(cfg.get("coverage_categories", []))
    per_category = 3
    expected = max(1, len(categories) * per_category)
    coverage_ratio = clamp(ctx.photo_count / expected)
    pillar.checkpoints.append(
        Checkpoint(
            key="coverage",
            label="Photo coverage across room / bathroom / common / exterior / food",
            observed=round(coverage_ratio, 2),
            observed_display=f"{coverage_ratio:.0%} inferred coverage ({ctx.photo_count} photos)",
            cluster_display=f"{expected}+ photos for full coverage",
            gap=ctx.photo_count - expected,
            gap_display=gap_str(ctx.photo_count, expected, " photos", 0),
            points=round(25 * coverage_ratio, 1),
            max_points=25,
            confidence=CONF_LOW,
            source=SOURCE_GOOGLE,
            note=(
                "inferred from photo volume — Google does not label photo subjects. "
                "Confirm room/bathroom/common-area/exterior coverage manually before "
                "quoting this line to the owner."
            ),
            evidence=[f"{ctx.photo_count} photos against an expected {expected} for full coverage"],
        )
    )
    return pillar


# --------------------------------------------------------------------------
# Pillar 2 — Content
# --------------------------------------------------------------------------


def content(ctx: PropertyContext, cluster: ClusterStats) -> Pillar:
    weights = config.get("scoring.weights", {})
    pillar = Pillar("content", "Content", float(weights.get("content", 0.20)))

    chars = int(ctx.richness.get("description_chars") or 0)
    hits = int(ctx.richness.get("keyword_hits") or 0)
    median_chars = cluster.median("description_chars")
    target_chars = max(200.0, median_chars or 0.0)
    points = 25 * clamp(chars / target_chars) + 15 * clamp(hits / 8)
    pillar.checkpoints.append(
        Checkpoint(
            key="description",
            label="Listing description richness",
            observed=chars,
            observed_display=f"{chars} chars, {hits} relevant keywords",
            cluster_median=median_chars,
            cluster_display=fmt(median_chars, " chars", 0),
            gap=chars - (median_chars or 0),
            gap_display=gap_str(chars, median_chars, " chars", 0),
            points=round(points, 1),
            max_points=40,
            confidence=CONF_HIGH if chars else CONF_MEDIUM,
            source=SOURCE_GOOGLE,
            note="" if chars else "no editorial description exposed on the Google listing",
            evidence=(
                [f"keywords present: {', '.join(ctx.richness.get('keywords_found', [])[:8])}"]
                if hits else ["no descriptive text found on the Google listing"]
            ),
        )
    )

    present = [k for k, v in ctx.amenities.items() if v]
    missing = [k for k, v in ctx.amenities.items() if not v]
    median_amenities = cluster.median("amenity_count") or 4.0
    pillar.checkpoints.append(
        Checkpoint(
            key="amenities",
            label="Amenities discoverable in public text",
            observed=len(present),
            observed_display=f"{len(present)} of {len(ctx.amenities)} tracked amenities",
            cluster_median=median_amenities,
            cluster_display=fmt(median_amenities, " amenities"),
            gap=len(present) - median_amenities,
            gap_display=gap_str(len(present), median_amenities, "", 1),
            points=round(40 * clamp(len(present) / max(median_amenities, 4.0)), 1),
            max_points=40,
            confidence=CONF_MEDIUM,
            source=SOURCE_GOOGLE,
            note="detected from listing description and review text, not from an owner-supplied list",
            evidence=[
                f"found: {', '.join(present) if present else 'none'}",
                f"not found: {', '.join(missing) if missing else 'none'}",
            ],
        )
    )

    signals = {
        "opening hours published": bool(ctx.opening_hours),
        "website listed": bool(ctx.website),
        "phone listed": bool(ctx.phone),
    }
    earned = 8 * signals["opening hours published"] + 7 * signals["website listed"] + 5 * signals["phone listed"]
    pillar.checkpoints.append(
        Checkpoint(
            key="policy_clarity",
            label="Policy & contact clarity",
            observed=sum(signals.values()),
            observed_display=f"{sum(signals.values())} of 3 basics published",
            cluster_display="3 of 3",
            gap=sum(signals.values()) - 3,
            gap_display=gap_str(sum(signals.values()), 3, "", 0),
            points=float(earned),
            max_points=20,
            confidence=CONF_HIGH,
            source=SOURCE_GOOGLE,
            evidence=[f"{name}: {'yes' if ok else 'no'}" for name, ok in signals.items()],
        )
    )
    return pillar


# --------------------------------------------------------------------------
# Pillar 3 — Communication
# --------------------------------------------------------------------------


def communication(ctx: PropertyContext, cluster: ClusterStats) -> Pillar:
    weights = config.get("scoring.weights", {})
    pillar = Pillar("communication", "Communication", float(weights.get("communication", 0.25)))

    median_rating = cluster.median("rating")
    if ctx.rating is None:
        pillar.checkpoints.append(
            Checkpoint.not_assessed("rating_gap", "Review score vs cluster", 35, "no rating published")
        )
    else:
        base = median_rating if median_rating is not None else 4.0
        diff = ctx.rating - base
        pillar.checkpoints.append(
            Checkpoint(
                key="rating_gap",
                label="Review score vs cluster median",
                observed=ctx.rating,
                observed_display=f"{ctx.rating:.1f}★",
                cluster_median=base,
                cluster_display=f"{base:.1f}★",
                gap=round(diff, 2),
                gap_display=gap_str(ctx.rating, base, "★", 2),
                points=round(35 * clamp((diff + 0.8) / 1.2), 1),
                max_points=35,
                confidence=CONF_HIGH,
                source=SOURCE_GOOGLE,
                note=f"cluster median across {cluster.count('rating')} properties in this run",
                evidence=[f"{ctx.rating:.1f}★ from {ctx.review_count or 0} Google reviews"],
            )
        )

    rate = ctx.responses.get("rate")
    if rate is None:
        pillar.checkpoints.append(
            Checkpoint.not_assessed(
                "response_rate", "Owner response rate on reviews", 30,
                ctx.responses.get("method", "no review text available to scan"),
            )
        )
    else:
        median_rate = cluster.median("response_rate")
        confidence = {"medium": CONF_MEDIUM, "low": CONF_LOW}.get(
            ctx.responses.get("confidence", "low"), CONF_LOW
        )
        pillar.checkpoints.append(
            Checkpoint(
                key="response_rate",
                label="Owner response rate on visible reviews",
                observed=rate,
                observed_display=f"{rate:.0%} of {ctx.responses.get('scanned', 0)} snippets",
                cluster_median=median_rate,
                cluster_display=f"{median_rate:.0%}" if median_rate is not None else "—",
                gap=(rate - median_rate) if median_rate is not None else None,
                gap_display=(f"{(rate - median_rate) * 100:+.0f} pts" if median_rate is not None else "—"),
                points=round(30 * clamp(rate / 0.6), 1),
                max_points=30,
                confidence=confidence,
                source=SOURCE_GOOGLE,
                note=ctx.responses.get("method", ""),
                evidence=[
                    f"{ctx.responses.get('responded', 0)} of {ctx.responses.get('scanned', 0)} "
                    "review snippets show an owner reply"
                ],
            )
        )

    density = ctx.complaints.get("density")
    if density is None:
        pillar.checkpoints.append(
            Checkpoint.not_assessed("complaints", "Negative complaint themes", 20, "no review text to scan")
        )
    else:
        median_density = cluster.median("complaint_density")
        top = ctx.complaints.get("top_category")
        examples = []
        for category, quotes in (ctx.complaints.get("examples") or {}).items():
            for quote in quotes[:1]:
                examples.append(f"[{category}] “{quote}”")
        pillar.checkpoints.append(
            Checkpoint(
                key="complaints",
                label="Negative complaint density in review text",
                observed=density,
                observed_display=(
                    f"{density:.0%} of {ctx.complaints.get('reviews_scanned', 0)} snippets"
                    + (f", led by {top}" if top else "")
                ),
                cluster_median=median_density,
                cluster_display=f"{median_density:.0%}" if median_density is not None else "—",
                gap=(density - median_density) if median_density is not None else None,
                gap_display=(
                    f"{(density - median_density) * 100:+.0f} pts" if median_density is not None else "—"
                ),
                points=round(20 * clamp(1 - density / 0.8), 1),
                max_points=20,
                confidence=CONF_MEDIUM,
                source=SOURCE_GOOGLE,
                note="scanned against the editable complaint-keyword list (English + Tamil)",
                evidence=examples[:4] or ["no complaint keywords matched in the available snippets"],
            )
        )

    newest = ctx.velocity.get("newest_days")
    if newest is None:
        pillar.checkpoints.append(
            Checkpoint.not_assessed("velocity", "Review velocity", 15, "no dated reviews available")
        )
    else:
        points = 15 if newest <= 14 else 12 if newest <= 30 else 8 if newest <= 60 else 4 if newest <= 90 else 0
        pillar.checkpoints.append(
            Checkpoint(
                key="velocity",
                label="Review velocity / recency",
                observed=newest,
                observed_display=f"newest review {newest} days ago",
                cluster_display="active = within 30 days",
                gap=newest - 30,
                gap_display=gap_str(newest, 30, " days", 0),
                points=float(points),
                max_points=15,
                confidence=CONF_MEDIUM,
                source=SOURCE_GOOGLE,
                note="based on the review snippets Google exposes, not the full review history",
                evidence=[
                    f"{ctx.velocity.get('sample', 0)} dated snippets spanning "
                    f"{ctx.velocity.get('span_days', 0)} days"
                    + (f" · ~{ctx.velocity['per_month']} reviews/month" if ctx.velocity.get("per_month") else "")
                ],
            )
        )
    return pillar


# --------------------------------------------------------------------------
# Pillar 4 — Pricing & Positioning
# --------------------------------------------------------------------------


def pricing(ctx: PropertyContext, cluster: ClusterStats) -> Pillar:
    weights = config.get("scoring.weights", {})
    pillar = Pillar("pricing", "Pricing & Positioning", float(weights.get("pricing", 0.35)))
    ota = ctx.ota or {}
    symbol = config.get("report.currency_symbol", "₹")

    weekday = ota.get("weekday_rate")
    weekend = ota.get("weekend_rate")
    if weekday and weekend:
        uplift = (weekend - weekday) / weekday
        pillar.checkpoints.append(
            Checkpoint(
                key="rate_variance",
                label="Weekday vs weekend rate variance",
                observed=round(uplift, 3),
                observed_display=f"{uplift:+.0%} ({symbol}{weekday:,.0f} → {symbol}{weekend:,.0f})",
                cluster_display="healthy corridor uplift ≥ 20%",
                gap=uplift - 0.20,
                gap_display=f"{(uplift - 0.20) * 100:+.0f} pts",
                points=round(30 * clamp(uplift / 0.20), 1),
                max_points=30,
                confidence=CONF_HIGH,
                source=SOURCE_OTA,
                note="captured from the operator-supplied listing URL" if uplift > 0.02 else
                     "flat pricing — weekend demand is not being priced",
                evidence=[f"captured from {ota.get('url', 'the pasted listing')}"],
            )
        )
    else:
        pillar.checkpoints.append(
            Checkpoint.not_assessed(
                "rate_variance", "Weekday vs weekend rate variance", 30,
                "no OTA rate captured — paste a listing URL in OTA capture to assess this",
                SOURCE_OTA,
            )
        )

    median_adr = cluster.median("adr") if cluster.has("adr", 3) else None
    if weekday and median_adr:
        index = weekday / median_adr
        rating_edge = (ctx.rating or 0) - (cluster.median("rating") or 0)
        # Priced below the cluster while rated at or above it = money left on
        # the table; priced above while rated below = conversion risk.
        if index >= 1.0:
            points = 30 if rating_edge >= -0.2 else 30 * clamp(1.3 - index)
        else:
            points = 30 * clamp(index) * (0.7 if rating_edge >= 0 else 1.0)
        pillar.checkpoints.append(
            Checkpoint(
                key="positioning",
                label="Rate positioning vs cluster",
                observed=weekday,
                observed_display=f"{symbol}{weekday:,.0f} ({index:.0%} of cluster median)",
                cluster_median=median_adr,
                cluster_display=f"{symbol}{median_adr:,.0f}",
                gap=weekday - median_adr,
                gap_display=f"{symbol}{weekday - median_adr:+,.0f}",
                points=round(points, 1),
                max_points=30,
                confidence=CONF_HIGH,
                source=SOURCE_OTA,
                note=f"rating edge vs cluster {rating_edge:+.1f}★",
                evidence=[f"captured weekday rate {symbol}{weekday:,.0f}"],
            )
        )
    elif ctx.price_level is not None and cluster.has("price_level", 3):
        median_level = cluster.median("price_level")
        rating_edge = (ctx.rating or 0) - (cluster.median("rating") or 0)
        index = ctx.price_level / median_level if median_level else 1.0
        points = 22 * clamp(index, 0, 1.2) if rating_edge >= 0 else 22 * clamp(index)
        pillar.checkpoints.append(
            Checkpoint(
                key="positioning",
                label="Price-band positioning vs cluster (Google price level)",
                observed=ctx.price_level,
                observed_display=f"price level {ctx.price_level}/4",
                cluster_median=median_level,
                cluster_display=f"level {median_level:.1f}/4",
                gap=ctx.price_level - median_level,
                gap_display=gap_str(ctx.price_level, median_level, " levels", 1),
                points=round(points, 1),
                max_points=30,
                confidence=CONF_LOW,
                source=SOURCE_GOOGLE,
                note=(
                    "Google's coarse 1–4 price band, not an actual rate. Capture an OTA "
                    "listing URL to replace this with a measured rate comparison."
                ),
                evidence=[f"Google price level {ctx.price_level} vs cluster median {median_level:.1f}"],
            )
        )
    else:
        pillar.checkpoints.append(
            Checkpoint.not_assessed(
                "positioning", "Rate positioning vs cluster", 30,
                "no rate or price-band data available for this property",
            )
        )

    platform_count = ctx.platform_count
    median_platforms = cluster.median("platform_count")
    if cluster.has("platform_count", 3) and (cluster.mean("platform_count") or 0) > 0:
        target = max(1.0, median_platforms or 1.0)
        pillar.checkpoints.append(
            Checkpoint(
                key="channels",
                label="Booking channel coverage",
                observed=platform_count,
                observed_display=f"{platform_count} channel(s) visible",
                cluster_median=median_platforms,
                cluster_display=fmt(median_platforms, " channels"),
                gap=platform_count - (median_platforms or 0),
                gap_display=gap_str(platform_count, median_platforms, " channels", 1),
                points=round(25 * clamp(platform_count / target), 1),
                max_points=25,
                confidence=CONF_MEDIUM,
                source=SOURCE_CLUSTER,
                note=(
                    "counted only from booking links Google itself exposes on the Place "
                    "record plus any listing the operator captured — OTA sites are never "
                    "crawled to build this"
                ),
                evidence=ctx.booking_links[:4] or ["no booking partner links exposed by Google"],
            )
        )
    else:
        pillar.checkpoints.append(
            Checkpoint.not_assessed(
                "channels", "Booking channel coverage", 25,
                "Google exposed no booking links for this cluster; capture listing URLs to assess",
                SOURCE_CLUSTER,
            )
        )

    festival = ota.get("festival_rate")
    base_rate = weekday or ota.get("base_rate")
    if festival and base_rate:
        uplift_low = float(config.get("benchmarks.festival_uplift_pct.low", 0.15))
        actual = (festival - base_rate) / base_rate
        pillar.checkpoints.append(
            Checkpoint(
                key="seasonal",
                label="Festival / peak-date pricing",
                observed=round(actual, 3),
                observed_display=f"{actual:+.0%} on the captured peak date",
                cluster_display=f"≥{uplift_low:.0%} expected on demand-calendar peaks",
                gap=actual - uplift_low,
                gap_display=f"{(actual - uplift_low) * 100:+.0f} pts",
                points=round(15 * clamp(actual / uplift_low), 1),
                max_points=15,
                confidence=CONF_HIGH,
                source=SOURCE_OTA,
                note=ota.get("festival_note", ""),
                evidence=[f"peak-date rate {symbol}{festival:,.0f} vs base {symbol}{base_rate:,.0f}"],
            )
        )
    else:
        pillar.checkpoints.append(
            Checkpoint.not_assessed(
                "seasonal", "Festival / peak-date pricing", 15,
                "no peak-date rate captured — add one from the demand calendar in OTA capture",
                SOURCE_OTA,
            )
        )
    return pillar


ALL_PILLARS = (pictures, content, communication, pricing)
