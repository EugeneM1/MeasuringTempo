"""Collector configuration, loaded from watchlist.json at the repo root.

Phase 0 lesson (LEARNING.md): generic "open markets" listings don't scale —
one strike ladder floods every page. The collector therefore subscribes by
explicit identifier. watchlist.json shape:

    {
      "kalshi_tickers":    ["KXMLBGAME-26OCT07TBNYY-NYY", ...],
      "polymarket_tokens": ["10718358777413591571...", ...]
    }

Series-based auto-discovery (watch everything in KXMLBGAME as games appear)
is a planned Phase 1 extension; explicit lists keep the first deployment
simple and auditable.

Secrets stay in .env (KALSHI_KEY_ID, KALSHI_KEY_PATH), never in watchlist.json.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    kalshi_tickers: list[str]
    polymarket_tokens: list[str]
    kalshi_key_id: str
    kalshi_key_path: str
    raw_dir: Path


def _id_list(watchlist: dict, key: str, watchlist_path: str | Path) -> list[str]:
    """A watchlist entry must be a list of non-empty strings (or absent)."""
    value = watchlist.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise ValueError(f"{key} in {watchlist_path} must be a list of non-empty strings, got {value!r}")
    return value


def _require_env(name: str) -> str:
    """A missing secret should say what to do, not just raise KeyError."""
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"{name} is not set — copy .env.example to .env and fill it in")
    return value


def load(watchlist_path: str | Path = "watchlist.json") -> Config:
    load_dotenv()
    watchlist = json.loads(Path(watchlist_path).read_text())
    if not isinstance(watchlist, dict):
        raise ValueError(f"{watchlist_path} must contain a JSON object, got {type(watchlist).__name__}")
    # Keys starting with "_" are comments, ignored.
    unknown = {k for k in watchlist if not k.startswith("_")} - {"kalshi_tickers", "polymarket_tokens"}
    if unknown:
        raise ValueError(f"unknown keys in {watchlist_path}: {sorted(unknown)}")
    return Config(
        kalshi_tickers=_id_list(watchlist, "kalshi_tickers", watchlist_path),
        polymarket_tokens=_id_list(watchlist, "polymarket_tokens", watchlist_path),
        kalshi_key_id=_require_env("KALSHI_KEY_ID"),
        kalshi_key_path=_require_env("KALSHI_KEY_PATH"),
        raw_dir=Path(os.environ.get("TEMPO_RAW_DIR", "data/raw")),
    )
