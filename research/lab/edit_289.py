p='pead_v2.py'; s=open(p).read()
# --- upstox OHLC
a='''def refresh_live_quotes(store: EventStore, ctx: SourceContext) -> int:'''
b='''UPSTOX_OHLC_URL = "https://api.upstox.com/v3/market-quote/ohlc"
UPSTOX_NIFTY500_KEY = "NSE_INDEX|Nifty 500"


def parse_upstox_ohlc(payload: Any) -> dict[str, dict[str, Any]]:
    """2.9.89: {"data": {"NSE_EQ:SYM": {"last_price", "instrument_token", "live_ohlc": {open, high, low, close, volume}}}}
    -> {instrument_token: {"price", "open", "high", "low", "volume"}}."""
    out: dict[str, dict[str, Any]] = {}
    for row in ((payload or {}).get("data") or {}).values() if isinstance(payload, dict) else []:
        if not isinstance(row, dict):
            continue
        lo = row.get("live_ohlc") or {}
        price = safe_num(row.get("last_price")) or safe_num(lo.get("close"))
        key = str(row.get("instrument_token") or "")
        if key and price and price > 0:
            out[key] = {"price": price, "open": safe_num(lo.get("open")), "high": safe_num(lo.get("high")),
                        "low": safe_num(lo.get("low")), "volume": safe_num(lo.get("volume"))}
    return out


def upstox_ohlc(stocks: list[tuple[str | None, str | None]], extra_keys: tuple[str, ...] = (), token: str | None = None,
                timeout: int = 20) -> dict[str, dict[str, Any]]:
    """2.9.89: today's live open / high / low and last price for (symbol, ISIN) pairs (and raw
    instrument keys such as the NIFTY 500 index). Returns {SYMBOL or the raw key: quote}."""
    token = token or upstox_token()
    if not token:
        return {}
    try:
        keys = upstox_instrument_keys()
    except Exception:
        keys = {}
    want: dict[str, str] = {k: k for k in extra_keys}
    for sym, isin in stocks:
        key = upstox_key_for(sym, isin, keys)
        if key:
            want.setdefault(key, normalize_symbol(sym) or str(isin).upper())
    out: dict[str, dict[str, Any]] = {}
    ks = sorted(want)
    for i in range(0, len(ks), UPSTOX_BATCH):
        batch = ks[i:i + UPSTOX_BATCH]
        resp = requests.get(UPSTOX_OHLC_URL, params={"instrument_key": ",".join(batch), "interval": "1d"},
                            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, timeout=timeout)
        if resp.status_code == 401:
            raise PermissionError("Upstox rejected the token (HTTP 401): it may have expired or been revoked")
        resp.raise_for_status()
        for k, q in parse_upstox_ohlc(resp.json()).items():
            who = want.get(k)
            if who:
                out[who] = q
    return out


''' + a
assert s.count(a)==1; s=s.replace(a,b,1)

# --- darvas_scan v2
a='''    started, rows, scanned, bt_trades = time.time(), [], 0, []'''
b='''    started, rows, scanned, bt_trades, bt_v2 = time.time(), [], 0, [], []
    idx = load_index_cache()                                          # 2.9.89: NIFTY 500 above its 50 EMA
    mk = pead_plus.market_ok_by_date([str(x)[:10] for x in idx.get("dates") or []], idx.get("closes") or [])
    e50 = pead_plus._ema_series(idx.get("closes") or [], 50) if idx.get("closes") else []
    market = {"asOf": str((idx.get("dates") or [None])[-1])[:10] if idx.get("dates") else None,
              "close": _r2(idx["closes"][-1]) if idx.get("closes") else None, "ema50": _r2(e50[-1]) if e50 else None,
              "ok": mk.get(str((idx.get("dates") or [None])[-1])[:10]) if idx.get("dates") else None, "index": idx.get("index")}'''
assert s.count(a)==1; s=s.replace(a,b,1)
a='''        if row:
            rows.append(row)
        try:                                                          # 2.9.88 track record
            bt_trades += pead_plus.darvas_backtest_stock(it["symbol"], *bars)
        except Exception as exc:
            print(f"Darvas backtest {it['symbol']}: {type(exc).__name__}: {exc}")'''
b='''        if row:
            try:                                                      # 2.9.89 v2 setup on today's candle + tomorrow's live state
                st_ = pead_plus.darvas_v2_state(*bars)
                c_, h_ = bars[4], bars[2]
                n_ = len(c_)
                s50_ = sum(c_[-50:]) / 50 if n_ >= 50 else None
                row["v2"] = pead_plus.darvas_v2_setup(row["ema10"], row["ema20"], s50_, row.get("sma200"),
                                                      max(x for x in h_[-250:-1] if x is not None) if n_ > 1 else None,
                                                      bars[1][-1], h_[-1], bars[3][-1], c_[-1], True, market.get("ok"))
                row["live"] = st_
            except Exception as exc:
                print(f"Darvas v2 {it['symbol']}: {type(exc).__name__}: {exc}")
            rows.append(row)
        try:                                                          # 2.9.88 / 2.9.89 track records
            bt_trades += pead_plus.darvas_backtest_stock(it["symbol"], *bars)
            bt_v2 += pead_plus.darvas_backtest_v2(it["symbol"], *bars, mk)
        except Exception as exc:
            print(f"Darvas backtest {it['symbol']}: {type(exc).__name__}: {exc}")'''
assert s.count(a)==1; s=s.replace(a,b,1)
a='''           "sectorRs": rs, "rows": pead_plus.darvas_finish(rows, rs),
           "backtest": pead_plus.darvas_backtest_summary(bt_trades)}'''
b='''           "sectorRs": rs, "rows": pead_plus.darvas_finish_v2(pead_plus.darvas_finish(rows, rs)), "market": market, "rules": "v2",
           "backtest": pead_plus.darvas_backtest_summary(bt_v2),
           "oldRule": {k: v for k, v in pead_plus.darvas_backtest_summary(bt_trades).items() if k not in ("recent", "open", "byMonth")}}'''
assert s.count(a)==1; s=s.replace(a,b,1)
s=s.replace('DARVAS_REV = "2.9.88"   # a new rev re-runs the scan on the same close (2.9.88: track record)',
            'DARVAS_REV = "2.9.89"   # a new rev re-runs the scan on the same close (2.9.89: rules v2)',1)
# safety: watch rows instead of entry
a='''                r_["noEntry"] = pead_plus.darvas_no_entry(r_) or None
                if r_["noEntry"] and r_.get("entry") is not None:
                    r_["blockedEntry"], r_["entry"] = r_["entry"], None'''
b='''                r_["noEntry"] = pead_plus.darvas_no_entry(r_) or None'''
assert s.count(a)==1; s=s.replace(a,b,1)
open(p,'w').write(s)

p='pead_plus.py'; s=open(p).read()
# darvas_finish_v2
s += '''

DARVAS_WATCH_DIST_PCT = 6.0     # a close within 6% above the 10 EMA can tag it tomorrow


def darvas_finish_v2(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """v2: no next-day buy level. 'formedToday' = the v2 setup on today's close (the buy was at
    today's 3:15-3:25 pm close); 'watch' = could form it tomorrow (screen hit still in the
    window, Stage 2, above the 20 EMA, near enough to the 10 EMA and the 52-week high)."""
    for r in rows:
        v2, lv = r.get("v2") or {}, r.get("live") or {}
        r["entry"] = None
        r["formedToday"] = bool(v2.get("ok"))
        near_high = lv.get("hi250") and r.get("close") and r["close"] >= max(lv["hi250"], r.get("high") or 0) * (1 - DARVAS_NEAR_HIGH_PCT / 100)
        r["watch"] = bool(lv.get("hitWindow") and r.get("stage2") and r.get("signal") != "FAILED" and r.get("distPct") is not None
                          and -DARVAS_ZONE_PCT <= r["distPct"] <= DARVAS_WATCH_DIST_PCT and near_high)
    rows.sort(key=lambda r: (not r.get("formedToday"), not r.get("watch"), {"REVERSAL": 0, "BREAKOUT": 1, "WATCH": 2, "CAUTION": 3, "FAILED": 4}.get(r["signal"], 9),
                             -(r.get("ret1mPct") or -999)))
    return rows
'''
# position_view DARVAS v2
a='''        trail = max(stop0, e10) if e10 is not None else stop0
        view.update({"swingStop": _r2(trail), "positionStop": _r2(trail), "restStop": _r2(trail), "halfStop": None,
                     "oneRHit": False, "halfHit": False, "trailStop": _r2(trail)})
        if last is None:
            view["note"] = "No price for this stock yet."
        elif close is not None and close < trail:
            view["status"], view["note"] = "EXIT", (f"Darvas trade: closed at {close:,.2f}, below "
                                                    f"{'the 10 EMA' if e10 is not None and trail == e10 else 'the stop'} {trail:,.2f}: sell.")
        else:
            view["status"], view["note"] = "HOLD", (f"Darvas trade: hold while it closes above "
                                                    f"{'the 10 EMA' if e10 is not None and trail == e10 else 'the stop'} {trail:,.2f}.")'''
b='''        # 2.9.89 rules v2: half sells at +2R (a limit order); the rest keeps the stop until a close at +0.5R,
        # then trails the higher of the stop and the 10 EMA, judged on the close.
        armed = (_num(st.get("peakClose")) or 0) >= entry + DARVAS_ARM_R * risk
        trail = (max(stop0, e10) if e10 is not None else stop0) if armed else stop0
        half_target = entry + DARVAS_HALF_AT_R * risk
        half_done = bool(pos.get("partialExits"))
        view.update({"swingStop": _r2(trail), "positionStop": _r2(trail), "restStop": _r2(trail), "halfStop": None,
                     "oneRHit": False, "halfHit": half_done, "trailStop": _r2(trail), "trailArmed": armed,
                     "armAt": _r2(entry + DARVAS_ARM_R * risk), "halfTarget": _r2(half_target)})
        what = ("the 10 EMA" if e10 is not None and trail == e10 and armed else "the stop")
        if last is None:
            view["note"] = "No price for this stock yet."
        elif close is not None and close < trail:
            view["status"], view["note"] = "EXIT", f"Darvas trade: closed at {close:,.2f}, below {what} {trail:,.2f}: sell what is left."
        else:
            view["status"], view["note"] = "HOLD", (
                ("Half sold. " if half_done else f"Sell half at +2R ({half_target:,.2f}, a limit order). ")
                + (f"The rest trails the 10 EMA: sell on a close below {trail:,.2f}." if armed else
                   f"Stop {trail:,.2f} until a close at +0.5R ({entry + DARVAS_ARM_R * risk:,.2f}); then the 10 EMA trail starts."))'''
assert s.count(a)==1; s=s.replace(a,b,1)
open(p,'w').write(s)
print("ok")
