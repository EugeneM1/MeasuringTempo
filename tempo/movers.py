"""Biggest price moves between two daily snapshots — a first look at the data.

tempo/snapshot.py writes one CSV per day under snapshots/. This reads the two
most recent ones (or any two you name), matches markets that appear in both,
and prints the ones whose YES price changed the most on each venue:

    python -m tempo.movers                      # two latest files in snapshots/
    python -m tempo.movers -n 20                # show 20 per venue instead of 10
    python -m tempo.movers OLD.csv NEW.csv      # compare two specific files

Standard library only, read-only: it never writes to snapshots/.

Things to know before trusting a number here:

- "Price" is the bid/ask midpoint when the market has both and the spread is
  at most MAX_SPREAD; otherwise the last traded price. The midpoint of a
  0.01 / 0.99 book is 0.50 and means nothing, so wide books fall back to the
  last trade.
- The second line of the output says when each snapshot was taken and how
  many hours apart they are. "The two latest" are usually about a day apart
  but not always: the daily job runs late on some days and misses others.
- Only markets present in BOTH files are compared. Each snapshot keeps the
  top 200 per venue by 24h volume, so a market can drop out simply because
  it got quiet. The summary line says how many matched.
- A row marked * had a close_time earlier than the snapshot that recorded it
  (for example a game already under way or waiting to be settled). Its move
  may be the result coming in, not a forecast changing — keep that apart
  when thinking about calibration.
  In practice only Polymarket rows get the mark. Kalshi sets a game's
  close_time days after the game (see tempo/horizons.py for the numbers),
  so a Kalshi game that finished between the two snapshots moves to 0.99
  or 0.01 WITHOUT a *. No mark on a Kalshi row does not mean the event was
  still undecided.
- A book with one side empty is read as a bid of 0 or an ask of 1. YES on
  offer at 0.001 with no bid is a market priced at about zero (usually one
  that is already decided), whatever its last trade was: in the snapshots
  such rows show last trades as high as 0.47, left over from before the
  result was known. With both sides empty there is only the last trade.
"""

import argparse
import csv
from datetime import datetime
from pathlib import Path

MAX_SPREAD = 0.10   # widest bid/ask gap for which the midpoint is used as the price
PRICE_FIELDS = ("yes_bid", "yes_ask", "last_price", "volume_24h", "volume_total")


def load_snapshot(path: str | Path) -> list[dict]:
    """Read one snapshot CSV; numeric columns become float, or None when empty."""
    with Path(path).open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        for field in PRICE_FIELDS:
            row[field] = float(row[field]) if row.get(field) else None
    return rows


def price(row: dict) -> float | None:
    """Best single estimate of the YES probability in one row (see module docstring)."""
    bid, ask = row["yes_bid"], row["yes_ask"]
    if bid is None and ask is None:
        return row["last_price"]
    # One side empty: nobody is bidding (so the price can be anything down
    # to 0) or nobody is offering (anything up to 1). The side that IS there
    # still limits the price, so use the edge of the range for the other.
    low = 0.0 if bid is None else bid
    high = 1.0 if ask is None else ask
    if high - low <= MAX_SPREAD:
        return (low + high) / 2
    return row["last_price"]


def closed_before_snapshot(row: dict) -> bool:
    """True when the row's close_time had already passed when it was recorded."""
    try:
        return datetime.fromisoformat(row["close_time"]) < datetime.fromisoformat(row["snapshot_ts"])
    except (ValueError, TypeError):
        return False  # missing or unreadable close_time: no claim either way


def movers(old_rows: list[dict], new_rows: list[dict]) -> list[dict]:
    """One entry per market found in both snapshots, largest absolute move first."""
    old_by_id = {(r["venue"], r["market_id"]): r for r in old_rows}
    result = []
    for new in new_rows:
        old = old_by_id.get((new["venue"], new["market_id"]))
        if old is None:
            continue
        before, after = price(old), price(new)
        if before is None or after is None:
            continue
        result.append({
            "venue": new["venue"],
            "market_id": new["market_id"],
            "title": new["title"],
            "yes_outcome": new["yes_outcome"],
            "old_price": before,
            "new_price": after,
            "change": after - before,
            "closed_before_snapshot": closed_before_snapshot(new),
        })
    return sorted(result, key=lambda m: abs(m["change"]), reverse=True)


def latest_two(snapshot_dir: str | Path) -> tuple[Path, Path]:
    """The two most recent snapshot files (older, newer), judged by snapshot_ts."""
    stamped = []
    for path in Path(snapshot_dir).glob("*/*.csv"):
        with path.open(newline="", encoding="utf-8") as f:
            first = next(csv.DictReader(f), None)
        if first and first.get("snapshot_ts"):
            stamped.append((datetime.fromisoformat(first["snapshot_ts"]), path))
    if len(stamped) < 2:
        raise SystemExit(f"need at least two snapshot files under {snapshot_dir}, found {len(stamped)}")
    stamped.sort()
    return stamped[-2][1], stamped[-1][1]


def time_between(old_rows: list[dict], new_rows: list[dict]) -> str | None:
    """One line saying when the two snapshots were taken and how far apart.

    A move over 24 hours and the same move over 54 hours are different
    facts, and the file names do not tell them apart: the daily job starts
    hours late on some days and misses others. Returns None when either
    file has no readable snapshot_ts.
    """
    try:
        older = datetime.fromisoformat(old_rows[0]["snapshot_ts"])
        newer = datetime.fromisoformat(new_rows[0]["snapshot_ts"])
        hours = (newer - older).total_seconds() / 3600
    except (IndexError, KeyError, ValueError, TypeError):
        return None
    line = f"taken {older:%Y-%m-%d %H:%M} and {newer:%Y-%m-%d %H:%M} UTC, {abs(hours):.1f} hours apart"
    if hours < 0:
        line += (
            "\nNOTE: the first file is the NEWER one, so every change below runs backwards in time"
            " (give the older file first)"
        )
    return line


def report(old_path: Path, new_path: Path, n: int) -> str:
    old_rows, new_rows = load_snapshot(old_path), load_snapshot(new_path)
    moved = movers(old_rows, new_rows)
    lines = [f"{old_path}  ->  {new_path}"]
    between = time_between(old_rows, new_rows)
    if between:
        lines.append(between)
    for venue in sorted({r["venue"] for r in new_rows}):
        rows = [m for m in moved if m["venue"] == venue]
        total = sum(1 for r in new_rows if r["venue"] == venue)
        lines.append("")
        lines.append(f"{venue}: {len(rows)} of {total} markets are in both snapshots")
        for m in rows[:n]:
            flag = "*" if m["closed_before_snapshot"] else " "
            label = f"{m['title']} [{m['yes_outcome']}]" if m["yes_outcome"] else m["title"]
            lines.append(
                f"  {m['change']:+.3f}{flag} {m['old_price']:.3f} -> {m['new_price']:.3f}  {label[:90]}"
            )
    if any(m["closed_before_snapshot"] for m in moved):
        lines.append("")
        lines.append("* close_time had already passed when the newer snapshot was taken")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Biggest YES-price moves between two snapshots.")
    parser.add_argument("files", nargs="*", help="OLD.csv NEW.csv (default: the two latest in --dir)")
    parser.add_argument("--dir", default="snapshots", help="snapshot directory (default: snapshots)")
    parser.add_argument("-n", type=int, default=10, help="rows to show per venue (default: 10)")
    args = parser.parse_args(argv)
    if len(args.files) == 2:
        old_path, new_path = Path(args.files[0]), Path(args.files[1])
    elif not args.files:
        old_path, new_path = latest_two(args.dir)
    else:
        parser.error("give exactly two files, or none")
    print(report(old_path, new_path, args.n))


if __name__ == "__main__":
    main()
