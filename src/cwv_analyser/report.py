"""Matplotlib charts and a Markdown report built from the analysis tables."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

import matplotlib

matplotlib.use("Agg")  # render to files; no display needed

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import pandas as pd

from cwv_analyser.analyse import (
    METRICS,
    classify,
    detect_regressions,
    rank_by_impact,
    summarise_latest,
)

STRATEGY_COLOURS = {"mobile": "#257de0", "desktop": "#f47230"}
GOOD_COLOUR, POOR_COLOUR = "#0aac23", "#dc3c3d"
INK, MUTED = "#191919", "#666666"
# Fixed categorical order for per-page colours in trend charts (colour = page,
# line style = strategy), so a page keeps its colour from chart to chart.
PAGE_COLOURS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]

FIELD_CHART = ["field_lcp_ms", "field_cls", "field_inp_ms"]
LAB_CHART = ["lab_lcp_ms", "lab_cls", "lab_tbt_ms", "lab_fcp_ms"]
TREND_METRICS = ["performance_score", "lab_lcp_ms", "lab_tbt_ms", "lab_cls"]

plt.rcParams.update(
    {
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.edgecolor": MUTED,
        "axes.labelcolor": MUTED,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "axes.titlecolor": INK,
        "font.size": 9,
    }
)


def short_label(url: str) -> str:
    """'https://www.example.com/collections/x/' -> 'example.com/collections/x'."""
    parts = urlsplit(url)
    host = parts.netloc.removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}"


def _display(column: str, value: float) -> float:
    """Charts show milliseconds as seconds for readability."""
    return value / 1000 if METRICS[column].unit == "ms" else value


def _unit(column: str) -> str:
    return "s" if METRICS[column].unit == "ms" else ""


def plot_metric_bars(summary: pd.DataFrame, columns: list[str], title: str, path: Path) -> bool:
    """Small multiples: one panel per metric, a bar per page and strategy,
    with the good/poor thresholds drawn as reference lines."""
    columns = [c for c in columns if summary[c].notna().any()]
    if not columns:
        return False

    labels = sorted(summary["url"].unique(), key=short_label)
    strategies = [s for s in STRATEGY_COLOURS if s in set(summary["strategy"])]
    bar_height = 0.8 / len(strategies)

    fig, axes = plt.subplots(
        1, len(columns), figsize=(3.6 * len(columns), 0.6 * len(labels) + 1.8), sharey=True
    )
    axes = [axes] if len(columns) == 1 else list(axes)
    for ax, column in zip(axes, columns):
        metric = METRICS[column]
        for i, strategy in enumerate(strategies):
            rows = summary[summary["strategy"] == strategy].set_index("url")
            values = [rows[column].get(url) for url in labels]
            positions = [y + (i - (len(strategies) - 1) / 2) * bar_height for y in range(len(labels))]
            ax.barh(
                positions,
                [_display(column, v) if pd.notna(v) else 0 for v in values],
                height=bar_height * 0.9,
                color=STRATEGY_COLOURS[strategy],
                label=strategy,
            )
        for limit, colour, name in [(metric.good, GOOD_COLOUR, "good"), (metric.poor, POOR_COLOUR, "poor")]:
            ax.axvline(_display(column, limit), color=colour, linestyle="--", linewidth=1)
            ax.annotate(name, (_display(column, limit), 1.0), xycoords=("data", "axes fraction"),
                        color=colour, fontsize=7, ha="left", va="bottom", xytext=(2, 0),
                        textcoords="offset points")
        ax.set_title(metric.label, pad=14)
        ax.set_xlabel(_unit(column))
        ax.grid(axis="x", color="#e6e6e6", linewidth=0.6)
        ax.set_axisbelow(True)

    axes[0].set_yticks(range(len(labels)), [short_label(u) for u in labels])
    axes[0].invert_yaxis()
    axes[-1].legend(loc="lower right", frameon=False, fontsize=8)
    fig.suptitle(title, color=INK, fontsize=11, x=0.01, ha="left")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


def plot_trends(runs: pd.DataFrame, path: Path) -> bool:
    """Line per page/strategy over collection batches. Needs at least 2 batches."""
    if runs["batch_id"].nunique() < 2:
        return False
    per_batch = (
        runs.groupby(["url", "strategy", "batch_id"])
        .agg(fetched_at=("fetched_at", "max"), **{c: (c, "median") for c in TREND_METRICS})
        .reset_index()
        .sort_values("fetched_at")
    )
    pages = sorted(per_batch["url"].unique(), key=short_label)
    colour_of = {url: PAGE_COLOURS[i % len(PAGE_COLOURS)] for i, url in enumerate(pages)}

    fig, axes = plt.subplots(2, 2, figsize=(11, 7))
    for ax, column in zip(axes.flat, TREND_METRICS):
        for (url, strategy), group in per_batch.groupby(["url", "strategy"]):
            ax.plot(
                group["fetched_at"],
                group[column].map(lambda v: _display(column, v)),
                marker="o",
                markersize=4,
                linewidth=2,
                color=colour_of[url],
                linestyle="-" if strategy == "mobile" else ":",
                label=f"{short_label(url)} ({strategy})",
            )
        ax.set_title(METRICS[column].label)
        ax.set_ylabel(_unit(column))
        ax.grid(color="#e6e6e6", linewidth=0.6)
        locator = mdates.AutoDateLocator()
        ax.xaxis.set_major_locator(locator)
        ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))
    handles, names = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, names, loc="lower center", ncol=2, frameon=False, fontsize=7)
    fig.tight_layout(rect=(0, 0.12, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return True


def _fmt(column: str, value: float | None) -> str:
    if value is None or pd.isna(value):
        return "-"
    unit = METRICS[column].unit
    if unit == "ms":
        text = f"{value / 1000:.2f}s" if value >= 1000 else f"{value:.0f}ms"
    elif column == "performance_score":
        text = f"{value:.0f}"
    else:
        text = f"{value:.3f}"
    status = classify(column, value)
    return f"{text} ({status})" if status else text


def _table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


def build_markdown(
    summary: pd.DataFrame,
    ranking: pd.DataFrame,
    regressions: pd.DataFrame,
    charts: list[str],
    tolerance_pct: float,
) -> str:
    generated = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    collected = summary["fetched_at"].max().strftime("%Y-%m-%d")
    out = [
        "# Core Web Vitals report",
        "",
        f"Generated {generated} from PageSpeed Insights data collected {collected}. "
        "Values are the median of the runs in each page's latest collection batch.",
        "",
        "## Field data (CrUX, p75 of real Chrome users, last 28 days)",
        "",
    ]

    field_cols = ["field_lcp_ms", "field_cls", "field_inp_ms"]
    out.append(
        _table(
            ["Page", "Strategy", *(METRICS[c].label for c in field_cols), "Overall", "Scope"],
            [
                [short_label(r.url), r.strategy, *(_fmt(c, getattr(r, c)) for c in field_cols),
                 r.field_category or "-", r.field_scope or "no CrUX data"]
                for r in summary.itertuples()
            ],
        )
    )

    lab_cols = ["performance_score", "lab_lcp_ms", "lab_cls", "lab_tbt_ms", "lab_fcp_ms", "lab_si_ms"]
    out += ["", "## Lab data (Lighthouse, simulated device and network)", ""]
    out.append(
        _table(
            ["Page", "Strategy", "Runs", *(METRICS[c].label for c in lab_cols)],
            [
                [short_label(r.url), r.strategy, str(r.runs), *(_fmt(c, getattr(r, c)) for c in lab_cols)]
                for r in summary.itertuples()
            ],
        )
    )

    out += [
        "",
        "## Impact ranking",
        "",
        "Each Core Web Vital contributes how far it sits past the *good* threshold, scaled so "
        "1.0 means it is exactly on the *poor* threshold. Field values are used where CrUX has "
        "them, otherwise the lab equivalent (TBT stands in for INP). Higher = fix first.",
        "",
    ]
    out.append(
        _table(
            ["#", "Page", "Strategy", "Impact", "LCP", "CLS", "INP/TBT"],
            [
                [str(i + 1), short_label(r.url), r.strategy, f"{r.impact_score:.2f}",
                 f"{r.lcp_excess:.2f}", f"{r.cls_excess:.2f}", f"{r.interaction_excess:.2f}"]
                for i, r in enumerate(ranking.itertuples())
            ],
        )
    )

    out += ["", f"## Regressions (worse than baseline median by more than {tolerance_pct:g}%)", ""]
    if regressions.empty:
        out.append("None detected. (Needs at least two collection batches per page.)")
    else:
        out.append(
            _table(
                ["Page", "Strategy", "Metric", "Baseline", "Latest", "Change"],
                [
                    [short_label(r.url), r.strategy, METRICS[r.metric].label,
                     _fmt(r.metric, r.baseline), _fmt(r.metric, r.latest), f"{r.change_pct:+.1f}%"]
                    for r in regressions.itertuples()
                ],
            )
        )

    if charts:
        out += ["", "## Charts", ""]
        out += [f"![{name}]({name})\n" for name in charts]
    return "\n".join(out).rstrip() + "\n"


def write_report(runs: pd.DataFrame, out_dir: Path, tolerance_pct: float = 10.0) -> Path:
    """Run the full analysis and write charts + report.md into ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarise_latest(runs)
    ranking = rank_by_impact(summary)
    regressions = detect_regressions(runs, tolerance_pct)

    charts = []
    if plot_metric_bars(summary, FIELD_CHART, "Field data (CrUX p75)", out_dir / "field_metrics.png"):
        charts.append("field_metrics.png")
    if plot_metric_bars(summary, LAB_CHART, "Lab data (Lighthouse median)", out_dir / "lab_metrics.png"):
        charts.append("lab_metrics.png")
    if plot_metric_bars(summary, ["performance_score"], "Lighthouse performance score",
                        out_dir / "performance_score.png"):
        charts.append("performance_score.png")
    if plot_trends(runs, out_dir / "trends.png"):
        charts.append("trends.png")

    report_path = out_dir / "report.md"
    report_path.write_text(build_markdown(summary, ranking, regressions, charts, tolerance_pct))
    return report_path
