"""Venue sessions (kalshi.run_once / polymarket.run_once) against a fake
WebSocket: what gets subscribed to, and what ends up on disk. No network."""

import asyncio
import json

from tempo import kalshi, polymarket
from tempo.config import Config
from tempo.recorder import Recorder


class FakeWebSocket:
    """Plays back a fixed list of frames, then closes cleanly (code 1000)."""

    close_code = 1000

    def __init__(self, frames):
        self.frames = list(frames)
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
        if not self.frames:
            raise StopAsyncIteration
        return self.frames.pop(0)


def make_config(tmp_path):
    return Config(
        kalshi_tickers=["KXONE-1"],
        polymarket_tokens=["123"],
        kalshi_key_id="kid",
        kalshi_key_path="/keys/k.pem",
        raw_dir=tmp_path,
    )


def run_session(run_once, tmp_path, stream):
    """Run one session to its clean close; return the recorded lines."""
    recorder = Recorder(stream, raw_dir=tmp_path)
    try:
        asyncio.run(run_once(make_config(tmp_path), recorder))
    finally:
        recorder.close()
    (path,) = tmp_path.glob(f"{stream}_*.jsonl")
    return [json.loads(line) for line in path.read_text().splitlines()]


def fake_kalshi(monkeypatch, frames):
    ws = FakeWebSocket(frames)

    async def connect(url, additional_headers=None):
        return ws

    monkeypatch.setattr(kalshi.websockets, "connect", connect)
    monkeypatch.setattr(kalshi, "auth_headers", lambda *args: {"KALSHI-ACCESS-KEY": "kid"})
    return ws


def fake_polymarket(monkeypatch, frames):
    ws = FakeWebSocket(frames)
    monkeypatch.setattr(polymarket.websockets, "connect", lambda url: ws)
    return ws


def test_kalshi_subscribes_to_the_watchlist(monkeypatch, tmp_path):
    ws = fake_kalshi(monkeypatch, ['{"type": "subscribed"}'])
    run_session(kalshi.run_once, tmp_path, "kalshi_ws")
    (sent,) = ws.sent
    params = json.loads(sent)["params"]
    assert params["market_tickers"] == ["KXONE-1"]
    assert params["channels"] == ["ticker", "trade"]


def test_kalshi_records_every_frame_and_survives_bad_ones(monkeypatch, tmp_path):
    frames = [
        '{"type": "ticker", "msg": {"market_ticker": "KXONE-1"}}',
        '{"type": "error", "msg": {"code": 6}}',  # venue error: logged, not fatal
        "not json at all",                        # used to raise before recording
        '{"type": "trade", "msg": {"count": 3}}',
    ]
    fake_kalshi(monkeypatch, frames)
    lines = run_session(kalshi.run_once, tmp_path, "kalshi_ws")
    assert [l.get("type") for l in lines] == ["ticker", "error", None, "trade"]
    assert lines[2]["unparsed_frame"] == "not json at all"
    assert all("recv_ts" in l for l in lines)


def test_polymarket_subscribes_to_the_watchlist(monkeypatch, tmp_path):
    ws = fake_polymarket(monkeypatch, ['{"event_type": "book"}'])
    run_session(polymarket.run_once, tmp_path, "polymarket_ws")
    assert json.loads(ws.sent[0]) == {"assets_ids": ["123"], "type": "market"}


def test_polymarket_splits_arrays_skips_pongs_and_survives_bad_frames(monkeypatch, tmp_path):
    frames = [
        '[{"event_type": "book", "asset_id": "123"}, {"event_type": "book", "asset_id": "456"}]',
        "PONG",                                   # keepalive reply: not recorded
        "INVALID OPERATION",                      # plain text: used to end the session
        '{"event_type": "price_change"}',
    ]
    fake_polymarket(monkeypatch, frames)
    lines = run_session(polymarket.run_once, tmp_path, "polymarket_ws")
    assert [l.get("event_type") for l in lines] == ["book", "book", None, "price_change"]
    assert lines[2]["unparsed_frame"] == "INVALID OPERATION"
