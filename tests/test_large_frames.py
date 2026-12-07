"""Frames bigger than 1 MiB, against a real WebSocket server on this machine.

The fake sockets in test_sessions.py hand frames straight to run_once, so
they cannot show the websockets library's own size limit. These tests start
a small server on 127.0.0.1 (no outside network) that sends one frame larger
than the library's 1 MiB default, the way a venue's opening snapshot for a
long watchlist would, and check that the session records it instead of dying.
"""

import asyncio
import json

import pytest
import websockets
from websockets.exceptions import ConnectionClosedError

from tempo import kalshi, polymarket
from tempo.config import Config
from tempo.recorder import Recorder

LIBRARY_DEFAULT = 2**20   # what websockets.connect allows when max_size is not given
PADDING = "x" * 1024


def big_frame(event_key: str) -> str:
    """A JSON array of 1,500 events of about 1 KiB each: about 1.5 MiB as one frame."""
    frame = json.dumps([{event_key: "book", "asset_id": str(i), "pad": PADDING} for i in range(1500)])
    assert len(frame) > LIBRARY_DEFAULT
    return frame


def make_config(tmp_path):
    return Config(
        kalshi_tickers=["KXONE-1"],
        polymarket_tokens=["123"],
        kalshi_key_id="kid",
        kalshi_key_path="/keys/k.pem",
        raw_dir=tmp_path,
    )


def run_against_local_server(monkeypatch, tmp_path, module, url_name, frame, stream):
    """Run module.run_once against a server that answers the subscribe message
    with `frame` and then closes cleanly. Returns the recorded lines."""
    # A proxy configured in the environment must not be used for 127.0.0.1.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)

    async def handler(server_side):
        await server_side.recv()          # the subscribe message
        await server_side.send(frame)

    async def scenario():
        async with websockets.serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            monkeypatch.setattr(module, url_name, f"ws://127.0.0.1:{port}")
            recorder = Recorder(stream, raw_dir=tmp_path)
            try:
                await asyncio.wait_for(module.run_once(make_config(tmp_path), recorder), 10)
            finally:
                recorder.close()

    asyncio.run(scenario())
    (path,) = tmp_path.glob(f"{stream}_*.jsonl")
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_the_limit_is_well_above_the_library_default():
    assert polymarket.MAX_FRAME_BYTES >= 8 * LIBRARY_DEFAULT
    assert kalshi.MAX_FRAME_BYTES == polymarket.MAX_FRAME_BYTES


def test_polymarket_records_an_opening_snapshot_bigger_than_1_mib(monkeypatch, tmp_path):
    lines = run_against_local_server(
        monkeypatch, tmp_path, polymarket, "WS_MARKET_URL", big_frame("event_type"), "polymarket_ws"
    )
    assert len(lines) == 1500
    assert lines[0]["event_type"] == "book" and lines[-1]["asset_id"] == "1499"


def test_kalshi_records_a_frame_bigger_than_1_mib(monkeypatch, tmp_path):
    monkeypatch.setattr(kalshi, "auth_headers", lambda *args: {"KALSHI-ACCESS-KEY": "kid"})
    lines = run_against_local_server(monkeypatch, tmp_path, kalshi, "WS_URL", big_frame("type"), "kalshi_ws")
    assert len(lines) == 1500


def test_a_frame_over_our_own_limit_still_ends_the_session(monkeypatch, tmp_path):
    # The limit is raised, not removed: a frame larger than MAX_FRAME_BYTES
    # is refused by the library and the session ends with an error, which is
    # what the supervisor is there to see.
    monkeypatch.setattr(polymarket, "MAX_FRAME_BYTES", 1024)
    with pytest.raises(ConnectionClosedError):
        run_against_local_server(
            monkeypatch, tmp_path, polymarket, "WS_MARKET_URL", big_frame("event_type"), "polymarket_ws"
        )
