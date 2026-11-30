"""Client and parser for the Google PageSpeed Insights (PSI) v5 API.

A PSI response carries two very different kinds of data:

* ``loadingExperience`` - field data from the Chrome UX Report (CrUX): the
  75th percentile of what real Chrome users experienced over the last 28 days.
* ``lighthouseResult`` - lab data from a single Lighthouse run on Google's
  servers, with a simulated device and network.

This module turns one response into a flat ``PageSpeedResult`` holding both.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import requests

log = logging.getLogger(__name__)

API_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
STRATEGIES = ("mobile", "desktop")

# CrUX metric keys -> our field names.
FIELD_METRICS = {
    "LARGEST_CONTENTFUL_PAINT_MS": "field_lcp_ms",
    "CUMULATIVE_LAYOUT_SHIFT_SCORE": "field_cls",
    "INTERACTION_TO_NEXT_PAINT": "field_inp_ms",
}

# Lighthouse audit ids -> our lab field names.
LAB_AUDITS = {
    "largest-contentful-paint": "lab_lcp_ms",
    "cumulative-layout-shift": "lab_cls",
    "total-blocking-time": "lab_tbt_ms",
    "first-contentful-paint": "lab_fcp_ms",
    "speed-index": "lab_si_ms",
}

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class PSIError(RuntimeError):
    """Raised when PSI returns an error we should not (or can no longer) retry."""


@dataclass(frozen=True, slots=True)
class PageSpeedResult:
    url: str
    strategy: str
    fetched_at: str
    performance_score: float | None = None
    lab_lcp_ms: float | None = None
    lab_cls: float | None = None
    lab_tbt_ms: float | None = None
    lab_fcp_ms: float | None = None
    lab_si_ms: float | None = None
    field_lcp_ms: float | None = None
    field_cls: float | None = None
    field_inp_ms: float | None = None
    field_category: str | None = None
    field_scope: str | None = None  # "url", "origin" or None when CrUX has no data


def _parse_field(payload: dict[str, Any]) -> dict[str, Any]:
    """Extract CrUX p75 values, falling back to origin-level data if needed."""
    scope = "url"
    experience = payload.get("loadingExperience") or {}
    if experience.get("origin_fallback") or not experience.get("metrics"):
        # PSI sets origin_fallback when the page itself lacks enough traffic.
        scope = "origin"
        experience = payload.get("originLoadingExperience") or experience

    metrics = experience.get("metrics") or {}
    if not metrics:
        return {"field_scope": None}

    values: dict[str, Any] = {
        "field_category": experience.get("overall_category"),
        "field_scope": scope,
    }
    for crux_key, name in FIELD_METRICS.items():
        percentile = metrics.get(crux_key, {}).get("percentile")
        if percentile is None:
            continue
        # CrUX reports CLS multiplied by 100 as an integer (e.g. 5 == 0.05).
        values[name] = percentile / 100 if name == "field_cls" else float(percentile)
    return values


def _parse_lab(lighthouse: dict[str, Any]) -> dict[str, Any]:
    audits = lighthouse.get("audits") or {}
    values: dict[str, Any] = {
        name: audits.get(audit_id, {}).get("numericValue")
        for audit_id, name in LAB_AUDITS.items()
    }
    score = lighthouse.get("categories", {}).get("performance", {}).get("score")
    values["performance_score"] = round(score * 100, 1) if score is not None else None
    return values


def parse_response(payload: dict[str, Any], url: str, strategy: str) -> PageSpeedResult:
    """Flatten a raw PSI JSON response into a ``PageSpeedResult``.

    ``url`` is the URL we asked for, not ``finalUrl``, so redirects don't split
    one page's history across two keys.
    """
    lighthouse = payload.get("lighthouseResult") or {}
    fetched_at = (
        payload.get("analysisUTCTimestamp")
        or lighthouse.get("fetchTime")
        or datetime.now(UTC).isoformat()
    )
    return PageSpeedResult(
        url=url,
        strategy=strategy,
        fetched_at=fetched_at,
        **_parse_lab(lighthouse),
        **_parse_field(payload),
    )


class PageSpeedClient:
    """Thin PSI client with timeouts and exponential backoff on 429/5xx."""

    def __init__(
        self,
        api_key: str | None,
        *,
        timeout: float = 120,
        max_retries: int = 3,
        backoff_seconds: float = 5,
        session: requests.Session | None = None,
    ) -> None:
        self._session = session or requests.Session()
        if api_key:
            # Send the key as a header, not a query param, so it never shows up
            # in exception messages or logs that include the request URL.
            self._session.headers["X-Goog-Api-Key"] = api_key
        self._timeout = timeout
        self._max_retries = max_retries
        self._backoff = backoff_seconds

    def fetch_raw(self, url: str, strategy: str) -> dict[str, Any]:
        if strategy not in STRATEGIES:
            raise ValueError(f"strategy must be one of {STRATEGIES}, got {strategy!r}")
        params = {"url": url, "strategy": strategy, "category": "performance"}

        for attempt in range(self._max_retries + 1):
            try:
                response = self._session.get(API_URL, params=params, timeout=self._timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                reason = type(exc).__name__
            else:
                if response.ok:
                    return response.json()
                if response.status_code not in RETRYABLE_STATUS:
                    raise PSIError(f"{response.status_code}: {_error_message(response)}")
                reason = f"HTTP {response.status_code}"

            if attempt == self._max_retries:
                raise PSIError(f"giving up after {attempt + 1} attempts ({reason})")
            delay = self._backoff * 2**attempt
            log.warning("%s %s: %s, retrying in %.0fs", strategy, url, reason, delay)
            time.sleep(delay)

        raise AssertionError("unreachable")

    def fetch(self, url: str, strategy: str) -> PageSpeedResult:
        return parse_response(self.fetch_raw(url, strategy), url, strategy)


def _error_message(response: requests.Response) -> str:
    try:
        return response.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        return response.text[:200]
