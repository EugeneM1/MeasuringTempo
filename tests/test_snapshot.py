"""Snapshot: venue JSON -> uniform CSV rows, ranked by 24h volume. No network."""

import csv

import pytest

from tempo import snapshot

TS = "2026-11-26T20:17:00+00:00"

# Trimmed from real responses (Nov 2026). Note the venue quirks the parser
# must survive: Gamma's JSON-encoded-string lists, Kalshi's dollar strings.
GAMMA_MARKET = {
    "id": "6248123",
    "question": "Patriots vs. Lions",
    "conditionId": "0xecbfaf9f",
    "slug": "nfl-ne-det-2026-11-15",
    "endDate": "2026-11-15T14:30:00Z",
    "outcomes": '["Patriots", "Lions"]',
    "outcomePrices": '["0.015", "0.985"]',
    "volume24hr": 2278988.508725,
    "volumeNum": 2361125.891395,
    "bestBid": 0.014,
    "bestAsk": 0.016,
    "lastTradePrice": 0.015,
}

KALSHI_MARKET = {
    "ticker": "KXELONMARS-99",
    "event_ticker": "KXELONMARS-99",
    "title": "Will Elon Musk visit Mars before Aug 1, 2099?",
    "yes_sub_title": "Before 2099",
    "status": "active",
    "yes_bid_dollars": "0.1000",
    "yes_ask_dollars": "0.1300",
    "last_price_dollars": "0.1000",
    "volume_fp": "127842.05",
    "volume_24h_fp": "22.66",
    "close_time": "2099-08-01T04:59:00Z",
}


def test_polymarket_row_parses_string_encoded_outcomes():
    row = snapshot.polymarket_row(GAMMA_MARKET, TS)
    assert row["venue"] == "polymarket"
    assert row["market_id"] == "0xecbfaf9f"
    assert row["yes_outcome"] == "Patriots"
    assert (row["yes_bid"], row["yes_ask"], row["last_price"]) == (0.014, 0.016, 0.015)
    assert row["volume_24h"] == pytest.approx(2278988.508725)


def test_kalshi_row_converts_dollar_strings():
    row = snapshot.kalshi_row(KALSHI_MARKET, TS)
    assert row["venue"] == "kalshi"
    assert row["market_id"] == "KXELONMARS-99"
    assert (row["yes_bid"], row["yes_ask"], row["last_price"]) == (0.10, 0.13, 0.10)
    assert row["volume_24h"] == pytest.approx(22.66)
    assert row["volume_total"] == pytest.approx(127842.05)


def test_rows_have_exactly_the_csv_columns():
    for row in (snapshot.polymarket_row(GAMMA_MARKET, TS), snapshot.kalshi_row(KALSHI_MARKET, TS)):
        assert list(row) == snapshot.COLUMNS


def test_missing_prices_become_none_not_a_crash():
    sparse = {"ticker": "KXTHIN-1", "yes_bid_dollars": "", "volume_24h_fp": None}
    row = snapshot.kalshi_row(sparse, TS)
    assert row["yes_bid"] is None and row["yes_ask"] is None and row["volume_24h"] is None


def test_top_by_volume_ranks_and_truncates():
    rows = [{"volume_24h": v} for v in (5.0, None, 50.0, 0.5)]
    assert [r["volume_24h"] for r in snapshot.top_by_volume(rows, 2)] == [50.0, 5.0]


def test_fetch_kalshi_follows_cursor_and_skips_inactive(monkeypatch):
    closed = {**KALSHI_MARKET, "ticker": "KXCLOSED-1", "status": "closed"}
    busy = {**KALSHI_MARKET, "ticker": "KXBUSY-1", "volume_24h_fp": "9000.00"}
    pages = {
        None: {"events": [{"markets": [KALSHI_MARKET, closed]}], "cursor": "page2"},
        "page2": {"events": [{"markets": [busy]}, {"markets": None}], "cursor": ""},
    }
    monkeypatch.setattr(snapshot, "get_json", lambda url, params: pages[params.get("cursor")])
    rows = snapshot.fetch_kalshi(TS)
    assert [r["market_id"] for r in rows] == ["KXBUSY-1", "KXELONMARS-99"]


def test_fetch_kalshi_warns_when_page_cap_cuts_the_listing_short(monkeypatch, capsys):
    monkeypatch.setattr(snapshot, "KALSHI_MAX_PAGES", 2)
    served = []

    def endless(url, params):
        # A different market on every page, and always another page to come.
        served.append({**KALSHI_MARKET, "ticker": f"KXPAGE-{len(served)}"})
        return {"events": [{"markets": [served[-1]]}], "cursor": "more"}

    monkeypatch.setattr(snapshot, "get_json", endless)
    assert len(snapshot.fetch_kalshi(TS)) == 2
    assert "may be incomplete" in capsys.readouterr().err


def test_fetch_kalshi_is_quiet_when_the_listing_ends(monkeypatch, capsys):
    done = {"events": [{"markets": [KALSHI_MARKET]}], "cursor": ""}
    monkeypatch.setattr(snapshot, "get_json", lambda url, params: done)
    snapshot.fetch_kalshi(TS)
    assert capsys.readouterr().err == ""


def test_fetch_kalshi_says_how_much_of_the_venue_it_read(monkeypatch, capsys):
    # The Actions log is the only place to see whether the page cap is close.
    closed = {**KALSHI_MARKET, "ticker": "KXCLOSED-1", "status": "closed"}
    other = {**KALSHI_MARKET, "ticker": "KXOTHER-1"}
    pages = {
        None: {"events": [{"markets": [KALSHI_MARKET, closed]}, {"markets": None}], "cursor": "page2"},
        "page2": {"events": [{"markets": [other, KALSHI_MARKET]}], "cursor": ""},
    }
    monkeypatch.setattr(snapshot, "get_json", lambda url, params: pages[params.get("cursor")])
    snapshot.fetch_kalshi(TS)
    # 3 events on 2 pages; the closed market and the repeat are not counted.
    assert "kalshi: read 3 open events on 2 page(s); 2 active markets to rank" in capsys.readouterr().out


def test_fetch_polymarket_pages_until_empty(monkeypatch):
    def fake(url, params):
        return [GAMMA_MARKET] if params["offset"] == 0 else []

    monkeypatch.setattr(snapshot, "get_json", fake)
    assert len(snapshot.fetch_polymarket(TS)) == 1


def test_unique_markets_keeps_the_first_row_for_each_market():
    rows = [
        {"market_id": "A", "last_price": 0.40},
        {"market_id": "B", "last_price": 0.10},
        {"market_id": "A", "last_price": 0.45},
    ]
    assert snapshot.unique_markets(rows) == rows[:2]


def test_fetch_polymarket_drops_a_market_repeated_on_the_next_page(monkeypatch):
    # Between the two requests "0xslid" lost a place in the volume ranking,
    # so it is the last market of page 1 and again the first of page 2.
    def market(condition_id, volume):
        return {**GAMMA_MARKET, "conditionId": condition_id, "volume24hr": volume}

    pages = {
        0: [market("0xtop", 300.0), market("0xslid", 200.0)],
        100: [market("0xslid", 190.0), market("0xnext", 100.0)],
    }
    monkeypatch.setattr(snapshot, "get_json", lambda url, params: pages.get(params["offset"], []))
    rows = snapshot.fetch_polymarket(TS)
    assert [r["market_id"] for r in rows] == ["0xtop", "0xslid", "0xnext"]
    assert rows[1]["volume_24h"] == 200.0  # the first sighting is the one kept


def test_fetch_polymarket_repeats_do_not_count_toward_n(monkeypatch):
    def market(condition_id, volume):
        return {**GAMMA_MARKET, "conditionId": condition_id, "volume24hr": volume}

    pages = {
        0: [market("0xa", 300.0), market("0xb", 200.0)],
        100: [market("0xb", 200.0), market("0xc", 100.0)],
    }
    monkeypatch.setattr(snapshot, "get_json", lambda url, params: pages.get(params["offset"], []))
    # Counting the repeat, three rows would be in hand after page 2 and the
    # loop could stop one market short of the three asked for.
    assert [r["market_id"] for r in snapshot.fetch_polymarket(TS, n=3)] == ["0xa", "0xb", "0xc"]


def test_fetch_polymarket_stops_when_a_page_brings_nothing_new(monkeypatch, capsys):
    # A server that ignores "offset" sends the first page for every request.
    # Without a stop this loop never ends: it never reaches n and never sees
    # an empty page.
    calls = []

    def same_page_every_time(url, params):
        calls.append(params["offset"])
        if len(calls) > 5:
            raise AssertionError("fetch_polymarket kept asking for pages with nothing new")
        return [GAMMA_MARKET]

    monkeypatch.setattr(snapshot, "get_json", same_page_every_time)
    rows = snapshot.fetch_polymarket(TS)
    assert [r["market_id"] for r in rows] == ["0xecbfaf9f"]
    assert calls == [0, 100]
    assert "offset 100 had no new markets; stopping with 1 of the 200 wanted" in capsys.readouterr().err


def test_fetch_polymarket_is_quiet_when_the_listing_ends(monkeypatch, capsys):
    monkeypatch.setattr(
        snapshot, "get_json", lambda url, params: [GAMMA_MARKET] if params["offset"] == 0 else []
    )
    snapshot.fetch_polymarket(TS)
    assert capsys.readouterr().err == ""


def test_fetch_kalshi_drops_a_market_listed_twice(monkeypatch):
    pages = {
        None: {"events": [{"markets": [KALSHI_MARKET]}], "cursor": "page2"},
        "page2": {"events": [{"markets": [KALSHI_MARKET]}], "cursor": ""},
    }
    monkeypatch.setattr(snapshot, "get_json", lambda url, params: pages[params.get("cursor")])
    assert [r["market_id"] for r in snapshot.fetch_kalshi(TS)] == ["KXELONMARS-99"]


def test_main_writes_dated_csv(monkeypatch, tmp_path):
    monkeypatch.setattr(snapshot, "fetch_kalshi", lambda ts: [snapshot.kalshi_row(KALSHI_MARKET, ts)])
    monkeypatch.setattr(snapshot, "fetch_polymarket", lambda ts: [snapshot.polymarket_row(GAMMA_MARKET, ts)])
    snapshot.main(str(tmp_path))
    (path,) = tmp_path.glob("*/*.csv")
    rows = list(csv.DictReader(path.open()))
    assert [r["venue"] for r in rows] == ["kalshi", "polymarket"]
    assert rows[1]["title"] == "Patriots vs. Lions"


def test_main_refuses_to_write_when_a_venue_is_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(snapshot, "fetch_kalshi", lambda ts: [])
    monkeypatch.setattr(snapshot, "fetch_polymarket", lambda ts: [snapshot.polymarket_row(GAMMA_MARKET, ts)])
    with pytest.raises(SystemExit):
        snapshot.main(str(tmp_path))
    assert not list(tmp_path.rglob("*.csv"))


@pytest.mark.parametrize(
    "renamed, message",
    [
        (("yes_bid_dollars", "yes_ask_dollars", "last_price_dollars"), "kalshi: none of the 2 rows has a price"),
        (("volume_24h_fp",), "kalshi: none of the 2 rows has a volume_24h"),
    ],
)
def test_main_refuses_to_write_when_a_venue_has_lost_a_column(monkeypatch, tmp_path, renamed, message):
    # What a field rename on the venue's side looks like from here: every
    # market still parses, and the renamed field is None on all of them.
    market = {k: v for k, v in KALSHI_MARKET.items() if k not in renamed}
    other = {**market, "ticker": "KXOTHER-1"}
    monkeypatch.setattr(
        snapshot, "fetch_kalshi", lambda ts: [snapshot.kalshi_row(market, ts), snapshot.kalshi_row(other, ts)]
    )
    monkeypatch.setattr(snapshot, "fetch_polymarket", lambda ts: [snapshot.polymarket_row(GAMMA_MARKET, ts)])
    with pytest.raises(SystemExit, match=message):
        snapshot.main(str(tmp_path))
    assert not list(tmp_path.rglob("*.csv"))


def test_one_market_without_a_price_does_not_stop_the_snapshot(monkeypatch, tmp_path):
    # A market nobody has traded or quoted yet is normal; only a whole venue
    # with nothing is a sign that something changed.
    untraded = {
        k: v
        for k, v in {**KALSHI_MARKET, "ticker": "KXNEW-1"}.items()
        if k not in ("yes_bid_dollars", "yes_ask_dollars", "last_price_dollars")
    }
    monkeypatch.setattr(
        snapshot,
        "fetch_kalshi",
        lambda ts: [snapshot.kalshi_row(KALSHI_MARKET, ts), snapshot.kalshi_row(untraded, ts)],
    )
    monkeypatch.setattr(snapshot, "fetch_polymarket", lambda ts: [snapshot.polymarket_row(GAMMA_MARKET, ts)])
    snapshot.main(str(tmp_path))
    (path,) = tmp_path.glob("*/*.csv")
    assert len(list(csv.DictReader(path.open()))) == 3


def test_second_run_on_the_same_day_keeps_the_first_snapshot(monkeypatch, tmp_path):
    busier = {**KALSHI_MARKET, "last_price_dollars": "0.9000"}
    monkeypatch.setattr(snapshot, "fetch_polymarket", lambda ts: [snapshot.polymarket_row(GAMMA_MARKET, ts)])

    monkeypatch.setattr(snapshot, "fetch_kalshi", lambda ts: [snapshot.kalshi_row(KALSHI_MARKET, ts)])
    snapshot.main(str(tmp_path))
    (first,) = tmp_path.glob("*/*.csv")
    before = first.read_text()

    # Same UTC date, prices have moved: the earlier file must survive as-is.
    monkeypatch.setattr(snapshot, "fetch_kalshi", lambda ts: [snapshot.kalshi_row(busier, ts)])
    snapshot.main(str(tmp_path))
    assert first.read_text() == before
    (second,) = set(tmp_path.glob("*/*.csv")) - {first}
    assert second.name.startswith(first.stem + "_")
    assert list(csv.DictReader(second.open()))[0]["last_price"] == "0.9"
