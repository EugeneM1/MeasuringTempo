"""Config loading: watchlist + env secrets, bad input rejected with a clear error."""

import json

import pytest

from tempo import config as config_mod


def test_loads_watchlist_and_env(tmp_path, monkeypatch):
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"kalshi_tickers": ["T1"], "polymarket_tokens": ["123"]}))
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    cfg = config_mod.load(wl)
    assert cfg.kalshi_tickers == ["T1"]
    assert cfg.polymarket_tokens == ["123"]
    assert cfg.kalshi_key_id == "kid"


def test_unknown_watchlist_keys_rejected(tmp_path, monkeypatch):
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"kalshi_tickers": [], "typo_key": []}))
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    with pytest.raises(ValueError, match="typo_key"):
        config_mod.load(wl)


@pytest.mark.parametrize("bad", ["KXONE-1", [123], [""], None])
def test_watchlist_ids_must_be_lists_of_strings(tmp_path, monkeypatch, bad):
    # A bare string is the easy mistake: it would otherwise be subscribed to
    # one character at a time.
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"kalshi_tickers": bad}))
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    with pytest.raises(ValueError, match="kalshi_tickers"):
        config_mod.load(wl)


def test_missing_secret_names_the_variable(tmp_path, monkeypatch):
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"kalshi_tickers": ["T1"], "polymarket_tokens": []}))
    monkeypatch.setattr(config_mod, "load_dotenv", lambda: None)  # ignore any real .env
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.delenv("KALSHI_KEY_PATH", raising=False)
    with pytest.raises(ValueError, match="KALSHI_KEY_PATH"):
        config_mod.load(wl)


def test_polymarket_only_watchlist_needs_no_kalshi_key(tmp_path, monkeypatch):
    # Polymarket's feed is public. Someone without a Kalshi account (or
    # before the key is set up) can still record Polymarket.
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"kalshi_tickers": [], "polymarket_tokens": ["123"]}))
    monkeypatch.setattr(config_mod, "load_dotenv", lambda: None)  # ignore any real .env
    monkeypatch.delenv("KALSHI_KEY_ID", raising=False)
    monkeypatch.delenv("KALSHI_KEY_PATH", raising=False)
    cfg = config_mod.load(wl)
    assert cfg.polymarket_tokens == ["123"]
    assert (cfg.kalshi_key_id, cfg.kalshi_key_path) == ("", "")


def test_comment_keys_are_ignored(tmp_path, monkeypatch):
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"_comment": "notes", "polymarket_tokens": ["123"]}))
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    cfg = config_mod.load(wl)
    assert cfg.kalshi_tickers == [] and cfg.polymarket_tokens == ["123"]


def test_missing_watchlist_file_says_where_it_looked(tmp_path, monkeypatch):
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    with pytest.raises(ValueError, match="watchlist.json not found"):
        config_mod.load(tmp_path / "watchlist.json")


def test_invalid_json_names_the_file_and_the_line(tmp_path, monkeypatch):
    # A trailing comma is the classic hand-editing mistake; JSON forbids it.
    wl = tmp_path / "watchlist.json"
    wl.write_text('{\n  "kalshi_tickers": ["T1",],\n  "polymarket_tokens": []\n}')
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    with pytest.raises(ValueError, match=r"watchlist\.json is not valid JSON.*line 2"):
        config_mod.load(wl)


def test_repeated_id_is_rejected_and_named(tmp_path, monkeypatch):
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"polymarket_tokens": ["123", "456", "123"]}))
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    with pytest.raises(ValueError, match=r"polymarket_tokens.*more than once.*'123'"):
        config_mod.load(wl)


@pytest.mark.parametrize("bad", ["KXONE-1 ", " KXONE-1", "KXONE-1\n", "KXONE -1", "KXONE-1\t"])
def test_id_with_a_stray_space_or_line_break_is_rejected_and_shown(tmp_path, monkeypatch, bad):
    # Pasted ids pick up a trailing space or newline easily, and "KXONE-1 "
    # is not a market either venue knows: without this check the mistake
    # would show up later, as a market with nothing recorded.
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"kalshi_tickers": ["KXTWO-2", bad]}))
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    with pytest.raises(ValueError) as excinfo:
        config_mod.load(wl)
    message = str(excinfo.value)
    assert "kalshi_tickers" in message and repr(bad) in message
    assert "KXTWO-2" not in message   # only the bad id is named
