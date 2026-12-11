"""Collector startup: which streams run for a given watchlist. No network."""

import asyncio

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from tempo import collector
from tempo.config import Config


def write_key(path, key=None, password=None):
    """Write a private key as PEM (a fresh Ed25519 key unless one is given)."""
    key = key or ed25519.Ed25519PrivateKey.generate()
    encryption = (
        serialization.BestAvailableEncryption(password) if password else serialization.NoEncryption()
    )
    path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption)
    )
    return str(path)


def make_config(tmp_path, kalshi=(), polymarket=(), key_path=None):
    return Config(
        kalshi_tickers=list(kalshi),
        polymarket_tokens=list(polymarket),
        kalshi_key_id="kid",
        kalshi_key_path=key_path or write_key(tmp_path / "k.pem"),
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


def test_config_problem_exits_with_one_line_not_a_traceback(monkeypatch, tmp_path, started):
    # The real config.load(), pointed at a folder with no .env values and no
    # watchlist: whatever it complains about must reach the user as a
    # SystemExit message (printed as one line), not as a ValueError traceback.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(collector.config_mod, "load_dotenv", lambda: None)  # ignore any real .env
    with pytest.raises(SystemExit, match="cannot start the collector: watchlist file watchlist.json not found"):
        asyncio.run(collector.run(once=True))
    assert started == []


def test_missing_secret_is_reported_the_same_way(monkeypatch, tmp_path, started):
    (tmp_path / "watchlist.json").write_text('{"kalshi_tickers": ["KXONE-1"], "polymarket_tokens": []}')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(collector.config_mod, "load_dotenv", lambda: None)
    monkeypatch.delenv("KALSHI_KEY_ID", raising=False)
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    with pytest.raises(SystemExit, match="cannot start the collector: KALSHI_KEY_ID is not set"):
        asyncio.run(collector.run(once=True))
    assert started == []


def bad_key_paths(tmp_path):
    not_pem = tmp_path / "not-a-key.pem"
    not_pem.write_text("this is not a PEM file")
    return {
        "missing file": str(tmp_path / "typo.pem"),
        "not a PEM key": str(not_pem),
        "password-protected": write_key(tmp_path / "locked.pem", password=b"hunter2"),
        # A valid key of a kind Kalshi does not issue (elliptic curve P-256).
        "unsupported type": write_key(tmp_path / "ec.pem", key=ec.generate_private_key(ec.SECP256R1())),
    }


@pytest.mark.parametrize("problem", ["missing file", "not a PEM key", "password-protected", "unsupported type"])
def test_unusable_kalshi_key_stops_startup_before_any_stream(monkeypatch, tmp_path, started, problem):
    key_path = bad_key_paths(tmp_path)[problem]
    cfg = make_config(tmp_path, kalshi=["KXONE-1"], polymarket=["123"], key_path=key_path)
    monkeypatch.setattr(collector.config_mod, "load", lambda: cfg)
    with pytest.raises(SystemExit, match="KALSHI_KEY_PATH") as excinfo:
        asyncio.run(collector.run(once=True))
    assert key_path in str(excinfo.value)
    assert started == []


def test_kalshi_key_is_not_checked_when_no_kalshi_market_is_watched(monkeypatch, tmp_path, started):
    cfg = make_config(tmp_path, polymarket=["123"], key_path=str(tmp_path / "typo.pem"))
    monkeypatch.setattr(collector.config_mod, "load", lambda: cfg)
    asyncio.run(collector.run(once=True))
    assert started == ["polymarket_ws"]


def test_once_a_failing_stream_ends_the_run_and_every_file_is_closed(monkeypatch, tmp_path):
    # What --once does today when one venue's session crashes: the other
    # stream is cancelled, the error comes out of run(), and both raw files
    # are closed with what was written before the crash safely on disk.
    recorders = {}
    polymarket_cancelled = []

    async def kalshi_fails(config, recorder):
        recorders["kalshi_ws"] = recorder
        recorder.write({"type": "ticker"})
        await asyncio.sleep(0)          # let the other stream start first
        raise RuntimeError("kalshi connection lost")

    async def polymarket_stays_open(config, recorder):
        recorders["polymarket_ws"] = recorder
        recorder.write({"event_type": "book"})
        try:
            await asyncio.Event().wait()    # a healthy session: never ends on its own
        except asyncio.CancelledError:
            polymarket_cancelled.append(True)
            raise

    monkeypatch.setattr(
        collector, "STREAMS", {"kalshi_ws": kalshi_fails, "polymarket_ws": polymarket_stays_open}
    )
    cfg = make_config(tmp_path, kalshi=["KXONE-1"], polymarket=["123"])
    monkeypatch.setattr(collector.config_mod, "load", lambda: cfg)

    with pytest.raises(ExceptionGroup) as excinfo:
        asyncio.run(asyncio.wait_for(collector.run(once=True), 5))

    assert [str(exc) for exc in excinfo.value.exceptions] == ["kalshi connection lost"]
    assert polymarket_cancelled == [True]
    assert all(recorder._file is None for recorder in recorders.values())   # close() ran for both
    files = sorted(tmp_path.glob("*.jsonl"))
    assert [path.name.split("_ws_")[0] for path in files] == ["kalshi", "polymarket"]
    assert all(len(path.read_text().splitlines()) == 1 for path in files)


def test_raw_dir_that_is_really_a_file_stops_startup_before_any_stream(monkeypatch, tmp_path, started):
    # TEMPO_RAW_DIR pointing at a file: no folder can be made there. Without
    # the startup check this only fails when the first message arrives.
    not_a_dir = tmp_path / "raw"
    not_a_dir.write_text("oops")
    cfg = make_config(tmp_path, polymarket=["123"])
    cfg = Config(**{**cfg.__dict__, "raw_dir": not_a_dir})
    monkeypatch.setattr(collector.config_mod, "load", lambda: cfg)
    with pytest.raises(SystemExit, match="cannot write raw data to .*raw \\(TEMPO_RAW_DIR\\)"):
        asyncio.run(collector.run(once=True))
    assert started == []


def test_raw_dir_that_cannot_be_written_stops_startup(monkeypatch, tmp_path, started):
    # A folder that exists but refuses new files (owned by someone else, or a
    # read-only mount). Simulated, because the tests may run as root, and
    # root is allowed to write anywhere.
    def refuse(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(collector.tempfile, "TemporaryFile", refuse)
    monkeypatch.setattr(collector.config_mod, "load", lambda: make_config(tmp_path, polymarket=["123"]))
    with pytest.raises(SystemExit, match="Permission denied"):
        asyncio.run(collector.run(once=True))
    assert started == []


def test_missing_raw_dir_is_created_and_the_check_leaves_no_file_behind(monkeypatch, tmp_path, started):
    raw_dir = tmp_path / "data" / "raw"
    cfg = make_config(tmp_path, polymarket=["123"])
    cfg = Config(**{**cfg.__dict__, "raw_dir": raw_dir})
    monkeypatch.setattr(collector.config_mod, "load", lambda: cfg)
    asyncio.run(collector.run(once=True))
    assert started == ["polymarket_ws"]
    assert raw_dir.is_dir() and list(raw_dir.iterdir()) == []
