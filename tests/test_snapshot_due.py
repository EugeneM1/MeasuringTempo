"""snapshot_due: the guard that lets the daily job have several start times.
Files are written with the real snapshot.write_csv, so the columns match."""

from datetime import datetime, timezone

from tempo import snapshot, snapshot_due


def write_snapshot(tmp_path, ts, name=None):
    row = {
        "snapshot_ts": ts, "venue": "kalshi", "market_id": "KXONE-1", "event_id": "EV",
        "title": "Will it happen?", "yes_outcome": "Yes",
        "yes_bid": 0.40, "yes_ask": 0.42, "last_price": 0.41,
        "volume_24h": 1000.0, "volume_total": 5000.0, "close_time": "2027-01-01T00:00:00Z",
    }
    path = tmp_path / ts[:4] / (name or f"{ts[:10]}.csv")
    snapshot.write_csv([row], path)
    return path


def utc(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)


def test_not_due_when_the_newest_snapshot_is_recent(tmp_path):
    write_snapshot(tmp_path, "2026-12-01T20:17:00+00:00")
    write_snapshot(tmp_path, "2026-12-02T20:17:00+00:00")
    # The 02:17 start time, six hours after an on-time run: nothing to do.
    due, why = snapshot_due.decide(tmp_path, utc(3, 2, 17))
    assert due is False
    assert "2026-12-02 20:17 UTC, 6.0 hours ago" in why


def test_due_a_day_later(tmp_path):
    write_snapshot(tmp_path, "2026-12-02T20:17:00+00:00")
    assert snapshot_due.decide(tmp_path, utc(3, 20, 17))[0] is True


def test_due_exactly_at_the_limit_and_not_just_before(tmp_path):
    write_snapshot(tmp_path, "2026-12-02T20:00:00+00:00")
    assert snapshot_due.decide(tmp_path, utc(3, 16, 0), min_hours=20)[0] is True
    assert snapshot_due.decide(tmp_path, utc(3, 15, 59), min_hours=20)[0] is False


def test_newest_is_judged_by_snapshot_ts_not_by_file_name(tmp_path):
    # A second run on one date is stored as <date>_<time>.csv, which sorts
    # after the next day's file name only by accident; read the time inside.
    write_snapshot(tmp_path, "2026-12-02T01:00:00+00:00")
    write_snapshot(tmp_path, "2026-12-02T23:30:00+00:00", name="2026-12-02_233000.csv")
    assert snapshot_due.latest_snapshot_time(tmp_path) == utc(2, 23, 30)


def test_the_new_year_folder_is_seen(tmp_path):
    write_snapshot(tmp_path, "2026-12-31T20:17:00+00:00")
    write_snapshot(tmp_path, "2027-01-01T20:17:00+00:00")
    assert snapshot_due.latest_snapshot_time(tmp_path) == datetime(2027, 1, 1, 20, 17, tzinfo=timezone.utc)


def test_no_files_means_due(tmp_path):
    due, why = snapshot_due.decide(tmp_path, utc(3, 2))
    assert due is True and "no readable snapshot" in why


def test_files_that_cannot_be_read_are_ignored_not_fatal(tmp_path):
    good = write_snapshot(tmp_path, "2026-12-01T20:17:00+00:00")
    (good.parent / "2026-12-02.csv").write_text("")                                 # empty
    (good.parent / "2026-12-03.csv").write_text("snapshot_ts,venue\nnot-a-time,kalshi\n")
    (good.parent / "2026-12-04.csv").write_text("venue,market_id\nkalshi,KXONE-1\n")   # no snapshot_ts
    (good.parent / "2026-12-05.csv").write_bytes(b"\xff\xfe\x00 not text")
    assert snapshot_due.latest_snapshot_time(tmp_path) == utc(1, 20, 17)


def test_only_unreadable_files_means_due(tmp_path):
    path = tmp_path / "2026" / "2026-12-02.csv"
    path.parent.mkdir(parents=True)
    path.write_text("")
    assert snapshot_due.decide(tmp_path, utc(3, 2))[0] is True


def test_command_line_prints_a_line_github_actions_can_read(tmp_path, capsys):
    write_snapshot(tmp_path, "2026-12-02T20:17:00+00:00")
    snapshot_due.main(["--dir", str(tmp_path)], now=utc(3, 2, 17))
    captured = capsys.readouterr()
    assert captured.out == "due=false\n"          # stdout is appended to $GITHUB_OUTPUT as is
    assert "snapshot not due" in captured.err     # the explanation goes to the log instead

    snapshot_due.main(["--dir", str(tmp_path), "--hours", "6"], now=utc(3, 2, 17))
    assert capsys.readouterr().out == "due=true\n"
