# Scoring reference

Every number below is configurable in `backend/app/data/default_config.json` (or the
Settings screen). This document describes the shipped defaults.

## Pillar checkpoints

### Pictures — 20%

| Checkpoint | Max | How it scores | Source |
|---|---|---|---|
| `photo_count` | 50 | `50 × clamp(photos ÷ (1.2 × cluster median))`. Falls back to a 12-photo starter benchmark only if the cluster has no photo data. | Google |
| `hero_image` | 25 | Fetches the primary photo and checks resolution, mean brightness and contrast; −9 points per issue. Without image bytes, degrades to a resolution-only check at medium confidence, then to `not assessed`. | Google |
| `coverage` | 25 | `25 × clamp(photos ÷ (categories × 3))`. Marked **low confidence** — Google does not label photo subjects, so the note tells you to confirm room/bathroom/common/exterior coverage manually before quoting it. | Google |

### Content — 20%

| Checkpoint | Max | How it scores |
|---|---|---|
| `description` | 40 | `25 × clamp(chars ÷ target) + 15 × clamp(keyword hits ÷ 8)`, target = max(200, cluster median). |
| `amenities` | 40 | Tracked amenities found in listing and review text vs cluster median. |
| `policy_clarity` | 20 | Opening hours (8) + website (7) + phone (5). |

### Communication — 25%

| Checkpoint | Max | How it scores |
|---|---|---|
| `rating_gap` | 35 | `35 × clamp((rating − cluster median + 0.8) ÷ 1.2)` — a property 0.8★ below the median scores 0, 0.4★ above scores full. |
| `response_rate` | 30 | `30 × clamp(rate ÷ 0.6)`. Rate is inferred from reply markers in review text; confidence and method are always printed. |
| `complaints` | 20 | `20 × clamp(1 − density ÷ 0.8)`, density = share of snippets matching the complaint keyword list (English + Tamil script + transliterations), categorised into cleanliness / staff / maintenance / value / safety / noise. |
| `velocity` | 15 | Newest review ≤14d → 15, ≤30d → 12, ≤60d → 8, ≤90d → 4, else 0. |

### Pricing & Positioning — 35%

| Checkpoint | Max | Needs | How it scores |
|---|---|---|---|
| `rate_variance` | 30 | OTA capture | `30 × clamp(uplift ÷ 0.20)`. Flat weekday/weekend pricing scores 0. |
| `positioning` | 30 | OTA rate, else Google price band | Rate vs cluster median, adjusted by the property's rating edge. Below median while rated at or above it = money on the table. The price-band fallback is capped at 22/30 and marked low confidence. |
| `channels` | 25 | Google-exposed booking links | Visible channels vs cluster median. `not assessed` when Google exposed no links anywhere in the cluster. |
| `seasonal` | 15 | OTA peak-date rate | Captured peak-date uplift vs the demand calendar norm (15%). |

**Pillar score** = points earned ÷ points *assessable*, ×100. Unassessable checkpoints
leave both sides of that fraction, and lower the pillar's reported coverage instead.

**Quality score** = weighted mean of the pillars that had at least one assessable
checkpoint, renormalised across their weights.

## Priority and tiers

```
gap          = 100 − quality
volume index = 100 × log1p(reviews) ÷ log1p(400)      # saturates at 400 reviews
priority     = 0.65 × gap + 0.35 × volume index
```

Tier A ≥ 70 · B ≥ 50 · C ≥ 30 · D below. Any property at or under the low-signal floor
(8 reviews) is forced to Tier D regardless of priority.

**FLAG-RISK** replaces the tier when review count ≤ 15 **and** rating ≤ 3.2 **and** a
fraud/scam keyword appears in the reviews (or rating ≤ 3.2 with fraud keywords present).
It is a warning, not a target.

## Revenue leaks

| Leak | Fires when | Monthly figure |
|---|---|---|
| `flat_weekend_pricing` | Captured weekend uplift < 8% | `(0.08 − actual) × weekday rate × weekend room-nights` |
| `rate_below_cluster` | Captured rate < 92% of cluster median while rated within 0.1★ of it | Half the per-night gap × monthly room-nights (low end) |
| `rating_gap` | Rating below cluster median | `gap × 4%–11% of ADR × monthly room-nights` |
| `unanswered_reviews` | Response rate < 40% | `1.5%–5% of room revenue`, pro-rata to the shortfall |
| `photo_deficit` | Photos < 80% of cluster median | `2%–6% of room revenue`, pro-rata to the shortfall |
| `content_gap` | No description, or amenities below cluster median | `1%–3.5% of room revenue` |
| `channel_gap` | Fewer visible channels than cluster median | `2%–6% occupancy points`, net of 18% OTA commission |
| `festival_underpricing` | Captured peak-date uplift < 15% | `(0.15 − actual) × base rate × peak room-nights` |

Room count and occupancy default to benchmarks keyed on Google's price level; both are
replaced by operator-supplied values when available, and whichever remains a benchmark
is printed in the leak's `assumed_inputs`. Complaint themes deliberately do **not** carry
their own rupee figure — they already drive the rating gap, and double-counting would
inflate the headline.

Totals are capped at 25% of modelled monthly room revenue.

## Tuning after real runs

The numbers most worth revisiting once you have a few live corridors:

1. `benchmarks.adr_by_price_level` and `room_count_by_price_level` — the biggest lever on
   every modelled figure.
2. `benchmarks.assumed_occupancy` — 55% is deliberately conservative.
3. `complaint_keywords` — add the phrasings you actually see, in both scripts.
4. `scoring.priority.volume_saturation_reviews` — lower it for corridors where 400
   reviews is unusually high.
5. `scoring.tier_thresholds` — tune so Tier A is a week's worth of outreach, not thirty.

Change any of these, then hit **Re-score from stored evidence** to re-run past audits
against the new settings without spending an API call.
