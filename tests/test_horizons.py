"""horizons: time left until close for the rows in each snapshot. Files are
written to tmp_path with the real snapshot writer, so the columns match."""

import pytest

from tempo import horizons, snapshot

TS = "2026-12-02T16:00:00+00:00"


def row(market_id, close_time, venue="kalshi", ts=TS):
    return {
        "snapshot_ts": ts, "venue": venue, "market_id": market_id, "event_id": "EV",
        "title": f"Title of {market_id}", "yes_outcome": "Yes",
        "yes_bid": 0.4, "yes_ask": 0.42, "last_price": 0.41,
        "volume_24h": 100.0, "volume_total": 1000.0, "close_time": close_time,
    }


def test_hours_to_close_is_measured_from_the_snapshot_not_from_today():
    assert horizons.hours_to_close(row("A", "2026-12-03T16:00:00Z")) == 24.0
    assert horizons.hours_to_close(row("A", "2026-12-02T10:00:00Z")) == -6.0


def test_hours_to_close_reads_the_formats_the_venues_send():
    # Both seen in the real files: whole seconds, and Polymarket's milliseconds.
    assert horizons.hours_to_close(row("A", "2026-12-02T17:00:00Z")) == 1.0
    assert horizons.hours_to_close(row("A", "2026-12-02T17:00:00.000Z")) == 1.0
    # A time without a zone is taken as UTC instead of failing to compare.
    assert horizons.hours_to_close(row("A", "2026-12-02T17:00:00")) == 1.0


def test_missing_or_unreadable_close_time_is_unknown_not_a_crash():
    assert horizons.hours_to_close(row("A", "")) is None
    assert horizons.hours_to_close(row("A", "soon")) is None
    assert horizons.bucket(None) == "unknown"


@pytest.mark.parametrize(
    "hours, label",
    [
        (-0.5, "passed"),
        (0.0, "under 1d"),      # closing this very second has not passed yet
        (23.9, "under 1d"),
        (24.0, "1-7d"),         # each limit belongs to the farther column
        (7 * 24 - 1, "1-7d"),
        (7 * 24, "7-30d"),
        (30 * 24, "30d-1y"),
        (365 * 24, "over 1y"),
        (50_000.0, "over 1y"),
    ],
)
def test_bucket_edges(hours, label):
    assert horizons.bucket(hours) == label


def test_count_rows_keeps_the_venues_apart():
    rows = [
        row("K1", "2026-12-02T20:00:00Z"),
        row("K2", "2028-11-07T15:00:00Z"),
        row("P1", "2026-12-02T20:00:00Z", venue="polymarket"),
    ]
    assert horizons.count_rows(rows, "kalshi") == {"under 1d": 1, "over 1y": 1}
    assert horizons.count_rows(rows, "polymarket") == {"under 1d": 1}


def test_report_has_a_line_per_snapshot_and_a_total(tmp_path):
    first, second = "2026-12-01T16:00:00+00:00", TS
    snapshot.write_csv(
        [row("K1", "2026-12-05T16:00:00Z", ts=first), row("P1", "2026-12-01T10:00:00Z", "polymarket", ts=first)],
        tmp_path / "2026" / "2026-12-01.csv",
    )
    snapshot.write_csv(
        [row("K1", "2026-12-05T16:00:00Z"), row("K2", "", ts=TS), row("P2", "2027-06-01T00:00:00Z", "polymarket")],
        tmp_path / "2026" / "2026-12-02.csv",
    )
    lines = horizons.report(tmp_path).splitlines()
    assert lines[0] == "2 snapshot(s), 2026-12-01 16:00 to 2026-12-02 16:00 UTC"

    # columns: passed, under 1d, 1-7d, 7-30d, 30d-1y, over 1y, unknown
    kalshi_from = lines.index(next(l for l in lines if l.startswith("kalshi")))
    polymarket_from = lines.index(next(l for l in lines if l.startswith("polymarket")))
    kalshi, polymarket = lines[kalshi_from:polymarket_from], lines[polymarket_from:]
    assert [int(n) for n in kalshi[1].split()[2:]] == [0, 0, 1, 0, 0, 0, 0]     # K1: four days left
    assert [int(n) for n in kalshi[2].split()[2:]] == [0, 0, 1, 0, 0, 0, 1]     # K1: three days; K2: unknown
    assert [int(n) for n in kalshi[3].split()[2:]] == [0, 0, 2, 0, 0, 0, 1]     # all snapshots
    assert [int(n) for n in polymarket[1].split()[2:]] == [1, 0, 0, 0, 0, 0, 0]  # P1 had already passed
    assert [int(n) for n in polymarket[2].split()[2:]] == [0, 0, 0, 0, 1, 0, 0]
    assert polymarket[3].startswith("all snapshots")


def test_one_snapshot_has_no_total_line(tmp_path):
    snapshot.write_csv([row("K1", "2026-12-05T16:00:00Z")], tmp_path / "2026" / "2026-12-02.csv")
    assert "all snapshots" not in horizons.report(tmp_path)


def test_command_line_prints_the_table(tmp_path, capsys):
    snapshot.write_csv([row("K1", "2026-12-05T16:00:00Z")], tmp_path / "2026" / "2026-12-02.csv")
    horizons.main(["--dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert "passed" in out and "under 1d" in out and "unknown" in out


def test_empty_directory_exits_with_a_message(tmp_path):
    with pytest.raises(SystemExit, match="no snapshot files"):
        horizons.report(tmp_path)
