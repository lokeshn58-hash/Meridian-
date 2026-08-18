"""Text signal extraction from public review snippets and listing text.

All keyword lists come from the editable config (English plus Tamil script and
Tamil transliterations), so the operator can tune them after real runs without
touching code.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from ... import config

RESPONSE_MARKER_RE = re.compile(
    r"(response from the (owner|hotel|management)|owner'?s response|reply from the owner)",
    re.I,
)


def _contains(haystack: str, needle: str) -> bool:
    needle = needle.strip().lower()
    if not needle:
        return False
    if re.search(r"[a-z0-9]", needle):
        # Word-ish boundary for latin keywords; plain containment for phrases
        # and for scripts (Tamil) where \b does not behave.
        if " " in needle:
            return needle in haystack
        return re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", haystack) is not None
    return needle in haystack


def review_text(review: dict[str, Any]) -> str:
    return (review.get("text") or "").strip()


def detect_complaints(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """Count and categorise complaint themes across the available review text."""
    keywords: dict[str, list[str]] = config.get("complaint_keywords", {})
    by_category: dict[str, int] = {}
    examples: dict[str, list[str]] = {}
    flagged_reviews = 0

    for review in reviews:
        text = review_text(review).lower()
        if not text:
            continue
        hit_here = False
        for category, terms in keywords.items():
            matched = [term for term in terms if _contains(text, term)]
            if not matched:
                continue
            hit_here = True
            by_category[category] = by_category.get(category, 0) + 1
            if len(examples.setdefault(category, [])) < 3:
                snippet = review_text(review)
                snippet = snippet.split("Response from the owner")[0].strip()
                examples[category].append(
                    (snippet[:220] + "…") if len(snippet) > 220 else snippet
                )
        if hit_here:
            flagged_reviews += 1

    total = len(reviews)
    ranked = sorted(by_category.items(), key=lambda kv: kv[1], reverse=True)
    return {
        "reviews_scanned": total,
        "reviews_with_complaints": flagged_reviews,
        "density": round(flagged_reviews / total, 3) if total else None,
        "by_category": dict(ranked),
        "top_category": ranked[0][0] if ranked else None,
        "examples": examples,
    }


def detect_fraud_signals(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    terms: list[str] = config.get("fraud_keywords", [])
    hits: list[dict[str, str]] = []
    for review in reviews:
        text = review_text(review)
        low = text.lower()
        matched = [term for term in terms if _contains(low, term)]
        if matched:
            hits.append({"keywords": ", ".join(matched), "quote": text[:220]})
    return {"count": len(hits), "hits": hits[:3], "detected": bool(hits)}


def detect_owner_responses(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """Estimate the owner review-response rate from available review text.

    Google Places does not expose owner replies as a structured field, so this
    scans for reply markers and reply-style phrasing inside the review text.
    The confidence level returned says exactly how sure we are: `medium` when
    an explicit reply marker was found, `low` when only phrasing suggested it,
    and `not_assessed` when there is no review text to scan at all.
    """
    indicators: list[str] = [i.lower() for i in config.get("response_indicators", [])]
    scanned = 0
    explicit = 0
    inferred = 0

    for review in reviews:
        text = review_text(review)
        if not text:
            continue
        scanned += 1
        if RESPONSE_MARKER_RE.search(text):
            explicit += 1
            continue
        low = text.lower()
        if sum(1 for phrase in indicators if phrase in low) >= 2:
            inferred += 1

    if scanned == 0:
        return {
            "scanned": 0,
            "responded": 0,
            "rate": None,
            "confidence": "not_assessed",
            "method": "no review text available in the API response",
        }
    responded = explicit + inferred
    return {
        "scanned": scanned,
        "responded": responded,
        "explicit": explicit,
        "inferred": inferred,
        "rate": round(responded / scanned, 3),
        "confidence": "medium" if explicit else ("low" if inferred else "medium"),
        "method": (
            "owner-reply markers found in review text"
            if explicit
            else "inferred from reply-style phrasing; verify manually"
            if inferred
            else "no owner replies visible in the review snippets Google exposes"
        ),
    }


def detect_amenities(blobs: list[str]) -> dict[str, bool]:
    terms: dict[str, list[str]] = config.get("amenity_terms", {})
    hay = " ".join(b.lower() for b in blobs if b)
    return {key: any(term.lower() in hay for term in variants) for key, variants in terms.items()}


def content_richness(summary: str | None, website: str | None, reviews: list[dict[str, Any]]) -> dict[str, Any]:
    keywords: list[str] = config.get("content_keywords", [])
    text = (summary or "").strip()
    hay = text.lower()
    hits = [k for k in keywords if k.lower() in hay]
    return {
        "description_chars": len(text),
        "keyword_hits": len(hits),
        "keywords_found": hits,
        "has_website": bool(website),
        "has_description": bool(text),
        "review_text_available": sum(1 for r in reviews if review_text(r)),
    }


_REL_RE = re.compile(r"(\d+)\s*(day|week|month|year)s?\s*ago", re.I)
_REL_UNITS = {"day": 1, "week": 7, "month": 30, "year": 365}


def _age_days(review: dict[str, Any]) -> float | None:
    stamp = review.get("publish_time")
    if stamp:
        try:
            parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            return max(0.0, (datetime.now(timezone.utc) - parsed).total_seconds() / 86400)
        except ValueError:
            pass
    match = _REL_RE.search(str(review.get("relative_time") or ""))
    if match:
        return float(match.group(1)) * _REL_UNITS[match.group(2).lower()]
    if re.search(r"\ba (day|week|month|year) ago\b", str(review.get("relative_time") or ""), re.I):
        unit = re.search(r"\ba (day|week|month|year) ago\b", str(review.get("relative_time")), re.I)
        return float(_REL_UNITS[unit.group(1).lower()])
    return None


def review_velocity(reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """Recency and cadence from the review snippets Google returns."""
    ages = sorted(a for a in (_age_days(r) for r in reviews) if a is not None)
    if not ages:
        return {"newest_days": None, "span_days": None, "per_month": None, "confidence": "not_assessed"}
    newest, oldest = ages[0], ages[-1]
    span = max(oldest - newest, 1.0)
    per_month = round(len(ages) / (span / 30.0), 2) if len(ages) > 1 else None
    return {
        "newest_days": round(newest),
        "oldest_days": round(oldest),
        "span_days": round(span),
        "sample": len(ages),
        "per_month": per_month,
        "dormant": newest > 90,
        "confidence": "medium",  # based on the snippet sample, not the full review history
    }
