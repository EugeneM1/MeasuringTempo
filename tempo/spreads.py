"""How wide are the bid/ask spreads in each snapshot? — the cost of trading.

Research question 4 asks whether any mispricing survives spreads, fees and
delays. The spread is the first of those costs and the snapshots already
hold it: every row has the best YES bid and ask at the moment it was taken.
This summarises, for every snapshot and venue, how wide those books were:

    python -m tempo.spreads                # read snapshots/
    python -m tempo.spreads --dir DIR      # read another directory

Standard library only, read-only: it never writes to snapshots/.

The columns:

- quoted    rows with a price on both sides of the book
- no quote  rows with one side or both sides empty (no spread to measure)
- median    the middle spread among the quoted rows
- p90       nine in ten quoted rows had a spread this wide or narrower
- <=0.01    share of quoted rows with a spread of one cent or less
- >0.10     share of quoted rows wider than movers.MAX_SPREAD, where
            tempo.movers and tempo.history stop trusting the midpoint

Things to know before trusting a number here:

- The spread is yes_ask minus yes_bid, in dollars per $1 payout: buy one
  YES share at the ask, sell it straight back at the bid, and this is what
  you lose. A price difference between two venues smaller than the spreads
  you would have to cross is not a profit.
- An empty side is written differently by the two venues in the files so
  far: Polymarket leaves the cell empty, Kalshi writes a bid of 0 or an ask
  of 1. Both are read as "no quote" here, so a market with no bid does not
  show up as a huge spread.
- Fees are not in these numbers, and neither is size: the best bid and ask
  may be for a few dollars only.
- One snapshot is one instant per day, and each keeps the top 200 per venue
  by 24h volume. Those are the busiest markets; spreads across everything
  listed on a venue are wider than what is shown here.
"""

import argparse
import math
from pathlib import Path

from .coverage import load_all
from .movers import MAX_SPREAD


def spread(row: dict) -> float | None:
    """yes_ask - yes_bid for a row with a real quote on both sides, else None."""
    try:
        bid, ask = float(row["yes_bid"]), float(row["yes_ask"])
    except (ValueError, TypeError):
        return None     # empty or unreadable cell
    if bid <= 0.0 or ask >= 1.0:
        return None     # Kalshi's way of writing an empty side
    return ask - bid


def percentile(ordered: list[float], share: float) -> float:
    """The smallest value with at least `share` of the list at or below it (list must be sorted)."""
    rank = max(1, math.ceil(len(ordered) * share))
    return ordered[rank - 1]


def summary(rows: list[dict], venue: str) -> dict:
    """The numbers for one venue's rows in one snapshot (or in several, pooled)."""
    spreads = [spread(row) for row in rows if row["venue"] == venue]
    quoted = sorted(s for s in spreads if s is not None)
    result = {"quoted": len(quoted), "no_quote": len(spreads) - len(quoted)}
    if quoted:
        result["median"] = percentile(quoted, 0.5)
        result["p90"] = percentile(quoted, 0.9)
        # 1e-9: 0.57 - 0.56 is 0.010000000000000009 in floating point, and it is one cent.
        result["tight"] = sum(s <= 0.01 + 1e-9 for s in quoted) / len(quoted)
        result["wide"] = sum(s > MAX_SPREAD + 1e-9 for s in quoted) / len(quoted)
    return result


def line(label: str, numbers: dict) -> str:
    text = f"{label:<18}{numbers['quoted']:>8}{numbers['no_quote']:>10}"
    if numbers["quoted"]:
        text += f"{numbers['median']:>9.3f}{numbers['p90']:>8.3f}{numbers['tight']:>8.0%}{numbers['wide']:>8.0%}"
    return text


def report(snapshot_dir: str | Path) -> str:
    snapshots = load_all(snapshot_dir)
    if not snapshots:
        raise SystemExit(f"no snapshot files under {snapshot_dir}")
    first, last = snapshots[0][0], snapshots[-1][0]
    lines = [
        f"{len(snapshots)} snapshot(s), {first:%Y-%m-%d %H:%M} to {last:%Y-%m-%d %H:%M} UTC",
        "bid/ask spread (yes_ask - yes_bid, dollars per $1 payout) of the rows with a quote on both sides",
    ]
    heading = f"{'quoted':>8}{'no quote':>10}{'median':>9}{'p90':>8}{'<=0.01':>8}{'>' + format(MAX_SPREAD, '.2f'):>8}"
    for venue in sorted({row["venue"] for _, rows in snapshots for row in rows}):
        lines.append("")
        lines.append(f"{venue:<18}{heading}")
        for taken, rows in snapshots:
            lines.append(line(f"{taken:%Y-%m-%d %H:%M}", summary(rows, venue)))
        if len(snapshots) > 1:
            pooled = [row for _, rows in snapshots for row in rows]
            lines.append(line("all snapshots", summary(pooled, venue)))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Bid/ask spreads of the markets in each snapshot.")
    parser.add_argument("--dir", default="snapshots", help="snapshot directory (default: snapshots)")
    args = parser.parse_args(argv)
    print(report(args.dir))


if __name__ == "__main__":
    main()
