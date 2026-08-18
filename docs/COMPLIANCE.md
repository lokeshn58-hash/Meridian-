# Compliance guardrails

Five rules, each enforced in code and covered by a test. `backend/app/guardrails.py`
is the single place they live.

---

## G1 — No automated bulk scraping of any OTA website

**Why.** Bulk-scraping Booking.com, Agoda, MakeMyTrip or Airbnb breaches their terms of
service and reliably ends in an IP block. A blocked IP does not degrade the pipeline
gracefully — it takes the entire run dark, usually mid-batch, and usually at the worst
moment. The speed you gain is borrowed against the day the whole thing stops working.

**How it is enforced.** Not by a comment asking future contributors to behave:

| Mechanism | Effect |
|---|---|
| `AUTOMATED_CONTEXT` context var | The whole pipeline runs inside `guardrails.automated_run()`. Any OTA fetch attempted from inside it raises `OtaScrapingBlocked` immediately. |
| `HumanRequest` token | Minted only by the manual-capture API route, from the URL the operator typed. Single use, expires in 120s, bound to that exact URL — it cannot be stashed and replayed across a list. |
| Minting is itself blocked | `mint_human_request()` refuses to issue a token inside an automated run, so a batch job cannot mint its own permission. |
| Per-domain throttle | 6s minimum spacing between requests to the same domain (configurable up, not meaningfully down). |
| Hourly ceiling | 20 fetches per domain per hour. A loop hits `RateLimitExceeded` in seconds, not after a thousand requests. |
| Honest User-Agent | Identifies the tool and the operator's contact address. No browser impersonation. |
| Source guard test | `test_no_ota_hostnames_outside_the_compliance_modules` fails the build if an OTA hostname appears anywhere outside the five files that legitimately reference them. |
| Runner import test | Asserts `runner.py` never imports `fetch_listing` or `mint_human_request`, and does run inside `automated_run()`. |

**What is allowed instead.**

1. **Presence check via Google.** `extract_booking_links()` reads booking partner URLs
   out of the Place record Google already returned. Google's own aggregated public data,
   through Google's own API — no request is made to the OTA domain.
2. **Manual capture.** One operator-pasted URL → one request for that one public page,
   exactly as a person browsing would. Rate limited, labelled, logged.
3. **Paste-HTML.** The operator can paste page source instead; zero network requests.
4. **Licensed datasets.** `services/ota_datasets.py` is the seam for AirDNA/Airbtics-type
   official APIs. That is the supported route to bulk rate data.

**Graceful degradation.** With no OTA data, `rate_variance` and `seasonal` are marked
`not assessed`, `positioning` falls back to Google's coarse 1–4 price band at low
confidence, and the pricing pillar scores on what remains. Coverage drops; the audit
still ships.

### If someone asks you to "just scrape Booking.com, it'll be faster"

It is faster, right up until the IP is blocked and every corridor goes dark at once.
The block is not per-run, it is per-address, and it arrives without warning in the
middle of a batch. Capture the handful of URLs that actually matter through the manual
form, or license a dataset.

---

## G2 — Villa exclusion on by default and prominently visible

Vacation-rental villas and holiday homes are a different business to the properties
this audit is built for, and leaving them in skews every cluster median.

- `exclusions.villa_filter_enabled` defaults to `true`.
- The toggle is the **first control** on the Settings screen, not buried.
- Turning it off raises a persistent banner on every screen.
- Excluded properties are still stored, with the reason recorded
  (`name contains excluded keyword 'villa'`), and listed in the cluster summary — the
  filter is transparent, not silent.
- Both keyword and Google place-type exclusions are operator-editable.

---

## G3 — Every score traceable to its source data

`PropertySnapshot.raw` stores the verbatim API payload; `Score` stores computed values.
They are separate tables on purpose:

- every checkpoint carries `observed`, `cluster_median`, `gap`, `evidence[]`,
  `confidence` and `source`;
- reports print the working line for every checkpoint, never a bare number;
- because the raw evidence is retained, **Re-score from stored evidence** re-runs the
  entire engine with new weights or keywords without touching the network.

Confidence is stated honestly. Owner response rate, for example, is inferred by scanning
review text for reply markers — Google does not expose it as a field — so the checkpoint
carries `confidence: medium` or `low` and prints the method it used.

---

## G4 — Every monetary estimate labelled MEASURED or MODELED

`Leak.__post_init__` rejects any leak that is not labelled, any MODELED leak that does
not declare its assumptions, and any MEASURED leak that depends on one. Reports quote
the low end of every range, print the assumptions inline, and cap the per-property total
at 25% of modelled monthly room revenue.

---

## G5 — Respect rate limits and terms of service everywhere

- Google Places: token-spaced limiter (4 req/s default), exponential backoff with jitter
  on 429/5xx, 7-day response cache, at most 3 result pages per query variant.
- Meta: 4s minimum spacing; no owner-authenticated endpoints; the responsiveness badge
  and Instagram follower counts are marked "requires manual check" rather than scraped.
- One failed property lookup logs a warning and the run continues.
