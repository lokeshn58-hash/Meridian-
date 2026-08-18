"""Discovery: query variants, dedupe by place_id and by coordinate + name."""

from __future__ import annotations

from app import config
from app.services.dedupe import deduplicate, name_similarity, normalize_name
from app.services.google_places import build_query_variants, extract_booking_links, price_level_to_int


def test_query_variants_cover_property_types_and_stay_within_bounds():
    variants = build_query_variants("ECR Chennai")
    assert 8 <= len(variants) <= 12
    assert len(set(variants)) == len(variants)
    joined = " ".join(variants).lower()
    for term in ("hotel", "resort", "guest house", "service apartment"):
        assert term in joined
    assert all("ECR Chennai" in variant for variant in variants)


def test_query_variant_floor_survives_a_trimmed_template_list():
    config.save_overrides({"discovery": {"query_templates": ["hotels in {location}"]}})
    assert len(build_query_variants("Madurai")) >= 8


def test_duplicate_place_ids_collapse_to_the_richest_record():
    records = [
        {"place_id": "abc", "name": "Hotel X", "lat": 12.0, "lng": 80.0, "review_count": 10},
        {"place_id": "abc", "name": "Hotel X", "lat": 12.0, "lng": 80.0, "review_count": 400,
         "website": "https://x.example", "phone": "1", "address": "a", "rating": 4.1},
    ]
    result = deduplicate(records)
    assert len(result.kept) == 1
    assert result.kept[0]["review_count"] == 400
    assert result.merged[0]["reason"] == "duplicate place_id"


def test_near_identical_names_at_the_same_coordinates_merge():
    records = [
        {"place_id": "a", "name": "Sea Breeze Beach Resort", "lat": 12.7834, "lng": 80.2489,
         "review_count": 820},
        {"place_id": "b", "name": "Seabreeze Resort ECR", "lat": 12.78345, "lng": 80.24897,
         "review_count": 190},
    ]
    result = deduplicate(records)
    assert len(result.kept) == 1
    assert result.kept[0]["place_id"] == "a"
    assert "name similarity" in result.merged[0]["reason"]


def test_different_properties_at_the_same_address_are_kept_apart():
    records = [
        {"place_id": "a", "name": "Hotel Marina Grand", "lat": 12.83, "lng": 80.22, "review_count": 900},
        {"place_id": "b", "name": "Coral Reef Guest House", "lat": 12.83, "lng": 80.22, "review_count": 120},
    ]
    assert len(deduplicate(records).kept) == 2


def test_same_name_far_apart_is_not_merged():
    records = [
        {"place_id": "a", "name": "Sunrise Lodge", "lat": 12.80, "lng": 80.24, "review_count": 90},
        {"place_id": "b", "name": "Sunrise Lodge", "lat": 13.20, "lng": 80.29, "review_count": 40},
    ]
    assert len(deduplicate(records).kept) == 2


def test_name_normalisation_and_similarity():
    assert normalize_name("The Coastal Inn, Pvt. Ltd.") == "the coastal inn pvt ltd"
    assert name_similarity("Sea Breeze Beach Resort", "Seabreeze Resort ECR") >= 0.82
    assert name_similarity("Hotel Marina Grand", "Coral Reef Guest House") < 0.5


def test_booking_links_are_read_from_googles_own_payload_only():
    details = {
        "id": "x",
        "websiteUri": "https://hotelx.example.in/",
        "placeUri": "https://www.booking.com/hotel/in/hotel-x.html",
        "misc": "https://www.agoda.com/hotel-x/hotel/chennai-in.html",
    }
    links = extract_booking_links(details)
    assert any("booking.com" in link for link in links)
    assert any("agoda.com" in link for link in links)
    assert not any("hotelx.example.in" in link for link in links)


def test_price_level_enum_maps_to_int():
    assert price_level_to_int("PRICE_LEVEL_MODERATE") == 2
    assert price_level_to_int("PRICE_LEVEL_VERY_EXPENSIVE") == 4
    assert price_level_to_int(None) is None
