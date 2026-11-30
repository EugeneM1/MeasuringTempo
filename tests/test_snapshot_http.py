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
            status, body = item
            return httpx.Response(status, content=body, request=httpx.Request("GET", url))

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
