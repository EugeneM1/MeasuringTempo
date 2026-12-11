"""kalshi.run_once before any market data flows: the signed handshake, and
what happens when Kalshi refuses it. websockets.connect is replaced, so
nothing touches the network."""

import asyncio
import base64

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from websockets.datastructures import Headers
from websockets.exceptions import InvalidStatus
from websockets.http11 import Response

from tempo import kalshi
from tempo.config import Config
from tempo.recorder import Recorder


class ClosedAtOnce:
    """A connection the server closes cleanly before sending anything."""

    close_code = 1000

    def __init__(self):
        self.sent = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def send(self, data):
        self.sent.append(data)

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


@pytest.fixture
def key(tmp_path):
    """A fresh Ed25519 key on disk, as (private key object, path to its PEM file)."""
    private_key = ed25519.Ed25519PrivateKey.generate()
    path = tmp_path / "kalshi.pem"
    path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return private_key, str(path)


def make_config(tmp_path, key_path):
    return Config(
        kalshi_tickers=["KXONE-1"],
        polymarket_tokens=[],
        kalshi_key_id="my-key-id",
        kalshi_key_path=key_path,
        raw_dir=tmp_path / "raw",
    )


def test_handshake_sends_headers_signed_for_the_websocket_path(monkeypatch, tmp_path, key):
    private_key, key_path = key
    seen = {}

    async def connect(url, additional_headers=None, max_size=None):
        seen["url"] = url
        seen["headers"] = additional_headers
        return ClosedAtOnce()

    monkeypatch.setattr(kalshi.websockets, "connect", connect)
    asyncio.run(kalshi.run_once(make_config(tmp_path, key_path), Recorder("kalshi_ws", tmp_path / "raw")))

    headers = seen["headers"]
    assert seen["url"] == "wss://external-api-ws.kalshi.com/trade-api/ws/v2"
    assert headers["KALSHI-ACCESS-KEY"] == "my-key-id"
    # Kalshi rebuilds this exact string from the request it receives and
    # checks the signature against it: timestamp + method + path. If
    # run_once signed a different path than it connects to, or shipped a
    # different timestamp than it signed, this verify() would raise.
    signed = (headers["KALSHI-ACCESS-TIMESTAMP"] + "GET" + "/trade-api/ws/v2").encode()
    private_key.public_key().verify(base64.b64decode(headers["KALSHI-ACCESS-SIGNATURE"]), signed)


def test_rejected_handshake_raises_with_status_and_body(monkeypatch, tmp_path, key):
    _, key_path = key
    body = b'{"error":{"code":"authentication_error","message":"invalid signature"}}'

    async def connect(url, additional_headers=None, max_size=None):
        raise InvalidStatus(Response(401, "Unauthorized", Headers(), body))

    monkeypatch.setattr(kalshi.websockets, "connect", connect)
    with pytest.raises(RuntimeError) as excinfo:
        asyncio.run(kalshi.run_once(make_config(tmp_path, key_path), Recorder("kalshi_ws", tmp_path / "raw")))
    message = str(excinfo.value)
    # The status says what kind of refusal it was; the body is where the
    # venue says why. Both have to survive into the log line.
    assert "HTTP 401" in message and "invalid signature" in message
    # Nothing was received, so nothing may have been written.
    assert not (tmp_path / "raw").exists()


def test_rejected_handshake_with_a_body_that_is_not_text_still_reports(monkeypatch, tmp_path, key):
    _, key_path = key

    async def connect(url, additional_headers=None, max_size=None):
        raise InvalidStatus(Response(503, "Service Unavailable", Headers(), b"\xff\xfe gateway"))

    monkeypatch.setattr(kalshi.websockets, "connect", connect)
    with pytest.raises(RuntimeError, match="HTTP 503"):
        asyncio.run(kalshi.run_once(make_config(tmp_path, key_path), Recorder("kalshi_ws", tmp_path / "raw")))
