"""Scoring engine: evidence, cluster benchmarking, tier direction, leaks."""

from __future__ import annotations

import pytest

from app import config
from app.services.scoring import build_context, score_cluster, score_property
from app.services.scoring.cluster import ClusterStats
from app.services.scoring.types import CONF_NOT_ASSESSED, Leak


def test_every_assessed_checkpoint_shows_its_working(scored_cluster):
    for score in scored_cluster["scores"]:
        for pillar in score.pillars.values():
            for checkpoint in pillar.checkpoints:
                assert "observed" in checkpoint.working
                assert "cluster median" in checkpoint.working
                assert "gap" in checkpoint.working
                if checkpoint.assessed:
                    assert checkpoint.evidence or checkpoint.note, (
                        f"{checkpoint.key} has no evidence backing its score"
                    )


def test_all_four_pillars_present_with_configured_weights(scored_cluster):
    weights = config.get("scoring.weights")
    for score in scored_cluster["scores"]:
        assert set(score.pillars) == {"pictures", "content", "communication", "pricing"}
        for key, pillar in score.pillars.items():
            assert pillar.weight == pytest.approx(weights[key])


def test_strong_property_is_low_priority_and_weak_high_volume_is_tier_a(scored_cluster):
    strong = scored_cluster["by_name"]["Hotel Marina Grand"]      # 4.5★, 2100 reviews, 52 photos
    weak = scored_cluster["by_name"]["Silver Shore Resort"]        # 3.3★, 780 reviews, 7 photos

    assert strong.quality_score > weak.quality_score
    assert strong.priority_score < weak.priority_score
    assert weak.tier == "A", "a struggling property with real volume is an audit priority"
    assert strong.tier in {"C", "D"}, "a well-run property is an upsell, not an audit target"


def test_low_review_count_is_forced_to_tier_d(scored_cluster):
    tiny = scored_cluster["by_name"]["Tiny Stay Rooms"]  # 4.6★ but only 5 reviews
    assert tiny.tier == "D"
    assert "low-signal" in tiny.tier_rationale


def test_flag_risk_surfaces_as_a_warning_not_a_target(scored_cluster):
    flagged = scored_cluster["by_name"]["Kovalam Beach Retreat"]
    assert flagged.flag_risk is True
    assert flagged.tier == "FLAG"
    assert any("fraud" in reason or "reviews at" in reason for reason in flagged.flag_reasons)


def test_priority_working_is_explainable(scored_cluster):
    working = scored_cluster["by_name"]["Silver Shore Resort"].coverage["priority_working"]
    assert "gap-from-potential" in working and "volume index" in working


def test_cluster_medians_are_local_not_hardcoded(scored_cluster):
    cluster: ClusterStats = scored_cluster["cluster"]
    assert cluster.size >= 10
    assert cluster.median("rating") is not None
    assert cluster.median("photo_count") is not None
    # The photo checkpoint must benchmark against that local median.
    score = scored_cluster["by_name"]["Silver Shore Resort"]
    checkpoint = next(c for c in score.pillars["pictures"].checkpoints if c.key == "photo_count")
    assert checkpoint.cluster_median == cluster.median("photo_count")


def test_pricing_checks_degrade_to_not_assessed_without_ota_data(scored_cluster):
    pricing = scored_cluster["by_name"]["Silver Shore Resort"].pillars["pricing"]
    unassessed = {c.key for c in pricing.checkpoints if c.confidence == CONF_NOT_ASSESSED}
    assert {"rate_variance", "seasonal"} <= unassessed
    assert pricing.score > 0, "the pillar still scores on what could be assessed"
    assert pricing.coverage < 1.0, "coverage must record what was missing"


def test_ota_data_activates_the_pricing_checkpoints(fixture_places):
    place = next(p for p in fixture_places if p["name"] == "Silver Shore Resort")
    without = build_context(place)
    with_ota = build_context(
        place,
        ota={
            "url": "https://www.booking.com/hotel/in/x.html",
            "domain": "booking.com",
            "weekday_rate": 2400.0,
            "weekend_rate": 2400.0,
            "festival_rate": 2500.0,
            "amenities": ["wifi", "parking"],
        },
    )
    cluster = ClusterStats.build([without.observation(), with_ota.observation()])
    scored = score_property(with_ota, cluster)
    variance = next(c for c in scored.pillars["pricing"].checkpoints if c.key == "rate_variance")
    assert variance.confidence != CONF_NOT_ASSESSED
    assert variance.points == 0, "flat weekday/weekend pricing scores zero on variance"
    assert any(leak.key == "flat_weekend_pricing" for leak in scored.leaks)


def test_complaint_detection_handles_tamil_transliteration_and_script():
    place = {
        "name": "Test Lodge", "rating": 3.0, "review_count": 120, "photo_count": 5,
        "types": ["lodging"], "photos": [], "booking_links": [],
        "reviews": [
            {"text": "Sutham illai, room was dirty", "rating": 2, "relative_time": "2 days ago"},
            {"text": "சுத்தம் இல்லை", "rating": 1, "relative_time": "3 days ago"},
            {"text": "AC velai seiyala at all", "rating": 2, "relative_time": "4 days ago"},
        ],
    }
    ctx = build_context(place)
    assert ctx.complaints["reviews_with_complaints"] == 3
    assert "cleanliness" in ctx.complaints["by_category"]
    assert "maintenance" in ctx.complaints["by_category"]


def test_owner_response_detection_reports_its_confidence():
    place = {
        "name": "Reply Hotel", "rating": 4.0, "review_count": 90, "photo_count": 10,
        "types": ["hotel"], "photos": [], "booking_links": [],
        "reviews": [
            {"text": "Nice stay\n\nResponse from the owner: Dear Guest, thank you.", "rating": 5,
             "relative_time": "1 day ago"},
            {"text": "It was fine", "rating": 4, "relative_time": "2 days ago"},
        ],
    }
    ctx = build_context(place)
    assert ctx.responses["rate"] == 0.5
    assert ctx.responses["confidence"] in {"medium", "low"}
    assert ctx.responses["method"]


# --- leaks ------------------------------------------------------------------


def test_every_leak_is_labelled_and_conservative(scored_cluster):
    for score in scored_cluster["scores"]:
        for leak in score.leaks:
            assert leak.basis in {"MEASURED", "MODELED"}
            assert leak.monthly_low <= leak.monthly_high
            assert leak.headline == leak.monthly_low, "reports must quote the low end"
            assert leak.rationale
            if leak.basis == "MODELED":
                assert leak.assumed_inputs


def test_modeled_leak_without_assumptions_is_rejected():
    with pytest.raises(ValueError, match="MODELED"):
        Leak(key="x", title="x", basis="MODELED", monthly_low=1, monthly_high=2, rationale="x")


def test_measured_leak_may_not_depend_on_assumptions():
    with pytest.raises(ValueError, match="MEASURED"):
        Leak(key="x", title="x", basis="MEASURED", monthly_low=1, monthly_high=2,
             rationale="x", assumed_inputs=["occupancy 55%"])


def test_leak_total_is_capped_against_modelled_revenue(scored_cluster):
    for score in scored_cluster["scores"]:
        summary = score.leak_summary
        revenue = summary["economics"]["monthly_room_revenue"]
        assert summary["monthly_low"] <= revenue * 0.2501


def test_weights_are_configurable_and_change_the_score(fixture_places):
    place = next(p for p in fixture_places if p["name"] == "Silver Shore Resort")
    cluster = ClusterStats.build([build_context(p).observation() for p in fixture_places])
    before = score_property(build_context(place), cluster).quality_score

    config.save_overrides({"scoring": {"weights": {
        "pictures": 0.10, "content": 0.10, "communication": 0.10, "pricing": 0.70}}})
    after = score_property(build_context(place), cluster).quality_score
    assert before != after
