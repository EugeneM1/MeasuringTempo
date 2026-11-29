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
    wl.write_text(json.dumps({"kalshi_tickers": [], "polymarket_tokens": []}))
    monkeypatch.setattr(config_mod, "load_dotenv", lambda: None)  # ignore any real .env
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.delenv("KALSHI_KEY_PATH", raising=False)
    with pytest.raises(ValueError, match="KALSHI_KEY_PATH"):
        config_mod.load(wl)


def test_comment_keys_are_ignored(tmp_path, monkeypatch):
    wl = tmp_path / "watchlist.json"
    wl.write_text(json.dumps({"_comment": "notes", "polymarket_tokens": ["123"]}))
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    cfg = config_mod.load(wl)
    assert cfg.kalshi_tickers == [] and cfg.polymarket_tokens == ["123"]
