# Core Web Vitals Performance Analyser

A small Python tool that collects Google PageSpeed Insights (PSI) data for a list of
storefront URLs, keeps every run in SQLite, and turns it into a ranked, charted
Markdown report: which pages fail Core Web Vitals, by how much, and whether anything
got worse since the last run.

I built it to replace the routine of pasting URLs into pagespeed.web.dev one at a time
and copying numbers into a spreadsheet.

## Field data vs lab data

Each PSI response contains two different things, and the tool keeps them apart:

- **Field data** (`loadingExperience`, from the Chrome UX Report): the 75th percentile
  of what real Chrome users experienced over the last 28 days. This is what Google uses
  for Core Web Vitals in search. It changes slowly and only exists for pages (or
  origins) with enough traffic. When the page has too little data, PSI falls back to the
  whole origin; the report shows which scope was used.
- **Lab data** (`lighthouseResult`, from one Lighthouse run): a single synthetic test
  on a throttled device. It's available for any page and is useful for diagnosing *why*
  something is slow, but it is noisy between runs and is not what users experience.
  That's why `collect --runs N` exists: the analysis uses the median of N runs.

Lighthouse can't measure INP (it needs real interactions), so Total Blocking Time is
the lab stand-in for interactivity.

## What it measures

| Metric | Source | Good | Poor |
|---|---|---|---|
| LCP | field p75 + lab | <= 2.5s | > 4s |
| CLS | field p75 + lab | <= 0.1 | > 0.25 |
| INP | field p75 only | <= 200ms | > 500ms |
| TBT | lab only | <= 200ms | > 600ms |
| FCP | lab only | <= 1.8s | > 3s |
| Speed Index | lab only | <= 3.4s | > 5.8s |
| Performance score | lab | >= 90 | < 50 |

Field thresholds are Google's published Core Web Vitals thresholds. The lab-only
thresholds are Lighthouse's mobile scoring boundaries, applied to desktop runs too
for simplicity (Lighthouse's desktop boundaries are stricter).

## Architecture

```
urls.txt ──> cli.py collect ──> psi.py ──> PSI v5 API
                                  │  parse_response(): flat PageSpeedResult
                                  v
                               store.py ──> data/cwv.db  (runs table, one row per API call)
                                  │
             cli.py report ───────┘ load_runs() -> pandas DataFrame
                                  v
                               analyse.py   classify / summarise_latest /
                                  │         detect_regressions / rank_by_impact
                                  v
                               report.py ──> reports/*.png + reports/report.md
```

- `src/cwv_analyser/psi.py`: API client. Sends the key in the `X-Goog-Api-Key` header
  (so it never appears in a logged URL), uses a 120s timeout, and retries 429/5xx and
  network timeouts with exponential backoff. Other 4xx errors fail fast.
- `src/cwv_analyser/store.py`: SQLite schema (created idempotently) and load into pandas.
  Every `collect` call gets a `batch_id`, so repeated runs from one session can be
  grouped and compared against earlier sessions.
- `src/cwv_analyser/analyse.py`: pure functions with no I/O, which is where most of the
  tests are.
  - `summarise_latest`: median of each metric in each page's latest batch.
  - `detect_regressions`: latest batch median vs the median of all earlier runs for the
    same page and strategy; flags anything worse by more than `--tolerance` percent.
  - `rank_by_impact`: for LCP, CLS and INP (TBT in the lab), measures how far the value
    is past "good", scaled so `1.0` means it sits exactly on the "poor" threshold. That
    puts milliseconds and unitless CLS on the same scale so they can be summed (equal
    weights by default). Field values are used when CrUX has them, otherwise lab values.
- `src/cwv_analyser/report.py`: matplotlib charts (bars per page vs threshold lines; trend
  lines once there are two or more batches) and the Markdown report.
- `src/cwv_analyser/cli.py`: `argparse` entry point exposed as the `cwv` command.

## Setup

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
export PAGESPEED_API_KEY=...   # Google Cloud API key with the PageSpeed Insights API enabled
```

## Usage

```bash
# Test every URL in urls.txt, mobile and desktop, twice each (median of 2)
uv run cwv collect --strategy both --runs 2

# Or test specific URLs
uv run cwv collect https://example.com/ --strategy mobile --runs 3

# Print the impact ranking
uv run cwv analyse

# Write charts and reports/report.md (regression tolerance 10% by default)
uv run cwv report --tolerance 10

# Tests
uv run pytest
```

A failed URL is logged and skipped; the rest of the batch carries on. Each PSI call
takes roughly 20-60 seconds, so 3 URLs x 2 strategies x 2 runs takes several minutes.

## Sample results

Not available yet. The first collection run (2026-11-30) failed because Google rejected
the API key (`400 API key not valid`), so there is no real data in this repo yet. The
report and charts will be generated into `reports/` and summarised here after a successful
`collect`. I'm not including example numbers in the meantime.

## What I'd add next

- Pull CrUX history from the CrUX History API so field trends cover months, not just
  the dates this tool happened to run.
- Store the LCP element and the LCP phase breakdown (TTFB, load delay, load time, render
  delay) from the Lighthouse result, since that's what tells you what to fix.
- Use Lighthouse's desktop thresholds for desktop runs.
- Run `collect` on a schedule (GitHub Actions cron) and fail the job on regressions.
- Group URLs by page template (home, collection, product) and compare templates, which
  matches how Shopify themes are actually built and fixed.
