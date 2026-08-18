"""Test bootstrap.

The environment has to be set before `app.db` is imported, because the engine
is created at import time from the resolved data directory.
"""

from __future__ import annotations

import os
import pathlib
import tempfile

TEST_DATA_DIR = pathlib.Path(tempfile.mkdtemp(prefix="propertyaudit-tests-"))
os.environ["PROPERTYAUDIT_DATA_DIR"] = str(TEST_DATA_DIR)
os.environ["PROPERTYAUDIT_USE_FIXTURES"] = "1"
os.environ["PROPERTYAUDIT_GOOGLE_MAPS_API_KEY"] = ""
os.environ["PROPERTYAUDIT_META_ACCESS_TOKEN"] = ""

import pytest  # noqa: E402

from app import config, guardrails  # noqa: E402
from app.db import init_db  # noqa: E402
from app.services.google_places import FixtureProvider, normalize_place  # noqa: E402
from app.services.scoring import build_context, score_cluster  # noqa: E402

init_db()


@pytest.fixture(autouse=True)
def clean_config():
    """Every test starts from shipped defaults and an empty OTA throttle."""
    config.reset_overrides()
    guardrails.reset_ota_throttle()
    yield
    config.reset_overrides()
    guardrails.reset_ota_throttle()


@pytest.fixture
def fixture_places() -> list[dict]:
    provider = FixtureProvider()
    return [normalize_place(place) for place in provider.places]


@pytest.fixture
def scored_cluster(fixture_places):
    qualifying = [
        place for place in fixture_places
        if not guardrails.exclusion_reason(place["name"], place["types"])
    ]
    contexts = [build_context(place) for place in qualifying]
    scores, cluster = score_cluster(contexts, label="test cluster")
    return {"scores": scores, "cluster": cluster, "by_name": {s.context.name: s for s in scores}}
