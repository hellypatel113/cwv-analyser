import math

import pandas as pd
import pytest

from cwv_analyser.analyse import (
    classify,
    detect_regressions,
    rank_by_impact,
    summarise_latest,
    threshold_excess,
)


def make_runs(rows):
    """Build a runs DataFrame like store.load_runs() returns, filling unset metrics with NaN."""
    df = pd.DataFrame(rows)
    df["id"] = range(1, len(df) + 1)
    df["fetched_at"] = pd.to_datetime(df["fetched_at"], utc=True, format="ISO8601")
    for col in [
        "performance_score", "lab_lcp_ms", "lab_cls", "lab_tbt_ms", "lab_fcp_ms",
        "lab_si_ms", "field_lcp_ms", "field_cls", "field_inp_ms",
    ]:
        if col not in df:
            df[col] = math.nan
    for col in ["field_category", "field_scope"]:
        if col not in df:
            df[col] = None
    return df


@pytest.mark.parametrize(
    ("column", "value", "expected"),
    [
        ("field_lcp_ms", 2500, "good"),  # boundary is inclusive
        ("field_lcp_ms", 2501, "needs-improvement"),
        ("field_lcp_ms", 4000, "needs-improvement"),
        ("field_lcp_ms", 4001, "poor"),
        ("field_cls", 0.1, "good"),
        ("field_cls", 0.18, "needs-improvement"),
        ("field_cls", 0.26, "poor"),
        ("field_inp_ms", 199, "good"),
        ("field_inp_ms", 500, "needs-improvement"),
        ("field_inp_ms", 501, "poor"),
        ("performance_score", 90, "good"),
        ("performance_score", 50, "needs-improvement"),
        ("performance_score", 49, "poor"),
    ],
)
def test_classify(column, value, expected):
    assert classify(column, value) == expected


def test_classify_missing_value():
    assert classify("field_lcp_ms", None) is None
    assert classify("field_lcp_ms", math.nan) is None


def test_summarise_uses_median_of_latest_batch_only():
    runs = make_runs(
        [
            {"batch_id": "b1", "url": "u", "strategy": "mobile", "fetched_at": "2026-01-01", "lab_lcp_ms": 9000},
            {"batch_id": "b2", "url": "u", "strategy": "mobile", "fetched_at": "2026-01-02", "lab_lcp_ms": 3000},
            {"batch_id": "b2", "url": "u", "strategy": "mobile", "fetched_at": "2026-01-02 00:01", "lab_lcp_ms": 4000},
            {"batch_id": "b2", "url": "u", "strategy": "mobile", "fetched_at": "2026-01-02 00:02", "lab_lcp_ms": 10000},
        ]
    )
    summary = summarise_latest(runs)
    assert len(summary) == 1
    assert summary.loc[0, "lab_lcp_ms"] == 4000  # median, robust to the 10s outlier
    assert summary.loc[0, "runs"] == 3


def test_summarise_keeps_strategies_separate():
    runs = make_runs(
        [
            {"batch_id": "b1", "url": "u", "strategy": "mobile", "fetched_at": "2026-01-01", "lab_lcp_ms": 5000},
            {"batch_id": "b1", "url": "u", "strategy": "desktop", "fetched_at": "2026-01-01", "lab_lcp_ms": 1000},
        ]
    )
    summary = summarise_latest(runs).set_index("strategy")
    assert summary.loc["mobile", "lab_lcp_ms"] == 5000
    assert summary.loc["desktop", "lab_lcp_ms"] == 1000


def regression_runs(latest_lcp, latest_score):
    return make_runs(
        [
            {"batch_id": "b1", "url": "u", "strategy": "mobile", "fetched_at": "2026-01-01",
             "lab_lcp_ms": 2000, "performance_score": 80},
            {"batch_id": "b2", "url": "u", "strategy": "mobile", "fetched_at": "2026-01-02",
             "lab_lcp_ms": 2200, "performance_score": 80},
            {"batch_id": "b3", "url": "u", "strategy": "mobile", "fetched_at": "2026-01-03",
             "lab_lcp_ms": latest_lcp, "performance_score": latest_score},
        ]
    )


def test_detects_regression_beyond_tolerance():
    # baseline median LCP = 2100; 2600 is +23.8%
    regressions = detect_regressions(regression_runs(2600, 80), tolerance_pct=10)
    assert list(regressions["metric"]) == ["lab_lcp_ms"]
    row = regressions.iloc[0]
    assert row["baseline"] == 2100
    assert row["change_pct"] == pytest.approx(23.81, abs=0.01)


def test_change_within_tolerance_is_not_a_regression():
    assert detect_regressions(regression_runs(2300, 78), tolerance_pct=10).empty


def test_improvement_is_not_a_regression():
    assert detect_regressions(regression_runs(1000, 95), tolerance_pct=10).empty


def test_score_drop_is_a_regression_because_higher_is_better():
    regressions = detect_regressions(regression_runs(2100, 60), tolerance_pct=10)
    assert list(regressions["metric"]) == ["performance_score"]
    assert regressions.iloc[0]["change_pct"] == pytest.approx(-25.0)


def test_single_batch_has_no_baseline():
    runs = make_runs(
        [{"batch_id": "b1", "url": "u", "strategy": "mobile", "fetched_at": "2026-01-01", "lab_lcp_ms": 9000}]
    )
    assert detect_regressions(runs).empty


def test_threshold_excess_scaling():
    assert threshold_excess("field_lcp_ms", 2000) == 0
    assert threshold_excess("field_lcp_ms", 4000) == 1.0  # on the poor line
    assert threshold_excess("field_cls", 0.25) == pytest.approx(1.0)
    assert threshold_excess("field_inp_ms", None) == 0


def test_rank_by_impact_orders_worst_first_and_prefers_field_data():
    summary = pd.DataFrame(
        [
            # field LCP is good even though lab LCP is bad -> field wins, low impact
            {"url": "fast", "strategy": "mobile", "field_lcp_ms": 2000, "lab_lcp_ms": 6000,
             "field_cls": 0.05, "lab_cls": 0.0, "field_inp_ms": 150, "lab_tbt_ms": 900},
            # no field data at all -> lab values used, INP falls back to TBT
            {"url": "slow", "strategy": "mobile", "field_lcp_ms": math.nan, "lab_lcp_ms": 5500,
             "field_cls": math.nan, "lab_cls": 0.175, "field_inp_ms": math.nan, "lab_tbt_ms": 600},
        ]
    )
    ranked = rank_by_impact(summary)
    assert list(ranked["url"]) == ["slow", "fast"]

    slow = ranked.iloc[0]
    assert slow["lcp_source"] == "lab_lcp_ms"
    assert slow["interaction_source"] == "lab_tbt_ms"
    assert slow["lcp_excess"] == 2.0          # (5500-2500)/1500
    assert slow["cls_excess"] == 0.5          # (0.175-0.1)/0.15
    assert slow["interaction_excess"] == 1.0  # (600-200)/400
    assert slow["impact_score"] == 3.5

    fast = ranked.iloc[1]
    assert fast["lcp_source"] == "field_lcp_ms"
    assert fast["impact_score"] == 0


def test_rank_by_impact_respects_weights():
    summary = pd.DataFrame(
        [
            {"url": "a", "strategy": "mobile", "lab_lcp_ms": 4000, "lab_cls": 0.0, "lab_tbt_ms": 0},
            {"url": "b", "strategy": "mobile", "lab_lcp_ms": 0, "lab_cls": 0.4, "lab_tbt_ms": 0},
        ]
    )
    ranked = rank_by_impact(summary, weights={"lcp": 5.0, "cls": 1.0, "interaction": 1.0})
    assert ranked.iloc[0]["url"] == "a"
