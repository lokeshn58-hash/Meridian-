"""Config validation, plus a source-level guard against a future OTA crawler."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app import config
from app.settings_env import BACKEND_ROOT


def test_defaults_are_valid():
    config.validate(config.load_defaults())


def test_weights_must_total_one():
    with pytest.raises(config.ConfigError, match="sum to 1.0"):
        config.save_overrides({"scoring": {"weights": {
            "pictures": 0.5, "content": 0.5, "communication": 0.5, "pricing": 0.5}}})


def test_tier_thresholds_must_descend():
    with pytest.raises(config.ConfigError, match="A > B > C"):
        config.save_overrides({"scoring": {"tier_thresholds": {"A": 30, "B": 50, "C": 70}}})


def test_calendar_entries_are_validated():
    with pytest.raises(config.ConfigError, match="ends before it starts"):
        config.save_overrides({"demand_calendar": [
            {"name": "Bad", "start": "2026-05-10", "end": "2026-05-01"}]})


def test_overrides_merge_and_reset():
    config.save_overrides({"exclusions": {"extra_keywords": ["dormitory"]}})
    assert "dormitory" in config.get("exclusions.extra_keywords")
    # untouched sections keep their defaults
    assert config.get("scoring.weights.pricing") == 0.35
    config.reset_overrides()
    assert config.get("exclusions.extra_keywords") == []


def test_starter_demand_calendar_ships_with_tamil_nadu_dates():
    names = " ".join(entry["name"].lower() for entry in config.get("demand_calendar"))
    for expected in ("pongal", "deepavali", "tamil new year", "karthigai"):
        assert expected in names


def test_complaint_keywords_include_tamil():
    blob = " ".join(
        term for terms in config.get("complaint_keywords").values() for term in terms
    )
    assert re.search(r"[஀-௿]", blob), "Tamil script keywords must ship by default"
    assert "sutham illai" in blob, "Tamil transliterations must ship by default"


# --------------------------------------------------------------------------
# Source guard: OTA hostnames may only appear where the compliance story lives.
# If someone adds `httpx.get("https://www.booking.com/...")` to the scoring or
# runner code, this test fails before the scraper ever ships.
# --------------------------------------------------------------------------

OTA_HOSTS = ["booking.com", "agoda.com", "makemytrip.com", "airbnb.com", "goibibo.com"]
ALLOWED = {
    Path("app/services/ota.py"),           # the manual-capture module itself
    Path("app/services/ota_datasets.py"),  # licensed-dataset seam
    Path("app/guardrails.py"),             # the blocker
    Path("app/data/default_config.json"),  # the domain list
    Path("app/api/ota.py"),                # the single human-initiated route
}


def test_no_ota_hostnames_outside_the_compliance_modules():
    offenders = []
    for path in sorted(BACKEND_ROOT.glob("app/**/*.py")) + sorted(BACKEND_ROOT.glob("app/**/*.json")):
        relative = path.relative_to(BACKEND_ROOT)
        if relative in ALLOWED or "fixtures" in relative.parts:
            continue
        text = path.read_text(encoding="utf-8").lower()
        for host in OTA_HOSTS:
            if host in text:
                offenders.append(f"{relative} mentions {host}")
    assert not offenders, (
        "OTA hostnames appeared outside the manual-capture path — bulk OTA scraping is "
        f"prohibited by design: {offenders}"
    )


def test_the_runner_never_imports_the_ota_fetcher():
    """The pipeline may read stored listings, but must not be able to fetch."""
    source = (BACKEND_ROOT / "app" / "services" / "runner.py").read_text(encoding="utf-8")
    assert "fetch_listing" not in source
    assert "mint_human_request" not in source
    assert "guardrails.automated_run()" in source, (
        "the pipeline must run inside the automated-run context that blocks OTA fetches"
    )
