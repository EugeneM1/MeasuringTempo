"""movers: compare two snapshot CSVs. Files are written to tmp_path with the
real snapshot writer, so the column layout always matches tempo/snapshot.py."""

import pytest

from tempo import movers, snapshot

DAY1 = "2026-11-27T00:07:02+00:00"
DAY2 = "2026-11-28T02:43:58+00:00"


def row(market_id, ts, venue="kalshi", bid=None, ask=None, last=None, close="2027-01-01T00:00:00Z"):
    return {
        "snapshot_ts": ts, "venue": venue, "market_id": market_id, "event_id": "EV",
        "title": f"Title of {market_id}", "yes_outcome": "Yes",
        "yes_bid": bid, "yes_ask": ask, "last_price": last,
        "volume_24h": 100.0, "volume_total": 1000.0, "close_time": close,
    }


def write(tmp_path, name, rows):
    path = tmp_path / "2026" / name
    snapshot.write_csv(rows, path)
    return path


def test_load_snapshot_turns_numbers_into_floats_and_blanks_into_none(tmp_path):
    path = write(tmp_path, "a.csv", [row("M1", DAY1, bid=0.4, last=0.41)])
    (loaded,) = movers.load_snapshot(path)
    assert loaded["yes_bid"] == 0.4 and loaded["last_price"] == 0.41
    assert loaded["yes_ask"] is None
    assert loaded["title"] == "Title of M1"


def test_price_is_the_midpoint_of_a_tight_book():
    assert movers.price(row("M1", DAY1, bid=0.40, ask=0.44, last=0.10)) == pytest.approx(0.42)


def test_price_falls_back_to_last_trade_when_the_book_is_wide_or_empty():
    assert movers.price(row("M1", DAY1, bid=0.01, ask=0.99, last=0.30)) == 0.30
    assert movers.price(row("M1", DAY1, last=0.30)) == 0.30
    assert movers.price(row("M1", DAY1)) is None


def test_price_of_a_one_sided_book_is_limited_by_the_side_that_is_there():
    # A real row from snapshots/2026/2026-12-05.csv ("Spread: Liberty
    # (-17.5)", after the game): no bid, YES offered at 0.001, last trade
    # 0.47. Nobody would pay 0.47 for what is on sale at 0.001.
    assert movers.price(row("M1", DAY1, ask=0.001, last=0.47)) == pytest.approx(0.0005)
    # The mirror image: a bid at 0.97 and nobody selling.
    assert movers.price(row("M1", DAY1, bid=0.97, last=0.40)) == pytest.approx(0.985)


def test_a_one_sided_book_far_from_the_edge_still_uses_the_last_trade():
    # An ask at 0.43 with no bid only says "somewhere from 0 to 0.43": that
    # is as wide as a wide two-sided book, so the last trade is used.
    assert movers.price(row("M1", DAY1, ask=0.43, last=0.20)) == 0.20
    assert movers.price(row("M1", DAY1, bid=0.60, last=0.70)) == 0.70
    assert movers.price(row("M1", DAY1, ask=0.43)) is None


def test_movers_matches_on_venue_and_id_and_sorts_by_size_of_move():
    old = [
        row("SMALL", DAY1, last=0.50),
        row("BIG", DAY1, last=0.50),
        row("GONE", DAY1, last=0.50),
        row("BIG", DAY1, venue="polymarket", last=0.90),  # same id, other venue
    ]
    new = [
        row("SMALL", DAY2, last=0.52),
        row("BIG", DAY2, last=0.20),
        row("NEW", DAY2, last=0.70),
        row("BIG", DAY2, venue="polymarket", last=0.95),
    ]
    result = movers.movers(old, new)
    assert [(m["venue"], m["market_id"]) for m in result] == [
        ("kalshi", "BIG"), ("polymarket", "BIG"), ("kalshi", "SMALL"),
    ]
    assert result[0]["change"] == pytest.approx(-0.30)
    assert (result[0]["old_price"], result[0]["new_price"]) == (0.50, 0.20)


def test_movers_skips_markets_with_no_usable_price():
    assert movers.movers([row("M1", DAY1)], [row("M1", DAY2, last=0.5)]) == []


def test_closed_before_snapshot_flag():
    assert movers.closed_before_snapshot(row("M1", DAY2, close="2026-11-27T18:00:00Z"))
    assert not movers.closed_before_snapshot(row("M1", DAY2, close="2026-12-25T00:00:00Z"))
    assert not movers.closed_before_snapshot(row("M1", DAY2, close=""))


def test_latest_two_orders_by_snapshot_ts_not_by_file_name(tmp_path):
    newest = write(tmp_path, "a.csv", [row("M1", DAY2, last=0.5)])
    middle = write(tmp_path, "z.csv", [row("M1", DAY1, last=0.5)])
    write(tmp_path, "m.csv", [row("M1", "2026-11-20T00:00:00+00:00", last=0.5)])
    assert movers.latest_two(tmp_path) == (middle, newest)


def test_latest_two_needs_two_files(tmp_path):
    write(tmp_path, "a.csv", [row("M1", DAY1, last=0.5)])
    with pytest.raises(SystemExit, match="at least two"):
        movers.latest_two(tmp_path)


def test_command_line_prints_the_biggest_moves(tmp_path, capsys):
    write(tmp_path, "2026-11-27.csv", [row("M1", DAY1, last=0.50), row("M2", DAY1, last=0.50)])
    write(tmp_path, "2026-11-28.csv", [
        row("M1", DAY2, last=0.75, close="2026-11-27T18:00:00Z"),
        row("M2", DAY2, last=0.49),
    ])
    movers.main(["--dir", str(tmp_path), "-n", "1"])
    out = capsys.readouterr().out
    assert "kalshi: 2 of 2 markets are in both snapshots" in out
    assert "+0.250* 0.500 -> 0.750  Title of M1 [Yes]" in out
    assert "Title of M2" not in out  # -n 1 keeps only the biggest move


def test_report_says_when_the_snapshots_were_taken_and_how_far_apart(tmp_path):
    old = write(tmp_path, "2026-11-27.csv", [row("M1", DAY1, last=0.50)])
    new = write(tmp_path, "2026-11-28.csv", [row("M1", DAY2, last=0.60)])
    lines = movers.report(old, new, 10).splitlines()
    # 00:07:02 on the 27th to 02:43:58 on the 28th is 26 h 37 min.
    assert lines[1] == "taken 2026-11-27 00:07 and 2026-11-28 02:43 UTC, 26.6 hours apart"
    assert "NOTE" not in "\n".join(lines)


def test_report_points_out_files_given_newest_first(tmp_path):
    # With the files swapped every sign is reversed (+0.100 becomes -0.100)
    # and nothing else in the output would give it away.
    old = write(tmp_path, "2026-11-27.csv", [row("M1", DAY1, last=0.50)])
    new = write(tmp_path, "2026-11-28.csv", [row("M1", DAY2, last=0.60)])
    text = movers.report(new, old, 10)
    assert "26.6 hours apart" in text
    assert "NOTE: the first file is the NEWER one" in text
    assert "-0.100" in text


def test_time_between_is_left_out_when_a_file_has_no_readable_time(tmp_path):
    assert movers.time_between([], [row("M1", DAY2)]) is None
    assert movers.time_between([row("M1", "yesterday")], [row("M1", DAY2)]) is None
    # One time with a UTC offset and one without cannot be subtracted.
    assert movers.time_between([row("M1", "2026-11-27T00:07:02")], [row("M1", DAY2)]) is None
    empty = write(tmp_path, "empty.csv", [])
    new = write(tmp_path, "2026-11-28.csv", [row("M1", DAY2, last=0.60)])
    assert movers.report(empty, new, 10).splitlines()[1] == ""
