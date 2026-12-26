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
They are only required when kalshi_tickers is not empty: recording Polymarket
alone needs no key.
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
    spaced = [v for v in value if any(ch.isspace() for ch in v)]
    if spaced:
        # A space, tab or line break that came along when the id was pasted.
        # No ticker or token id contains one, so the venue would not know
        # the market, and at best the collector logs a venue error while it
        # records nothing for it. Stopping here costs a second; finding out
        # from an empty file costs the game. repr() makes the stray
        # character visible.
        raise ValueError(
            f"{key} in {watchlist_path} has an id with a space or line break in it: "
            f"{', '.join(repr(v) for v in spaced)}"
        )
    repeated = sorted({v for v in value if value.count(v) > 1})
    if repeated:
        # Almost always a copy-paste slip; subscribing to one market twice is
        # never what was meant, so say which entry it is instead of guessing.
        raise ValueError(f"{key} in {watchlist_path} lists the same id more than once: {repeated}")
    return value


def _require_env(name: str) -> str:
    """A missing secret should say what to do, not just raise KeyError."""
    value = os.environ.get(name)
    if not value:
        raise ValueError(f"{name} is not set — copy .env.example to .env and fill it in")
    return value


def load(watchlist_path: str | Path = "watchlist.json") -> Config:
    load_dotenv()
    try:
        text = Path(watchlist_path).read_text()
    except FileNotFoundError:
        raise ValueError(
            f"watchlist file {watchlist_path} not found — run the collector from the repo root"
        ) from None
    try:
        watchlist = json.loads(text)
    except json.JSONDecodeError as exc:
        # The bare JSONDecodeError gives a line and column but not the file.
        raise ValueError(f"{watchlist_path} is not valid JSON: {exc}") from exc
    if not isinstance(watchlist, dict):
        raise ValueError(f"{watchlist_path} must contain a JSON object, got {type(watchlist).__name__}")
    # Keys starting with "_" are comments, ignored.
    unknown = {k for k in watchlist if not k.startswith("_")} - {"kalshi_tickers", "polymarket_tokens"}
    if unknown:
        raise ValueError(f"unknown keys in {watchlist_path}: {sorted(unknown)}")
    kalshi_tickers = _id_list(watchlist, "kalshi_tickers", watchlist_path)
    # The Kalshi key is only used to open the Kalshi WebSocket. Polymarket's
    # market feed is public, so a watchlist with no Kalshi tickers must not
    # demand a key the run will never use (the collector does not start the
    # Kalshi stream in that case). The two fields are then empty strings.
    need_key = bool(kalshi_tickers)
    return Config(
        kalshi_tickers=kalshi_tickers,
        polymarket_tokens=_id_list(watchlist, "polymarket_tokens", watchlist_path),
        kalshi_key_id=_require_env("KALSHI_KEY_ID") if need_key else os.environ.get("KALSHI_KEY_ID", ""),
        kalshi_key_path=_require_env("KALSHI_KEY_PATH") if need_key else os.environ.get("KALSHI_KEY_PATH", ""),
        raw_dir=Path(os.environ.get("TEMPO_RAW_DIR", "data/raw")),
    )
