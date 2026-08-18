# PropertyAudit

Automated hospitality revenue-and-visibility audits for independent hotels, resorts,
guesthouses and service apartments.

Enter a location once. Get back a scored, evidence-backed audit of every qualifying
property in that area — repeatable weekly with one click, with a week-over-week delta.

```
Location  →  discover (Google Places, 8–12 query variants)
          →  dedupe + exclude vacation rentals
          →  enrich (ratings, reviews, photos, hours, price band, booking links)
          →  score against the LOCAL cluster (PCCP, four pillars)
          →  ranked Tier A/B/C/D prospect table + CSV
          →  4-page PDF audit per property, on demand
```

---

## Deploy it (v1.0.0)

**On your own machine — two commands:**

```bash
./deploy/install.sh      # venv, dependencies, UI build, .env with a generated token
./deploy/start.sh        # http://127.0.0.1:8000
```

**With Docker — for a VPS or anywhere you want it running unattended:**

```bash
cp .env.example .env     # add your Google key + an access token
docker compose up -d --build
docker compose --profile scheduler up -d      # optional: weekly batch
```

Add `PROPERTYAUDIT_GOOGLE_MAPS_API_KEY` to `.env` for live runs. Full guide,
including systemd units, reverse proxy, backups and the PaaS caveat:
**[docs/DEPLOY.md](docs/DEPLOY.md)**.

### Access control

The app has no user accounts, which is fine on `127.0.0.1` and dangerous
anywhere else — anyone who reached it could spend your Google API budget. So it
**refuses to start** unauthenticated on a non-loopback interface. Set
`PROPERTYAUDIT_ACCESS_TOKEN` (the installer generates one) and sign in with any
username and that token as the password.

Open <http://localhost:8000>. Type `ECR Chennai`, press **Run audit**.

**No API key yet?** Everything runs on a synthetic demo corridor:

```bash
cd backend && PROPERTYAUDIT_USE_FIXTURES=1 ../.venv/bin/uvicorn app.main:app --port 8000
```

Demo runs are labelled as such in the UI and in every report footer, so fixture
figures can never be mistaken for a real market.

### Frontend dev loop

```bash
cd frontend && npm run dev      # :5173, proxies /api to :8000
```

### Command line (same pipeline, no UI)

```bash
cd backend
../.venv/bin/python -m app.cli run "ECR Chennai" --save --pdf
../.venv/bin/python -m app.cli runs
../.venv/bin/python -m app.cli rescore 3          # re-score stored evidence, no API calls
../.venv/bin/python -m app.cli report 3 --all     # 4-page PDF for every property
../.venv/bin/python -m app.cli weekly             # re-run every saved location
```

### Weekly automation

`app.cli weekly` is the scheduler entry point — it re-runs every saved location
sequentially, writes the CSV and cluster summary for each, and keeps going if one
location fails.

```cron
30 6 * * 1 cd /path/to/PropertyAudit/backend && ../.venv/bin/python -m app.cli weekly >> var/weekly.log 2>&1
```

---

## What it produces

**Ranked prospect table** — every property tiered, with priority score, quality score,
four pillar scores, rating, review count, monthly value at risk and the single top
finding. Sortable, exportable, clickable through to full evidence.

**Per-property 4-page PDF** (generated on demand):

| Page | Contents |
|---|---|
| 1 | Overall score, four pillar traffic lights, estimated monthly value at risk, price-vs-rating quadrant against the local cluster |
| 2 | Pillar-by-pillar findings — top 3 per pillar, each showing `observed \| cluster median \| gap`, its evidence, confidence and source |
| 3 | The money page — every revenue leak quantified, each labelled **MEASURED** or **MODELED**, always quoting the conservative end |
| 4 | Your first 30 days — three dated actions, retainer offer, signature line |

**Per-run exports** — ranked CSV for pipeline tracking outside the app, and a one-page
cluster intelligence summary (median rate, median rating, common gaps, the
best-performing property as the local benchmark, and the delta since last run).

---

## The scoring model (PCCP)

Four weighted pillars, each 0–100, rolled into one score. Weights are config, not code.

| Pillar | Weight | Checkpoints |
|---|---|---|
| **Pictures** | 20% | photo count vs cluster median · hero image quality (resolution, brightness, contrast) · coverage across room/bathroom/common/exterior/food |
| **Content** | 20% | description richness · amenities discoverable vs cluster · policy & contact clarity |
| **Communication** | 25% | rating vs cluster median · owner response rate · complaint density by theme · review velocity |
| **Pricing & Positioning** | 35% | weekday vs weekend variance · rate positioning vs cluster · booking channel coverage · festival/peak pricing vs the demand calendar |

### Two scores, pointing opposite ways

This is the part worth being precise about:

- **Quality score** — 0–100, higher means the property is running well.
- **Priority score** — 0–100, higher means a better acquisition target.

`priority = 65% × gap-from-potential + 35% × review-volume index`

A great property has a high quality score and therefore a **low** priority score:
Tier C/D, an upsell conversation. A struggling property with real review volume scores
low on quality and high on volume, so it lands in **Tier A** — audit it first. Tiers are
cut on priority, never on quality.

- **Tier A** — priority ≥ 70: large gap on real volume
- **Tier B** — ≥ 50: moderate gaps at scale
- **Tier C** — ≥ 30: healthy, upsell only
- **Tier D** — below that, or at/under the low-signal review floor (8 reviews by default)
- **FLAG-RISK** — very low review count + very low rating + a fraud/scam keyword in the
  reviews. Surfaced as a warning, never as a standard target.

### Every score shows its working

No bare numbers, anywhere. Each checkpoint carries observed value, cluster median, the
gap, the evidence behind it, a confidence level and its source:

```
Review score vs cluster median          4/35 pts
observed 3.3★ | cluster median 4.0★ | gap −0.65★
— 3.3★ from 780 Google reviews
confidence: high · source: google_places
```

Benchmarks are **local and run-derived** — the median comes from the properties actually
discovered on that corridor in that run, never from a fixed national number.

Checkpoints that cannot be assessed with the data legitimately available (typically the
OTA-fed pricing checks before a listing URL has been captured) are marked
`not assessed` and drop out of both numerator and denominator. A missing data source
lowers **coverage**, never the score — and coverage is displayed everywhere.

### Money figures

Every rupee figure is labelled:

- **MEASURED** — every input came from observed data.
- **MODELED** — at least one input is an industry benchmark. The assumptions are printed
  next to the figure (`room count ≈ 22 (benchmark for price level 2); occupancy ≈ 55%`).

Ranges are always quoted at the **low end**, and the sum of all leaks for a property is
capped at 25% of modelled monthly room revenue so the headline stays defensible in a
meeting. Benchmark inputs live in `scoring → benchmarks` and should be tuned after the
first few real runs.

---

## Data sources and what we refuse to do

**Google Places API (New)** — the primary source. Text Search across 8–12
auto-generated property-type × locality variants, then Place Details for ratings, review
snippets, photos, hours, price level, website and phone. Responses cached 7 days.

**Meta** — public surfaces only. Public Page fields via the Graph API when a token is
configured; the Meta Ad Library (a public transparency tool) for competitive ad
intelligence; Instagram public profile **link** only. No login wall is ever bypassed —
anything behind one stays null with a "requires manual check" note.

**OTA listings — manual-assisted only, and this is enforced in code.**

Bulk-scraping Booking.com / Agoda / MakeMyTrip / Airbnb violates their terms of service
and gets the IP blocked, which takes the whole pipeline dark mid-run. So there is no
crawler here, and `backend/app/guardrails.py` makes sure one cannot be added by
accident. Three compliant routes instead:

1. **Presence check via Google** — booking partner links Google itself returns on the
   Place record. No request ever leaves for the OTA domain.
2. **Manual capture** — the operator pastes one listing URL for one property; the app
   makes one lightweight request for that one public page, throttled per domain
   (6s minimum spacing, 20/hour ceiling), with a User-Agent that says honestly what the
   tool is. Or paste the page source instead and no request is made at all.
3. **Licensed datasets** — `backend/app/services/ota_datasets.py` is the pluggable seam
   for AirDNA/Airbtics-style official APIs.

See [docs/COMPLIANCE.md](docs/COMPLIANCE.md) for how each rule is enforced and tested.

---

## Configuration

Nothing tunable is hardcoded. `backend/app/data/default_config.json` ships the defaults;
the Settings screen writes overrides to `backend/var/config.json`, which you can also
edit by hand. Editable: pillar weights, tier thresholds, delta thresholds, cache TTL,
query variant templates, dedupe tolerances, the villa exclusion list, complaint keywords
(English **and** Tamil script and transliterations), fraud keywords, amenity terms,
benchmark economics, the demand calendar, and report branding.

The **demand calendar** ships with a starter Tamil Nadu set (Pongal, Tamil New Year,
Chithirai, Aadi Perukku, Navratri/Ayudha Pooja, Deepavali, Karthigai Deepam, the
Christmas–New Year window, summer holidays). Festival dates shift year to year — verify
them against the official calendar before quoting peak-date pricing to an owner. Every
starter row is marked `"source": "starter"` for exactly that reason.

The **villa / vacation-rental exclusion filter is on by default** and sits at the top of
the Settings screen. If you switch it off, a banner appears on every screen until you
switch it back on.

---

## Repeat runs

Re-running a saved location:

- skips re-fetching anything cached within the TTL (7 days by default);
- highlights what changed — new properties, properties that disappeared, rating moves
  beyond ±0.2, tier changes, review-count jumps beyond 15%;
- stores raw API responses separately from computed scores, so **Re-score from stored
  evidence** re-runs the whole scoring engine with new weights, new keywords or newly
  captured OTA rates without a single API call.

---

## Testing

```bash
cd backend && ../.venv/bin/python -m pytest        # 64 tests
```

Covers the scoring engine (tier direction, evidence completeness, cluster benchmarking,
Tamil complaint detection, leak labelling and capping), dedupe, config validation, the
full pipeline on fixtures (including a deliberately failing property lookup), PDF page
count for every property, and the guardrails — including a source-level test that fails
if OTA hostnames ever appear outside the manual-capture path.

---

## Layout

```
backend/
  app/
    config.py            editable config store (defaults + operator overrides)
    guardrails.py        compliance rules enforced in code
    models.py            raw evidence stored separately from computed scores
    cli.py               run / weekly / rescore / report commands
    api/                 FastAPI routes
    services/
      google_places.py   Places API (New) client + offline fixture provider
      dedupe.py          place_id + coordinate/name-similarity dedupe
      meta.py            public Page + Ad Library
      ota.py             manual-assisted single-URL capture
      ota_datasets.py    licensed dataset seam
      runner.py          pipeline orchestration, progress, delta, batch queue
      scoring/           PCCP engine — pillars, cluster stats, leaks, evidence
      reporting/         4-page PDF, ranked CSV, cluster summary
  tests/
frontend/                React app (audit screen, property detail, settings)
deploy/                  install / start / backup scripts, systemd units, scheduler
Dockerfile               multi-stage build (Node UI -> Python runtime, non-root)
docker-compose.yml       app + optional weekly scheduler, persistent volume
docs/
```

---

## Status

Phases 1–3 of the build plan are implemented: the Google module and scoring engine with
CSV export; the 4-page PDF, manual OTA capture, saved locations and delta; the Meta
module, batch/scheduler mode and demand-calendar-aware seasonal checks.

Not built, deliberately: authentication, multi-tenancy, any public-facing version. This
is a single-operator tool.

**Recommended first QA step:** point it at a corridor you have already screened by hand
and compare the output property by property before trusting it on a corridor you
haven't. The post-deploy checklist in [docs/DEPLOY.md](docs/DEPLOY.md) walks through it.
