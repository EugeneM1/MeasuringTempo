"""Is it time for another snapshot? — the guard behind the fallback schedule.

GitHub does not start scheduled workflows on time, and on a quiet repository
it can start them many hours late or drop a run entirely. The daily snapshot
(.github/workflows/daily-snapshot.yml) therefore has several start times a
day instead of one. This decides, at each of them, whether a snapshot is
still needed:

    python -m tempo.snapshot_due                # look in snapshots/
    python -m tempo.snapshot_due --dir DIR      # look in another directory
    python -m tempo.snapshot_due --hours 20     # how old the newest must be

It prints one line, "due=true" or "due=false" (the name=value form a GitHub
Actions step appends to $GITHUB_OUTPUT), and explains the decision on stderr
so the reason is in the Actions log. The exit code is always 0.

A snapshot is due when the newest one under the directory was taken at least
MIN_HOURS ago, judged by the snapshot_ts inside the files, not by file names
or modification times (a fresh checkout gives every file the same mtime).

It fails open: no files, or files whose time cannot be read, mean "due". A
snapshot too many costs one extra CSV; a snapshot skipped by mistake is a
day of price history that cannot be fetched again.

Standard library only, read-only: it never writes to snapshots/.
"""

import argparse
import csv
import sys
from datetime import datetime, timezone
from pathlib import Path

MIN_HOURS = 20.0   # with start times 6 hours apart this keeps runs about a day apart


def latest_snapshot_time(snapshot_dir: str | Path) -> datetime | None:
    """When the newest snapshot under the directory was taken; None if none can be read."""
    latest = None
    for path in Path(snapshot_dir).glob("*/*.csv"):
        try:
            with path.open(newline="", encoding="utf-8") as f:
                first = next(csv.DictReader(f), None)
            taken = datetime.fromisoformat(first["snapshot_ts"])
        except (OSError, UnicodeDecodeError, csv.Error, KeyError, TypeError, ValueError):
            continue   # empty, damaged or foreign file: it cannot tell us anything
        if taken.tzinfo is None:
            taken = taken.replace(tzinfo=timezone.utc)   # snapshot.py always writes UTC
        if latest is None or taken > latest:
            latest = taken
    return latest


def decide(snapshot_dir: str | Path, now: datetime, min_hours: float = MIN_HOURS) -> tuple[bool, str]:
    """(is a snapshot due?, one sentence saying why)."""
    latest = latest_snapshot_time(snapshot_dir)
    if latest is None:
        return True, f"no readable snapshot under {snapshot_dir}"
    hours = (now - latest).total_seconds() / 3600
    when = f"the newest snapshot was taken {latest:%Y-%m-%d %H:%M} UTC, {hours:.1f} hours ago"
    if hours >= min_hours:
        return True, f"{when} (at least {min_hours:g})"
    return False, f"{when} (less than {min_hours:g})"


def main(argv: list[str] | None = None, now: datetime | None = None) -> None:
    parser = argparse.ArgumentParser(description="Say whether the daily snapshot should run now.")
    parser.add_argument("--dir", default="snapshots", help="snapshot directory (default: snapshots)")
    parser.add_argument(
        "--hours", type=float, default=MIN_HOURS,
        help=f"take a snapshot when the newest is at least this old (default: {MIN_HOURS:g})",
    )
    args = parser.parse_args(argv)
    due, why = decide(args.dir, now or datetime.now(timezone.utc), args.hours)
    print(f"snapshot {'due' if due else 'not due'}: {why}", file=sys.stderr)
    print(f"due={'true' if due else 'false'}")


if __name__ == "__main__":
    main()
