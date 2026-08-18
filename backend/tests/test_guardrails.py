"""The guardrails are the product's compliance posture. If these fail, the app
is doing something it promised not to do."""

from __future__ import annotations

import asyncio

import pytest

from app import config, guardrails
from app.services import ota


# --- G1: no automated bulk OTA scraping -----------------------------------


def test_ota_fetch_refused_inside_an_automated_run():
    token = guardrails.mint_human_request("https://www.booking.com/hotel/in/x.html")
    with guardrails.automated_run():
        with pytest.raises(guardrails.OtaScrapingBlocked, match="automated run"):
            guardrails.authorize_ota_fetch("https://www.booking.com/hotel/in/x.html", token)


def test_token_cannot_be_minted_inside_an_automated_run():
    with guardrails.automated_run():
        with pytest.raises(guardrails.OtaScrapingBlocked):
            guardrails.mint_human_request("https://www.agoda.com/x/hotel/y.html")


def test_ota_fetch_without_a_token_is_blocked():
    with pytest.raises(guardrails.OtaScrapingBlocked, match="operator-initiated"):
        guardrails.authorize_ota_fetch("https://www.booking.com/hotel/in/x.html", None)


def test_token_is_single_use():
    url = "https://www.booking.com/hotel/in/single-use.html"
    token = guardrails.mint_human_request(url)
    guardrails.authorize_ota_fetch(url, token)
    with pytest.raises(guardrails.OtaScrapingBlocked, match="already been used"):
        guardrails.authorize_ota_fetch(url, token)


def test_token_is_bound_to_one_url():
    token = guardrails.mint_human_request("https://www.booking.com/hotel/in/a.html")
    with pytest.raises(guardrails.OtaScrapingBlocked, match="different URL"):
        guardrails.authorize_ota_fetch("https://www.booking.com/hotel/in/b.html", token)


def test_hourly_cap_stops_a_loop_dead():
    config.save_overrides({"ota": {"max_manual_fetches_per_hour": 3,
                                   "min_seconds_between_requests_per_domain": 0}})
    for index in range(3):
        url = f"https://www.agoda.com/hotel/{index}.html"
        guardrails.authorize_ota_fetch(url, guardrails.mint_human_request(url))
    url = "https://www.agoda.com/hotel/overflow.html"
    with pytest.raises(guardrails.RateLimitExceeded, match="hourly cap"):
        guardrails.authorize_ota_fetch(url, guardrails.mint_human_request(url))


def test_per_domain_spacing_is_enforced():
    config.save_overrides({"ota": {"min_seconds_between_requests_per_domain": 30}})
    first = "https://www.makemytrip.com/hotels/a.html"
    second = "https://www.makemytrip.com/hotels/b.html"
    assert guardrails.authorize_ota_fetch(first, guardrails.mint_human_request(first)) == 0
    wait = guardrails.authorize_ota_fetch(second, guardrails.mint_human_request(second))
    assert wait >= 29, "second request to the same domain must be made to wait"


def test_fetch_listing_refuses_in_automated_context():
    """The public fetch entry point, not just the authorizer, must refuse."""
    url = "https://www.booking.com/hotel/in/x.html"
    token = guardrails.mint_human_request(url)
    with guardrails.automated_run():
        with pytest.raises(guardrails.OtaScrapingBlocked):
            asyncio.run(ota.fetch_listing(url, token))


# --- G2: villa exclusion ---------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["Palm Grove Villa", "Casa Bonita Holiday Home", "Sunset Vacation Home", "Green Farmhouse"],
)
def test_villa_like_properties_are_excluded_by_default(name):
    assert guardrails.exclusion_reason(name, ["lodging"]) is not None


@pytest.mark.parametrize("name", ["Hotel Marina Grand", "Villager Inn", "Sea Breeze Beach Resort"])
def test_ordinary_hotels_are_not_excluded(name):
    assert guardrails.exclusion_reason(name, ["hotel", "lodging"]) is None


def test_exclusion_can_be_switched_off_but_is_on_by_default():
    assert config.get("exclusions.villa_filter_enabled") is True
    config.save_overrides({"exclusions": {"villa_filter_enabled": False}})
    assert guardrails.exclusion_reason("Palm Grove Villa", ["lodging"]) is None


def test_excluded_place_types_are_honoured():
    assert guardrails.exclusion_reason("Riverside Camp", ["campground"]) is not None


# --- G4: measured / modeled labelling --------------------------------------


def test_unlabelled_money_is_rejected():
    with pytest.raises(guardrails.GuardrailViolation, match="MEASURED or MODELED"):
        guardrails.assert_labelled("guessed", "test leak")
    assert guardrails.assert_labelled("MEASURED", "test leak") == "MEASURED"


# --- G5: rate limiting ------------------------------------------------------


def test_rate_limiter_spaces_requests():
    limiter = guardrails.RateLimiter(requests_per_second=2)
    waits = [limiter.reserve() for _ in range(3)]
    assert waits[0] == 0
    assert waits[1] >= 0.45 and waits[2] >= 0.95
