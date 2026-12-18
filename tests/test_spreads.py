"""spreads: bid/ask spread per snapshot and venue. Files are written to
tmp_path with the real snapshot writer, so the columns match."""

import pytest

from tempo import snapshot, spreads

TS = "2026-12-02T16:00:00+00:00"


def row(market_id, bid, ask, venue="kalshi", ts=TS):
    return {
        "snapshot_ts": ts, "venue": venue, "market_id": market_id, "event_id": "EV",
        "title": f"Title of {market_id}", "yes_outcome": "Yes",
        "yes_bid": bid, "yes_ask": ask, "last_price": 0.5,
        "volume_24h": 100.0, "volume_total": 1000.0, "close_time": "2027-01-01T00:00:00Z",
    }


def test_spread_is_ask_minus_bid():
    assert spreads.spread(row("A", 0.40, 0.43)) == pytest.approx(0.03)
    # The same from a file, where every cell is text.
    assert spreads.spread(row("A", "0.40", "0.43")) == pytest.approx(0.03)


@pytest.mark.parametrize(
    "bid, ask",
    [
        ("", "0.43"),       # Polymarket: no bid, the cell is empty
        ("0.40", ""),       # ... no ask
        ("", ""),
        (None, 0.43),       # the writer's None before it becomes an empty cell
        ("0.0", "0.02"),    # Kalshi: no bid is written as 0
        ("0.97", "1.0"),    # ... no ask as 1
        ("0.0", "1.0"),
        ("n/a", "0.43"),    # a damaged cell must not stop the report
    ],
)
def test_a_book_with_an_empty_side_has_no_spread(bid, ask):
    assert spreads.spread(row("A", bid, ask)) is None


@pytest.mark.parametrize(
    "share, expected",
    [(0.5, 5), (0.9, 9), (1.0, 10), (0.01, 1), (0.51, 6)],
)
def test_percentile_is_the_smallest_value_covering_that_share(share, expected):
    assert spreads.percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], share) == expected


def test_percentile_of_a_single_value_is_that_value():
    assert spreads.percentile([0.02], 0.5) == 0.02 and spreads.percentile([0.02], 0.9) == 0.02


def test_summary_counts_and_shares_for_one_venue():
    rows = [
        row("K1", 0.56, 0.57),              # one cent (0.010000000000000009 as a float)
        row("K2", 0.10, 0.12),
        row("K3", 0.30, 0.45),              # wider than MAX_SPREAD
        row("K4", 0.50, 0.60),              # exactly MAX_SPREAD: not "wider than"
        row("K5", 0.0, 0.01),               # no bid
        row("P1", 0.20, 0.21, venue="polymarket"),
    ]
    numbers = spreads.summary(rows, "kalshi")
    assert numbers["quoted"] == 4 and numbers["no_quote"] == 1
    assert numbers["median"] == pytest.approx(0.02)
    assert numbers["p90"] == pytest.approx(0.15)
    assert numbers["tight"] == 0.25 and numbers["wide"] == 0.25


def test_summary_of_a_venue_with_no_quotes_has_only_the_counts():
    assert spreads.summary([row("K1", "", "")], "kalshi") == {"quoted": 0, "no_quote": 1}


def test_report_has_a_line_per_snapshot_and_a_pooled_line(tmp_path):
    first = "2026-12-01T16:00:00+00:00"
    snapshot.write_csv(
        [row("K1", 0.40, 0.41, ts=first), row("K2", None, 0.05, ts=first),
         row("P1", 0.200, 0.204, "polymarket", ts=first)],
        tmp_path / "2026" / "2026-12-01.csv",
    )
    snapshot.write_csv(
        [row("K1", 0.40, 0.45), row("P1", None, None, "polymarket")],
        tmp_path / "2026" / "2026-12-02.csv",
    )
    lines = spreads.report(tmp_path).splitlines()
    assert lines[0] == "2 snapshot(s), 2026-12-01 16:00 to 2026-12-02 16:00 UTC"

    kalshi_from = next(i for i, text in enumerate(lines) if text.startswith("kalshi"))
    polymarket_from = next(i for i, text in enumerate(lines) if text.startswith("polymarket"))
    kalshi, polymarket = lines[kalshi_from:polymarket_from], lines[polymarket_from:]
    assert kalshi[0].split() == ["kalshi", "quoted", "no", "quote", "median", "p90", "<=0.01", ">0.10"]
    # date, time, quoted, no quote, median, p90, <=0.01, >0.10
    assert kalshi[1].split() == ["2026-12-01", "16:00", "1", "1", "0.010", "0.010", "100%", "0%"]
    assert kalshi[2].split() == ["2026-12-02", "16:00", "1", "0", "0.050", "0.050", "0%", "0%"]
    assert kalshi[3].split() == ["all", "snapshots", "2", "1", "0.010", "0.050", "50%", "0%"]
    assert polymarket[1].split() == ["2026-12-01", "16:00", "1", "0", "0.004", "0.004", "100%", "0%"]
    # A snapshot with nothing quoted shows the counts and leaves the rest empty.
    assert polymarket[2].split() == ["2026-12-02", "16:00", "0", "1"]


def test_one_snapshot_has_no_pooled_line(tmp_path):
    snapshot.write_csv([row("K1", 0.40, 0.41)], tmp_path / "2026" / "2026-12-02.csv")
    assert "all snapshots" not in spreads.report(tmp_path)


def test_empty_directory_exits_with_a_message(tmp_path):
    with pytest.raises(SystemExit, match="no snapshot files"):
        spreads.report(tmp_path)


def test_command_line_prints_the_report(tmp_path, capsys):
    snapshot.write_csv([row("K1", 0.40, 0.41)], tmp_path / "2026" / "2026-12-02.csv")
    spreads.main(["--dir", str(tmp_path)])
    assert "bid/ask spread" in capsys.readouterr().out
