"""Command line entry points — including the weekly scheduler hook.

    python -m app.cli run "ECR Chennai" --save
    python -m app.cli weekly                  # every saved location, sequentially
    python -m app.cli rescore 3
    python -m app.cli report 3 --all
    python -m app.cli locations

Cron (weekly, Monday 06:30):

    30 6 * * 1 cd /path/to/PropertyAudit/backend && \
        ../.venv/bin/python -m app.cli weekly >> var/weekly.log 2>&1
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from typing import Any

from sqlalchemy import select

from . import config
from .db import init_db, session_scope
from .models import Run, SavedLocation, Score
from .services import runner
from .services.reporting import cluster_summary, csv_export, pdf
from .settings_env import get_env_settings


def _new_run(label: str, query: str, *, lat: float | None = None, lng: float | None = None,
             radius_m: int | None = None, include_meta: bool = False, mode: str = "location",
             use_fixtures: bool | None = None, trigger: str = "manual",
             location_id: int | None = None) -> int:
    with session_scope() as session:
        run = Run(
            label=label,
            query=query,
            mode=mode,
            trigger=trigger,
            location_id=location_id,
            status="queued",
            message="Queued",
            params={
                "query": query,
                "lat": lat,
                "lng": lng,
                "radius_m": radius_m or config.get("discovery.default_radius_m", 8000),
                "mode": mode,
                "include_meta": include_meta,
                "use_fixtures": use_fixtures,
            },
        )
        session.add(run)
        session.flush()
        return run.id


def _print_results(run_id: int) -> None:
    rows = csv_export.rows_for_run(run_id)
    if not rows:
        print("no scored properties")
        return
    print(f"\n{'#':>3}  {'TIER':<5} {'PRI':>5} {'QUAL':>5}  {'NAME':<34} {'RATING':>7} {'REVIEWS':>8}  VALUE AT RISK")
    print("-" * 118)
    for row in rows:
        print(
            f"{row['rank']:>3}  {row['tier']:<5} {row['priority_score']:>5.1f} {row['quality_score']:>5.1f}  "
            f"{str(row['name'])[:34]:<34} {str(row['rating'] or '—'):>7} {str(row['reviews'] or 0):>8}  "
            f"₹{row['monthly_value_lost_low_inr']:,}/mo"
        )
    print()


async def cmd_run(args: argparse.Namespace) -> int:
    label = args.label or args.query
    location_id = None
    if args.save:
        with session_scope() as session:
            existing = session.execute(
                select(SavedLocation).where(SavedLocation.label == label)
            ).scalar_one_or_none()
            if existing is None:
                existing = SavedLocation(label=label, query=args.query, lat=args.lat,
                                         lng=args.lng, radius_m=args.radius)
                session.add(existing)
                session.flush()
            location_id = existing.id

    run_id = _new_run(
        label, args.query, lat=args.lat, lng=args.lng, radius_m=args.radius,
        include_meta=args.meta, mode=args.mode,
        use_fixtures=True if args.fixtures else None, location_id=location_id,
    )
    print(f"run #{run_id} — {label}")
    await runner.execute_run(run_id)
    _print_results(run_id)

    with session_scope() as session:
        run = session.get(Run, run_id)
        print(f"status: {run.status} · {run.message}")
        print(f"stats:  {run.stats}")
        if run.delta and not run.delta.get("first_run"):
            print(f"delta:  {run.delta}")
    csv_path = csv_export.write_run_csv(run_id)
    cluster_path = pdf.build_cluster_report(run_id)
    print(f"csv:     {csv_path}")
    print(f"cluster: {cluster_path}")
    if args.pdf:
        await cmd_report(argparse.Namespace(run_id=run_id, property_id=None, all=True, tier=None))
    return 0


async def cmd_weekly(args: argparse.Namespace) -> int:
    """Scheduler entry point: re-run every saved location, sequentially."""
    with session_scope() as session:
        locations = session.execute(select(SavedLocation).order_by(SavedLocation.label)).scalars().all()
        targets = [
            (loc.id, loc.label, loc.query, loc.lat, loc.lng, loc.radius_m) for loc in locations
        ]
    if not targets:
        print("no saved locations — add one with: python -m app.cli run \"<location>\" --save")
        return 1
    print(f"weekly batch: {len(targets)} saved location(s)")
    failures = 0
    for location_id, label, query, lat, lng, radius in targets:
        run_id = _new_run(label, query, lat=lat, lng=lng, radius_m=radius,
                          include_meta=args.meta, trigger="schedule", location_id=location_id)
        print(f"\n▶ {label} (run #{run_id})")
        try:
            await runner.execute_run(run_id)
            _print_results(run_id)
            csv_export.write_run_csv(run_id)
            pdf.build_cluster_report(run_id)
        except Exception as exc:  # one failed location must not stop the batch
            failures += 1
            print(f"  ! {label} failed: {exc}", file=sys.stderr)
    print(f"\nweekly batch finished — {len(targets) - failures}/{len(targets)} succeeded")
    return 1 if failures else 0


async def cmd_report(args: argparse.Namespace) -> int:
    with session_scope() as session:
        query = select(Score).where(Score.run_id == args.run_id).order_by(Score.priority_score.desc())
        if args.tier:
            query = query.where(Score.tier == args.tier.upper())
        targets = [score.property_id for score in session.execute(query).scalars().all()]
    if args.property_id:
        targets = [args.property_id]
    elif not args.all:
        targets = targets[:1]
    if not targets:
        print("nothing to report on")
        return 1
    for property_id in targets:
        path = pdf.build_property_report(args.run_id, property_id)
        print(f"  {path}")
    return 0


async def cmd_rescore(args: argparse.Namespace) -> int:
    stats = runner.rescore_run(args.run_id)
    print(f"re-scored run #{args.run_id}: {stats}")
    _print_results(args.run_id)
    return 0


async def cmd_runs(args: argparse.Namespace) -> int:
    with session_scope() as session:
        runs = session.execute(select(Run).order_by(Run.created_at.desc()).limit(args.limit)).scalars().all()
        for run in runs:
            print(
                f"#{run.id:<4} {run.status:<9} {run.label[:30]:<32} "
                f"{(run.stats or {}).get('qualified', 0):>3} scored  "
                f"{run.created_at:%Y-%m-%d %H:%M}  {run.message[:40]}"
            )
    return 0


async def cmd_cluster(args: argparse.Namespace) -> int:
    summary = cluster_summary.build(args.run_id)
    import json

    print(json.dumps(summary, indent=2, default=str))
    return 0


async def cmd_locations(args: argparse.Namespace) -> int:
    with session_scope() as session:
        locations = session.execute(select(SavedLocation).order_by(SavedLocation.label)).scalars().all()
        if not locations:
            print("no saved locations")
        for location in locations:
            print(f"#{location.id:<3} {location.label:<30} “{location.query}” · runs: {location.run_count}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="app.cli", description="PropertyAudit CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="run an audit for one location (or one property)")
    run_parser.add_argument("query")
    run_parser.add_argument("--label")
    run_parser.add_argument("--lat", type=float)
    run_parser.add_argument("--lng", type=float)
    run_parser.add_argument("--radius", type=int)
    run_parser.add_argument("--mode", choices=["location", "property"], default="location")
    run_parser.add_argument("--meta", action="store_true", help="include the public Meta module")
    run_parser.add_argument("--save", action="store_true", help="save as a recurring location")
    run_parser.add_argument("--fixtures", action="store_true", help="use synthetic demo data")
    run_parser.add_argument("--pdf", action="store_true", help="also build every property PDF")
    run_parser.set_defaults(func=cmd_run)

    weekly = sub.add_parser("weekly", help="re-run every saved location (cron entry point)")
    weekly.add_argument("--meta", action="store_true")
    weekly.set_defaults(func=cmd_weekly)

    report = sub.add_parser("report", help="build 4-page PDF reports for a run")
    report.add_argument("run_id", type=int)
    report.add_argument("--property-id", type=int)
    report.add_argument("--tier")
    report.add_argument("--all", action="store_true")
    report.set_defaults(func=cmd_report)

    rescore = sub.add_parser("rescore", help="re-score a run from stored evidence (no API calls)")
    rescore.add_argument("run_id", type=int)
    rescore.set_defaults(func=cmd_rescore)

    runs_parser = sub.add_parser("runs", help="list recent runs")
    runs_parser.add_argument("--limit", type=int, default=20)
    runs_parser.set_defaults(func=cmd_runs)

    cluster = sub.add_parser("cluster", help="print the cluster intelligence summary")
    cluster.add_argument("run_id", type=int)
    cluster.set_defaults(func=cmd_cluster)

    locations_parser = sub.add_parser("locations", help="list saved locations")
    locations_parser.set_defaults(func=cmd_locations)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    init_db()
    env = get_env_settings()
    if getattr(args, "fixtures", False):
        print("· using synthetic fixture data (no live API calls)")
    elif not env.google_maps_api_key and not env.use_fixtures:
        print("· warning: no Google Maps API key configured; use --fixtures for a demo run")
    return asyncio.run(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
