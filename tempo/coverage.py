"""How long do markets stay in the daily snapshots? — a check on the history.

tempo/snapshot.py keeps only the top 200 markets per venue by 24h volume, so
which markets are recorded changes from one day to the next. The calibration
question needs the same market on many days before it resolves; a market that
was in the top 200 once and never again gives a single price. This counts,
per venue, how many snapshots each market appears in:

    python -m tempo.coverage                  # read snapshots/
    python -m tempo.coverage --dir DIR        # read another directory
    python -m tempo.coverage --list 5         # also list markets in at least 5 snapshots

Standard library only, read-only: it never writes to snapshots/.

Things to know before trusting a number here:

- It counts snapshots, not calendar days. A day with two runs counts twice.
- "also in the next snapshot" compares each snapshot with the one after it.
  A low number there does not mean markets closed: a market also drops out
  simply because 200 others traded more that day, and it can come back.
- A market counts as present whatever its prices were, including a row with
  an empty bid, ask or last price.
"""

import argparse
import csv
from collections import Counter
from datetime import datetime
from pathlib import Path

Key = tuple[str, str]   # (venue, market_id): the same id on two venues is two markets


def load_all(snapshot_dir: str | Path) -> list[tuple[datetime, list[dict]]]:
    """Every snapshot file as (time taken, rows), oldest first. Empty files are skipped."""
    snapshots = []
    for path in Path(snapshot_dir).glob("*/*.csv"):
        with path.open(newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        if rows:
            snapshots.append((datetime.fromisoformat(rows[0]["snapshot_ts"]), rows))
    return sorted(snapshots, key=lambda snap: snap[0])


def appearances(snapshots: list[tuple[datetime, list[dict]]]) -> Counter:
    """How many snapshots each (venue, market_id) appears in.

    A market listed twice in one file still counts once for that snapshot.
    """
    seen: Counter = Counter()
    for _, rows in snapshots:
        seen.update({(row["venue"], row["market_id"]) for row in rows})
    return seen


def carried_over(snapshots: list[tuple[datetime, list[dict]]], venue: str) -> list[tuple[int, int]]:
    """For each snapshot but the last: (markets also in the next one, markets in this one)."""
    ids = [{row["market_id"] for row in rows if row["venue"] == venue} for _, rows in snapshots]
    return [(len(now & after), len(now)) for now, after in zip(ids, ids[1:])]


def latest_rows(snapshots: list[tuple[datetime, list[dict]]]) -> dict[Key, dict]:
    """The most recent row recorded for each market (for its title)."""
    latest: dict[Key, dict] = {}
    for _, rows in snapshots:
        for row in rows:
            latest[(row["venue"], row["market_id"])] = row
    return latest


def report(snapshot_dir: str | Path, list_at_least: int | None = None) -> str:
    snapshots = load_all(snapshot_dir)
    if not snapshots:
        raise SystemExit(f"no snapshot files under {snapshot_dir}")
    total = len(snapshots)
    seen = appearances(snapshots)
    first, last = snapshots[0][0], snapshots[-1][0]
    lines = [f"{total} snapshot(s), {first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M} UTC"]
    for venue in sorted({venue for venue, _ in seen}):
        counts = [count for (v, _), count in seen.items() if v == venue]
        how_many = Counter(counts)
        lines.append("")
        lines.append(f"{venue}: {len(counts)} different markets recorded")
        for n in range(1, total + 1):
            if how_many[n]:
                label = f"in all {total} snapshots" if n == total and total > 1 else f"in {n} snapshot(s)"
                lines.append(f"  {label:<20} {how_many[n]:>5}  ({how_many[n] / len(counts):.0%})")
        pairs = carried_over(snapshots, venue)
        if pairs:
            lines.append(
                "  also in the next snapshot: " + ", ".join(f"{kept} of {size}" for kept, size in pairs)
            )
    if list_at_least is not None:
        latest = latest_rows(snapshots)
        chosen = sorted(key for key, count in seen.items() if count >= list_at_least)
        lines.append("")
        lines.append(f"{len(chosen)} market(s) in at least {list_at_least} snapshot(s):")
        for key in chosen:
            row = latest[key]
            label = f"{row['title']} [{row['yes_outcome']}]" if row["yes_outcome"] else row["title"]
            lines.append(f"  {seen[key]:>3}  {key[0]}  {key[1]}  {label[:80]}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="How many snapshots each market appears in.")
    parser.add_argument("--dir", default="snapshots", help="snapshot directory (default: snapshots)")
    parser.add_argument(
        "--list", type=int, metavar="N", dest="list_at_least",
        help="also list every market that is in at least N snapshots",
    )
    args = parser.parse_args(argv)
    if args.list_at_least is not None and args.list_at_least < 1:
        parser.error("--list needs a number of snapshots, 1 or more")
    print(report(args.dir, args.list_at_least))


if __name__ == "__main__":
    main()
