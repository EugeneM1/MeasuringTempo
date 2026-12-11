"""check_snapshots: a clean directory passes, and each kind of damage is named.
Files are written with the real snapshot.write_csv, so the columns always match."""

from datetime import datetime, timezone

import pytest

from tempo import check_snapshots, snapshot

# "Now" for the tests that go through main(): a few hours after the newest
# file they write, so the files do not look abandoned.
SOON_AFTER = datetime(2026, 11, 29, 1, 0, tzinfo=timezone.utc)


def row(venue="kalshi", market_id="KXONE-1", ts="2026-11-27T20:17:00+00:00", **changes):
    base = {
        "snapshot_ts": ts,
        "venue": venue,
        "market_id": market_id,
        "event_id": "EVENT",
        "title": "Will it happen?",
        "yes_outcome": "Yes",
        "yes_bid": 0.40,
        "yes_ask": 0.42,
        "last_price": 0.41,
        "volume_24h": 1000.0,
        "volume_total": 5000.0,
        "close_time": "2027-01-01T00:00:00Z",
    }
    return {**base, **changes}


def write_day(tmp_path, day, rows=None, hour=20):
    """Write one snapshot file for 2026-11-<day>, taken at <hour>:17 UTC."""
    ts = f"2026-11-{day:02d}T{hour:02d}:17:00+00:00"
    if rows is None:
        rows = [row("kalshi", "KXONE-1"), row("polymarket", "0xabc")]
    path = tmp_path / "2026" / f"2026-11-{day:02d}.csv"
    snapshot.write_csv([{**r, "snapshot_ts": ts} for r in rows], path)
    return path


def test_clean_directory_passes(tmp_path, capsys):
    write_day(tmp_path, 27)
    write_day(tmp_path, 28)
    check_snapshots.main(["--dir", str(tmp_path)], now=SOON_AFTER)  # no SystemExit
    out = capsys.readouterr().out
    assert "taken 2026-11-27 20:17 UTC, 1 kalshi + 1 polymarket" in out
    assert "2 file(s), no problems found" in out


def test_empty_bid_is_not_a_problem(tmp_path):
    # An empty side of the book is normal (17-25 rows a day in the real files).
    write_day(tmp_path, 27, [row("kalshi", "KXONE-1", yes_bid=None), row("polymarket", "0xabc")])
    assert check_snapshots.report(tmp_path)[1] == 0


@pytest.mark.parametrize(
    "rows, expected",
    [
        ([row("kalshi", "KXONE-1")], "no polymarket rows"),
        (
            [row("kalshi", "KXONE-1"), row("kalshi", "KXONE-1"), row("polymarket", "0xabc")],
            "kalshi KXONE-1: listed 2 times",
        ),
        (
            [row("kalshi", "KXONE-1", last_price=41.0), row("polymarket", "0xabc")],
            "last_price=41.0 is outside 0..1",  # cents written where dollars belong
        ),
        (
            [row("kalshi", "KXONE-1", yes_bid=0.60, yes_ask=0.55), row("polymarket", "0xabc")],
            "yes_bid 0.6 is above yes_ask 0.55",
        ),
        (
            [row("kalshi", "KXONE-1", volume_24h="lots"), row("polymarket", "0xabc")],
            "volume_24h is not a number: 'lots'",
        ),
    ],
)
def test_bad_rows_are_reported_and_exit_non_zero(tmp_path, capsys, rows, expected):
    path = write_day(tmp_path, 27, rows)
    with pytest.raises(SystemExit) as excinfo:
        check_snapshots.main(["--dir", str(tmp_path)])
    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert expected in out and str(path) in out


def test_two_runs_mixed_into_one_file_are_reported(tmp_path):
    path = tmp_path / "2026" / "2026-11-27.csv"
    snapshot.write_csv(
        [row("kalshi", "KXONE-1"), row("polymarket", "0xabc", ts="2026-11-27T21:00:00+00:00")], path
    )
    text, count = check_snapshots.report(tmp_path)
    assert count == 1 and "expected one snapshot_ts, found 2" in text


def test_wrong_header_is_reported_without_reading_further(tmp_path):
    path = tmp_path / "2026" / "2026-11-27.csv"
    path.parent.mkdir(parents=True)
    path.write_text("venue,market_id\nkalshi,KXONE-1\n")
    text, count = check_snapshots.report(tmp_path)
    assert count == 1 and "header is ['venue', 'market_id']" in text


def test_row_cut_short_is_reported_by_line_not_a_crash(tmp_path):
    # What a write interrupted half-way through a row leaves behind. The
    # checker used to stop with a TypeError here, on exactly the kind of
    # damage it exists to find.
    path = write_day(tmp_path, 27)
    path.write_text(path.read_text() + "2026-11-27T20:17:00+00:00,polymarket,0xcut,slug,Title,Yes,0.4")
    text, count = check_snapshots.report(tmp_path)
    assert count == 1 and "line 4: has 7 values, expected 12" in text
    # The intact rows are still checked and summarised.
    assert "1 kalshi + 1 polymarket" in text


def test_row_with_extra_values_is_reported(tmp_path):
    path = write_day(tmp_path, 27)
    path.write_text(path.read_text().rstrip("\n") + ",extra,more\n")
    text, count = check_snapshots.report(tmp_path)
    # The damaged polymarket row is set aside, so the venue has no rows left.
    assert count == 2
    assert "line 3: has 14 values, expected 12" in text and "no polymarket rows" in text


def test_file_with_only_damaged_rows_is_unreadable(tmp_path):
    path = tmp_path / "2026" / "2026-11-27.csv"
    path.parent.mkdir(parents=True)
    path.write_text(",".join(snapshot.COLUMNS) + "\n2026-11-27T20:17:00+00:00,kalshi\n")
    text, count = check_snapshots.report(tmp_path)
    assert count == 1 and "unreadable" in text and "line 2: has 2 values, expected 12" in text


def test_file_named_for_a_different_date_is_reported(tmp_path):
    path = write_day(tmp_path, 27)
    path.rename(path.with_name("2026-11-26.csv"))
    text, count = check_snapshots.report(tmp_path)
    assert count == 1 and "does not start with the snapshot's UTC date 2026-11-27" in text


def test_missed_day_is_reported_as_a_gap(tmp_path):
    write_day(tmp_path, 27)
    write_day(tmp_path, 29)  # nothing on the 28th: 48 hours apart
    text, count = check_snapshots.report(tmp_path)
    assert count == 1
    assert "48 hours with no snapshot between 2026-11-27.csv and 2026-11-29.csv" in text


def test_a_late_run_is_not_a_gap(tmp_path):
    # GitHub often starts the scheduled job hours late; 30 hours between two
    # daily runs is a delay, not a missed day.
    write_day(tmp_path, 27, hour=20)
    write_day(tmp_path, 29, hour=2)
    assert check_snapshots.report(tmp_path)[1] == 0


def test_empty_directory_is_a_failure(tmp_path, capsys):
    with pytest.raises(SystemExit):
        check_snapshots.main(["--dir", str(tmp_path)])
    assert "no snapshot files" in capsys.readouterr().out
