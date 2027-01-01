"""One market's price across every daily snapshot — the day-by-day view.

tempo/movers.py compares two days. This follows a single market through all
the files under snapshots/, which is the shape the calibration question
needs: what the market said on each day before it resolved.

    python -m tempo.history KXPRESNOMD-28-AOC       # by market_id (exact)
    python -m tempo.history "riemann hypothesis"    # or by words in the title
    python -m tempo.history "fed hike january"      # the words can be in any order
    python -m tempo.history --dir DIR QUERY         # read another directory

If the words match more than one market, the matches are listed with their
market_id so you can run it again with the one you meant.

Standard library only, read-only: it never writes to snapshots/.

Things to know before trusting a number here:

- "price" is the same estimate tempo/movers.py uses: the bid/ask midpoint
  when the spread is at most movers.MAX_SPREAD, otherwise the last trade.
- A day marked "not in that day's snapshot" does NOT mean the market was
  closed. Each snapshot keeps only the top 200 per venue by 24h volume, so a
  market drops out on a quiet day and can come back later.
- volume_24h is contracts on Kalshi and USD on Polymarket.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

from .movers import load_snapshot, price

SEARCH_FIELDS = ("market_id", "event_id", "title", "yes_outcome")
MAX_LISTED = 25   # how many matching markets to list when the query is not specific enough


def load_all(snapshot_dir: str | Path) -> list[tuple[datetime, list[dict]]]:
    """Every snapshot file as (time taken, rows), oldest first. Empty files are skipped."""
    snapshots = []
    for path in Path(snapshot_dir).glob("*/*.csv"):
        rows = load_snapshot(path)
        if rows:
            snapshots.append((datetime.fromisoformat(rows[0]["snapshot_ts"]), rows))
    return sorted(snapshots, key=lambda snap: snap[0])


def find_markets(snapshots: list[tuple[datetime, list[dict]]], query: str) -> dict[tuple[str, str], dict]:
    """Markets matching the query, as {(venue, market_id): the latest row seen}.

    Three tries, and the first one that finds anything wins:

    1. a query equal to a market_id (ignoring upper/lower case) selects only
       that market;
    2. the query text as typed, somewhere in one market's id, event, title
       or outcome;
    3. every word of the query somewhere in those four fields, in any order
       and not necessarily next to each other. Titles are long and worded
       differently on each venue ("Will the Federal Reserve Hike rates by
       25bps at their January 2027 meeting?"), so "fed hike january" is how
       a search is typed, and step 2 alone finds nothing for it.
    """
    wanted = query.casefold()
    words = wanted.split()
    exact: dict[tuple[str, str], dict] = {}
    phrase: dict[tuple[str, str], dict] = {}
    all_words: dict[tuple[str, str], dict] = {}
    for _, rows in snapshots:
        for row in rows:
            key = (row["venue"], row["market_id"])
            fields = [row[field].casefold() for field in SEARCH_FIELDS]
            if row["market_id"].casefold() == wanted:
                exact[key] = row
            elif any(wanted in field for field in fields):
                phrase[key] = row
            elif words and all(any(word in field for field in fields) for word in words):
                all_words[key] = row
    return exact or phrase or all_words


def fmt(value: float | None) -> str:
    """A price as 0.123, or a dash when the snapshot had none."""
    return "  -  " if value is None else f"{value:.3f}"


def history_lines(snapshots: list[tuple[datetime, list[dict]]], key: tuple[str, str]) -> list[str]:
    """One line per snapshot for one market, oldest first."""
    lines = ["taken (UTC)        price    bid    ask   last   volume_24h"]
    for taken, rows in snapshots:
        row = next((r for r in rows if (r["venue"], r["market_id"]) == key), None)
        if row is None:
            lines.append(f"{taken:%Y-%m-%d %H:%M}   not in that day's snapshot")
            continue
        volume = "-" if row["volume_24h"] is None else f"{row['volume_24h']:,.0f}"
        lines.append(
            f"{taken:%Y-%m-%d %H:%M}   {fmt(price(row))}  {fmt(row['yes_bid'])}  {fmt(row['yes_ask'])}  "
            f"{fmt(row['last_price'])}  {volume:>11}"
        )
    return lines


def report(snapshot_dir: str | Path, query: str) -> tuple[str, bool]:
    """The text to print, and whether exactly one market was found."""
    snapshots = load_all(snapshot_dir)
    if not snapshots:
        return f"no snapshot files under {snapshot_dir}", False
    found = find_markets(snapshots, query)
    if not found:
        return f"no market matches {query!r} in {len(snapshots)} snapshot(s)", False
    if len(found) > 1:
        lines = [f"{len(found)} markets match {query!r} — run again with one market_id:"]
        for (venue, market_id), row in sorted(found.items())[:MAX_LISTED]:
            label = f"{row['title']} [{row['yes_outcome']}]" if row["yes_outcome"] else row["title"]
            lines.append(f"  {venue}  {market_id}  {label[:80]}")
        if len(found) > MAX_LISTED:
            lines.append(f"  ... and {len(found) - MAX_LISTED} more")
        return "\n".join(lines), False
    (key, row), = found.items()
    label = f"{row['title']} [{row['yes_outcome']}]" if row["yes_outcome"] else row["title"]
    header = [f"{key[0]}  {key[1]}", label, f"closes {row['close_time'] or 'unknown'}", ""]
    return "\n".join(header + history_lines(snapshots, key)), True


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="One market's price across every daily snapshot.")
    parser.add_argument("query", help="a market_id, or words from the market's title")
    parser.add_argument("--dir", default="snapshots", help="snapshot directory (default: snapshots)")
    args = parser.parse_args(argv)
    text, found_one = report(args.dir, args.query)
    print(text)
    if not found_one:
        sys.exit(1)


if __name__ == "__main__":
    main()
