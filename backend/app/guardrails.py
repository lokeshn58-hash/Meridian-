"""Compliance guardrails, enforced in code rather than in documentation.

The rules this module exists to make unbreakable:

  G1  No automated bulk scraping of any OTA website. OTA fetches are legal
      here only as *one* request, for *one* URL, that a human just pasted in.
      Anything else raises `OtaScrapingBlocked` — loudly, never silently
      degrading into a working scraper.
  G2  The villa/vacation-rental exclusion filter is on by default.
  G4  Every monetary figure carries a MEASURED or MODELED label.
  G5  Rate limits are respected for every external service.

If a future contributor tries to route a batch job through the OTA module,
they will hit G1 on the first property, not on the thousandth.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from . import config

# --------------------------------------------------------------------------
# G1 — OTA access control
# --------------------------------------------------------------------------

#: True while a background/batch pipeline is executing. OTA fetches are refused
#: outright inside this context, whatever token is presented.
AUTOMATED_CONTEXT: ContextVar[bool] = ContextVar("propertyaudit_automated_context", default=False)


class GuardrailViolation(RuntimeError):
    """Base class for guardrail failures. Always fatal to the calling operation."""


class OtaScrapingBlocked(GuardrailViolation):
    """Raised when something tries to fetch OTA content outside the manual path."""


class RateLimitExceeded(GuardrailViolation):
    pass


@dataclass
class HumanRequest:
    """Proof that a specific person just asked for one specific URL.

    Minted only by `mint_human_request`, which the manual-capture API route
    calls with the URL the operator typed. Single use, short lived, bound to
    that exact URL — it cannot be stashed and replayed over a list of URLs.
    """

    url: str
    nonce: str = field(default_factory=lambda: secrets.token_hex(8))
    issued_at: float = field(default_factory=time.monotonic)
    _spent: bool = False

    MAX_AGE_SECONDS = 120

    def spend(self, url: str) -> None:
        if self._spent:
            raise OtaScrapingBlocked(
                "G1: this human-request token has already been used. Each OTA fetch "
                "needs its own operator-initiated request — tokens cannot be reused "
                "to walk a list of URLs."
            )
        if url != self.url:
            raise OtaScrapingBlocked(
                "G1: token was issued for a different URL. An OTA fetch may only "
                "target the exact URL the operator pasted."
            )
        if time.monotonic() - self.issued_at > self.MAX_AGE_SECONDS:
            raise OtaScrapingBlocked(
                "G1: human-request token expired. Re-submit the URL from the capture form."
            )
        self._spent = True


def mint_human_request(url: str) -> HumanRequest:
    if AUTOMATED_CONTEXT.get():
        raise OtaScrapingBlocked(
            "G1: refusing to mint an OTA request token inside an automated run. "
            "OTA capture is a manual, one-URL-at-a-time action by design; it must "
            "not be wired into the discovery/scoring pipeline."
        )
    return HumanRequest(url=url.strip())


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def is_known_ota(url: str) -> bool:
    host = domain_of(url)
    return any(host == d or host.endswith("." + d) for d in config.get("ota.known_ota_domains", []))


class _DomainThrottle:
    """Per-domain minimum spacing plus an hourly ceiling."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._history: dict[str, list[datetime]] = {}

    def reserve(self, domain: str, min_interval: float, hourly_cap: int) -> float:
        """Return how long the caller must wait before issuing the request."""
        now_wall = datetime.now(timezone.utc)
        with self._lock:
            history = [t for t in self._history.get(domain, []) if now_wall - t < timedelta(hours=1)]
            if len(history) >= hourly_cap:
                self._history[domain] = history
                raise RateLimitExceeded(
                    f"G1/G5: hourly cap of {hourly_cap} manual fetches for {domain} reached. "
                    "This ceiling exists so manual capture can never drift into bulk collection."
                )
            elapsed = time.monotonic() - self._last.get(domain, -1e9)
            wait = max(0.0, min_interval - elapsed)
            self._last[domain] = time.monotonic() + wait
            history.append(now_wall)
            self._history[domain] = history
            return wait

    def reset(self) -> None:
        with self._lock:
            self._last.clear()
            self._history.clear()


_ota_throttle = _DomainThrottle()


def authorize_ota_fetch(url: str, token: HumanRequest | None) -> float:
    """Gate for every OTA HTTP request. Returns the seconds the caller must wait.

    Raises `OtaScrapingBlocked` unless all of the following hold:
      * we are not inside an automated run;
      * a single-use token minted for this exact URL is presented;
      * the URL is a plain https listing URL;
      * the per-domain spacing and hourly ceiling still allow one request.
    """
    if AUTOMATED_CONTEXT.get():
        raise OtaScrapingBlocked(
            "G1: OTA fetch attempted from inside an automated run. Bulk scraping of "
            "OTA sites is prohibited by this application's design and by those sites' "
            "terms of service. If you need bulk OTA data, plug in a licensed dataset "
            "through app/services/ota_datasets.py instead."
        )
    if token is None:
        raise OtaScrapingBlocked(
            "G1: OTA fetch attempted without an operator-initiated request token. "
            "Only the manual capture form may trigger an OTA fetch."
        )
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise OtaScrapingBlocked(f"G1: '{url}' is not a valid listing URL.")
    token.spend(url)

    domain = domain_of(url)
    cfg = config.get("ota", {})
    return _ota_throttle.reserve(
        domain,
        float(cfg.get("min_seconds_between_requests_per_domain", 6)),
        int(cfg.get("max_manual_fetches_per_hour", 20)),
    )


def reset_ota_throttle() -> None:
    """Test hook."""
    _ota_throttle.reset()


class automated_run:
    """Context manager marking a block as automated (blocks OTA fetches)."""

    def __enter__(self) -> "automated_run":
        self._token = AUTOMATED_CONTEXT.set(True)
        return self

    def __exit__(self, *exc: object) -> None:
        AUTOMATED_CONTEXT.reset(self._token)


# --------------------------------------------------------------------------
# G2 — villa / vacation-rental exclusion
# --------------------------------------------------------------------------


def exclusion_reason(name: str, types: list[str] | None = None) -> str | None:
    """Return why a property is excluded, or None if it qualifies."""
    cfg = config.get("exclusions", {})
    if not cfg.get("villa_filter_enabled", True):
        return None
    haystack = f" {(name or '').lower()} "
    keywords = list(cfg.get("name_keywords", [])) + list(cfg.get("extra_keywords", []))
    for keyword in keywords:
        kw = keyword.lower().strip()
        if not kw:
            continue
        if re.search(rf"(?<![a-z]){re.escape(kw)}(?![a-z])", haystack):
            return f"name contains excluded keyword '{keyword}'"
    for ptype in types or []:
        if ptype in cfg.get("place_types", []):
            return f"Google place type '{ptype}' is excluded"
    return None


# --------------------------------------------------------------------------
# G4 — measured vs modeled labelling
# --------------------------------------------------------------------------

BASIS_MEASURED = "MEASURED"
BASIS_MODELED = "MODELED"
VALID_BASES = {BASIS_MEASURED, BASIS_MODELED}


def assert_labelled(basis: str, where: str) -> str:
    if basis not in VALID_BASES:
        raise GuardrailViolation(
            f"G4: monetary estimate in {where} must be labelled "
            f"{BASIS_MEASURED} or {BASIS_MODELED} (got {basis!r})."
        )
    return basis


# --------------------------------------------------------------------------
# G5 — generic async-friendly rate limiter for first-party APIs
# --------------------------------------------------------------------------


class RateLimiter:
    """Simple monotonic spacing limiter, shared by the Google and Meta clients."""

    def __init__(self, requests_per_second: float) -> None:
        self.min_interval = 1.0 / requests_per_second if requests_per_second > 0 else 0.0
        self._next_slot = 0.0
        self._lock = threading.Lock()

    def reserve(self) -> float:
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self.min_interval
            return max(0.0, slot - now)
