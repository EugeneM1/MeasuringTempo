"""history: follow one market through every snapshot. Files are written to
tmp_path with the real snapshot writer, so the columns match tempo/snapshot.py."""

import pytest

from tempo import history, snapshot

DAY1 = "2026-11-27T00:07:02+00:00"
DAY2 = "2026-11-28T02:43:58+00:00"
DAY3 = "2026-11-29T01:19:10+00:00"


def row(market_id, ts, venue="kalshi", title=None, bid=None, ask=None, last=None):
    return {
        "snapshot_ts": ts, "venue": venue, "market_id": market_id, "event_id": "EV",
        "title": title or f"Title of {market_id}", "yes_outcome": "Yes",
        "yes_bid": bid, "yes_ask": ask, "last_price": last,
        "volume_24h": 1234.0, "volume_total": 99999.0, "close_time": "2027-01-01T00:00:00Z",
    }


@pytest.fixture
def three_days(tmp_path):
    """KXRAIN-1 is in days 1 and 3 only; KXSNOW-1 and a Polymarket market are in day 1."""
    days = {
        "2026-11-27.csv": [
            row("KXRAIN-1", DAY1, title="Will it rain?", bid=0.40, ask=0.42, last=0.39),
            row("KXSNOW-1", DAY1, title="Will it snow?", last=0.10),
            row("0xabc", DAY1, venue="polymarket", title="Rain in Seattle?", last=0.70),
        ],
        "2026-11-28.csv": [row("KXOTHER-1", DAY2, last=0.50)],
        "2026-11-29.csv": [row("KXRAIN-1", DAY3, title="Will it rain?", last=0.55)],
    }
    for name, rows in days.items():
        snapshot.write_csv(rows, tmp_path / "2026" / name)
    return tmp_path


def test_load_all_orders_by_snapshot_time_not_file_name(tmp_path):
    snapshot.write_csv([row("M1", DAY2)], tmp_path / "2026" / "a.csv")
    snapshot.write_csv([row("M1", DAY1)], tmp_path / "2026" / "b.csv")
    assert [f"{taken:%d}" for taken, _ in history.load_all(tmp_path)] == ["27", "28"]


def test_market_id_selects_one_market_whatever_the_case(three_days):
    found = history.find_markets(history.load_all(three_days), "kxrain-1")
    assert list(found) == [("kalshi", "KXRAIN-1")]


def test_words_search_titles_on_both_venues(three_days):
    found = history.find_markets(history.load_all(three_days), "rain")
    assert sorted(found) == [("kalshi", "KXRAIN-1"), ("polymarket", "0xabc")]


def test_words_may_be_in_any_order_and_apart(three_days):
    # "rain seattle" is not a piece of the title "Rain in Seattle?", and
    # "seattle rain" is the wrong way round, but both name that market.
    snapshots = history.load_all(three_days)
    assert list(history.find_markets(snapshots, "rain seattle")) == [("polymarket", "0xabc")]
    assert list(history.find_markets(snapshots, "Seattle RAIN")) == [("polymarket", "0xabc")]


def test_words_may_come_from_different_columns(three_days):
    # "kxrain" is in the market_id, "will" only in the title.
    found = history.find_markets(history.load_all(three_days), "will kxrain")
    assert list(found) == [("kalshi", "KXRAIN-1")]


def test_every_word_has_to_be_there(three_days):
    assert history.find_markets(history.load_all(three_days), "rain tacoma") == {}


def test_the_text_as_typed_wins_over_scattered_words(tmp_path):
    # Both titles hold the words "it" and "rain"; only one holds "it rain".
    # Without this order a query that used to name one market would start
    # listing every market that happens to share its words.
    snapshot.write_csv(
        [row("A-1", DAY1, title="Will it rain?"), row("B-1", DAY1, title="Rain: will it stop?")],
        tmp_path / "2026" / "2026-11-27.csv",
    )
    snapshots = history.load_all(tmp_path)
    assert list(history.find_markets(snapshots, "it rain")) == [("kalshi", "A-1")]
    assert sorted(history.find_markets(snapshots, "rain it")) == [("kalshi", "A-1"), ("kalshi", "B-1")]


def test_history_shows_every_day_including_the_one_the_market_missed(three_days, capsys):
    history.main(["--dir", str(three_days), "KXRAIN-1"])  # no SystemExit
    lines = capsys.readouterr().out.splitlines()
    assert lines[:3] == ["kalshi  KXRAIN-1", "Will it rain? [Yes]", "closes 2027-01-01T00:00:00Z"]
    day1, day2, day3 = lines[-3:]
    # Tight book: the price is the midpoint of 0.40 / 0.42, not the last trade.
    assert day1.split() == ["2026-11-27", "00:07", "0.410", "0.400", "0.420", "0.390", "1,234"]
    assert day2 == "2026-11-28 02:43   not in that day's snapshot"
    # No book on day 3: the price falls back to the last trade.
    assert day3.split() == ["2026-11-29", "01:19", "0.550", "-", "-", "0.550", "1,234"]


def test_ambiguous_words_list_the_matches_and_exit_non_zero(three_days, capsys):
    with pytest.raises(SystemExit) as excinfo:
        history.main(["--dir", str(three_days), "rain"])
    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "2 markets match 'rain'" in out
    assert "kalshi  KXRAIN-1  Will it rain? [Yes]" in out
    assert "polymarket  0xabc  Rain in Seattle? [Yes]" in out


@pytest.mark.parametrize("query, message", [("zebra", "no market matches 'zebra' in 3 snapshot(s)")])
def test_no_match_says_so_and_exits_non_zero(three_days, capsys, query, message):
    with pytest.raises(SystemExit):
        history.main(["--dir", str(three_days), query])
    assert message in capsys.readouterr().out


def test_empty_directory_says_so(tmp_path, capsys):
    with pytest.raises(SystemExit):
        history.main(["--dir", str(tmp_path), "anything"])
    assert "no snapshot files" in capsys.readouterr().out
