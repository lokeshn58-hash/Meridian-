"""End-to-end: a run produces evidence, scores, exports and a 4-page PDF."""

from __future__ import annotations

import asyncio
import csv

import pypdfium2 as pdfium
import pytest
from sqlalchemy import select

from app import config
from app.db import session_scope
from app.models import OtaListing, Property, PropertySnapshot, Run, Score
from app.services import runner
from app.services.google_places import FixtureProvider
from app.services.reporting import cluster_summary, csv_export, pdf


def _make_run(label: str = "ECR Chennai Test") -> int:
    with session_scope() as session:
        run = Run(
            label=label, query=label, mode="location", status="queued",
            params={"query": label, "mode": "location", "use_fixtures": True},
        )
        session.add(run)
        session.flush()
        return run.id


@pytest.fixture(scope="module")
def completed_run() -> int:
    run_id = _make_run()
    asyncio.run(runner.execute_run(run_id, provider=FixtureProvider()))
    return run_id


def test_run_completes_and_records_stats(completed_run):
    with session_scope() as session:
        run = session.get(Run, completed_run)
        assert run.status == "complete"
        assert run.progress == 1.0
        assert run.stats["qualified"] >= 10
        assert run.stats["excluded"] >= 2, "villas must have been filtered out"
        assert run.stats["duplicates_merged"] >= 1
        assert run.stats["tiers"]


def test_raw_evidence_is_stored_alongside_scores(completed_run):
    with session_scope() as session:
        snapshots = session.execute(
            select(PropertySnapshot).where(PropertySnapshot.run_id == completed_run)
        ).scalars().all()
        scores = session.execute(select(Score).where(Score.run_id == completed_run)).scalars().all()
        assert len(snapshots) == len(scores)
        for snapshot in snapshots:
            assert snapshot.raw, "raw API payload must be retained for traceability"
            assert "reviews" in snapshot.raw
        for score in scores:
            assert score.pillars and score.coverage
            assert score.top_finding


def test_excluded_properties_are_recorded_with_a_reason(completed_run):
    with session_scope() as session:
        excluded = session.execute(
            select(Property).where(Property.excluded.is_(True))
        ).scalars().all()
        assert excluded
        assert all(prop.exclusion_reason for prop in excluded)


def test_csv_export_is_ranked_and_complete(completed_run):
    path = csv_export.write_run_csv(completed_run)
    with path.open(encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    assert rows
    assert set(csv_export.COLUMNS) == set(rows[0])
    priorities = [float(row["priority_score"]) for row in rows]
    assert priorities == sorted(priorities, reverse=True)
    assert any(row["tier"] == "A" for row in rows)
    assert all(row["top_finding"] for row in rows)


def test_property_report_is_exactly_four_pages(completed_run):
    with session_scope() as session:
        score = session.execute(
            select(Score).where(Score.run_id == completed_run).order_by(Score.priority_score.desc())
        ).scalars().first()
    path = pdf.build_property_report(completed_run, score.property_id)
    document = pdfium.PdfDocument(str(path))
    assert len(document) == 4, "the 4-page format is fixed and must not spill"


def test_every_property_report_stays_at_four_pages(completed_run):
    """Content varies wildly between properties; the page count must not."""
    with session_scope() as session:
        property_ids = session.execute(
            select(Score.property_id).where(Score.run_id == completed_run)
        ).scalars().all()
    for property_id in property_ids:
        path = pdf.build_property_report(completed_run, property_id)
        assert len(pdfium.PdfDocument(str(path))) == 4, f"property {property_id} overflowed"


def test_cluster_summary_and_pdf(completed_run):
    summary = cluster_summary.build(completed_run)
    assert summary["properties_scored"] >= 10
    assert summary["benchmark_property"]["name"]
    assert summary["common_gaps"]
    assert summary["medians"]["rating"]
    path = pdf.build_cluster_report(completed_run)
    assert len(pdfium.PdfDocument(str(path))) == 1


def test_rescore_uses_stored_evidence_without_network(completed_run):
    """Re-scoring must work with a provider that would explode if called."""
    config.save_overrides({"scoring": {"weights": {
        "pictures": 0.10, "content": 0.10, "communication": 0.10, "pricing": 0.70}}})
    stats = runner.rescore_run(completed_run)
    assert stats["qualified"] >= 10
    assert "rescored_at" in stats


def test_ota_capture_feeds_the_pricing_pillar(completed_run):
    with session_scope() as session:
        row = session.execute(
            select(Score, Property)
            .join(Property, Property.id == Score.property_id)
            .where(Score.run_id == completed_run)
            .order_by(Score.priority_score.desc())
        ).first()
        score, prop = row
        before = {c["key"]: c for c in score.pillars["pricing"]["checkpoints"]}
        assert before["rate_variance"]["assessed"] is False

        session.add(OtaListing(
            property_id=prop.id, url="https://www.booking.com/hotel/in/test.html",
            domain="booking.com", platform="Booking.com", status="ok",
            weekday_rate=2400.0, weekend_rate=2450.0, festival_rate=2600.0,
            capture_method="manual_paste", raw={"room_count": 18},
        ))

    runner.rescore_run(completed_run)

    with session_scope() as session:
        score = session.execute(
            select(Score).where(Score.run_id == completed_run, Score.property_id == prop.id)
        ).scalar_one()
        after = {c["key"]: c for c in score.pillars["pricing"]["checkpoints"]}
        assert after["rate_variance"]["assessed"] is True
        assert after["seasonal"]["assessed"] is True
        assert any(leak["key"] == "flat_weekend_pricing" for leak in score.leaks)
        rooms = score.coverage["leak_summary"]["economics"]["rooms"]
        assert rooms == 18, "operator-supplied room count must replace the benchmark"


def test_second_run_reports_a_week_over_week_delta():
    first = _make_run("Delta ECR Chennai")
    asyncio.run(runner.execute_run(first, provider=FixtureProvider()))
    second = _make_run("Delta ECR Chennai")
    asyncio.run(runner.execute_run(second, provider=FixtureProvider()))
    with session_scope() as session:
        run = session.get(Run, second)
        delta = run.delta
        assert delta["first_run"] is False
        assert delta["previous_run_id"] == first
        # Identical fixture data: nothing appears, disappears or moves.
        assert delta["new_properties"] == []
        assert delta["disappeared_properties"] == []
        assert delta["tier_changes"] == []


def test_a_failing_property_lookup_does_not_kill_the_run():
    class FlakyProvider(FixtureProvider):
        async def place_details(self, place_id):
            if place_id.endswith("sunrise-lodge"):
                raise RuntimeError("simulated Places 500")
            return await super().place_details(place_id)

    run_id = _make_run("Flaky ECR Chennai")
    asyncio.run(runner.execute_run(run_id, provider=FlakyProvider()))
    with session_scope() as session:
        run = session.get(Run, run_id)
        assert run.status == "complete"
        assert run.stats["detail_failures"] == 1
        assert run.stats["qualified"] >= 10
