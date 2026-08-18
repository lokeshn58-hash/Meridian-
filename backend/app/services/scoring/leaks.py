"""Revenue-leak quantification (report page 3, "the money page").

Rules enforced here:
  * every figure is labelled MEASURED or MODELED (guardrail #4);
  * MODELED figures must declare which inputs are assumed;
  * reports quote the LOW end of every range;
  * the sum of leaks is capped at a share of modelled room revenue so a
    stack of individually-plausible estimates can never add up to a
    number the operator cannot defend in a meeting.
"""

from __future__ import annotations

from typing import Any

from ... import config
from ...guardrails import BASIS_MEASURED, BASIS_MODELED
from .cluster import ClusterStats
from .pillars import PropertyContext
from .types import CONF_HIGH, CONF_LOW, CONF_MEDIUM, Leak

TOTAL_CAP_SHARE = 0.25  # leaks may not exceed 25% of modelled monthly room revenue


def economics(ctx: PropertyContext, cluster: ClusterStats) -> dict[str, Any]:
    """Room count / ADR / occupancy basis, flagging what is observed vs assumed."""
    bench = config.get("benchmarks", {})
    level_key = str(ctx.price_level if ctx.price_level is not None else 2)
    rooms = float(bench.get("room_count_by_price_level", {}).get(level_key, bench.get("default_room_count", 20)))
    occupancy = float(bench.get("assumed_occupancy", 0.55))

    ota = ctx.ota or {}
    observed: list[str] = []
    assumed: list[str] = [
        f"room count ≈ {rooms:.0f} (benchmark for Google price level {level_key})",
        f"occupancy ≈ {occupancy:.0%} (benchmark)",
    ]
    if ota.get("room_count"):
        rooms = float(ota["room_count"])
        assumed = [a for a in assumed if not a.startswith("room count")]
        observed.append(f"room count {rooms:.0f} (operator-supplied)")

    if ota.get("weekday_rate"):
        adr = float(ota["weekday_rate"])
        observed.append(f"ADR ₹{adr:,.0f} (captured from the pasted listing)")
    else:
        adr = float(bench.get("adr_by_price_level", {}).get(level_key, bench.get("default_adr_inr", 2800)))
        assumed.append(f"ADR ≈ ₹{adr:,.0f} (benchmark for price level {level_key})")

    return {
        "rooms": rooms,
        "adr": adr,
        "occupancy": occupancy,
        "room_nights_per_month": rooms * 30 * occupancy,
        "monthly_room_revenue": rooms * 30 * occupancy * adr,
        "observed_inputs": observed,
        "assumed_inputs": assumed,
    }


def _band(key: str, default_low: float, default_high: float) -> tuple[float, float]:
    node = config.get(f"benchmarks.{key}", {}) or {}
    return float(node.get("low", default_low)), float(node.get("high", default_high))


def build_leaks(ctx: PropertyContext, cluster: ClusterStats, pillars: dict[str, Any]) -> tuple[list[Leak], dict[str, Any]]:
    econ = economics(ctx, cluster)
    room_nights = econ["room_nights_per_month"]
    adr = econ["adr"]
    revenue = econ["monthly_room_revenue"]
    base_observed = econ["observed_inputs"]
    base_assumed = econ["assumed_inputs"]
    ota = ctx.ota or {}
    leaks: list[Leak] = []

    # 1 — flat weekday/weekend pricing (needs captured rates) ----------------
    weekday, weekend = ota.get("weekday_rate"), ota.get("weekend_rate")
    if weekday and weekend:
        actual_uplift = (weekend - weekday) / weekday
        low_target, high_target = _band("flat_pricing_weekend_uplift_pct", 0.08, 0.22)
        if actual_uplift < low_target:
            weekend_nights = float(config.get("benchmarks.weekend_nights_per_month", 8))
            nights = weekend_nights * econ["rooms"] * econ["occupancy"]
            low = (low_target - actual_uplift) * weekday * nights
            high = (high_target - actual_uplift) * weekday * nights
            leaks.append(
                Leak(
                    key="flat_weekend_pricing",
                    title="Weekend demand is not priced",
                    basis=BASIS_MODELED,
                    monthly_low=low,
                    monthly_high=high,
                    rationale=(
                        f"Captured weekday rate ₹{weekday:,.0f} and weekend rate ₹{weekend:,.0f} "
                        f"— an uplift of {actual_uplift:+.0%} against a corridor norm of "
                        f"{low_target:.0%}–{high_target:.0%}. Applied to ~{nights:.0f} sold "
                        "weekend room-nights a month."
                    ),
                    inputs={"weekday_rate": weekday, "weekend_rate": weekend, "uplift": actual_uplift},
                    observed_inputs=[f"weekday ₹{weekday:,.0f} and weekend ₹{weekend:,.0f} from the captured listing"],
                    assumed_inputs=[a for a in base_assumed if "room count" in a or "occupancy" in a]
                    + [f"corridor weekend uplift norm {low_target:.0%}–{high_target:.0%} (benchmark)"],
                    evidence=[f"listing: {ota.get('url', 'operator-captured URL')}"],
                    confidence=CONF_HIGH,
                    fix="Set a weekend rate rule: +15% Fri/Sat, reviewed weekly against pickup.",
                )
            )

    # 2 — priced below the cluster while rated with it ------------------------
    median_adr = cluster.median("adr") if cluster.has("adr", 3) else None
    median_rating = cluster.median("rating")
    if weekday and median_adr and median_rating is not None and ctx.rating is not None:
        floor = median_adr * 0.92
        if weekday < floor and ctx.rating >= median_rating - 0.1:
            gap_per_night = floor - weekday
            leaks.append(
                Leak(
                    key="rate_below_cluster",
                    title="Rate sits below the local cluster despite comparable ratings",
                    basis=BASIS_MODELED,
                    monthly_low=0.5 * gap_per_night * room_nights,
                    monthly_high=gap_per_night * room_nights,
                    rationale=(
                        f"Captured rate ₹{weekday:,.0f} vs cluster median ₹{median_adr:,.0f} "
                        f"({weekday / median_adr:.0%}), while rated {ctx.rating:.1f}★ against a "
                        f"cluster median of {median_rating:.1f}★. Low end assumes only half the "
                        "gap is recoverable."
                    ),
                    inputs={"weekday_rate": weekday, "cluster_median_adr": median_adr},
                    observed_inputs=[f"captured rate ₹{weekday:,.0f}", f"cluster median rate ₹{median_adr:,.0f}"],
                    assumed_inputs=base_assumed + ["half the gap treated as recoverable (conservative)"],
                    confidence=CONF_MEDIUM,
                    fix="Move base rate to within 8% of the cluster median and hold for two weeks.",
                )
            )

    # 3 — rating gap suppressing achievable rate ------------------------------
    if ctx.rating is not None and median_rating is not None and ctx.rating < median_rating - 0.05:
        deficit = median_rating - ctx.rating
        low_e, high_e = _band("rating_gap_adr_elasticity_per_point", 0.04, 0.11)
        leaks.append(
            Leak(
                key="rating_gap",
                title="Rating gap suppresses achievable rate",
                basis=BASIS_MODELED,
                monthly_low=deficit * low_e * adr * room_nights,
                monthly_high=deficit * high_e * adr * room_nights,
                rationale=(
                    f"Rated {ctx.rating:.1f}★ against a cluster median of {median_rating:.1f}★ "
                    f"(gap {deficit:.1f}★). Industry elasticity of {low_e:.0%}–{high_e:.0%} of ADR "
                    "per rating point applied to modelled monthly room-nights."
                ),
                inputs={"rating": ctx.rating, "cluster_median_rating": median_rating, "gap": deficit},
                observed_inputs=[f"{ctx.rating:.1f}★ vs cluster {median_rating:.1f}★"] + base_observed,
                assumed_inputs=base_assumed + [f"rate elasticity {low_e:.0%}–{high_e:.0%} per rating point (benchmark)"],
                evidence=[
                    f"top complaint theme: {ctx.complaints.get('top_category')}"
                ] if ctx.complaints.get("top_category") else [],
                confidence=CONF_MEDIUM,
                fix="Fix the top complaint theme, then ask 20 recent satisfied guests for a review.",
            )
        )

    # 4 — unanswered reviews ---------------------------------------------------
    rate = ctx.responses.get("rate")
    if rate is not None and rate < 0.4:
        low_c, high_c = _band("unanswered_review_conversion_pct", 0.015, 0.05)
        shortfall = (0.4 - rate) / 0.4
        leaks.append(
            Leak(
                key="unanswered_reviews",
                title="Reviews go unanswered",
                basis=BASIS_MODELED,
                monthly_low=low_c * shortfall * revenue,
                monthly_high=high_c * shortfall * revenue,
                rationale=(
                    f"{rate:.0%} of visible review snippets carry an owner reply against a "
                    "40% working floor. Unanswered negatives depress click-through on the "
                    f"Google listing; {low_c:.1%}–{high_c:.1%} of monthly room revenue applied "
                    "pro-rata to the shortfall."
                ),
                inputs={"response_rate": rate, "scanned": ctx.responses.get("scanned")},
                observed_inputs=[
                    f"{ctx.responses.get('responded', 0)}/{ctx.responses.get('scanned', 0)} snippets answered"
                ],
                assumed_inputs=base_assumed + [f"conversion impact {low_c:.1%}–{high_c:.1%} of room revenue (benchmark)"],
                confidence=CONF_LOW if ctx.responses.get("confidence") == "low" else CONF_MEDIUM,
                fix="Reply to every review from the last 90 days, negatives first, within 7 days.",
            )
        )

    # 5 — photo deficit --------------------------------------------------------
    median_photos = cluster.median("photo_count")
    if median_photos and ctx.photo_count < median_photos * 0.8:
        low_c, high_c = _band("photo_deficit_conversion_pct", 0.02, 0.06)
        shortfall = (median_photos - ctx.photo_count) / median_photos
        leaks.append(
            Leak(
                key="photo_deficit",
                title="Listing photography below the corridor norm",
                basis=BASIS_MODELED,
                monthly_low=low_c * shortfall * revenue,
                monthly_high=high_c * shortfall * revenue,
                rationale=(
                    f"{ctx.photo_count} photos vs a cluster median of {median_photos:.0f} "
                    f"({shortfall:.0%} short). Photo-led browse conversion impact of "
                    f"{low_c:.0%}–{high_c:.0%} of room revenue applied pro-rata."
                ),
                inputs={"photo_count": ctx.photo_count, "cluster_median": median_photos},
                observed_inputs=[f"{ctx.photo_count} photos vs cluster median {median_photos:.0f}"],
                assumed_inputs=base_assumed + [f"photo conversion impact {low_c:.0%}–{high_c:.0%} (benchmark)"],
                confidence=CONF_MEDIUM,
                fix="Shoot 15 photos: 4 room types, bathroom, exterior at golden hour, breakfast, common areas.",
            )
        )

    # 6 — thin content ---------------------------------------------------------
    median_amenities = cluster.median("amenity_count") or 4
    if not ctx.richness.get("has_description") or ctx.amenity_count < median_amenities:
        low_c, high_c = _band("content_gap_conversion_pct", 0.01, 0.035)
        missing = [k for k, v in ctx.amenities.items() if not v]
        leaks.append(
            Leak(
                key="content_gap",
                title="Listing content is thinner than the cluster",
                basis=BASIS_MODELED,
                monthly_low=low_c * revenue,
                monthly_high=high_c * revenue,
                rationale=(
                    f"{'No description published. ' if not ctx.richness.get('has_description') else ''}"
                    f"{ctx.amenity_count} of {len(ctx.amenities)} tracked amenities discoverable "
                    f"vs a cluster median of {median_amenities:.0f}."
                ),
                inputs={"amenity_count": ctx.amenity_count, "cluster_median": median_amenities},
                observed_inputs=[f"amenities found: {ctx.amenity_count}", f"missing: {', '.join(missing[:6]) or 'none'}"],
                assumed_inputs=base_assumed + [f"content conversion impact {low_c:.0%}–{high_c:.0%} (benchmark)"],
                confidence=CONF_LOW,
                fix="Publish a 600-character description naming wifi, parking, breakfast, AC and check-in times.",
            )
        )

    # 7 — channel coverage -----------------------------------------------------
    median_platforms = cluster.median("platform_count")
    if median_platforms and ctx.platform_count < median_platforms:
        low_o, high_o = _band("channel_gap_occupancy_points", 0.02, 0.06)
        deficit = (median_platforms - ctx.platform_count) / max(median_platforms, 1)
        leaks.append(
            Leak(
                key="channel_gap",
                title="Fewer booking channels than the corridor average",
                basis=BASIS_MODELED,
                monthly_low=low_o * deficit * econ["rooms"] * 30 * adr * (1 - float(config.get("benchmarks.ota_commission_pct", 0.18))),
                monthly_high=high_o * deficit * econ["rooms"] * 30 * adr * (1 - float(config.get("benchmarks.ota_commission_pct", 0.18))),
                rationale=(
                    f"{ctx.platform_count} visible booking channel(s) vs a cluster median of "
                    f"{median_platforms:.0f}. Modelled as {low_o:.0%}–{high_o:.0%} of occupancy "
                    "points, net of OTA commission."
                ),
                inputs={"platform_count": ctx.platform_count, "cluster_median": median_platforms},
                observed_inputs=[f"channels visible: {ctx.platform_count}"],
                assumed_inputs=base_assumed + [f"occupancy uplift {low_o:.0%}–{high_o:.0%} per channel gap (benchmark)"],
                confidence=CONF_LOW,
                fix="List on the two channels the cluster leaders use, with rate parity to direct.",
            )
        )

    # 8 — festival / peak underpricing ----------------------------------------
    festival, base_rate = ota.get("festival_rate"), (weekday or ota.get("base_rate"))
    if festival and base_rate:
        low_u, high_u = _band("festival_uplift_pct", 0.15, 0.40)
        actual = (festival - base_rate) / base_rate
        if actual < low_u:
            peak_nights_month = float(config.get("benchmarks.peak_nights_per_year", 18)) / 12.0
            nights = peak_nights_month * econ["rooms"] * min(0.9, econ["occupancy"] + 0.2)
            leaks.append(
                Leak(
                    key="festival_underpricing",
                    title="Peak/festival dates priced like ordinary dates",
                    basis=BASIS_MODELED,
                    monthly_low=(low_u - actual) * base_rate * nights,
                    monthly_high=(high_u - actual) * base_rate * nights,
                    rationale=(
                        f"Captured peak-date rate is {actual:+.0%} over base against a "
                        f"{low_u:.0%}–{high_u:.0%} demand-calendar norm, spread across "
                        f"{config.get('benchmarks.peak_nights_per_year', 18)} peak nights a year."
                    ),
                    inputs={"festival_rate": festival, "base_rate": base_rate, "uplift": actual},
                    observed_inputs=[f"peak-date rate ₹{festival:,.0f} vs base ₹{base_rate:,.0f}"],
                    assumed_inputs=base_assumed + [f"peak uplift norm {low_u:.0%}–{high_u:.0%} (benchmark)"],
                    evidence=[ota.get("festival_note", "")] if ota.get("festival_note") else [],
                    confidence=CONF_HIGH,
                    fix="Load demand-calendar dates into the rate plan with a +20% floor 45 days out.",
                )
            )

    leaks.sort(key=lambda leak: leak.monthly_low, reverse=True)

    total_low = sum(leak.monthly_low for leak in leaks)
    total_high = sum(leak.monthly_high for leak in leaks)
    cap = revenue * TOTAL_CAP_SHARE
    capped = False
    if total_low > cap and total_low > 0:
        factor = cap / total_low
        for leak in leaks:
            leak.monthly_low *= factor
            leak.monthly_high *= factor
        total_low, total_high = cap, total_high * factor
        capped = True

    summary = {
        "monthly_low": round(total_low, 0),
        "monthly_high": round(total_high, 0),
        "measured_low": round(sum(l.monthly_low for l in leaks if l.basis == BASIS_MEASURED), 0),
        "modeled_low": round(sum(l.monthly_low for l in leaks if l.basis == BASIS_MODELED), 0),
        "capped": capped,
        "cap_note": (
            f"Total capped at {TOTAL_CAP_SHARE:.0%} of modelled monthly room revenue "
            f"(₹{revenue:,.0f}) so the headline stays defensible."
            if capped else ""
        ),
        "economics": {
            "rooms": econ["rooms"],
            "adr": econ["adr"],
            "occupancy": econ["occupancy"],
            "monthly_room_revenue": round(revenue, 0),
            "observed_inputs": base_observed,
            "assumed_inputs": base_assumed,
        },
    }
    return leaks, summary
