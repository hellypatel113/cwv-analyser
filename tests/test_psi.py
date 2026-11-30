import json
from pathlib import Path

import pytest
import requests

from cwv_analyser.psi import PageSpeedClient, PSIError, parse_response

FIXTURE = Path(__file__).parent / "fixtures" / "psi_mobile_trimmed.json"


@pytest.fixture
def payload():
    return json.loads(FIXTURE.read_text())


def test_parses_lab_metrics_and_score(payload):
    result = parse_response(payload, "https://example.com/", "mobile")
    assert result.performance_score == 42.0
    assert result.lab_lcp_ms == 5000.0
    assert result.lab_cls == 0.02
    assert result.lab_tbt_ms == 700.0
    assert result.lab_fcp_ms == 2000.0
    assert result.lab_si_ms == 6000.0
    assert result.fetched_at == "2026-01-01T00:00:00.000Z"


def test_falls_back_to_origin_field_data_and_rescales_cls(payload):
    result = parse_response(payload, "https://example.com/", "mobile")
    assert result.field_scope == "origin"
    assert result.field_lcp_ms == 3000.0
    assert result.field_cls == 0.05  # CrUX sends CLS * 100
    assert result.field_inp_ms == 250.0
    assert result.field_category == "AVERAGE"


def test_prefers_url_level_field_data_when_present(payload):
    payload["loadingExperience"] = {
        "origin_fallback": False,
        "overall_category": "FAST",
        "metrics": {"LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 1800}},
    }
    result = parse_response(payload, "https://example.com/", "desktop")
    assert result.field_scope == "url"
    assert result.field_lcp_ms == 1800.0
    assert result.field_inp_ms is None


def test_no_crux_data_leaves_field_metrics_empty(payload):
    del payload["loadingExperience"]
    del payload["originLoadingExperience"]
    result = parse_response(payload, "https://example.com/", "mobile")
    assert result.field_scope is None
    assert result.field_lcp_ms is None
    assert result.lab_lcp_ms == 5000.0


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self.ok = status < 400
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.headers = {}
        self.responses = list(responses)
        self.calls = 0

    def get(self, *args, **kwargs):
        self.calls += 1
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_client_retries_429_and_timeouts_then_succeeds(payload):
    session = FakeSession(
        [FakeResponse(429, {}), requests.Timeout(), FakeResponse(200, payload)]
    )
    client = PageSpeedClient("k", session=session, backoff_seconds=0)
    result = client.fetch("https://example.com/", "mobile")
    assert session.calls == 3
    assert result.performance_score == 42.0


def test_client_does_not_retry_client_errors():
    body = {"error": {"message": "API key not valid."}}
    session = FakeSession([FakeResponse(400, body)])
    client = PageSpeedClient("k", session=session, backoff_seconds=0)
    with pytest.raises(PSIError, match="API key not valid"):
        client.fetch_raw("https://example.com/", "mobile")
    assert session.calls == 1


def test_client_gives_up_after_max_retries():
    session = FakeSession([FakeResponse(503, {})] * 3)
    client = PageSpeedClient("k", session=session, max_retries=2, backoff_seconds=0)
    with pytest.raises(PSIError, match="giving up after 3 attempts"):
        client.fetch_raw("https://example.com/", "mobile")


def test_api_key_is_sent_as_header_not_query_param():
    session = FakeSession([])
    PageSpeedClient("secret", session=session)
    assert session.headers["X-Goog-Api-Key"] == "secret"
