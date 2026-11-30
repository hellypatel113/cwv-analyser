from cwv_analyser import store
from cwv_analyser.psi import PageSpeedResult


def test_schema_is_idempotent_and_round_trips(tmp_path):
    db = tmp_path / "cwv.db"
    store.connect(db).close()
    conn = store.connect(db)  # second create must not fail
    result = PageSpeedResult(
        url="https://example.com/", strategy="mobile",
        fetched_at="2026-01-01T00:00:00.000Z", performance_score=55.0, lab_lcp_ms=3100.0,
    )
    store.save_result(conn, "b1", result)
    runs = store.load_runs(conn)
    conn.close()

    assert len(runs) == 1
    row = runs.iloc[0]
    assert row["batch_id"] == "b1"
    assert row["lab_lcp_ms"] == 3100.0
    assert row["fetched_at"].year == 2026
