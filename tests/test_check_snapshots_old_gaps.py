"""check_snapshots: a gap in the history stops counting as a problem after
GAP_ALERT_DAYS. A missed day can never be filled in, so without this the
check (and the Snapshot health run on GitHub) would fail on every run for
good, and the next real problem would go unnoticed."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from tempo import check_snapshots, snapshot

GAP = "48 hours with no snapshot between 2026-11-27.csv and 2026-11-29.csv"
ENDED = datetime(2026, 11, 29, 20, 17, tzinfo=timezone.utc)   # the snapshot that ended that gap


def write_days(tmp_path, dates):
    """One clean file per date ("2026-11-27", ...), each taken at 20:17 UTC."""
    for date in dates:
        rows = [
            {
                "snapshot_ts": f"{date}T20:17:00+00:00", "venue": venue, "market_id": market_id,
                "event_id": "EVENT", "title": "Will it happen?", "yes_outcome": "Yes",
                "yes_bid": 0.40, "yes_ask": 0.42, "last_price": 0.41,
                "volume_24h": 1000.0, "volume_total": 5000.0, "close_time": "2027-01-01T00:00:00Z",
            }
            for venue, market_id in (("kalshi", "KXONE-1"), ("polymarket", "0xabc"))
        ]
        snapshot.write_csv(rows, tmp_path / date[:4] / f"{date}.csv")


def test_a_fresh_gap_is_a_problem(tmp_path):
    write_days(tmp_path, ["2026-11-27", "2026-11-29"])          # nothing on the 28th
    text, count = check_snapshots.report(tmp_path, now=ENDED + timedelta(hours=1))
    assert count == 1
    assert f"1 problem(s) in 2 file(s):\n  {GAP}" in text
    assert "older gap" not in text


def test_a_gap_counts_for_exactly_the_alert_period():
    taken = [(ENDED - timedelta(hours=48), Path("2026-11-27.csv")), (ENDED, Path("2026-11-29.csv"))]
    limit = timedelta(days=check_snapshots.GAP_ALERT_DAYS)
    assert check_snapshots.old_gaps(taken, ENDED + limit) == []
    assert check_snapshots.old_gaps(taken, ENDED + limit + timedelta(seconds=1)) == [GAP]


def test_an_old_gap_is_listed_but_the_check_passes(tmp_path, capsys):
    # The job missed the 28th and has run every day since.
    write_days(tmp_path, ["2026-11-27", "2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03"])
    now = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)
    check_snapshots.main(["--dir", str(tmp_path)], now=now)   # no SystemExit: exit code 0
    out = capsys.readouterr().out
    assert "6 file(s), no problems found" in out
    assert "1 older gap(s) in the history, ended more than 3 days ago" in out
    assert GAP in out


def test_an_old_gap_does_not_hide_a_new_one(tmp_path):
    # Missed the 21st (long ago) and the 28th (yesterday).
    write_days(tmp_path, ["2026-11-20", "2026-11-22", "2026-11-23", "2026-11-24", "2026-11-25",
                          "2026-11-26", "2026-11-27", "2026-11-29"])
    text, count = check_snapshots.report(tmp_path, now=ENDED + timedelta(hours=1))
    assert count == 1
    assert f"1 problem(s) in 8 file(s):\n  {GAP}" in text
    counted, listed = text.split("older gap(s)")
    assert "between 2026-11-20.csv and 2026-11-22.csv" in listed
    assert "between 2026-11-20.csv and 2026-11-22.csv" not in counted


def test_an_old_gap_does_not_hide_a_job_that_has_stopped(tmp_path):
    # Nothing since the 29th: the gap is old by now, but the age check still fails.
    write_days(tmp_path, ["2026-11-27", "2026-11-29"])
    text, count = check_snapshots.report(tmp_path, now=ENDED + timedelta(days=5))
    assert count == 1
    assert "the daily job may have stopped" in text and "1 older gap(s)" in text


def test_without_a_time_every_gap_still_counts(tmp_path):
    # report() without now stays a pure check of the files, as before.
    write_days(tmp_path, ["2026-11-20", "2026-11-22"])
    text, count = check_snapshots.report(tmp_path)
    assert count == 1 and "older gap" not in text


def test_a_gap_time_without_a_zone_is_read_as_utc():
    # Not something snapshot.py writes, but it must not turn the check into a crash.
    taken = [(datetime(2026, 11, 27, 20, 17), Path("2026-11-27.csv")),
             (datetime(2026, 11, 29, 20, 17), Path("2026-11-29.csv"))]
    assert check_snapshots.old_gaps(taken, ENDED + timedelta(days=10)) == [GAP]
