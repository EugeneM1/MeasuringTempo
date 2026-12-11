"""snapshot.get_json: which failures are retried and which are raised at once.
httpx.get and time.sleep are replaced, so nothing touches the network or waits."""

import httpx
import pytest

from tempo import snapshot

URL = "https://example.test/markets"


@pytest.fixture
def http(monkeypatch):
    """Queue up responses (or exceptions) for httpx.get; records calls and sleeps."""

    class Fake:
        def __init__(self):
            self.queue = []
            self.calls = 0
            self.sleeps = []

        def get(self, url, params=None, timeout=None):
            self.calls += 1
            item = self.queue.pop(0)
            if isinstance(item, Exception):
                raise item
            status, body, *headers = item
            return httpx.Response(
                status, content=body, headers=dict(headers), request=httpx.Request("GET", url)
            )

    fake = Fake()
    monkeypatch.setattr(snapshot.httpx, "get", fake.get)
    monkeypatch.setattr(snapshot.time, "sleep", fake.sleeps.append)
    return fake


def test_returns_parsed_json_on_first_success(http):
    http.queue = [(200, b'{"events": []}')]
    assert snapshot.get_json(URL, {}) == {"events": []}
    assert http.calls == 1 and http.sleeps == []


@pytest.mark.parametrize(
    "failure",
    [(503, b"busy"), (429, b"slow down"), (200, b"<html>not json</html>"), httpx.ConnectTimeout("timed out")],
)
def test_temporary_failures_are_retried(http, failure):
    http.queue = [failure, failure, (200, b"[1, 2]")]
    assert snapshot.get_json(URL, {}) == [1, 2]
    assert http.calls == 3
    assert http.sleeps == [5, 10]  # waits a little longer each time


def test_gives_up_after_the_last_retry(http):
    http.queue = [(503, b"busy")] * snapshot.RETRIES
    with pytest.raises(httpx.HTTPStatusError):
        snapshot.get_json(URL, {})
    assert http.calls == snapshot.RETRIES


@pytest.mark.parametrize("status", [400, 401, 404])
def test_client_errors_fail_at_once(http, status):
    # The server refused this exact request; sending it again cannot help.
    http.queue = [(status, b"bad request")]
    with pytest.raises(httpx.HTTPStatusError):
        snapshot.get_json(URL, {})
    assert http.calls == 1 and http.sleeps == []


def test_waits_as_long_as_the_server_asks_when_rate_limited(http):
    # 429 = "you are sending too many requests". Retry-After: 20 means "stay
    # away for 20 seconds"; the usual 5 s wait would be refused again.
    http.queue = [(429, b"slow down", ("Retry-After", "20")), (200, b"[1]")]
    assert snapshot.get_json(URL, {}) == [1]
    assert http.sleeps == [20]


def test_a_short_retry_after_does_not_shorten_the_normal_wait(http):
    http.queue = [(503, b"busy", ("Retry-After", "1")), (503, b"busy", ("Retry-After", "0")), (200, b"[1]")]
    assert snapshot.get_json(URL, {}) == [1]
    assert http.sleeps == [5, 10]


def test_a_very_long_retry_after_is_capped(http):
    # The job has 15 minutes in total; a server asking for an hour must not
    # make it sit there until GitHub kills it.
    http.queue = [(429, b"slow down", ("Retry-After", "3600")), (200, b"[1]")]
    assert snapshot.get_json(URL, {}) == [1]
    assert http.sleeps == [snapshot.MAX_RETRY_WAIT_S]


@pytest.mark.parametrize("value", ["Wed, 09 Dec 2026 07:28:00 GMT", "soon", "-5", "nan", ""])
def test_a_retry_after_that_is_not_a_number_of_seconds_gets_the_normal_wait(http, value):
    http.queue = [(429, b"slow down", ("Retry-After", value)), (200, b"[1]")]
    assert snapshot.get_json(URL, {}) == [1]
    assert http.sleeps == [5]


def test_retry_after_is_only_read_from_an_http_error_response(http):
    # A timeout has no response to read a header from.
    assert snapshot.retry_wait(httpx.ConnectTimeout("timed out"), 2) == 10
