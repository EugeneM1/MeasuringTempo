"""coverage: how many snapshots each market appears in. Files are written to
tmp_path with the real snapshot writer, so the columns match tempo/snapshot.py."""

import pytest

from tempo import coverage, snapshot

DAYS = ["2026-11-27T00:07:02+00:00", "2026-11-28T02:43:58+00:00", "2026-11-29T01:19:15+00:00"]


def row(market_id, ts, venue="kalshi", outcome="Yes"):
    return {
        "snapshot_ts": ts, "venue": venue, "market_id": market_id, "event_id": "EV",
        "title": f"Title of {market_id}", "yes_outcome": outcome,
        "yes_bid": 0.4, "yes_ask": 0.42, "last_price": 0.41,
        "volume_24h": 100.0, "volume_total": 1000.0, "close_time": "2027-01-01T00:00:00Z",
    }


def write_days(tmp_path, *days):
    """One file per argument; each argument is a list of (market_id, venue) pairs."""
    for ts, markets in zip(DAYS, days):
        rows = [row(market_id, ts, venue) for market_id, venue in markets]
        snapshot.write_csv(rows, tmp_path / "2026" / f"{ts[:10]}.csv")


K, P = "kalshi", "polymarket"


def test_appearances_counts_snapshots_per_venue_and_market(tmp_path):
    write_days(
        tmp_path,
        [("STAYS", K), ("ONCE", K), ("STAYS", P)],   # same id on the other venue is another market
        [("STAYS", K)],
        [("STAYS", K), ("BACK", K)],
    )
    seen = coverage.appearances(coverage.load_all(tmp_path))
    assert seen == {(K, "STAYS"): 3, (K, "ONCE"): 1, (K, "BACK"): 1, (P, "STAYS"): 1}


def test_a_market_listed_twice_in_one_file_counts_once(tmp_path):
    write_days(tmp_path, [("M1", K), ("M1", K)])
    assert coverage.appearances(coverage.load_all(tmp_path)) == {(K, "M1"): 1}


def test_load_all_orders_by_snapshot_time_and_skips_empty_files(tmp_path):
    snapshot.write_csv([row("LATE", DAYS[2])], tmp_path / "2026" / "a.csv")
    snapshot.write_csv([row("EARLY", DAYS[0])], tmp_path / "2026" / "z.csv")
    snapshot.write_csv([], tmp_path / "2026" / "header-only.csv")
    loaded = coverage.load_all(tmp_path)
    assert [rows[0]["market_id"] for _, rows in loaded] == ["EARLY", "LATE"]


def test_carried_over_compares_each_snapshot_with_the_next(tmp_path):
    write_days(
        tmp_path,
        [("A", K), ("B", K), ("C", K), ("A", P)],
        [("A", K), ("B", K), ("D", K)],
        [("D", K)],
    )
    snapshots = coverage.load_all(tmp_path)
    assert coverage.carried_over(snapshots, K) == [(2, 3), (1, 3)]
    assert coverage.carried_over(snapshots, P) == [(0, 1), (0, 0)]


def test_report_summarises_each_venue(tmp_path):
    write_days(
        tmp_path,
        [("STAYS", K), ("ONCE", K), ("P1", P)],
        [("STAYS", K), ("TWICE", K), ("P1", P)],
        [("STAYS", K), ("TWICE", K), ("P2", P)],
    )
    text = coverage.report(tmp_path)
    assert text.splitlines()[0] == "3 snapshot(s), 2026-11-27 00:07 to 2026-11-29 01:19 UTC"
    kalshi, polymarket = text.split("\n\n")[1:]
    assert "kalshi: 3 different markets recorded" in kalshi
    assert "in 1 snapshot(s)         1  (33%)" in kalshi
    assert "in 2 snapshot(s)         1  (33%)" in kalshi
    assert "in all 3 snapshots       1  (33%)" in kalshi
    assert "also in the next snapshot: 1 of 2, 2 of 2" in kalshi
    assert "polymarket: 2 different markets recorded" in polymarket
    assert "also in the next snapshot: 1 of 1, 0 of 1" in polymarket
    assert "in all 3" not in polymarket


def test_list_shows_the_markets_with_enough_history(tmp_path, capsys):
    write_days(
        tmp_path,
        [("STAYS", K), ("ONCE", K)],
        [("STAYS", K), ("TWICE", K)],
        [("STAYS", K), ("TWICE", K)],
    )
    coverage.main(["--dir", str(tmp_path), "--list", "2"])
    out = capsys.readouterr().out
    assert "2 market(s) in at least 2 snapshot(s):" in out
    assert "    3  kalshi  STAYS  Title of STAYS [Yes]" in out
    assert "    2  kalshi  TWICE  Title of TWICE [Yes]" in out
    assert "Title of ONCE" not in out


def test_without_list_no_market_is_named(tmp_path, capsys):
    write_days(tmp_path, [("M1", K)])
    coverage.main(["--dir", str(tmp_path)])
    assert "Title of" not in capsys.readouterr().out


def test_empty_directory_exits_with_a_message(tmp_path):
    with pytest.raises(SystemExit, match="no snapshot files"):
        coverage.report(tmp_path)


def test_list_must_be_at_least_one(tmp_path, capsys):
    with pytest.raises(SystemExit):
        coverage.main(["--dir", str(tmp_path), "--list", "0"])
    assert "1 or more" in capsys.readouterr().err
