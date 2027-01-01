"""What did the collector record, and where are the holes? — a look at data/raw.

The collector (tempo/collector.py) appends every venue message to
data/raw/<stream>_<YYYY-MM-DD>.jsonl with a recv_ts. Tick data cannot be
fetched again later, so it is worth knowing soon after a run how much was
written and whether the stream went quiet in the middle. This reads the
files and prints, per stream, one line per file and the longest silences:

    python -m tempo.check_raw                 # data/raw, or TEMPO_RAW_DIR from .env
    python -m tempo.check_raw --dir DIR       # read another directory
    python -m tempo.check_raw --gap 300       # a silence is 300 s or more (default 60)
    python -m tempo.check_raw --top 20        # list the 20 longest per stream (default 10)

Read-only: it never writes to the raw directory, and it is safe to run while
the collector is recording.

Things to know before trusting a number here:

- A silence is the time between one recorded message and the next on the
  same stream, including across midnight (the next day's file). It is NOT
  proof that the connection dropped: a stream also goes quiet when nothing
  trades in the markets on the watchlist, and the keepalive traffic
  (Polymarket's PONG, WebSocket pings) is not recorded. A drop and a quiet
  market look the same here; the collector's log says which it was.
- The time from the last message until now is not counted: only silences
  that ended with another message are.
- recv_ts is this machine's clock when the message arrived, not the venue's.
- "unparsed frames" are the lines the Recorder wrapped as
  {"unparsed_frame": ...} because the venue sent something that was not a
  JSON object. They are data, not damage, but worth a look.
- "unreadable lines" are lines that are not JSON or have no usable recv_ts.
  One at the very end of a file usually means the collector was killed in
  the middle of writing it.
"""

import argparse
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

DEFAULT_GAP_S = 60.0   # a silence shorter than this is not listed
DEFAULT_TOP = 10       # how many silences to list per stream


@dataclass
class FileSummary:
    """What one raw file holds."""
    path: Path
    lines: int = 0                      # readable lines, each one recorded message
    first: datetime | None = None       # recv_ts of the first and last readable line
    last: datetime | None = None
    unparsed: int = 0                   # readable lines that are {"unparsed_frame": ...}
    unreadable: list[int] = field(default_factory=list)   # line numbers


@dataclass
class Silence:
    """A stretch with no recorded message on one stream."""
    start: datetime
    end: datetime

    @property
    def seconds(self) -> float:
        return (self.end - self.start).total_seconds()


def stream_and_date(path: Path) -> tuple[str, str] | None:
    """("kalshi_ws", "2026-12-11") for kalshi_ws_2026-12-11.jsonl; None for any other name."""
    stream, _, date = path.stem.rpartition("_")
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        return None
    return (stream, date) if stream else None


def recv_time(line: str) -> tuple[datetime, bool] | None:
    """(recv_ts, is it an unparsed frame?) for one line; None if the line is unreadable."""
    try:
        message = json.loads(line)
        return datetime.fromisoformat(message["recv_ts"]), "unparsed_frame" in message
    except (ValueError, KeyError, TypeError):
        # not JSON, JSON that is not an object, no recv_ts, or a recv_ts that is not a time
        return None


def read_file(
    path: Path, previous: datetime | None, min_gap_s: float
) -> tuple[FileSummary, list[Silence], datetime | None]:
    """Summarise one file. previous is the last recv_ts of the stream's file before it.

    Returns the summary, the silences of at least min_gap_s that END in this
    file, and the last recv_ts seen so far (to pass on to the next file).
    The file is read line by line, so a large one does not have to fit in memory.
    """
    summary = FileSummary(path)
    silences = []
    with path.open(encoding="utf-8", errors="replace") as f:
        for number, line in enumerate(f, start=1):
            if not line.strip():
                continue
            found = recv_time(line)
            if found is None:
                summary.unreadable.append(number)
                continue
            recv, unparsed = found
            summary.lines += 1
            summary.unparsed += unparsed
            if summary.first is None:
                summary.first = recv
            summary.last = recv
            try:
                if previous is not None and (recv - previous).total_seconds() >= min_gap_s:
                    silences.append(Silence(previous, recv))
            except TypeError:
                pass   # one time with a zone and one without: no way to measure between them
            previous = recv
    return summary, silences, previous


def duration(seconds: float) -> str:
    """90 -> '1m 30s', 7500 -> '2h 05m'."""
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    return f"{seconds // 3600}h {seconds % 3600 // 60:02d}m"


def file_line(summary: FileSummary) -> str:
    text = f"  {summary.path.name}  {summary.lines:>9,} lines"
    if summary.first is not None:
        text += f"  {summary.first:%H:%M:%S} to {summary.last:%H:%M:%S}"
    if summary.unparsed:
        text += f"  ({summary.unparsed} unparsed frame(s))"
    if summary.unreadable:
        shown = ", ".join(str(n) for n in summary.unreadable[:5])
        more = ", ..." if len(summary.unreadable) > 5 else ""
        text += f"  ({len(summary.unreadable)} unreadable line(s): line {shown}{more})"
    return text


def report(raw_dir: str | Path, min_gap_s: float = DEFAULT_GAP_S, top: int = DEFAULT_TOP) -> tuple[str, bool]:
    """The text to print, and whether any raw file was found."""
    by_stream: dict[str, list[Path]] = {}
    for path in Path(raw_dir).glob("*.jsonl"):
        named = stream_and_date(path)
        if named is not None:
            by_stream.setdefault(named[0], []).append(path)
    if not by_stream:
        return f"no <stream>_<YYYY-MM-DD>.jsonl files under {raw_dir}", False
    total = sum(len(paths) for paths in by_stream.values())
    lines = [f"{raw_dir}: {len(by_stream)} stream(s), {total} file(s); times are recv_ts"]
    for stream in sorted(by_stream):
        lines.append("")
        lines.append(stream)
        silences: list[Silence] = []
        previous = None
        # The date is the end of the name, so sorting by name is oldest first.
        for path in sorted(by_stream[stream]):
            summary, found, previous = read_file(path, previous, min_gap_s)
            silences.extend(found)
            lines.append(file_line(summary))
        if not silences:
            lines.append(f"  no silence of {duration(min_gap_s)} or more")
            continue
        longest = sorted(silences, key=lambda s: s.seconds, reverse=True)[:top]
        heading = f"  {len(silences)} silence(s) of {duration(min_gap_s)} or more"
        lines.append(heading + (f", the {len(longest)} longest:" if len(silences) > len(longest) else ":"))
        for silence in sorted(longest, key=lambda s: s.start):
            lines.append(
                f"    {silence.start:%Y-%m-%d %H:%M:%S} to {silence.end:%Y-%m-%d %H:%M:%S}"
                f"  {duration(silence.seconds):>8}"
            )
    return "\n".join(lines), True


def default_dir() -> str:
    """Where the collector writes: TEMPO_RAW_DIR (from the environment or .env), else data/raw.

    The same lookup as tempo/config.py, so this reads what the collector wrote.
    """
    from dotenv import load_dotenv   # imported here so that --dir works without the package

    load_dotenv()
    return os.environ.get("TEMPO_RAW_DIR", "data/raw")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Line counts and silences in the collector's raw JSONL files.")
    parser.add_argument("--dir", help="raw directory (default: TEMPO_RAW_DIR, or data/raw)")
    parser.add_argument(
        "--gap", type=float, default=DEFAULT_GAP_S, metavar="SECONDS",
        help=f"shortest silence worth listing (default: {DEFAULT_GAP_S:g})",
    )
    parser.add_argument(
        "--top", type=int, default=DEFAULT_TOP, metavar="N",
        help=f"how many of the longest silences to list per stream (default: {DEFAULT_TOP})",
    )
    args = parser.parse_args(argv)
    if not args.gap > 0:
        parser.error("--gap needs a number of seconds above 0")
    if args.top < 1:
        parser.error("--top needs a number, 1 or more")
    text, found = report(args.dir or default_dir(), args.gap, args.top)
    print(text)
    if not found:
        sys.exit(1)


if __name__ == "__main__":
    main()
