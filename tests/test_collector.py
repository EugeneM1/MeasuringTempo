"""Collector startup: which streams run for a given watchlist. No network."""

import asyncio

import pytest

from tempo import collector
from tempo.config import Config


def make_config(tmp_path, kalshi=(), polymarket=()):
    return Config(
        kalshi_tickers=list(kalshi),
        polymarket_tokens=list(polymarket),
        kalshi_key_id="kid",
        kalshi_key_path="/keys/k.pem",
        raw_dir=tmp_path,
    )


@pytest.fixture
def started(monkeypatch):
    """Replace both venue sessions with fakes that record that they ran."""
    ran = []

    def fake(name):
        async def run_once(config, recorder):
            ran.append(name)

        return run_once

    monkeypatch.setattr(collector, "STREAMS", {n: fake(n) for n in collector.STREAMS})
    return ran


def test_every_stream_declares_what_it_watches():
    assert set(collector.WATCHED) == set(collector.STREAMS)


def test_once_runs_every_stream_with_a_watchlist(monkeypatch, tmp_path, started):
    cfg = make_config(tmp_path, kalshi=["KXONE-1"], polymarket=["123"])
    monkeypatch.setattr(collector.config_mod, "load", lambda: cfg)
    asyncio.run(collector.run(once=True))
    assert sorted(started) == ["kalshi_ws", "polymarket_ws"]


def test_stream_with_empty_watchlist_is_not_started(monkeypatch, tmp_path, started):
    cfg = make_config(tmp_path, polymarket=["123"])
    monkeypatch.setattr(collector.config_mod, "load", lambda: cfg)
    asyncio.run(collector.run(once=True))
    assert started == ["polymarket_ws"]


def test_empty_watchlist_exits_with_a_clear_message(monkeypatch, tmp_path, started):
    monkeypatch.setattr(collector.config_mod, "load", lambda: make_config(tmp_path))
    with pytest.raises(SystemExit, match="no markets"):
        asyncio.run(collector.run(once=True))
    assert started == []
