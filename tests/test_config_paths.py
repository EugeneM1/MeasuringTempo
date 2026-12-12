"""Paths read from .env: ~ means the home folder, and an empty value means unset.

A shell expands ~ before a program sees it; python-dotenv does not, so the
collector has to. See config._env_path for what goes wrong otherwise."""

import json
from pathlib import Path

import pytest

from tempo import config as config_mod


@pytest.fixture
def watchlist(tmp_path, monkeypatch):
    """A watchlist with one Kalshi ticker, a fake home folder, and no real .env."""
    monkeypatch.setattr(config_mod, "load_dotenv", lambda: None)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))   # what Windows uses for ~
    monkeypatch.setenv("KALSHI_KEY_ID", "kid")
    monkeypatch.setenv("KALSHI_KEY_PATH", "/keys/k.pem")
    monkeypatch.delenv("TEMPO_RAW_DIR", raising=False)
    path = tmp_path / "watchlist.json"
    path.write_text(json.dumps({"kalshi_tickers": ["T1"], "polymarket_tokens": ["123"]}))
    return path


def test_tilde_in_the_key_path_means_the_home_folder(watchlist, tmp_path, monkeypatch):
    monkeypatch.setenv("KALSHI_KEY_PATH", "~/.kalshi/key.pem")
    cfg = config_mod.load(watchlist)
    assert Path(cfg.kalshi_key_path) == tmp_path / "home" / ".kalshi" / "key.pem"


def test_tilde_in_the_raw_dir_means_the_home_folder(watchlist, tmp_path, monkeypatch):
    # Unexpanded, this would create a folder literally named "~" in the repo.
    monkeypatch.setenv("TEMPO_RAW_DIR", "~/tempo-data")
    assert config_mod.load(watchlist).raw_dir == tmp_path / "home" / "tempo-data"


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_raw_dir_falls_back_to_the_default(watchlist, monkeypatch, value):
    # "TEMPO_RAW_DIR=" in .env sets an empty string; Path("") is the current
    # directory, so the raw files would be written into the repo root.
    monkeypatch.setenv("TEMPO_RAW_DIR", value)
    assert config_mod.load(watchlist).raw_dir == Path("data/raw")


def test_ordinary_paths_are_left_alone(watchlist, monkeypatch):
    monkeypatch.setenv("TEMPO_RAW_DIR", "/mnt/disk/raw")
    cfg = config_mod.load(watchlist)
    assert cfg.raw_dir == Path("/mnt/disk/raw")
    assert cfg.kalshi_key_path == "/keys/k.pem"


def test_a_blank_key_path_is_still_reported_as_missing(watchlist, monkeypatch):
    monkeypatch.setenv("KALSHI_KEY_PATH", "")
    with pytest.raises(ValueError, match="KALSHI_KEY_PATH is not set"):
        config_mod.load(watchlist)
