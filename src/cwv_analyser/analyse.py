"""Pure pandas analysis: thresholds, per-page summaries, regressions, impact ranking.

Nothing here touches the network or the filesystem, which keeps it easy to test.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

GOOD, NEEDS_IMPROVEMENT, POOR = "good", "needs-improvement", "poor"
PAGE_KEY = ["url", "strategy"]


@dataclass(frozen=True, slots=True)
class Metric:
    column: str
    label: str
    unit: str
    good: float  # boundary of "good" (inclusive)
    poor: float  # boundary of "poor" (exclusive): worse than this is poor
    higher_is_better: bool = False


# Field CWV thresholds are Google's published ones (web.dev/articles/vitals).
# Lab TBT/FCP/SI thresholds are Lighthouse's mobile scoring boundaries.
METRICS: dict[str, Metric] = {
    m.column: m
    for m in [
        Metric("performance_score", "Performance score", "", 90, 50, higher_is_better=True),
        Metric("field_lcp_ms", "LCP (field p75)", "ms", 2500, 4000),
        Metric("field_cls", "CLS (field p75)", "", 0.1, 0.25),
        Metric("field_inp_ms", "INP (field p75)", "ms", 200, 500),
        Metric("lab_lcp_ms", "LCP (lab)", "ms", 2500, 4000),
        Metric("lab_cls", "CLS (lab)", "", 0.1, 0.25),
        Metric("lab_tbt_ms", "TBT (lab)", "ms", 200, 600),
        Metric("lab_fcp_ms", "FCP (lab)", "ms", 1800, 3000),
        Metric("lab_si_ms", "Speed Index (lab)", "ms", 3400, 5800),
    ]
}
METRIC_COLUMNS = list(METRICS)


def _is_missing(value: float | None) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def classify(column: str, value: float | None) -> str | None:
    """Return good / needs-improvement / poor for a metric value, or None if missing."""
    if _is_missing(value):
        return None
    m = METRICS[column]
    if m.higher_is_better:
        return GOOD if value >= m.good else NEEDS_IMPROVEMENT if value >= m.poor else POOR
    return GOOD if value <= m.good else NEEDS_IMPROVEMENT if value <= m.poor else POOR


def latest_batches(runs: pd.DataFrame) -> pd.DataFrame:
    """Keep only rows from each page's most recent collection batch."""
    last_fetch = runs.groupby([*PAGE_KEY, "batch_id"])["fetched_at"].transform("max")
    newest = last_fetch.groupby([runs["url"], runs["strategy"]]).transform("max")
    return runs[last_fetch == newest]


def summarise_latest(runs: pd.DataFrame) -> pd.DataFrame:
    """One row per (url, strategy): the median of every metric in the latest batch.

    Lighthouse lab numbers vary run to run, so the median of N runs is a much
    steadier signal than any single run.
    """
    latest = latest_batches(runs)
    summary = latest.groupby(PAGE_KEY).agg(
        **{col: (col, "median") for col in METRIC_COLUMNS},
        runs=("id", "count"),
        fetched_at=("fetched_at", "max"),
        field_category=("field_category", "last"),
        field_scope=("field_scope", "last"),
    )
    return summary.reset_index()


def detect_regressions(runs: pd.DataFrame, tolerance_pct: float = 10.0) -> pd.DataFrame:
    """Compare each page's latest batch median against the median of all earlier runs.

    A metric is flagged when it got worse by more than ``tolerance_pct`` percent.
    Pages with only one batch have no baseline and are skipped.
    """
    latest_mask = runs.index.isin(latest_batches(runs).index)
    current = runs[latest_mask].groupby(PAGE_KEY)[METRIC_COLUMNS].median()
    baseline = runs[~latest_mask].groupby(PAGE_KEY)[METRIC_COLUMNS].median()

    rows = []
    for page in current.index.intersection(baseline.index):
        for column, metric in METRICS.items():
            before, after = baseline.at[page, column], current.at[page, column]
            if _is_missing(before) or _is_missing(after):
                continue
            change = _pct_change(before, after)
            worse = -change if metric.higher_is_better else change
            if worse > tolerance_pct:
                rows.append(
                    {
                        "url": page[0],
                        "strategy": page[1],
                        "metric": column,
                        "baseline": before,
                        "latest": after,
                        "change_pct": change,
                    }
                )
    columns = [*PAGE_KEY, "metric", "baseline", "latest", "change_pct"]
    return pd.DataFrame(rows, columns=columns)


def _pct_change(before: float, after: float) -> float:
    if before == 0:
        return 0.0 if after == 0 else math.copysign(math.inf, after)
    return (after - before) / abs(before) * 100


# Impact ranking: one entry per Core Web Vital. Field data is what Google uses,
# so prefer it; fall back to the closest lab equivalent when CrUX has no data.
# TBT stands in for INP in the lab because Lighthouse cannot measure INP.
IMPACT_PILLARS: dict[str, tuple[str, str]] = {
    "lcp": ("field_lcp_ms", "lab_lcp_ms"),
    "cls": ("field_cls", "lab_cls"),
    "interaction": ("field_inp_ms", "lab_tbt_ms"),
}
DEFAULT_WEIGHTS = {"lcp": 1.0, "cls": 1.0, "interaction": 1.0}


def threshold_excess(column: str, value: float | None) -> float:
    """How far past "good" a value is, scaled so 1.0 == sitting on the "poor" line.

    0 means good. Scaling by the good->poor gap puts milliseconds and unitless
    CLS on the same footing so they can be summed.
    """
    if _is_missing(value):
        return 0.0
    m = METRICS[column]
    return max(0.0, (value - m.good) / (m.poor - m.good))


def rank_by_impact(
    summary: pd.DataFrame, weights: dict[str, float] | None = None
) -> pd.DataFrame:
    """Score each page by weighted distance past the good thresholds, worst first."""
    weights = weights or DEFAULT_WEIGHTS
    records = []
    for row in summary.to_dict("records"):
        record = {"url": row["url"], "strategy": row["strategy"]}
        total = 0.0
        for pillar, (field_col, lab_col) in IMPACT_PILLARS.items():
            column = lab_col if _is_missing(row.get(field_col)) else field_col
            excess = threshold_excess(column, row.get(column))
            record[f"{pillar}_excess"] = round(excess, 3)
            record[f"{pillar}_source"] = column
            total += weights.get(pillar, 0.0) * excess
        record["impact_score"] = round(total, 3)
        records.append(record)

    ranked = pd.DataFrame(records)
    if ranked.empty:
        return ranked
    return ranked.sort_values("impact_score", ascending=False, ignore_index=True)
