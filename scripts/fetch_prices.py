"""Fetch closing prices from the CSE for every share class in data/.

  python scripts/fetch_prices.py               # all symbols (daily job)
  python scripts/fetch_prices.py --missing-only  # only symbols with no price yet
  python scripts/fetch_prices.py --if-stale      # all symbols, but only if any price was
                                                 # fetched before the latest CSE close

If the CSE can't be reached, the previous prices are kept and a warning is
recorded; the site then shows how old the price is.

The same trade summary also gives every listed share's price: they're saved in
generated/market.json, so the Portfolio page can value a holding in a company the site
has no analysis for. It's the whole market, so it says nothing about what's held.
"""
import sys

import cse
from common import GENERATED, note_problem, read_json, tickers_and_symbols, write_json

VOLUME_KEYS = ("quantity", "shareVolume", "sharevolume", "tradeVolume", "tradevolume", "turnover")


def num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def traded(row):
    return any((num(row.get(k)) or 0) > 0 for k in VOLUME_KEYS)


def is_stale(symbols_store, wanted):
    """True if any wanted symbol has no price, or was fetched before the latest close."""
    import datetime
    session = datetime.date.fromisoformat(cse.last_session_date())
    close_at = datetime.datetime.combine(session, cse.MARKET_CLOSE, tzinfo=cse.COLOMBO)
    for s in wanted:
        fetched = (symbols_store.get(s) or {}).get("fetchedAt")
        if not fetched:
            return True
        try:
            if datetime.datetime.fromisoformat(fetched) < close_at:
                return True
        except ValueError:
            return True
    return False


def save_market(summary, session):
    """Every share in the trade summary: {symbol: {name, close, previousClose, priceDate}}."""
    rows = {}
    for sym, row in sorted(summary.items()):
        price = num(row.get("price"))
        if not price:
            continue
        trade_date = next((cse.date_from_cse(row.get(k)) for k in ("lastTradedTime", "tradeDate") if cse.date_from_cse(row.get(k))), None)
        rows[sym] = {"name": cse.nice_name(row.get("name")) if row.get("name") else None, "close": price,
                     "previousClose": num(row.get("previousClose")), "priceDate": trade_date or session}
    if not rows:
        return 0
    write_json(GENERATED / "market.json", {"source": "cse.lk trade summary (unofficial data feed)",
                                           "updatedAt": cse.now_utc(), "symbols": rows})
    return len(rows)


def market_stale():
    """True if generated/market.json is missing or older than the latest close."""
    return is_stale({"x": {"fetchedAt": read_json(GENERATED / "market.json", {}).get("updatedAt")}}, ["x"])


def main(missing_only=False, if_stale=False):
    path = GENERATED / "prices.json"
    store = read_json(path, {})
    symbols_store = store.setdefault("symbols", {})
    wanted = sorted({s for syms in tickers_and_symbols().values() for s in syms})
    if if_stale and not is_stale(symbols_store, wanted):
        print("Prices are already from the latest close.")
        missing_only = True
    if missing_only:
        wanted = [s for s in wanted if s not in symbols_store]
    need_market = market_stale()
    if not wanted and not need_market:
        print("No prices to fetch.")
        return 0

    session = cse.last_session_date()
    try:
        summary = cse.trade_summary()
    except Exception as e:
        summary = {}
        note_problem(f"CSE trade summary unavailable ({e}); trying each share separately.")
    if summary:
        print(f"Saved {save_market(summary, session)} market prices.")
    market_traded = any(traded(r) for r in summary.values())

    ok = 0
    for sym in wanted:
        old = symbols_store.get(sym, {})
        row = summary.get(sym)
        price = prev = None
        did_trade = False
        trade_date = None
        if row and num(row.get("price")):
            price, prev, did_trade = num(row.get("price")), num(row.get("previousClose")), traded(row)
            trade_date = next((cse.date_from_cse(row.get(k)) for k in ("lastTradedTime", "tradeDate") if cse.date_from_cse(row.get(k))), None)
        else:
            try:
                _, _, price, prev = cse.company_info(sym)
                price, prev = num(price), num(prev)
            except Exception as e:
                note_problem(f"{sym}: price fetch failed ({e}); keeping the last known price.")
                if old:
                    old["error"] = str(e)[:200]
                continue
        if not price:
            note_problem(f"{sym}: the CSE returned no price; keeping the last known price.")
            continue

        # Prefer the trade date the CSE reports; otherwise use the latest closed session.
        price_date = trade_date or (session if (market_traded or not old) else old.get("priceDate", session))
        entry = {
            "close": price,
            "previousClose": prev,
            "change": round(price - prev, 2) if prev else None,
            "changePct": round((price - prev) / prev * 100, 2) if prev else None,
            "priceDate": price_date,
            "lastTradeDate": (trade_date or price_date) if did_trade else old.get("lastTradeDate"),
            "fetchedAt": cse.now_utc(),
        }
        symbols_store[sym] = entry
        ok += 1
        print(f"{sym}: {price} (session {price_date}, traded: {did_trade})")

    store["source"] = "cse.lk (unofficial data feed)"
    store["updatedAt"] = cse.now_utc()
    write_json(path, store)
    print(f"Updated {ok} of {len(wanted)} prices.")
    return 0


if __name__ == "__main__":
    sys.exit(main("--missing-only" in sys.argv, "--if-stale" in sys.argv))
