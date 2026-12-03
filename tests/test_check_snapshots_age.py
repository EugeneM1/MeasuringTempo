"""check_snapshots: the newest snapshot must not be too old. The other checks
compare files with each other; this one is the only way a job that has
stopped altogether gets noticed."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from tempo import check_snapshots, snapshot

NEWEST = datetime(2026, 11, 28, 20, 17, tzinfo=timezone.utc)


def write_two_days(tmp_path):
    """Two clean daily files, the newer one taken at NEWEST."""
    for taken in (NEWEST - timedelta(days=1), NEWEST):
        ts = taken.isoformat(timespec="seconds")
        rows = [
            {
                "snapshot_ts": ts, "venue": venue, "market_id": market_id, "event_id": "EVENT",
                "title": "Will it happen?", "yes_outcome": "Yes",
                "yes_bid": 0.40, "yes_ask": 0.42, "last_price": 0.41,
                "volume_24h": 1000.0, "volume_total": 5000.0, "close_time": "2027-01-01T00:00:00Z",
            }
            for venue, market_id in (("kalshi", "KXONE-1"), ("polymarket", "0xabc"))
        ]
        snapshot.write_csv(rows, tmp_path / "2026" / f"{taken:%Y-%m-%d}.csv")


def test_a_stopped_job_is_reported(tmp_path):
    write_two_days(tmp_path)
    text, count = check_snapshots.report(tmp_path, now=NEWEST + timedelta(hours=72))
    assert count == 1
    assert "the newest snapshot (2026-11-28.csv) is 72 hours old" in text
    assert "Actions tab" in text


def test_a_run_that_is_only_late_is_not_reported(tmp_path):
    # Same allowance as between two files: MAX_GAP_HOURS, not 24.
    write_two_days(tmp_path)
    limit = timedelta(hours=check_snapshots.MAX_GAP_HOURS)
    assert check_snapshots.report(tmp_path, now=NEWEST + limit)[1] == 0
    assert check_snapshots.report(tmp_path, now=NEWEST + limit + timedelta(hours=1))[1] == 1


def test_age_is_not_checked_without_a_time(tmp_path):
    # report() on its own stays a pure check of the files.
    write_two_days(tmp_path)
    assert check_snapshots.report(tmp_path)[1] == 0


def test_command_line_checks_the_age_against_the_clock(tmp_path, capsys):
    # These files are from November 2026; run for real, today is much later.
    write_two_days(tmp_path)
    with pytest.raises(SystemExit) as excinfo:
        check_snapshots.main(["--dir", str(tmp_path)])
    assert excinfo.value.code == 1
    assert "the daily job may have stopped" in capsys.readouterr().out


def test_a_snapshot_time_without_a_zone_is_read_as_utc():
    # Not something snapshot.py writes, but it must not turn the check into a crash.
    taken = [(datetime(2026, 11, 28, 20, 17), Path("2026-11-28.csv"))]
    assert check_snapshots.check_age(taken, NEWEST + timedelta(hours=2)) == []
    assert len(check_snapshots.check_age(taken, NEWEST + timedelta(hours=50))) == 1


def test_no_readable_file_has_no_age_to_report():
    assert check_snapshots.check_age([], NEWEST) == []
