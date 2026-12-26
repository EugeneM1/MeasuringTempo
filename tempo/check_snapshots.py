"""Health check for the daily snapshot files — is the price history intact?

tempo/snapshot.py writes one CSV per run under snapshots/, unattended. That
history cannot be fetched again later, so a missed day or a damaged file is
worth finding the same week, not when the calibration analysis starts. This
reads every file and reports anything that looks wrong:

    python -m tempo.check_snapshots              # check snapshots/
    python -m tempo.check_snapshots --dir DIR    # check another directory

It prints one line per file, then any problems, and exits non-zero if it
found one (so it can be used as a CI step later). Standard library only,
read-only: it never writes to snapshots/.

What counts as a problem:

- a header that is not exactly snapshot.COLUMNS, or more than one
  snapshot_ts in a file (a file should be one run);
- a venue with no rows, or the same market listed twice for a venue;
- a number that does not parse, a price outside 0..1, or a bid above the ask;
- a line with too few or too many values (for example a file cut short
  half-way through a row);
- a file whose name does not start with the UTC date of its snapshot_ts;
- more than MAX_GAP_HOURS between one snapshot and the next. The gap is
  measured between run times, not calendar dates, because GitHub starts
  scheduled jobs late and the run time drifts by hours from day to day.
  A gap that ended more than GAP_ALERT_DAYS ago is still listed but no
  longer counts as a problem (see old_gaps for why);
- a newest snapshot that is itself more than MAX_GAP_HOURS old: the files
  that exist can all be fine while the daily job has quietly stopped.

An empty bid or ask is NOT a problem: it means that side of the book was
empty when the snapshot was taken.
"""

import argparse
import csv
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .snapshot import COLUMNS

VENUES = ("kalshi", "polymarket")
PRICE_COLUMNS = ("yes_bid", "yes_ask", "last_price")
NUMBER_COLUMNS = PRICE_COLUMNS + ("volume_24h", "volume_total")
MAX_GAP_HOURS = 36   # the job is daily; allow half a day of scheduling delay
GAP_ALERT_DAYS = 3   # how long a gap in the history keeps counting as a problem


def number(row: dict, column: str, problems: list[str]) -> float | None:
    """The column as a float, None if empty; records a problem if it is not a number."""
    text = row[column]
    if text == "":
        return None
    try:
        return float(text)
    except ValueError:
        problems.append(f"{row['venue']} {row['market_id']}: {column} is not a number: {text!r}")
        return None


def check_rows(rows: list[dict]) -> list[str]:
    """Problems inside one file's rows (see the module docstring for the list)."""
    problems: list[str] = []
    stamps = sorted({row["snapshot_ts"] for row in rows})
    if len(stamps) != 1:
        problems.append(f"expected one snapshot_ts, found {len(stamps)}: {stamps[:3]}")
    per_venue = Counter(row["venue"] for row in rows)
    for venue in VENUES:
        if not per_venue[venue]:
            problems.append(f"no {venue} rows")
    seen = Counter((row["venue"], row["market_id"]) for row in rows)
    for (venue, market_id), count in seen.items():
        if count > 1:
            problems.append(f"{venue} {market_id}: listed {count} times")
    for row in rows:
        values = {column: number(row, column, problems) for column in NUMBER_COLUMNS}
        for column in PRICE_COLUMNS:
            value = values[column]
            if value is not None and not 0.0 <= value <= 1.0:
                problems.append(f"{row['venue']} {row['market_id']}: {column}={value} is outside 0..1")
        bid, ask = values["yes_bid"], values["yes_ask"]
        if bid is not None and ask is not None and bid > ask:
            problems.append(f"{row['venue']} {row['market_id']}: yes_bid {bid} is above yes_ask {ask}")
    return problems


def check_file(path: Path) -> tuple[datetime | None, str, list[str]]:
    """Check one CSV. Returns (snapshot time or None, one-line summary, problems)."""
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        header = reader.fieldnames
        rows, damaged = [], []
        for row in reader:
            # csv.DictReader does not complain about a line with too few or
            # too many values: it fills the missing columns with None, or
            # collects the extras under the key None. Such a row (a write
            # that was cut short, a bad merge) cannot be checked column by
            # column, so it is reported by line number and set aside.
            if None in row or None in row.values():
                extras = row.pop(None, [])
                found = sum(value is not None for value in row.values()) + len(extras)
                damaged.append(f"line {reader.line_num}: has {found} values, expected {len(COLUMNS)}")
            else:
                rows.append(row)
    if header != COLUMNS:
        return None, "unreadable", [f"header is {header}, expected {COLUMNS}"]
    if not rows:
        return None, ("unreadable" if damaged else "empty"), damaged or ["no rows"]
    problems = damaged + check_rows(rows)
    try:
        taken = datetime.fromisoformat(rows[0]["snapshot_ts"])
    except ValueError:
        return None, "unreadable", problems + [f"snapshot_ts is not a time: {rows[0]['snapshot_ts']!r}"]
    if not path.name.startswith(f"{taken:%Y-%m-%d}"):
        problems.append(f"file name does not start with the snapshot's UTC date {taken:%Y-%m-%d}")
    per_venue = Counter(row["venue"] for row in rows)
    counts = " + ".join(f"{per_venue[venue]} {venue}" for venue in VENUES)
    return taken, f"taken {taken:%Y-%m-%d %H:%M} UTC, {counts}", problems


def find_gaps(taken: list[tuple[datetime, Path]]) -> list[tuple[datetime, str]]:
    """Consecutive snapshots too far apart, as (when the gap ended, one-line description)."""
    gaps = []
    ordered = sorted(taken)
    for (earlier, earlier_path), (later, later_path) in zip(ordered, ordered[1:]):
        hours = (later - earlier).total_seconds() / 3600
        if hours > MAX_GAP_HOURS:
            gaps.append(
                (later, f"{hours:.0f} hours with no snapshot between {earlier_path.name} and {later_path.name}")
            )
    return gaps


def check_gaps(taken: list[tuple[datetime, Path]]) -> list[str]:
    """Problems between files: consecutive snapshots too far apart."""
    return [description for _, description in find_gaps(taken)]


def old_gaps(taken: list[tuple[datetime, Path]], now: datetime) -> list[str]:
    """The gaps that ended more than GAP_ALERT_DAYS before now.

    Every other problem this module reports can be repaired, and the report
    goes back to "no problems" once it is. A missed day cannot: the prices
    were never recorded, so the gap is in the history for good. If it kept
    counting as a problem, the check would exit non-zero on every run from
    the first missed day on, the Actions run would be red every day, and a
    NEW problem would have nothing left to change. So a gap counts for
    GAP_ALERT_DAYS after the snapshot that ended it (long enough to be seen
    and for the cause to be looked into), and after that it is only listed.
    """
    old = []
    for ended, description in find_gaps(taken):
        if ended.tzinfo is None:
            ended = ended.replace(tzinfo=timezone.utc)   # snapshot.py always writes UTC
        if (now - ended).total_seconds() > GAP_ALERT_DAYS * 24 * 3600:
            old.append(description)
    return old


def check_age(taken: list[tuple[datetime, Path]], now: datetime) -> list[str]:
    """A problem if even the newest snapshot is too old: the job has stopped.

    check_gaps only compares files with each other, so it has nothing to say
    about the time since the last one. A scheduled run that GitHub drops, or
    a job that fails every day, leaves nothing behind in snapshots/ to find.
    """
    if not taken:
        return []
    newest, path = max(taken)
    if newest.tzinfo is None:
        newest = newest.replace(tzinfo=timezone.utc)   # snapshot.py always writes UTC
    hours = (now - newest).total_seconds() / 3600
    if hours <= MAX_GAP_HOURS:
        return []
    return [
        f"the newest snapshot ({path.name}) is {hours:.0f} hours old — the daily job may have "
        f"stopped; look at the Actions tab, where it can also be started by hand"
    ]


def report(snapshot_dir: str | Path, now: datetime | None = None) -> tuple[str, int]:
    """The full text report for a directory, and how many problems it lists.

    now is the time to measure the newest snapshot's age against; without it
    the age is not checked (the files are only compared with each other) and
    every gap counts as a problem however long ago it was.
    """
    paths = sorted(Path(snapshot_dir).glob("*/*.csv"))
    if not paths:
        return f"no snapshot files under {snapshot_dir}", 1
    lines, problems, taken = [], [], []
    for path in paths:
        when, summary, found = check_file(path)
        lines.append(f"{path}: {summary}")
        problems.extend(f"{path}: {problem}" for problem in found)
        if when is not None:
            taken.append((when, path))
    known = old_gaps(taken, now) if now is not None else []
    problems.extend(gap for gap in check_gaps(taken) if gap not in known)
    if now is not None:
        problems.extend(check_age(taken, now))
    lines.append("")
    if problems:
        lines.append(f"{len(problems)} problem(s) in {len(paths)} file(s):")
        lines.extend(f"  {problem}" for problem in problems)
    else:
        lines.append(f"{len(paths)} file(s), no problems found")
    if known:
        lines.append("")
        lines.append(
            f"{len(known)} older gap(s) in the history, ended more than {GAP_ALERT_DAYS} days ago "
            f"(cannot be filled in, not counted as a problem):"
        )
        lines.extend(f"  {gap}" for gap in known)
    return "\n".join(lines), len(problems)


def main(argv: list[str] | None = None, now: datetime | None = None) -> None:
    parser = argparse.ArgumentParser(description="Check the daily snapshot CSVs for gaps and bad rows.")
    parser.add_argument("--dir", default="snapshots", help="snapshot directory (default: snapshots)")
    args = parser.parse_args(argv)
    text, problem_count = report(args.dir, now or datetime.now(timezone.utc))
    print(text)
    if problem_count:
        sys.exit(1)


if __name__ == "__main__":
    main()
