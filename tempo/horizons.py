"""How far from closing are the markets in each snapshot? — a look at horizons.

The calibration question is asked at a horizon: "how good is the price one
week before the market closes?" How many rows the snapshots hold at each
horizon decides which of those questions the data can answer. This counts,
for every snapshot and venue, how long each market had left until its
close_time when the snapshot was taken:

    python -m tempo.horizons                # read snapshots/
    python -m tempo.horizons --dir DIR      # read another directory

Standard library only, read-only: it never writes to snapshots/.

Things to know before trusting a number here:

- close_time is the venue's own field (Kalshi close_time, Polymarket
  endDate): when trading is scheduled to stop. It is not when the outcome
  became known, and a venue can close a market early or move the date.
- On Kalshi, close_time is the LATEST the market may stay open, not when the
  event happens, and for a game that is days later. Measured on the 15
  snapshots up to 2026-12-12: the 185 Kalshi game and match markets
  (tickers like KXNBAGAME-26DEC12...) all have a close_time between 2.4 and
  8.2 days after the date in their ticker: about 3 days for NBA, NFL,
  college and soccer games, 7 to 8 days for tennis and test cricket. So a
  game played tonight is counted under "1-7d" here, not "under 1d", and
  "the price one day before close" asks about a day that comes after the
  game. Polymarket's endDate for a game is on the day of the game instead
  (which is why its rows do show up as "passed"). For Kalshi games, take
  the date from the ticker, not from close_time, until the snapshot
  records a better field.
- The Kalshi "passed" column has stayed at 0 (0 of 3,000 rows so far,
  against 506 of 3,000 on Polymarket), probably for the same reason: with
  a close_time that late, a market is settled and off the open list before
  the time arrives.
- "passed" means the close_time was already behind the snapshot although the
  venue still listed the market as open — for example a game under way or a
  market waiting to be settled. Those prices are often 0.99 or 0.01 and say
  more about the result than about a forecast.
- It counts rows, so a market that is in six snapshots is counted six times,
  once in each snapshot's line (usually in a nearer column each day).
- Each snapshot keeps the top 200 per venue by 24h volume. Markets about to
  close trade the most, so near horizons are over-represented compared with
  everything listed on the venue.
"""

import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .coverage import load_all

# (column label, upper limit in hours); a row goes in the first column whose
# limit is above its time left. Anything beyond the last limit is "over 1y".
BUCKETS = [("passed", 0.0), ("under 1d", 24.0), ("1-7d", 7 * 24.0), ("7-30d", 30 * 24.0), ("30d-1y", 365 * 24.0)]
BEYOND = "over 1y"
UNKNOWN = "unknown"   # close_time empty or not a time
LABELS = [label for label, _ in BUCKETS] + [BEYOND, UNKNOWN]


def as_utc(text: str) -> datetime:
    """An ISO time as an aware datetime; one written without a zone is taken as UTC."""
    moment = datetime.fromisoformat(text)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def hours_to_close(row: dict) -> float | None:
    """Hours from the snapshot to the row's close_time (negative if passed); None if unknown."""
    try:
        return (as_utc(row["close_time"]) - as_utc(row["snapshot_ts"])).total_seconds() / 3600
    except (ValueError, TypeError):
        return None


def bucket(hours: float | None) -> str:
    """The column a time-to-close belongs in."""
    if hours is None:
        return UNKNOWN
    for label, limit in BUCKETS:
        if hours < limit:
            return label
    return BEYOND


def count_rows(rows: list[dict], venue: str) -> Counter:
    """How many of one venue's rows fall in each column."""
    return Counter(bucket(hours_to_close(row)) for row in rows if row["venue"] == venue)


def report(snapshot_dir: str | Path) -> str:
    snapshots = load_all(snapshot_dir)
    if not snapshots:
        raise SystemExit(f"no snapshot files under {snapshot_dir}")
    first, last = snapshots[0][0], snapshots[-1][0]
    lines = [
        f"{len(snapshots)} snapshot(s), {first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M} UTC",
        "rows by time left until close_time when the snapshot was taken",
    ]
    heading = "".join(f"{label:>10}" for label in LABELS)
    for venue in sorted({row["venue"] for _, rows in snapshots for row in rows}):
        lines.append("")
        lines.append(f"{venue:<18}{heading}")
        total: Counter = Counter()
        for taken, rows in snapshots:
            counts = count_rows(rows, venue)
            total += counts
            lines.append(f"{taken:%Y-%m-%d %H:%M}  " + "".join(f"{counts[label]:>10}" for label in LABELS))
        if len(snapshots) > 1:
            lines.append(f"{'all snapshots':<18}" + "".join(f"{total[label]:>10}" for label in LABELS))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Time left until close for the markets in each snapshot.")
    parser.add_argument("--dir", default="snapshots", help="snapshot directory (default: snapshots)")
    args = parser.parse_args(argv)
    print(report(args.dir))


if __name__ == "__main__":
    main()
