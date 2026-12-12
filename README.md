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
| tempo/check_raw.py | line counts and silences in the collector's raw files (python -m tempo.check_raw) |
| schema.sql | Postgres tables the raw JSONL loads into |
| watchlist.json | which markets the collector records |
| tempo/snapshot.py | daily one-row-per-market snapshot of the top markets by 24h volume on each venue (python -m tempo.snapshot) |
| tempo/movers.py | biggest price moves between two daily snapshots (python -m tempo.movers) |
| tempo/history.py | one market's price across every daily snapshot (python -m tempo.history QUERY) |
| tempo/horizons.py | how long the markets in each snapshot had left until they close (python -m tempo.horizons) |
| snapshots/ | the daily snapshot CSVs, committed automatically by .github/workflows/daily-snapshot.yml |
| tests/ | pytest suite for everything testable offline |

## Setup

Needs Python 3.11 or newer (the collector uses asyncio.TaskGroup, which
older versions do not have). CI and the Docker image use 3.12.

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

To see what a run recorded, run python -m tempo.check_raw. It prints how
many messages each raw file holds, the first and last time in it, and the
longest stretches in which a stream recorded nothing (60 seconds or more by
default; --gap changes that). A stretch like that is either a dropped
connection or simply a quiet market, so read it next to the collector's log.

## Running with Docker

docker-compose.yml runs the collector next to a Postgres database, for a
laptop or a VPS that should keep recording after you log out:

```
docker compose up -d --build        # build the image, start both containers
docker compose logs -f collector    # watch the collector's log
docker compose down                 # stop (recorded data and the database are kept)
```

What it expects, and what to know before relying on it:

- .env must exist (same file as in Setup). KALSHI_KEY_PATH from .env is
  ignored inside the container: the key is read from /keys/kalshi.pem.
- Your private key must be a file named kalshi.pem in ~/.kalshi. To keep it
  in another folder, set KALSHI_KEY_DIR=/that/folder in .env. The folder is
  mounted read-only.
- Raw JSONL lands in ./data/raw on the host, the same place as a run
  without Docker, so it survives the container being rebuilt.
- watchlist.json is copied into the image when it is built. After editing
  it, run docker compose up -d --build again, or the container keeps
  recording the old list.
- The container starts python -m tempo.collector without --once, so until
  supervise() is written it exits with NotImplementedError and Docker
  restarts it in a loop (restart: unless-stopped). For a single session in
  the container today: docker compose run --rm collector python -m
  tempo.collector --once
- Postgres listens on localhost:5432 only (database tempo, user tempo,
  password from POSTGRES_PASSWORD in .env, default tempo-local-only).
  schema.sql is applied the first time the database starts with an empty
  volume; later edits to schema.sql are not applied automatically. Nothing
  loads data into Postgres yet.

## Daily snapshot

A GitHub Actions job records the 200 most-traded open markets on each venue
about once a day and commits snapshots/YYYY/YYYY-MM-DD.csv (named for the
UTC date the run started; a second run on the same date is kept alongside as
YYYY-MM-DD_HHMMSS.csv instead of replacing the first). GitHub starts
scheduled jobs late and sometimes drops one, so the job has four start times
a day (02:17, 08:17, 14:17 and 20:17 UTC) and skips any that come less than
20 hours after the newest snapshot (python -m tempo.snapshot_due makes that
decision). A run started by hand from the Actions tab always takes one. Prices
are dollars per $1 payout. volume_24h is contracts on Kalshi and USD on
Polymarket, so compare it within a venue, not across. This is the price
history the calibration question needs: what the market said before each
event resolved.

To check that the files collected so far are intact (no missed day, no
damaged rows), run python -m tempo.check_snapshots. It only reads snapshots/
and exits non-zero if it finds a problem. The same check runs on GitHub
after every daily snapshot job (.github/workflows/snapshot-health.yml), so
a problem shows up as a failed run in the Actions tab.

To see how much day-by-day history is building up, run python -m
tempo.coverage. Each snapshot keeps only the 200 busiest markets per venue,
so many markets are recorded once and never again; this counts how many
snapshots each market appears in (add --list N to name the markets that are
in at least N).

To see how far from closing the recorded markets are, run python -m
tempo.horizons. It counts, per snapshot and venue, the rows that had under a
day, 1-7 days, 7-30 days, and so on left until their close_time, which shows
which "price N days before close" questions the history can answer so far.

## Status

Phase 1 in progress: collector package scaffolded; reconnect supervisor and
Postgres loader in flight. Raw order-book data cannot be backfilled, so the
collector ships before any analysis.
