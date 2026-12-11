"""Daily cross-venue snapshot: the most-traded open markets on each venue.

The collector (tempo/collector.py) records tick-level data for a hand-picked
watchlist. This is the opposite trade-off: once a day, one row per market for
the top markets by 24h volume on Kalshi and Polymarket. It needs no API key
(both endpoints are public) and runs unattended in GitHub Actions
(.github/workflows/daily-snapshot.yml), which commits the CSV to snapshots/.

Why it is worth having: research question 3 (calibration) needs a price for
many markets at a known time BEFORE they resolve. That history cannot be
backfilled cheaply, so it gets recorded from day one.

Run from the repo root:

    python -m tempo.snapshot

Fail-loud like the rest of the project: if either venue errors, returns
nothing, or returns markets with no price or no volume on any of them, the
run exits non-zero and writes no file.
"""

import csv
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

GAMMA_BASE = "https://gamma-api.polymarket.com"
KALSHI_BASE = "https://api.elections.kalshi.com/trade-api/v2"

TOP_N = 200                # rows kept per venue
POLYMARKET_PAGE = 100      # Gamma page size
KALSHI_PAGE = 200          # Kalshi events page size (API maximum)
KALSHI_MAX_PAGES = 500     # safety cap: Kalshi cannot sort by volume server-side,
                           # so we page through open events and rank locally.
                           # It was 40 (8,000 events) and every run hit it, so
                           # the ranking only ever saw part of the venue. 40
                           # pages took about 10 seconds in Actions, so 500 is
                           # a couple of minutes at most, inside the job's
                           # 15-minute limit. fetch_kalshi prints how many
                           # pages it really needed: check that after a run.
TIMEOUT_S = 30
RETRIES = 3
MAX_RETRY_WAIT_S = 60      # longest single wait between attempts, whatever the server asks for

COLUMNS = [
    "snapshot_ts",   # UTC time this run started
    "venue",         # kalshi | polymarket
    "market_id",     # Kalshi ticker / Polymarket conditionId
    "event_id",      # Kalshi event_ticker / Polymarket slug
    "title",
    "yes_outcome",   # what a YES share pays out on
    "yes_bid",       # all prices are dollars per $1 payout, i.e. probabilities
    "yes_ask",
    "last_price",
    "volume_24h",    # Kalshi: contracts. Polymarket: USD. Not comparable across venues.
    "volume_total",
    "close_time",
]


def worth_retrying(exc: Exception) -> bool:
    """Could the same request succeed if we simply sent it again?

    Yes for timeouts, dropped connections, 5xx (the server's problem) and a
    garbled body. No for most 4xx: the server understood the request and
    refused it (bad parameter, moved endpoint), and it will refuse the
    identical request again. 408 (request timeout) and 429 (rate limited)
    are the two 4xx codes that mean "try later".
    """
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status >= 500 or status in (408, 429)
    return True


def retry_wait(exc: Exception, attempt: int) -> float:
    """Seconds to wait before sending the request again.

    Normally 5 seconds times the attempt number. A server that is rate
    limiting us (429) or overloaded (503) can say how long to stay away in a
    Retry-After header; coming back sooner than that just earns the same
    refusal and uses up one of the few attempts. So when the header gives a
    number of seconds, wait that long, but never less than the normal wait
    and never more than MAX_RETRY_WAIT_S (the job has a 15-minute limit).
    The header can also hold a date instead of a number; that form is not
    read here and gets the normal wait.
    """
    normal = 5 * attempt
    if not isinstance(exc, httpx.HTTPStatusError):
        return normal
    try:
        asked = float(exc.response.headers.get("Retry-After", ""))
    except ValueError:
        return normal
    if not asked >= 0:      # also turns away "nan"
        return normal
    return min(max(asked, normal), MAX_RETRY_WAIT_S)


def get_json(url: str, params: dict) -> object:
    """GET with a few retries; raises on the final failure, or at once on an
    error that retrying cannot fix (see worth_retrying)."""
    for attempt in range(1, RETRIES + 1):
        try:
            resp = httpx.get(url, params=params, timeout=TIMEOUT_S)
            resp.raise_for_status()
            return resp.json()
        except (httpx.HTTPError, json.JSONDecodeError) as exc:
            if attempt == RETRIES or not worth_retrying(exc):
                raise
            time.sleep(retry_wait(exc, attempt))


def to_float(value) -> float | None:
    """Venues send numbers as numbers, strings, or nothing at all."""
    if value is None or value == "":
        return None
    return float(value)


def as_list(value) -> list:
    """Gamma sends some lists as JSON-encoded strings ('["Yes", "No"]')."""
    if isinstance(value, str):
        return json.loads(value)
    return value or []


def polymarket_row(market: dict, snapshot_ts: str) -> dict:
    """One Gamma market dict -> one CSV row. YES = the first listed outcome."""
    outcomes = as_list(market.get("outcomes"))
    return {
        "snapshot_ts": snapshot_ts,
        "venue": "polymarket",
        "market_id": market["conditionId"],
        "event_id": market.get("slug", ""),
        "title": market.get("question", ""),
        "yes_outcome": outcomes[0] if outcomes else "",
        "yes_bid": to_float(market.get("bestBid")),
        "yes_ask": to_float(market.get("bestAsk")),
        "last_price": to_float(market.get("lastTradePrice")),
        "volume_24h": to_float(market.get("volume24hr")),
        "volume_total": to_float(market.get("volumeNum")),
        "close_time": market.get("endDate", ""),
    }


def kalshi_row(market: dict, snapshot_ts: str) -> dict:
    """One Kalshi market dict -> one CSV row."""
    return {
        "snapshot_ts": snapshot_ts,
        "venue": "kalshi",
        "market_id": market["ticker"],
        "event_id": market.get("event_ticker", ""),
        "title": market.get("title", ""),
        "yes_outcome": market.get("yes_sub_title", ""),
        "yes_bid": to_float(market.get("yes_bid_dollars")),
        "yes_ask": to_float(market.get("yes_ask_dollars")),
        "last_price": to_float(market.get("last_price_dollars")),
        "volume_24h": to_float(market.get("volume_24h_fp")),
        "volume_total": to_float(market.get("volume_fp")),
        "close_time": market.get("close_time", ""),
    }


def top_by_volume(rows: list[dict], n: int) -> list[dict]:
    """The n rows with the highest 24h volume (missing volume counts as 0)."""
    return sorted(rows, key=lambda r: r["volume_24h"] or 0.0, reverse=True)[:n]


def unique_markets(rows: list[dict]) -> list[dict]:
    """Drop repeated market_ids, keeping the first row seen for each.

    Both venues are read one page at a time while trading carries on. On
    Polymarket the listing is sorted by 24h volume, so a market whose volume
    rank drops between two requests slides onto the next page and is sent a
    second time. Two rows for one market in one snapshot would count that
    market twice in every later analysis.
    """
    first_seen: dict[str, dict] = {}
    for row in rows:
        first_seen.setdefault(row["market_id"], row)
    return list(first_seen.values())


def fetch_polymarket(snapshot_ts: str, n: int = TOP_N) -> list[dict]:
    """Top-n open Polymarket markets. Gamma sorts by volume for us."""
    rows: list[dict] = []
    offset = 0
    while len(rows) < n:
        page = get_json(
            f"{GAMMA_BASE}/markets",
            {
                "closed": "false",
                "order": "volume24hr",
                "ascending": "false",
                "limit": POLYMARKET_PAGE,
                "offset": offset,
            },
        )
        if not page:
            break
        already = len(rows)
        rows.extend(polymarket_row(m, snapshot_ts) for m in page if m.get("conditionId"))
        # Deduplicate before the loop checks len(rows): a repeat must not
        # count toward n, or the snapshot would end up short.
        rows = unique_markets(rows)
        if len(rows) == already:
            # A full page with nothing new on it. This loop only ends when it
            # has n markets or an empty page, so if Gamma ever ignored
            # "offset" and kept sending the same page, it would request it
            # again and again until the Actions job timed out, and no file
            # would be written. Keep what we have and say so instead.
            print(
                f"warning: polymarket page at offset {offset} had no new markets; "
                f"stopping with {len(rows)} of the {n} wanted",
                file=sys.stderr,
            )
            break
        offset += POLYMARKET_PAGE
    return top_by_volume(rows, n)


def fetch_kalshi(snapshot_ts: str, n: int = TOP_N) -> list[dict]:
    """Top-n open Kalshi markets, ranked locally after paging through events."""
    rows: list[dict] = []
    cursor = None
    pages = events = 0
    for _ in range(KALSHI_MAX_PAGES):
        params = {"status": "open", "limit": KALSHI_PAGE, "with_nested_markets": "true"}
        if cursor:
            params["cursor"] = cursor
        data = get_json(f"{KALSHI_BASE}/events", params)
        pages += 1
        events += len(data.get("events", []))
        for event in data.get("events", []):
            for market in event.get("markets") or []:
                if market.get("status") == "active":
                    rows.append(kalshi_row(market, snapshot_ts))
        cursor = data.get("cursor")
        if not cursor:
            break
    else:
        # The loop ran out of pages with a cursor still pending: some open
        # events were never seen, so the ranking may miss busy markets. Say
        # so in the Actions log instead of looking like a complete snapshot.
        print(
            f"warning: kalshi paging stopped at KALSHI_MAX_PAGES={KALSHI_MAX_PAGES} "
            f"with more events left; top-{n} ranking may be incomplete",
            file=sys.stderr,
        )
    rows = unique_markets(rows)
    # How much of the venue the ranking was chosen from. A page count equal
    # to KALSHI_MAX_PAGES means the cap needs raising again.
    print(f"kalshi: read {events} open events on {pages} page(s); {len(rows)} active markets to rank")
    return top_by_volume(rows, n)


def blank_columns(rows: list[dict]) -> list[str]:
    """What a venue's rows are missing entirely: "price", "volume_24h", or both.

    polymarket_row and kalshi_row read each number with market.get(), so a
    field the venue has renamed comes back as None for every market without
    any error. One market with no price is normal (nobody has traded it yet);
    every market with no price means the field names above are out of date.
    """
    blank = []
    if not any(r["yes_bid"] is not None or r["yes_ask"] is not None or r["last_price"] is not None for r in rows):
        blank.append("price")
    if not any(r["volume_24h"] is not None for r in rows):
        blank.append("volume_24h")
    return blank


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def main(out_dir: str = "snapshots") -> None:
    now = datetime.now(timezone.utc)
    snapshot_ts = now.isoformat(timespec="seconds")

    kalshi = fetch_kalshi(snapshot_ts)
    polymarket = fetch_polymarket(snapshot_ts)
    if not kalshi or not polymarket:
        sys.exit(f"empty venue: kalshi={len(kalshi)} polymarket={len(polymarket)} rows — not writing")
    for venue, rows in (("kalshi", kalshi), ("polymarket", polymarket)):
        blank = blank_columns(rows)
        if blank:
            # Without volume the "top markets" ranking is arbitrary, and
            # without prices the rows record nothing. A file like that would
            # be committed as if the day had been captured.
            sys.exit(
                f"{venue}: none of the {len(rows)} rows has a {' or a '.join(blank)} — "
                f"the venue has probably renamed a field; not writing"
            )

    path = Path(out_dir) / f"{now:%Y}" / f"{now:%Y-%m-%d}.csv"
    if path.exists():
        # A second run on the same UTC date (a manual run, or a scheduled run
        # that GitHub started late) must not replace the earlier snapshot:
        # that price history cannot be fetched again. Keep both.
        path = path.with_name(f"{now:%Y-%m-%d_%H%M%S}.csv")
        if path.exists():
            sys.exit(f"{path} already exists — not overwriting")
    write_csv(kalshi + polymarket, path)
    print(f"wrote {path}: {len(kalshi)} kalshi + {len(polymarket)} polymarket rows")


if __name__ == "__main__":
    main(*sys.argv[1:2])
