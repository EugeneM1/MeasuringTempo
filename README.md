# MeasuringTempo

How fast do prediction markets learn? A real-time, tick-level data pipeline
and research project measuring price discovery, news-reaction latency, and
calibration across Kalshi, Polymarket, and sportsbooks.

Extends Angelini & De Angelis (2026), "When Do Markets Fully Process Public
Information? Evidence from Real-Time Prediction Markets"
([arXiv:2606.07811](https://arxiv.org/abs/2606.07811)), from a single venue
to a cross-venue setting.

## Research questions

1. Which venue leads price discovery, and by how many seconds?
2. How long until a timestamped news event is fully priced in?
3. Are market prices well-calibrated probabilities?
4. Does any mispricing survive spreads, fees, and order delays?

## Layout

| Path | What |
| --- | --- |
| 01_explore.py – 04_tape.py | Phase 0: standalone, fail-loud exploration scripts (REST, WebSockets, the two-venue live tape) |
| tempo/ | Phase 1: the always-on collector package (python -m tempo.collector) |
| schema.sql | Postgres tables the raw JSONL loads into |
| watchlist.json | which markets the collector records |
| tempo/snapshot.py | daily one-row-per-market snapshot of the top markets by 24h volume on each venue (python -m tempo.snapshot) |
| snapshots/ | the daily snapshot CSVs, committed automatically by .github/workflows/daily-snapshot.yml |
| tests/ | pytest suite for everything testable offline |

## Setup

```
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env   # then fill in KALSHI_KEY_ID / KALSHI_KEY_PATH
pytest
```

Market data on both venues is public; Kalshi's WebSocket additionally needs
an API key from a verified account (data access only — this project places
no orders).

## Running the collector

```
python -m tempo.collector --once   # one session per stream, ends on the first drop
python -m tempo.collector          # run forever (needs supervise(), still a stub)
```

Fill in watchlist.json first: the collector only records the Kalshi tickers
and Polymarket tokens listed there. Every message lands in
data/raw/<stream>_<YYYY-MM-DD>.jsonl (UTC date), exactly as received plus a
recv_ts field. Set TEMPO_RAW_DIR in .env to write somewhere else.

## Daily snapshot

A GitHub Actions job runs once a day (20:17 UTC), records the 200 most-traded
open markets on each venue, and commits snapshots/YYYY/YYYY-MM-DD.csv. Prices
are dollars per $1 payout. volume_24h is contracts on Kalshi and USD on
Polymarket, so compare it within a venue, not across. This is the price
history the calibration question needs: what the market said before each
event resolved.

To check that the files collected so far are intact (no missed day, no
damaged rows), run python -m tempo.check_snapshots. It only reads snapshots/
and exits non-zero if it finds a problem.

## Status

Phase 1 in progress: collector package scaffolded; reconnect supervisor and
Postgres loader in flight. Raw order-book data cannot be backfilled, so the
collector ships before any analysis.
