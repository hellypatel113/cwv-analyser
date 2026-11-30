"""SQLite persistence for PSI runs. One row per API call."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from cwv_analyser.psi import PageSpeedResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id          TEXT    NOT NULL,  -- groups the runs of one `cwv collect`
    url               TEXT    NOT NULL,
    strategy          TEXT    NOT NULL CHECK (strategy IN ('mobile', 'desktop')),
    fetched_at        TEXT    NOT NULL,
    performance_score REAL,
    lab_lcp_ms        REAL,
    lab_cls           REAL,
    lab_tbt_ms        REAL,
    lab_fcp_ms        REAL,
    lab_si_ms         REAL,
    field_lcp_ms      REAL,
    field_cls         REAL,
    field_inp_ms      REAL,
    field_category    TEXT,
    field_scope       TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_page ON runs (url, strategy, batch_id);
"""

_COLUMNS = ["batch_id", *PageSpeedResult.__dataclass_fields__]


def connect(path: Path | str) -> sqlite3.Connection:
    """Open the database, creating the file and schema if they don't exist."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def save_result(conn: sqlite3.Connection, batch_id: str, result: PageSpeedResult) -> None:
    row = {"batch_id": batch_id, **asdict(result)}
    placeholders = ", ".join(f":{col}" for col in _COLUMNS)
    with conn:
        conn.execute(f"INSERT INTO runs ({', '.join(_COLUMNS)}) VALUES ({placeholders})", row)


def load_runs(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM runs ORDER BY fetched_at", conn)
    df["fetched_at"] = pd.to_datetime(df["fetched_at"], utc=True, format="ISO8601")
    return df
