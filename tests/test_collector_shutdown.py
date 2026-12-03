"""Stopping the collector on purpose: Ctrl-C (SIGINT) and docker stop (SIGTERM).

The tests send this process a real signal from inside a fake session, then
check that main() returns normally and the raw file was closed. Unix only:
Windows cannot deliver these signals to a running event loop.
"""

import asyncio
import logging
import os
import signal
import sys

import pytest

from tempo import collector
from tempo.config import Config

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")


@pytest.fixture
def session(monkeypatch, tmp_path):
    """A collector whose one stream writes a message, sends a signal, and stays open.

    Returns a dict: set session["signal"] before calling collector.main();
    afterwards it holds the Recorder and whether the session was cancelled.
    """
    state = {"signal": None, "cancelled": False}

    async def stays_open(config, recorder):
        state["recorder"] = recorder
        recorder.write({"event_type": "book"})
        os.kill(os.getpid(), state["signal"])
        try:
            await asyncio.sleep(5)      # a healthy session; 5 s only so a failure cannot hang the suite
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise
        raise AssertionError("the signal did not stop the session")

    cfg = Config(
        kalshi_tickers=[], polymarket_tokens=["123"],
        kalshi_key_id="kid", kalshi_key_path="unused.pem", raw_dir=tmp_path,
    )
    monkeypatch.setattr(collector, "STREAMS", {"kalshi_ws": stays_open, "polymarket_ws": stays_open})
    monkeypatch.setattr(collector.config_mod, "load", lambda: cfg)
    monkeypatch.setattr(sys, "argv", ["collector", "--once"])
    # main() calls logging.basicConfig; keep that from leaking into other tests.
    monkeypatch.setattr(logging, "basicConfig", lambda **kwargs: None)
    return state


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM], ids=["ctrl-c", "sigterm"])
def test_a_stop_signal_ends_main_without_a_traceback(session, tmp_path, caplog, signum):
    session["signal"] = signum
    with caplog.at_level(logging.INFO, logger="tempo.collector"):
        try:
            collector.main()            # must simply return
        except (KeyboardInterrupt, asyncio.CancelledError) as exc:
            # Caught here so a regression fails this one test; an escaped
            # KeyboardInterrupt would abort the whole pytest run instead.
            pytest.fail(f"main() let {type(exc).__name__} out: the user would see a traceback")
    assert session["cancelled"] is True
    assert session["recorder"]._file is None        # run()'s finally closed the raw file
    assert "collector stopped on request" in caplog.text
    (raw,) = tmp_path.glob("polymarket_ws_*.jsonl")
    assert len(raw.read_text().splitlines()) == 1   # what was recorded before the stop is on disk


def test_sigterm_handler_is_gone_once_the_run_is_over(session):
    # The handler belongs to one event loop. A later SIGTERM must not be
    # swallowed by a loop that no longer exists.
    before = signal.getsignal(signal.SIGTERM)
    session["signal"] = signal.SIGTERM
    collector.main()
    assert signal.getsignal(signal.SIGTERM) == before


def test_a_crash_is_still_a_crash(session, monkeypatch):
    # Only a requested stop is quiet. A session that fails must still come
    # out of main() as an error.
    async def fails(config, recorder):
        raise RuntimeError("connection lost")

    monkeypatch.setattr(collector, "STREAMS", {"kalshi_ws": fails, "polymarket_ws": fails})
    with pytest.raises(ExceptionGroup):
        collector.main()
