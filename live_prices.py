#!/usr/bin/env python3
"""2.9.59: live prices every LIVE_EVERY_SEC during market hours (09:15-15:30 IST,
trading days), from Upstox with the owner's read-only Analytics Token
(UPSTOX_TOKEN secret; never written or printed). Writes live.json and pushes it.
The stocks are the ones on the page: page.json (liquid declared results and the
owner's holdings). Runs until the close or MAX_MINUTES, whichever comes first;
the next engine run starts it again while the market is open."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import intraday_orb as io_
import pead_v2 as p
import pead_plus as pp
import telegram_bot as tg

ROOT = Path(__file__).resolve().parent
LIVE_PATH = ROOT / "live.json"
IST = ZoneInfo("Asia/Kolkata")
EVERY = int(os.getenv("LIVE_EVERY_SEC", "300"))
MAX_MINUTES = int(os.getenv("LIVE_MAX_MINUTES", "330"))


def market_open(now: datetime) -> bool:
    return p.is_trading_day(now.date()) and (9, 15) <= (now.hour, now.minute) <= (15, 31)


def seconds_to_open(now: datetime) -> float | None:
    """2.9.97: a job started before 9:15 on a trading day waits for the open instead of stopping (3 Dec: the
    9:02 job stopped and the next one started at 9:25, so the first 10 minutes had no live prices or alerts).
    2.9.101: from 8:00 (the morning scan now starts the job when it begins, about 8:36)."""
    if not p.is_trading_day(now.date()) or not ((8, 0) <= (now.hour, now.minute) < (9, 15)):
        return None
    return (now.replace(hour=9, minute=15, second=5, microsecond=0) - now).total_seconds()


_PAGE: dict = {}
_INTRA: dict = {}        # 2.9.98: today's intraday picks and their tracking (live.json "intraday")
_INTRA_REC: dict = {}    # 2.9.98: summary of master/intraday_log.json (live.json "intradayRecord")


def load_page() -> dict:
    for name in ("page.json", "intelligence.json"):
        try:
            return json.loads((ROOT / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


def watch_list() -> dict[str, str]:
    """{SYMBOL: ISIN} for every stock in page.json (falls back to intelligence.json)."""
    data = load_page()
    _PAGE.clear(); _PAGE.update(data or {})
    out: dict[str, str] = {}
    for it in (data or {}).get("items") or []:
        isin = str(it.get("eventId") or "").split("|")[0].strip().upper()
        if it.get("symbol"):
            out[str(it["symbol"]).upper()] = isin if isin.startswith("IN") else ""
    # 2.9.173: new listings (page newListings) are often not page items; the New listings tab needs their live price
    for r in ((data or {}).get("newListings") or {}).get("rows") or []:
        sym = str(r.get("symbol") or "").upper()
        if sym and sym not in out and r.get("status") in ("waiting", "today", "nobox"):
            out[sym] = ""
    # 2.9.120: the owner's watchlist zones need prices too; a stock not on page.json is looked up in page-more.json
    want = {r["symbol"] for r in tg.load_watchlist()} - set(out)
    if want:
        try:
            more = json.loads((ROOT / "page-more.json").read_text(encoding="utf-8"))
            for it in more.get("items") or []:
                sym = str(it.get("symbol") or "").upper()
                isin = str(it.get("eventId") or "").split("|")[0].strip().upper()
                if sym in want and isin.startswith("IN"):
                    out[sym] = isin
        except (OSError, ValueError, AttributeError):
            pass
    return out


def zone_alerts(prices: dict[str, dict]) -> list[tuple[str, str, str, str]]:
    """2.9.120: one alert a day per watchlist stock whose price is inside the owner's zone."""
    out = []
    for r in tg.load_watchlist():
        q = prices.get(r["symbol"])
        px = q and q.get("price")
        if px and r["low"] <= px <= r["high"]:
            out.append((f"{r['symbol']}:zone", f"{r['symbol']} is in your zone",
                        f"Now ₹{px:,.2f}, your zone ₹{r['low']:,.2f}–₹{r['high']:,.2f}"
                        + (f" ({r['note']})" if r.get("note") else "") + ". Your own watchlist, not a rule signal: "
                        "check the chart and the news before you act.", "high"))
    return out


def zone_view(prices: dict[str, dict]) -> list[dict]:
    rows = []
    for r in tg.load_watchlist():
        q = prices.get(r["symbol"]) or {}
        rows.append({**r, "price": q.get("price"), "prevClose": q.get("prevClose")})
    return rows


_BOARD: dict = {}         # 2.9.109: today's buy board (live.json "board")
_NEWLIST: dict = {}       # 2.9.169: new-listing box highs crossed today (live.json "newListings")
_SETUP2: dict = {}        # 2.9.168: the Setup 2 list on today's prices (live.json "setup2"; display only, no alert)
_LIVE_PRICES: dict = {}   # 2.9.112: the latest prices, for the swap rule's R


def snapshot(watch: dict[str, str], prices: dict[str, dict], now: datetime, sent: set[str] | None = None,
             darvas: dict | None = None, darvas_list: list | None = None) -> dict:
    return {"generatedAt": now.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "source": "UPSTOX", "count": len(prices),
            "alerts": {"date": now.date().isoformat(), "sent": sorted(sent or [])},
            **({"darvasSetups": {"date": now.date().isoformat(), "setups": darvas}} if darvas else {}),
            **({"darvasList": {"date": now.date().isoformat(), "rows": darvas_list}} if darvas_list else {}),   # 2.9.96
            **({"board": _BOARD} if _BOARD.get("date") == now.date().isoformat() else {}),                   # 2.9.109
            **({"setup2": _SETUP2} if _SETUP2.get("date") == now.date().isoformat() else {}),                  # 2.9.168
            **({"newListings": _NEWLIST} if _NEWLIST.get("date") == now.date().isoformat() else {}),              # 2.9.169
            **({"intraday": _INTRA} if _INTRA.get("picks") or _INTRA.get("error") else {}),                    # 2.9.98
            **({"intradayRecord": _INTRA_REC} if _INTRA_REC else {}),
            **({"watchZones": zone_view(prices)} if tg.load_watchlist() else {}),                              # 2.9.120
            "prices": {sym: [round(q["price"], 2), q.get("prevClose"), q.get("volume")]
                       for sym, q in prices.items() if sym in watch}}


# ---------------------------------------------------------------------------
# 2.9.60 Instant phone alerts (owner-approved 23 Nov 2026) through ntfy.sh.
# The topic name is the NTFY_TOPIC secret (anyone who knows it can read the
# alerts, so it is long and random and never committed). Each alert fires at
# most once a day; the day's sent keys are kept in live.json so a restarted
# job does not repeat them. Exits are judged on the CLOSE: an intraday alert
# says what the rule does IF the stock closes there.
# ---------------------------------------------------------------------------
NTFY_URL = "https://ntfy.sh/"
ENTRY_SIGNALS = {"ENTRY_EARLY", "ENTRY_PULLBACK", "ENTRY_BREAKOUT", "NEAR_ENTRY", "PULLBACK_ZONE"}


def _f(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def inr(v) -> str:
    return f"₹{v:,.2f}"


MAX_OPEN_TRADES = 5            # the owner's limit: 4-5 open trades
MAX_ABOVE_TRIGGER_PCT = 3.0    # do not buy more than 3% above the trigger
MAX_RISK_PCT = 10.0            # pead_plus.MAX_RISK_PCT


def limit_problem(page: dict, prices: dict | None = None) -> list[str]:
    """2.9.112: at the trade limit, name the trade to swap out (held 10+ sessions, under +0.5R), if any."""
    pos = page.get("positions") or []
    lim = max_trades(page)
    if len(pos) < lim:
        return []
    sw = pp.swap_candidate(pos, prices)
    if sw:
        return [f"{len(pos)} trades open (limit {lim}): to take it, sell {sw['symbol']} first "
                f"(held {sw['held']} sessions, {sw['r']:+.1f}R; swap rule)"]
    return [f"{len(pos)} trades already open (limit {lim}); none to swap (no trade held {pp.SWAP_MIN_SESSIONS}+ sessions "
            f"under +{pp.SWAP_MAX_R:.1f}R)"]


def max_trades(page: dict) -> int:
    """2.9.109: 8 open trades in a bull market, 5 otherwise (the market gauge); 5 without a gauge."""
    return int((page.get("market") or {}).get("maxTrades") or MAX_OPEN_TRADES)


def regime_problems(page: dict) -> list[str]:
    """2.9.109: the market gauge's rule (bear: no new trades); the old risk-off note when there is no gauge."""
    g = page.get("market") or {}
    if g.get("regime") == "BEAR":
        return ["bear market (gauge): no new trades"]
    if not g and ((page.get("regime") or {}).get("label")) == "RISK-OFF":
        return ["market is risk-off: half size at most"]
    return []


def size_note(page: dict, factor: float | None = None) -> str:
    """'Risk 0.75% of capital (mixed market).' from the gauge (factor x the 1% base; the page uses your own base)."""
    g = page.get("market") or {}
    f = g.get("riskFactor") if factor is None else factor
    if not g or f is None:
        return ""
    if f <= 0:
        return f" {g.get('label', '?')} market: no new trades."
    return f" Size: risk {f:g}% of capital ({str(g.get('label') or '?').lower()} market; {f:g}x your risk setting on the page)."


def pretrade_problems(page: dict, it: dict, price: float | None, now: datetime | None = None) -> list[str]:
    """2.9.77 pre-trade check: which of the owner's rules a buy at this price would break."""
    plus = it.get("plus") or {}
    plan, grade = plus.get("plan") or {}, plus.get("grade") or {}
    entry, sl = _f(plan.get("entry")), _f(plan.get("sl"))
    pos = page.get("positions") or []
    sector = plus.get("sectorKey") or it.get("sector")
    out = limit_problem(page)                                          # 2.9.112 with the swap rule
    same = [p_.get("symbol") for p_ in pos if sector and (p_.get("sector") == sector)]
    if same:
        out.append(f"already holding {', '.join(same)} in {sector}")
    if grade.get("tier") not in ("A", "B"):
        out.append(f"grade {grade.get('tier') or '?'}, not A or B")
    if (plus.get("liquidity") or {}).get("pass") is not True:
        out.append("not liquid enough")
    if price is not None and entry is not None:
        if price < entry:
            out.append(f"below the trigger {inr(entry)}")
        elif price > entry * (1 + MAX_ABOVE_TRIGGER_PCT / 100):
            out.append(f"{(price / entry - 1) * 100:.1f}% above the trigger (max {MAX_ABOVE_TRIGGER_PCT:.0f}%)")
    if price is not None and sl is not None and price > sl and (price - sl) / price * 100 > MAX_RISK_PCT:
        out.append(f"risk {(price - sl) / price * 100:.1f}% to the stop (max {MAX_RISK_PCT:.0f}%)")
    sv = plus.get("surveillance") or {}                                   # 2.9.87
    if sv.get("tags"):
        out.append(("exchange surveillance: " if sv.get("level") == "BLOCK" else "exchange caution: ") + ", ".join(sv["tags"]))
    out += regime_problems(page)
    now = now or datetime.now(IST)
    if not ((15, 15) <= (now.hour, now.minute) <= (15, 25)):
        out.append("outside 3:15-3:25 pm: the close has not confirmed it yet")
    return out


DARVAS_MAX_RISK = 5.0
DARVAS_LIST_WINDOW = ((14, 58), (15, 7))     # 2.9.92: one "buyable today" list at about 3 pm
DARVAS_WINDOW = ((15, 8), (15, 27))          # 2.9.89: the v2 buy is at the close, 3:15-3:25 pm


def darvas_candidates(page: dict) -> list[dict]:
    """Darvas rows that can form the v2 setup today (screen hit still in the window, not blocked, not held)."""
    held = {str(p_.get("symbol") or "").upper() for p_ in page.get("positions") or []}
    return [r for r in ((page.get("darvas") or {}).get("rows") or [])
            if (r.get("live") or {}).get("hitWindow") and not r.get("noEntry") and str(r.get("symbol") or "").upper() not in held]


def darvas_live_alerts(page: dict, ohlc: dict[str, dict], index_key: str) -> tuple[list[tuple[str, str, str, str]], dict]:
    """2.9.89: today's candle so far against the v2 setup -> (alerts, {SYM: setup}) for the 3:15 pm buy."""
    mkt = (page.get("darvas") or {}).get("market") or {}
    iq = ohlc.get(index_key) or {}
    if iq.get("price") and mkt.get("ema50"):
        ema = mkt["ema50"] + 2 / 51 * (iq["price"] - mkt["ema50"])
        market_ok = iq["price"] > ema
    else:
        market_ok = mkt.get("ok")
    alerts, setups = [], {}
    for r in darvas_candidates(page):
        sym = str(r.get("symbol") or "").upper()
        q = ohlc.get(sym) or {}
        if not (q.get("price") and q.get("high") and q.get("low")):
            continue
        s = pp.darvas_live_setup(r.get("live") or {}, q.get("open"), q["high"], q["low"], q["price"], market_ok)
        if not s or not s.get("ok"):
            continue
        setups[sym] = {"stop": s["stop"], "price": s["price"], "halfTarget": s["halfTarget"]}
        broken = darvas_problems(page, {**r, "stop": s["stop"]}, q["price"])
        alerts.append((f"{sym}:darvas", f"Darvas setup: {sym} reversal at the 10 EMA",
                       f"{sym} {inr(q['price'])}: today's candle touched the 10 EMA ({inr(s['ema10'])}) and holds the upper half. "
                       f"Buy 3:15-3:25 pm if it still holds. Stop {inr(s['stop'])} (risk {s['riskPct']:.1f}%); sell half at +2R "
                       f"{inr(s['halfTarget'])}; the rest trails the 10 EMA after a close at +0.5R."
                       + (" RULE CHECK: " + "; ".join(broken) + "." if broken else " Rule check: passes."), "default"))
    return alerts, setups


def darvas_list_message(page: dict, ohlc: dict[str, dict], index_key: str) -> tuple[tuple[str, str, str, str] | None, list[dict]]:
    """2.9.92: the 3 pm list: every candidate that can still pass at the close, with its buy zone and stop."""
    mkt = (page.get("darvas") or {}).get("market") or {}
    iq = ohlc.get(index_key) or {}
    if iq.get("price") and mkt.get("ema50"):
        market_ok = iq["price"] > mkt["ema50"] + 2 / 51 * (iq["price"] - mkt["ema50"])
    else:
        market_ok = mkt.get("ok")
    rows = []
    for r in darvas_candidates(page):
        sym = str(r.get("symbol") or "").upper()
        q = ohlc.get(sym) or {}
        if not (q.get("price") and q.get("high") and q.get("low")):
            continue
        z = pp.darvas_buy_zone(r.get("live") or {}, q.get("open"), q["high"], q["low"], q["price"], market_ok)
        if z:
            rows.append({"symbol": sym, **z})
    rows.sort(key=lambda z: (not z["inZone"], z["riskPct"] or 99))
    if market_ok is False:
        return ("darvaslist", "Darvas 3 pm: no buys today", "NIFTY 500 is below its 50 EMA, so the Darvas rules say no new buys today.", "default"), []
    if not rows:
        return ("darvaslist", "Darvas 3 pm: nothing buyable today",
                "No watch-list stock can form the 10 EMA reversal at today's close. No Darvas buy today.", "default"), []
    lines = []
    for z in rows[:8]:
        tag = "IN ZONE now" if z["inZone"] else ("touched, not in zone yet" if z["touched"] else "needs a dip to the 10 EMA first")
        lines.append(f"{z['symbol']} now {inr(z['now'])}: buy only between {inr(z['low'])} and {inr(z['high'])}, stop {inr(z['stop'])} "
                     f"(risk up to {z['riskPct']:.1f}%) - {tag}")
    body = ("Buy 3:15-3:25 pm only if the price is inside its zone then; not above the top, not below the bottom. "
            "A confirmation alert follows at 3:15 for the ones that qualify.\n" + "\n".join(lines))
    return ("darvaslist", f"Darvas 3 pm list: {sum(1 for z in rows if z['inZone'])} in zone, {len(rows)} possible", body, "high"), rows


def darvas_problems(page: dict, r: dict, price: float | None) -> list[str]:
    """2.9.88: which of the owner's rules a Darvas buy at this price would break."""
    pos = page.get("positions") or []
    out = limit_problem(page)                                          # 2.9.112 with the swap rule
    sector = r.get("sector")
    same = [p_.get("symbol") for p_ in pos if sector and p_.get("sector") == sector]
    if same:
        out.append(f"already holding {', '.join(same)} in {sector}")
    sl = _f(r.get("stop"))
    if price is not None and sl is not None and price > sl and (price - sl) / price * 100 > DARVAS_MAX_RISK:
        out.append(f"risk {(price - sl) / price * 100:.1f}% to the stop (max {DARVAS_MAX_RISK:.0f}%)")
    if str(r.get("sectorRs") or "").upper() == "WEAK":
        out.append("sector weak")
    out += regime_problems(page)
    sv = r.get("surveillance") or {}
    if sv.get("tags"):
        out.append("exchange caution: " + ", ".join(sv["tags"]))
    nr = r.get("nextResult") or {}
    if nr.get("sessions") is not None and nr["sessions"] <= 10:
        out.append(f"results on {nr['date']} ({nr['sessions']} sessions away)")
    return out


# ---------------------------------------------------------------------------
# 2.9.109 (owner, 5 Dec: "yes to all"): "Today's buys" board at 3:10 pm. Only the three entries the 8-year study
# found worth trading (2019-26, true BSE result days, 0.25% costs): the power earnings gap (+0.78R a trade, every
# year positive), the PEAD day-2 entry near the 52-week high (+0.68R) and the Darvas 4% day (+0.30-0.48R). The
# engine leaves tomorrow's candidates in page.json "buyBoard"; here today's candle decides. Buy 3:15-3:25 pm.
# ---------------------------------------------------------------------------
BOARD_SHOW = ((14, 30), (15, 27))      # rows on the page (live.json "board") from 2:30 pm
BOARD_ALERT = ((15, 8), (15, 27))      # phone alerts from 3:08 pm; the buy is 3:15-3:25 pm
MAX_BOARD_ALERTS = 6                   # a day, its own limit
BOARD_KINDS = {"peg": "Power earnings gap", "d2": "PEAD day 2", "dv4": "Darvas 4% day"}
BOARD_ORDER = {"peg": 0, "d2": 1, "dv4": 2}


def _market_ok(page: dict, ohlc: dict[str, dict], index_key: str):
    """NIFTY 500 above its 50 EMA with today's price (the Darvas rule's market filter)."""
    mkt = (page.get("darvas") or {}).get("market") or {}
    iq = ohlc.get(index_key) or {}
    if iq.get("price") and mkt.get("ema50"):
        return iq["price"] > mkt["ema50"] + 2 / 51 * (iq["price"] - mkt["ema50"])
    return mkt.get("ok")


def _day(iso) -> str:
    try:
        d = datetime.fromisoformat(str(iso)[:10])
        return f"{d.day} {d:%b}"
    except ValueError:
        return str(iso or "?")


def board_symbols(page: dict, today: str) -> list[str]:
    """Stocks whose candle today decides a board entry."""
    bb = page.get("buyBoard") or {}
    if not bb or str(bb.get("asOf") or "") >= today:
        return []
    out = [r.get("symbol") for r in (bb.get("d2") or []) + (bb.get("dv4") or [])]
    v50 = bb.get("vol50") or {}
    out += [it.get("symbol") for it in page.get("items") or []
            if str(it.get("reactionSession") or "")[:10] == today and it.get("symbol") in v50]
    seen, uniq = set(), []
    for x in out:
        x = str(x or "").upper()
        if x and x not in seen:
            seen.add(x)
            uniq.append(x)
    return uniq


def board_rows(page: dict, ohlc: dict[str, dict], prices: dict[str, dict], index_key: str, today: str) -> list[dict]:
    """Pure: today's qualifying board entries (best setup first), each with its buy price, stop and rule check."""
    bb = page.get("buyBoard") or {}
    if not bb or str(bb.get("asOf") or "") >= today:
        return []
    held = {str(p_.get("symbol") or "").upper() for p_ in page.get("positions") or []}
    mok = _market_ok(page, ohlc, index_key)
    rows = []
    for c in bb.get("d2") or []:
        sym = str(c.get("symbol") or "").upper()
        q = ohlc.get(sym) or {}
        x = pp.d2_live(c, _f(q.get("price")) or _f((prices.get(sym) or {}).get("price")))
        if x:
            rows.append({"symbol": sym, "kind": "d2", "sector": c.get("sector"), **x, "evidence": c.get("evidence"),
                         "why": f"result day {c.get('reactPct'):+.1f}% on {_day(c.get('reactionDate'))}, {c.get('belowHighPct'):.1f}% under the "
                                f"52-week high, holding above that day's close {inr(c['reactionClose'])}"})
    for st in bb.get("dv4") or []:
        sym = str(st.get("symbol") or "").upper()
        q = dict(ohlc.get(sym) or {})
        x = pp.dv4_live(st, q, mok)
        if x:
            rows.append({"symbol": sym, "kind": "dv4", "sector": st.get("sector"), **x,
                         "why": f"up {x['upPct']:.1f}% after a red day, above its 20-day high and in a Stage 2 trend"})
    v50 = bb.get("vol50") or {}
    for it in page.get("items") or []:
        sym = str(it.get("symbol") or "").upper()
        if str(it.get("reactionSession") or "")[:10] != today or sym not in v50:
            continue
        q = ohlc.get(sym) or {}
        prev = _f((prices.get(sym) or {}).get("prevClose")) or _f(q.get("prevClose"))
        x = pp.peg_live(q, prev, _f(v50.get(sym)))
        ev_ = pp.evidence_live((bb.get("evBase") or {}).get(sym), (x or {}).get("price"))     # 2.9.112
        if x and ev_ is not None and ev_ < pp.EVIDENCE_BOARD_MIN:
            continue
        if x:
            rows.append({"symbol": sym, "kind": "peg", "sector": (it.get("plus") or {}).get("sectorKey") or it.get("sector"), **x,
                         "evidence": ev_,
                         "why": f"result day: opened {x['gapPct']:+.1f}% on {x['rvol']:.1f}x its 50-day volume, holding the upper half"})
    rows.sort(key=lambda r: (-(r.get("evidence") or 0), BOARD_ORDER[r["kind"]], r["riskPct"] or 99))   # 2.9.112: best evidence first
    out, seen = [], set()
    for r in rows:                                        # one row a stock: the stronger setup
        if r["symbol"] in seen:
            continue
        seen.add(r["symbol"])
        r["label"] = BOARD_KINDS[r["kind"]]
        r["held"] = r["symbol"] in held
        r["oneR"] = pp._r2(r["price"] + (r["price"] - r["stop"]))
        r["problems"] = board_problems(page, r)
        out.append(r)
    return out


def board_problems(page: dict, r: dict) -> list[str]:
    pos = page.get("positions") or []
    out = []
    if r.get("held"):
        out.append("already held")
    out += limit_problem(page, _LIVE_PRICES)                           # 2.9.112 with the swap rule
    same = [p_.get("symbol") for p_ in pos if r.get("sector") and p_.get("sector") == r.get("sector")]
    if same:
        out.append(f"already holding {', '.join(same)} in {r['sector']}")
    it = next((x for x in page.get("items") or [] if str(x.get("symbol") or "").upper() == r["symbol"]), None)
    sv = (((it or {}).get("plus") or {}).get("surveillance")) or {}
    if sv.get("tags"):
        out.append(("exchange surveillance: " if sv.get("level") == "BLOCK" else "exchange caution: ") + ", ".join(sv["tags"]))
    return out + regime_problems(page)


def board_alerts(page: dict, rows: list[dict]) -> list[tuple[str, str, str, str]]:
    """One alert a stock; none in a bear market (the gauge's rule: no new trades)."""
    g = page.get("market") or {}
    if g.get("regime") == "BEAR":
        return []
    out = []
    for r in rows:
        if r.get("held"):
            continue
        R = r["price"] - r["stop"]
        if r["kind"] == "dv4":
            exit_ = (f"Exit (Darvas rule): sell half at +2R {inr(r['halfTarget'])}; the rest keeps the stop until a close at +0.5R, "
                     "then trails the 10 EMA.")
        else:
            exit_ = (f"Exit (PEAD rule): the stop holds until a close at +1R {inr(r['oneR'])}, then cost; half below the 10 EMA, "
                     f"the rest below the 20 EMA; from +3R {inr(r['price'] + 3 * R)} the 20 / 50 EMA.")
        out.append((f"{r['symbol']}:{r['kind']}", f"BUY {r['symbol']}: {r['label']} ({inr(r['price'])})",
                    f"{r['symbol']} {inr(r['price'])}: {r['why']}"
                    + (f"; evidence {r['evidence']:+d}" if r.get("evidence") is not None else "")
                    + ". Buy 3:15-3:25 pm only if it still qualifies then (limit order). "
                    f"Stop {inr(r['stop'])} (risk {r['riskPct']:.1f}%, {inr(R)} a share).{size_note(page)} {exit_}"
                    + (" RULE CHECK: " + "; ".join(r["problems"]) + "." if r["problems"] else " Rule check: passes."), "high"))
    return out


def _lines(pos: dict) -> tuple[str, str]:
    """2.9.105: the names of the half / rest lines (10 / 20 EMA; from +3R the 20 / 50 EMA)."""
    hl = pos.get("halfLine") or "10 EMA"
    rl = pos.get("restLine")
    rl = f"{rl} / cost" if rl and rl not in ("cost", "stop") else (rl or "20 EMA / cost")
    return hl, rl


def off_rule_action(pos: dict, price: float) -> tuple[str, str] | None:
    """2.9.155: an off-rule trade follows the exit the owner set when buying (2.9.149, the same lines as My trades):
    half on a close below the 10 EMA, the rest below the 20 EMA, an emergency stop. The phone messages still used the
    PEAD stop / +1R plan, so CMLL closing under its 10 EMA would have read "Hold". Returns (action, line text);
    action HOLD, HALF, REST, ALL or EXIT; None for a trade on the rules."""
    if str(pos.get("strategy") or "").upper() == "DARVAS":
        return None
    if pos.get("offRule") is not True and not re.search(r"\boff[- ]rule\b", str(pos.get("setup") or ""), re.I):
        return None
    if re.search(r"\bexit: PEAD exit\b", str(pos.get("setup") or ""), re.I):        # 2.9.183: bought off the rules, sold by them (INTEGRIS)
        return None
    e10, e20, es = _f(pos.get("ema10")), _f(pos.get("ema20")), _f(pos.get("initialStop"))
    sold = bool(pos.get("partialExits"))
    at = lambda v: inr(v) if v is not None else "(no data yet)"
    if es is not None and price < es:
        return "EXIT", f"the emergency stop {inr(es)}"
    if e20 is not None and price < e20:
        return ("REST" if sold else "ALL"), f"the 20 EMA {inr(e20)}"
    if not sold and e10 is not None and price < e10:
        return "HALF", f"the 10 EMA {inr(e10)}"
    if sold:
        return "HOLD", f"half sold, rest below the 20 EMA {at(e20)}"
    return "HOLD", f"your exit: half below the 10 EMA {at(e10)}, rest below the 20 EMA {at(e20)}"


OFF_RULE_WORDS = {"EXIT": "EXIT", "ALL": "SELL ALL", "REST": "SELL REST", "HALF": "SELL HALF"}


def close_summary(page: dict, prices: dict[str, dict]) -> tuple[str, str] | None:
    """2.9.77: one message after 3:30 pm with what the rule says on the closing price for every trade."""
    acts, holds = [], []
    for pos in page.get("positions") or []:
        sym = str(pos.get("symbol") or "").upper()
        price = _f((prices.get(sym) or {}).get("price")) or _f(pos.get("last"))
        e, s0, r1 = _f(pos.get("entryPrice")), _f(pos.get("initialStop")), _f(pos.get("oneR"))
        half, rest = _f(pos.get("halfStop")), _f(pos.get("restStop"))
        if price is None or e is None:
            continue
        head = f"{sym} {inr(price)} ({(price / e - 1) * 100:+.1f}%)"
        part = bool(pos.get("partialExits"))
        if str(pos.get("strategy") or "").upper() == "DARVAS":
            tr = _f(pos.get("trailStop")) or s0
            (acts if tr is not None and price < tr else holds).append(
                f"{'EXIT' if tr is not None and price < tr else 'Hold'}: {head} Darvas, 10 EMA trail {inr(tr)}")
            continue
        off = off_rule_action(pos, price)                              # 2.9.155
        if off:
            if off[0] == "HOLD":
                holds.append(f"Hold: {head}, {off[1]}")
            else:
                acts.append(f"{OFF_RULE_WORDS[off[0]]}: {head} closed below {off[1]} (your off-rule exit)")
            continue
        hl, rl = _lines(pos)
        if pos.get("oneRHit"):
            if rest is not None and price < rest:
                acts.append(f"SELL REST: {head} closed below {inr(rest)} ({rl})")
            elif half is not None and price < half and not part and not pos.get("halfHit"):
                acts.append(f"SELL HALF: {head} closed below the {hl} {inr(half)}; rest below {inr(rest)}")
            else:
                holds.append(f"Hold: {head}, {'half sold, ' if part else ''}{'rest' if part else 'half'} below {inr(rest if part else half)}")
        else:
            if s0 is not None and price < s0:
                acts.append(f"EXIT: {head} closed below the stop {inr(s0)}")
            elif r1 is not None and price >= r1:
                acts.append(f"+1R: {head} closed at/above {inr(r1)}; stop moves to cost {inr(e)}")
            else:
                holds.append(f"Hold: {head}, stop {inr(s0)}, +1R {inr(r1)}")
    if not acts and not holds:
        return None
    title = f"Close check: {len(acts)} action{'s' if len(acts) != 1 else ''}" if acts else "Close check: all hold"
    body = "\n".join(acts + holds) + "\nLast traded price at 3:30 pm; NSE's official close can differ slightly (tonight's check confirms)."
    return title, body


def alerts_for(page: dict, prices: dict[str, dict]) -> list[tuple[str, str, str, str]]:
    """(key, title, body, priority) for every condition met at these prices."""
    out = []
    held = set()
    for pos in page.get("positions") or []:
        sym = str(pos.get("symbol") or "").upper()
        held.add(sym)
        q = prices.get(sym)
        price = _f(q and q.get("price"))
        e, s0, r1 = _f(pos.get("entryPrice")), _f(pos.get("initialStop")), _f(pos.get("oneR"))
        half, rest = _f(pos.get("halfStop")), _f(pos.get("restStop"))
        if price is None or e is None:
            continue
        pnl = (price / e - 1) * 100
        if str(pos.get("strategy") or "").upper() == "DARVAS":           # 2.9.89 rules v2
            tr = _f(pos.get("trailStop")) or s0
            ht = _f(pos.get("halfTarget"))
            if tr is not None and price < tr:
                what = "10 EMA trail" if pos.get("trailArmed") else "stop"
                out.append((f"{sym}:stop", f"{sym} below its {what} {inr(tr)}",
                            f"Darvas trade {sym} {inr(price)} ({pnl:+.1f}%) is below the {what} {inr(tr)}. If it CLOSES below, the rule says sell what is left.", "high"))
            elif ht is not None and price >= ht and not pos.get("halfHit"):
                out.append((f"{sym}:half", f"{sym} at +2R {inr(ht)}: sell half",
                            f"Darvas trade {sym} {inr(price)} ({pnl:+.1f}%) reached +2R {inr(ht)}. The rule sells half here; the rest "
                            "keeps trailing the 10 EMA.", "default"))
            continue
        off = off_rule_action(pos, price)                              # 2.9.155
        if off:
            if off[0] != "HOLD":
                key = {"EXIT": "stop", "HALF": "half"}.get(off[0], "rest")
                out.append((f"{sym}:{key}", f"{sym} below {off[1]}",
                            f"Off-rule trade {sym} {inr(price)} ({pnl:+.1f}%) is below {off[1]}. If it CLOSES below, your own exit "
                            f"says {OFF_RULE_WORDS[off[0]].lower()}.", "default" if off[0] == "HALF" else "high"))
            continue
        hl, rl = _lines(pos)
        if pos.get("oneRHit"):
            if rest is not None and price < rest:
                out.append((f"{sym}:rest", f"{sym} below {inr(rest)} ({rl})",
                            f"{sym} {inr(price)} ({pnl:+.1f}%) is below {inr(rest)}. If it CLOSES below, the rule says sell everything left.", "high"))
            elif half is not None and price < half and not pos.get("halfHit"):
                out.append((f"{sym}:half", f"{sym} below its {hl} {inr(half)}",
                            f"{sym} {inr(price)} ({pnl:+.1f}%) is below the {hl} {inr(half)}. If it CLOSES below, the rule says sell half; the rest goes below {inr(rest) if rest else 'cost'}.", "default"))
        else:
            if s0 is not None and price < s0:
                out.append((f"{sym}:stop", f"{sym} below its stop {inr(s0)}",
                            f"{sym} {inr(price)} ({pnl:+.1f}%) is below the stop {inr(s0)}. If it CLOSES below, the rule says exit.", "high"))
            elif r1 is not None and price >= r1:
                out.append((f"{sym}:1r", f"{sym} at +1R {inr(r1)}",
                            f"{sym} {inr(price)} ({pnl:+.1f}%) reached +1R {inr(r1)}. On a CLOSE above it the stop moves to your cost {inr(e)}.", "default"))
    for it in page.get("items") or []:
        sym = str(it.get("symbol") or "").upper()
        plus = it.get("plus") or {}
        plan, grade = plus.get("plan") or {}, plus.get("grade") or {}
        stage2 = ((plus.get("price") or {}).get("stage") or {}).get("stage") == 2
        if sym in held or plan.get("signal") not in ENTRY_SIGNALS:
            continue
        if not (grade.get("tier") == "A" or (grade.get("tier") == "B" and stage2)):
            continue                                   # A grades, or B grades in Stage 2
        if (plus.get("liquidity") or {}).get("pass") is not True:
            continue
        q = prices.get(sym)
        price, entry, sl = _f(q and q.get("price")), _f(plan.get("entry")), _f(plan.get("sl"))
        if price is None or entry is None or sl is None or price < entry:
            continue
        if price > entry * 1.03:
            continue                                   # more than 3% above: do not chase
        risk = (price - sl) / price * 100
        stage = (plus.get("price") or {}).get("stage") or {}
        broken = pretrade_problems(page, it, price)                    # 2.9.77: the owner's own rules
        ed = plus.get("edge") or {}                                       # 2.9.90 edge score (display only)
        of = ed.get("of") or 3                                            # 2.9.103: 5 checks
        names = {"rs": "beats the NIFTY 500", "vol": "quiet result-day volume", "risk": "risk 6% or less",
                 "stage2": "Stage 2 trend", "accel": "revenue and profit up on the last quarter"}
        edge_txt = (f" Edge {ed.get('score')}/{of} (" + ", ".join(
            names.get(c["key"], c["key"]) for c in ed.get("checks") or [] if c.get("ok")) + ")." if ed.get("checks") and ed.get("score") else
            (f" Edge 0/{of}." if ed.get("known") == of else ""))
        pl_ = plus.get("plan") or {}
        if pl_.get("regimeBlock") or pl_.get("evidenceBlock") or pl_.get("handsBlock"):   # 2.9.109 bear; 2.9.112 evidence; 2.9.113 weak hands
            continue
        ev_ = plus.get("evidence") or {}
        if ev_.get("checks"):                                             # 2.9.112: the evidence replaces the edge text
            edge_txt = f" Evidence {ev_['score']:+d} (" + ", ".join(c["text"] for c in ev_["checks"] if c.get("pts")) + ")."
        if pl_.get("rsHalf"):                                             # 2.9.103 (owner, 4 Dec)
            edge_txt += f" HALF SIZE: RS {round(pl_.get('rsRating'))} is under 50."
        rf_ = _f(pl_.get("regimeFactor"))
        if rf_ is not None:                                               # 2.9.109 (owner, 5 Dec)
            edge_txt += (" MIXED MARKET: half size" if rf_ < 1 else " Bull market: full size") + size_note(page, rf_)
        out.append((f"{sym}:entry", f"{sym} at its trigger {inr(entry)} ({grade.get('tier')} {grade.get('score')}, "
                    + (f"evidence {ev_['score']:+d})" if ev_.get("checks") else f"edge {ed.get('score', '?')}/{of})"),
                    f"{sym} {inr(price)} is above its trigger {inr(entry)}. Stop {inr(sl)} (risk {risk:.1f}%)"
                    + (", Stage 2" if stage.get("stage") == 2 else "") + "." + edge_txt + " Buy only 3:15-3:25 pm if it is still above, limit order."
                    + (" RULE CHECK: " + "; ".join(broken) + "." if broken else " Rule check: passes."),
                    "default"))
    for r in ((page.get("darvas") or {}).get("rows") or []):              # 2.9.78 Darvas triggers
        sym, entry, sl = str(r.get("symbol") or "").upper(), _f(r.get("entry")), _f(r.get("stop"))
        if sym in held or entry is None or sl is None or r.get("noEntry"):
            continue
        q = prices.get(sym)
        price = _f(q and q.get("price"))
        if price is None or price < entry or price > entry * 1.03:
            continue
        risk = (price - sl) / price * 100
        broken = darvas_problems(page, r, price)                          # 2.9.88: the same checks as PEAD
        out.append((f"{sym}:darvas", f"Darvas: {sym} broke its reversal high {inr(entry)}",
                    f"{sym} {inr(price)} is above the reversal candle's high {inr(entry)}. Stop {inr(sl)} (risk {risk:.1f}%), "
                    f"trail the 10 EMA {inr(r.get('trail'))}. Sector {str(r.get('sectorRs') or 'n/a').lower()}."
                    + (" RULE CHECK: " + "; ".join(broken) + "." if broken else " Rule check: passes."), "default"))
    return out


MAX_ENTRY_ALERTS = 5          # a day; trade alerts are never capped
MAX_NEWLIST_ALERTS = 5        # 2.9.169: new-listing box breakouts, their own daily limit
MAX_NEWLIST_SKIP_ALERTS = 3   # 2.9.182: the ones a rule skips no longer use up those five (1 Jan: SYMBIOTEC was dropped)
MAX_DARVAS_ALERTS = 5         # 2.9.91: its own daily limit (2 Dec: 5 PEAD entries by 11:14 used up the shared one and 4 setups were never sent)


def send_alerts(found, sent: set[str], topic: str | None) -> list[str]:
    """Posts the ones not sent today; returns the keys posted."""
    import requests
    done = []
    entries = sum(1 for k in sent if k.endswith(":entry"))
    darvas = sum(1 for k in sent if k.endswith(":darvas"))
    newl = sum(1 for k in sent if k.endswith(":newlist"))
    nskip = sum(1 for k in sent if k.endswith(":newlistskip"))
    board = sum(1 for k in sent if k.rsplit(":", 1)[-1] in BOARD_KINDS)
    for key, title, body, prio in found:
        if key in sent or not (topic or tg.configured()):
            continue
        if key.rsplit(":", 1)[-1] in BOARD_KINDS:                # 2.9.109
            if board >= MAX_BOARD_ALERTS:
                continue
            board += 1
        if key.endswith(":entry"):
            if entries >= MAX_ENTRY_ALERTS:
                continue
            entries += 1
        if key.endswith(":darvas"):
            if darvas >= MAX_DARVAS_ALERTS:
                continue
            darvas += 1
        if key.endswith(":newlist"):
            if newl >= MAX_NEWLIST_ALERTS:
                continue
            newl += 1
        if key.endswith(":newlistskip"):                       # 2.9.182
            if nskip >= MAX_NEWLIST_SKIP_ALERTS or key[:-4] in sent:
                continue
            nskip += 1
        if key.endswith(":newlist") and key + "skip" in sent:
            continue                                            # told once already today
        ok = tg.send(title, body, key)                      # 2.9.74: Telegram with buttons (when configured)
        try:
            if topic:
                r = requests.post(NTFY_URL + topic, data=body.encode("utf-8"), timeout=15,
                                  headers={"Title": title.encode("utf-8"), "Priority": prio, "Tags": "chart_with_upwards_trend"})
                ok = ok or r.status_code < 300
        except Exception as exc:
            print(f"Alert {key} not sent: {type(exc).__name__}")
        if ok:
            done.append(key)
    return done


def start_next_live_job() -> bool:
    """2.9.91: hand over to a fresh live job (it queues behind this one in the concurrency group)."""
    repo, token = os.getenv("GITHUB_REPOSITORY"), os.getenv("GITHUB_TOKEN")
    if not repo or not token:
        return False
    try:
        import requests
        r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/live.yml/dispatches",
                          json={"ref": os.getenv("GITHUB_REF_NAME", "main")}, timeout=20,
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        return r.status_code < 300
    except Exception as exc:
        print(f"Next live job not started: {type(exc).__name__}")
        return False


# ---------------------------------------------------------------------------
# 2.9.98 Intraday stocks in play (owner, 3 Dec: "Can we add this to our webpage?"). At 9:20 the first
# 5-minute candle of every F&O stock gives the day's 3 picks (intraday_orb.choose) and one phone alert;
# each run then replays the 3 stocks' candles with the backtest's rules (paper; nothing is ordered).
# After 3:15 the day goes into master/intraday_log.json, the page's paper record.
# ---------------------------------------------------------------------------
def intraday_due(now: datetime) -> float | None:
    """Seconds until 9:20:10 while today's picks are still to come (the loop wakes then, not at its usual time)."""
    if _INTRA.get("date") == now.date().isoformat() and _INTRA.get("picks"):
        return None
    if not p.is_trading_day(now.date()):
        return None
    s = (now.replace(hour=io_.PICK_AT[0], minute=io_.PICK_AT[1], second=io_.PICK_AT[2], microsecond=0) - now).total_seconds()
    if 0 < s <= 600:
        return s
    return 60.0 if -900 < s <= 0 else None              # picks failed (Upstox slow): retry every minute until 9:35


def intraday_step(now: datetime, token: str | None = None) -> list[tuple[str, str, str, str]]:
    """Today's picks once the first candle is complete, then the trades' state. Returns the alert to send."""
    today = now.date().isoformat()
    if _INTRA.get("date") != today:
        _INTRA.clear()
        _INTRA["date"] = today
    if (now.hour, now.minute, now.second) < io_.PICK_AT:
        return []
    token = token or p.upstox_token()
    out = []
    if not _INTRA.get("picks"):
        fno = p.upstox_instrument_keys().get("fno") or {}
        if not fno:
            _INTRA["error"] = "The F&O list could not be read from Upstox."
            return []
        first = io_.first_candles(fno, token)
        if len(first) < 0.8 * len(fno):                     # a partial list could miss the real top 3
            _INTRA["error"] = f"First candles came for only {len(first)} of {len(fno)} F&O stocks; retrying."
            return []
        sectors = {str(it.get("symbol") or "").upper(): it.get("sector") for it in (_PAGE or load_page()).get("items") or []}
        picks = io_.choose(first, io_.avg_volumes(ROOT / "master" / "eod", now.date()), fno,
                           prev=io_.prev_closes(ROOT / "master" / "eod", now.date()), sectors=sectors)     # 2.9.99: sector view
        if not picks:
            _INTRA["error"] = f"First candles came for {len(first)} of {len(fno)} F&O stocks; no picks."
            return []
        late = (now.hour, now.minute) >= (9, 35)
        _INTRA.update(picks=picks, pickedAt=now.strftime("%H:%M"), universe=len(first), late=late)
        _INTRA.pop("error", None)
        print(f"{now:%H:%M} IST: intraday picks " + ", ".join(f"{x['symbol']} {x['side']}" for x in picks))
        if io_.ALERTS and (now.hour, now.minute) < (10, 15):      # 2.9.100: off (owner, 3 Dec); page record only
            out.append(io_.alert(picks, late))
    done = io_.done_bars(now)
    for pk in _INTRA["picks"]:
        if not pk.get("side"):
            pk["status"] = {"state": "SKIP"}
            continue
        if done > io_.EXIT_BAR and (pk.get("status") or {}).get("state") in io_.FINAL:
            continue
        try:
            pk["status"] = io_.track(pk, io_.fetch_candles(pk["key"], token), done)
        except PermissionError:
            raise
        except Exception as exc:
            print(f"Intraday {pk.get('symbol')}: {type(exc).__name__}: {exc}")
    _INTRA["updatedAt"] = now.strftime("%H:%M")
    return out


def board_step(now: datetime, watch: dict[str, str], prices: dict[str, dict]) -> list[tuple[str, str, str, str]]:
    """2.9.109: today's candles for the board's stocks -> live.json "board" rows; the alerts from 3:08 pm."""
    today = now.date().isoformat()
    syms = board_symbols(_PAGE, today)
    if _BOARD.get("date") != today:
        _BOARD.clear()
        _BOARD["date"] = today
    g = _PAGE.get("market") or {}
    _BOARD.update(regime=g.get("regime"), label=g.get("label"), riskPct=g.get("riskPct"), checked=len(syms),
                  at=now.strftime("%H:%M"), boardAsOf=(_PAGE.get("buyBoard") or {}).get("asOf"))
    if not syms:
        _BOARD["rows"] = []
        return []
    ohlc = p.upstox_ohlc([(s_, watch.get(s_)) for s_ in syms], extra_keys=(p.UPSTOX_NIFTY500_KEY,))
    _LIVE_PRICES.clear(); _LIVE_PRICES.update(prices)
    rows = board_rows(_PAGE, ohlc, prices, p.UPSTOX_NIFTY500_KEY, today)
    _BOARD["rows"] = rows
    _BOARD["marketOk"] = _market_ok(_PAGE, ohlc, p.UPSTOX_NIFTY500_KEY)
    print(f"{now:%H:%M} IST: buy board {len(rows)} of {len(syms)}: " + ", ".join(f"{r['symbol']} {r['kind']}" for r in rows))
    if BOARD_ALERT[0] <= (now.hour, now.minute) <= BOARD_ALERT[1]:
        board_log_step(_BOARD, rows, now, g.get("regime"))
        return board_alerts(_PAGE, rows)
    return []


BOARD_BUY_FROM = (15, 15)     # 2.9.112: a check at 3:15 pm or later is the price a buy could get


def board_log_step(board: dict, rows: list[dict], now: datetime, regime: str | None) -> None:
    """2.9.112: what the board showed, for its live record (the engine turns it into master/board_log.json)."""
    lg = board.setdefault("log", {})
    hm = now.strftime("%H:%M")
    for r in rows:
        e = lg.setdefault(f"{r['symbol']}:{r['kind']}", {"symbol": r["symbol"], "kind": r["kind"], "first": hm,
                                                         "firstPrice": r["price"], "evidence": r.get("evidence")})
        e.update(last=hm, lastPrice=r["price"], held=bool(r.get("held")), alerted=regime != "BEAR" and not r.get("held"))
        if (now.hour, now.minute) >= BOARD_BUY_FROM and e.get("buyPrice") is None:
            e.update(buyAt=hm, buyPrice=r["price"], buyStop=r["stop"], problems=r.get("problems") or [])


def intraday_log_day() -> bool:
    """After 3:15: today's rows into master/intraday_log.json (once); refreshes the page's record."""
    changed = io_.append_day(_INTRA)
    _INTRA_REC.clear()
    _INTRA_REC.update(io_.summary(io_.load_log()))
    return changed


def intraday_finish_past(state: dict, token: str | None = None) -> bool:
    """A day whose close the live job missed (job ended early): replay that day's candles and log it."""
    if not state.get("picks") or not state.get("date"):
        return False
    if any(r.get("date") == state["date"] for r in io_.load_log().get("rows") or []):
        return False
    token = token or p.upstox_token()
    for pk in state["picks"]:
        if pk.get("side") and pk.get("key"):
            try:
                pk["status"] = io_.track(pk, io_.fetch_candles(pk["key"], token, day=state["date"]), 75)
            except PermissionError:
                raise
            except Exception as exc:
                print(f"Intraday {state['date']} {pk.get('symbol')}: {type(exc).__name__}")
                return False
        else:
            pk["status"] = {"state": "SKIP"}
    return io_.append_day(state)


def save_intraday() -> None:
    """Writes the intraday blocks into the current live.json without touching its prices."""
    try:
        doc = json.loads(LIVE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    if _INTRA.get("picks") or _INTRA.get("error"):
        doc["intraday"] = _INTRA
    if _INTRA_REC:
        doc["intradayRecord"] = _INTRA_REC
    LIVE_PATH.write_text(json.dumps(doc, separators=(",", ":")) + "\n", encoding="utf-8")


NEWLIST_WINDOW = ((9, 15), (15, 30))


def newlist_sector(page: dict, r: dict) -> str | None:
    """A new listing's sector: from its row, else from the page's stock list; None when nobody has given one."""
    if r.get("sector") and str(r["sector"]).strip() not in {"—", "-"}:
        return r["sector"]
    it = next((x for x in page.get("items") or [] if str(x.get("symbol") or "").upper() == r.get("symbol")), None) or {}
    sec = (it.get("plus") or {}).get("sectorKey") or it.get("sector")
    return sec if sec and str(sec).strip() not in {"—", "-"} else None


def newlist_problems(page: dict, r: dict, prices: dict | None = None) -> list[str]:
    """2.9.182 (owner, 2 Jan 2027: "clear out any pending work"): every rule a new-listing buy would break, the same ones
    as the other alerts. Before this it read only the market filter and the exchange lists and said "passes" for
    MKJEWELS on 1 Jan with BLUESTONE held in the same sector."""
    m = (page.get("newListings") or {}).get("market") or {}
    out = []
    if r.get("marketOk") is False:
        out.append("market filter off at the last close (" + " and ".join(
            [x for x in ("NIFTY 500 under its 50 EMA" if m.get("nifty500") is False else "",
                         "NIFTY IPO under its 50-day" if (m.get("ipo") or {}).get("ok") is False else "") if x] or ["market"]) + ")")
    sec = newlist_sector(page, r)
    same = [p_.get("symbol") for p_ in page.get("positions") or [] if sec and p_.get("sector") == sec]
    if same:
        out.append(f"already holding {', '.join(same)} in {sec}, one trade per sector")
    out += limit_problem(page, prices)
    out += regime_problems(page)
    if (r.get("surveillance") or {}).get("level") == "BLOCK":
        out.append("exchange blocks new buys: " + ", ".join(r["surveillance"].get("tags") or ["yes"]))
    return out


def newlist_notes(page: dict, r: dict) -> str:
    """What to look at first, when no rule says skip."""
    sv, out = r.get("surveillance") or {}, ""
    if sv and sv.get("level") != "BLOCK":
        out += " Exchange caution: " + ", ".join(sv.get("tags") or ["yes"]) + "."
    if not newlist_sector(page, r):
        out += " Its sector is not known: check yourself that you hold nothing similar."
    return out


def newlist_step(now: datetime, prices: dict | None = None) -> list[tuple[str, str, str, str]]:
    """2.9.169: the waiting new-listing buy-stops (page newListings, built on the previous close) whose box high the
    live high crossed today. One alert a stock a day; a 3%+ gap open is recorded but not alerted (the rule skips it)."""
    block, today = _PAGE.get("newListings") or {}, now.date().isoformat()
    rows = [r for r in block.get("rows") or [] if r.get("status") == "waiting" and r.get("liquid")]
    watch = [r for r in block.get("rows") or [] if pp.newlist_fell(r)]              # 2.9.176: display only, never alerted
    asof = p.parse_date(block.get("asOf"))
    if not (rows or watch) or asof is None or p.trading_sessions_between(asof, now.date()) != 1:
        return []
    ohlc = p.upstox_ohlc([(r["symbol"], None) for r in rows + watch], timeout=10)
    if _NEWLIST.get("date") != today:
        _NEWLIST.clear()
        _NEWLIST.update(date=today, asOf=block.get("asOf"), hits={})
    _NEWLIST["at"] = now.strftime("%H:%M")
    seen = _NEWLIST.setdefault("watch", {})
    for sym, x in pp.newlist_watch_live(watch, ohlc).items():                       # when the level was first seen crossed
        at = (seen.get(sym) or {}).get("at") or (_NEWLIST["at"] if x.get("buy") else None)
        seen[sym] = {**x, **({"at": at} if at else {})}
    out = []
    held = {str(p_.get("symbol") or "").upper() for p_ in _PAGE.get("positions") or []}
    for r in pp.newlist_live(rows, ohlc):
        x, sym = r["cross"], r["symbol"]
        h = _NEWLIST["hits"].setdefault(sym, {"at": now.strftime("%H:%M"), "buy": x["buy"], "stop": x["stop"], "gap": x["gap"], "openPct": x["openPct"]})
        h["price"] = x["price"]
        if x["gap"]:
            continue
        if sym in held:                                       # 2.9.182: INTEGRIS, already bought, was alerted on 1 Jan
            continue
        b = r["box"]
        checks = newlist_problems(_PAGE, r, prices)
        notes = newlist_notes(_PAGE, r)
        head = " RULE CHECK: " + "; ".join(checks) + "." if checks else " Rule check: look first." if notes else " Rule check: passes."
        out.append((f"{sym}:{'newlistskip' if checks else 'newlist'}",
                    f"New listing: {sym} crossed {inr(x['buy'])}, your rules skip it" if checks else f"New listing: {sym} crossed its box high {inr(x['buy'])}",
                    f"{sym} (listed {r.get('listed')}, {r.get('age')} sessions) crossed its {b['days']}-day box "
                    f"{inr(b['low'])}–{inr(b['high'])}. Buy price {inr(x['buy'])}, stop {inr(x['stop'])} (5%). Now {inr(x['price'])}. "
                    f"Exit like PEAD. Size like any trade (gauge risk, max 18% of capital)."
                    + head + notes,
                    "default" if checks else "high"))
    return out


SETUP2_SHOW = ((14, 55), (15, 31))


def setup2_step(now: datetime, watch: dict[str, str], prices: dict[str, dict]) -> int | None:
    """2.9.168: the Setup 2 list if the market closed at these prices -> live.json "setup2". Only the previous session's
    list can be moved one day on. Information only: it sends no alert and nothing else reads it."""
    today, block = now.date().isoformat(), _PAGE.get("setup2") or {}
    cand = (block.get("live") or {}).get("cand") or []
    asof = p.parse_date(block.get("asOf"))
    if not cand or block.get("provisional") is None or asof is None or p.trading_sessions_between(asof, now.date()) != 1:
        return None
    ohlc = p.upstox_ohlc([(r["symbol"], watch.get(r["symbol"])) for r in cand if r["symbol"] in watch], extra_keys=(p.UPSTOX_NIFTY500_KEY,),
                         timeout=10)
    index = (ohlc.pop(p.UPSTOX_NIFTY500_KEY, None) or {}).get("price")
    res = pp.setup2_live(block, {s: q.get("price") for s, q in prices.items()},
                         {s: {**q, "prevClose": (prices.get(s) or {}).get("prevClose")} for s, q in ohlc.items()}, index, today)
    if res is None:
        return None
    _SETUP2.clear()
    _SETUP2.update(date=today, at=now.strftime("%H:%M"), asOf=block.get("asOf"), **res)
    return len(res["rows"])


def git(*args: str) -> int:
    return subprocess.run(["git", *args], cwd=ROOT).returncode


def provisional_eod(watch: dict[str, str], now: datetime, closing: dict[str, dict]) -> Path | None:
    """2.9.96 (owner, 2 Dec: "Radar won't update after market hours till 8-9 pm"): the exchange's end-of-day
    file appears about 6:20 pm, so plans, Radar and Darvas waited for it. Right after the close, today's
    open / high / low / close / volume from Upstox are written as a provisional master/eod file (the
    engine's refresh_eod replaces it with the exchange file in the evening) and a scan is started."""
    path = ROOT / "master" / "eod" / f"{now.date().isoformat()}.json"
    if path.exists():
        try:
            if not json.loads(path.read_text(encoding="utf-8")).get("provisional"):
                return None                                  # the exchange file is already there
        except ValueError:
            pass
    rows = eod_rows(p.upstox_ohlc(list(watch.items())), closing)
    if len(rows) < 1000:
        print(f"Provisional EOD: only {len(rows)} stocks; not written.")
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"date": now.date().isoformat(), "nse": rows, "bse": {}, "bseTries": 0,
                                "provisional": "UPSTOX", "at": now.isoformat(timespec="minutes")},
                               separators=(",", ":")) + "\n", encoding="utf-8")
    return path


def eod_rows(ohlc: dict[str, dict], closing: dict[str, dict]) -> dict[str, list]:
    """Pure: Upstox quotes -> {SYMBOL: [open, high, low, close, prevClose, volume]} (the EOD file's row)."""
    out = {}
    for sym, q in (ohlc or {}).items():
        o, h, l, c = (p.safe_num(q.get(k)) for k in ("open", "high", "low", "price"))
        if not all(x is not None and x > 0 for x in (o, h, l, c)) or not (l <= min(o, c) and max(o, c) <= h):
            continue
        prev = p.safe_num((closing.get(sym) or {}).get("prevClose"))
        out[sym] = [round(o, 2), round(h, 2), round(l, 2), round(c, 2), prev, p.safe_num(q.get("volume"))]
    return out


def start_scan() -> bool:
    """2.9.96: run the engine now (after the provisional EOD file) instead of waiting for the next queued run."""
    repo, token = os.getenv("GITHUB_REPOSITORY"), os.getenv("GITHUB_TOKEN")
    if not repo or not token:
        return False
    try:
        import requests
        r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/scan.yml/dispatches",
                          json={"ref": os.getenv("GITHUB_REF_NAME", "main"), "inputs": {"mode": "run"}}, timeout=20,
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
        return r.status_code < 300
    except Exception as exc:
        print(f"Scan not started: {type(exc).__name__}")
        return False


def push(now: datetime, extra: tuple[str, ...] = ()) -> None:
    git("add", "live.json")
    for f in extra:
        git("add", "--sparse", f)
    for f in ("master/positions.json", "master/telegram_state.json", "master/intraday_log.json", "master/watchlist.json"):   # 2.9.74, 2.9.98, 2.9.120
        if (ROOT / f).exists():
            git("add", "--sparse", f)
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT).returncode == 0:
        return
    git("commit", "-q", "-m", f"Live prices {now:%H:%M} IST")
    for i in range(5):
        if git("push", "-q") == 0:
            return
        git("pull", "-q", "--rebase", "-X", "theirs", "origin", os.getenv("GITHUB_REF_NAME", "main"))
        time.sleep(3 * (i + 1))
    print("Push failed after 5 attempts.")


# ---------------------------------------------------------------------------
# 2.9.87 (owner: "alert when the system breaks"): the live job reports its own
# failures and a page that stopped updating. Each health key is sent once a day.
# ---------------------------------------------------------------------------
PAGE_STALE_MIN = int(os.getenv("PAGE_STALE_MIN", "90"))
FAIL_ROUNDS = 3


def page_age_min(page: dict, now: datetime) -> float | None:
    try:
        t = datetime.fromisoformat(str(page.get("generatedAt")).replace("Z", "+00:00"))
        return (now - t).total_seconds() / 60
    except (TypeError, ValueError):
        return None


def health_messages(now: datetime, page: dict, fails: int, last_error: str = "") -> list[tuple[str, str, str, str]]:
    """Pure: (key, title, body, prio) for the live job's own health."""
    out = []
    age = page_age_min(page, now)
    # 2.9.113 (monitoring, 7 Dec): on a Monday or after a holiday the page is from the last evening's scan until the
    # first morning scan lands (about 9:20); that sent a false "not updating" at 9:15. A page published before today's
    # open is flagged only once the open is PAGE_STALE_MIN minutes old.
    opened = now.replace(hour=9, minute=15, second=0, microsecond=0)
    early = age is not None and (now - opened).total_seconds() / 60 <= PAGE_STALE_MIN \
        and (now.timestamp() - age * 60) < opened.timestamp()
    if age is not None and age > PAGE_STALE_MIN and market_open(now) and not early:
        out.append(("health:page", "PEAD page not updating",
                    f"The scan last published {age / 60:.1f} hours ago. Results, plans and stops on the page are old; "
                    "check the scan before trading on it.", "high"))
    if fails >= FAIL_ROUNDS:
        out.append(("health:prices", "Live prices failing",
                    f"{fails} price checks in a row failed ({last_error or 'unknown error'}). Exit and entry alerts are not "
                    "running until it recovers.", "high"))
    return out


def _sent_today() -> set[str]:
    try:
        prev = json.loads(LIVE_PATH.read_text(encoding="utf-8")).get("alerts") or {}
        if prev.get("date") == datetime.now(IST).date().isoformat():
            return set(prev.get("sent") or [])
    except (OSError, ValueError, AttributeError):
        pass
    return set()


def report_once(key: str, title: str, body: str, topic: str | None) -> None:
    """A health message outside the price loop, once a day (recorded in live.json)."""
    sent = _sent_today()
    if key in sent or not (topic or tg.configured()):
        return
    if send_alerts([(key, title, body, "high")], sent, topic):
        try:
            doc = json.loads(LIVE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        doc["alerts"] = {"date": datetime.now(IST).date().isoformat(), "sent": sorted(sent | {key})}
        LIVE_PATH.write_text(json.dumps(doc, separators=(",", ":")) + "\n", encoding="utf-8")
        push(datetime.now(IST))


def main() -> int:
    if not p.upstox_token():
        print("UPSTOX_TOKEN is not set: no live prices.")
        if market_open(datetime.now(IST)):
            report_once("health:upstox-missing", "Live prices off: no Upstox token",
                        "The UPSTOX_TOKEN secret is empty, so live prices and exit / entry alerts are off. "
                        "Add a new token in the repo's Actions secrets.", (os.getenv("NTFY_TOPIC") or "").strip() or None)
        return 0
    started = time.time()
    watch, loaded = watch_list(), time.time()
    topic = (os.getenv("NTFY_TOPIC") or "").strip() or None
    sent: set[str] = set()
    darvas_setups: dict = {}
    darvas_list: list = []
    try:
        prev_live = json.loads(LIVE_PATH.read_text(encoding="utf-8"))
        prev = prev_live.get("alerts") or {}
        today = datetime.now(IST).date().isoformat()
        if prev.get("date") == today:
            sent = set(prev.get("sent") or [])
        # 2.9.96: a restarted job keeps today's Darvas results (the close snapshot wiped them on 2 Dec)
        if (prev_live.get("darvasSetups") or {}).get("date") == today:
            darvas_setups = dict((prev_live["darvasSetups"].get("setups")) or {})
        if (prev_live.get("darvasList") or {}).get("date") == today:
            darvas_list = list((prev_live["darvasList"].get("rows")) or [])
        if (prev_live.get("board") or {}).get("date") == today:        # 2.9.109
            _BOARD.update(prev_live["board"])
        if (prev_live.get("setup2") or {}).get("date") == today:       # 2.9.168
            _SETUP2.update(prev_live["setup2"])
        if (prev_live.get("newListings") or {}).get("date") == today:  # 2.9.169
            _NEWLIST.update(prev_live["newListings"])
        prev_intra = prev_live.get("intraday") or {}                 # 2.9.98: a restarted job keeps today's picks
        if prev_intra.get("date") == today:
            _INTRA.update(prev_intra)
        elif prev_intra.get("date") and intraday_finish_past(prev_intra):
            print(f"Intraday {prev_intra['date']}: finished from that day's candles and logged.")
    except (OSError, ValueError, AttributeError):
        pass
    except PermissionError as exc:
        print(f"{exc}.")
    _INTRA_REC.update(io_.summary(io_.load_log()))
    fails, last_error = 0, ""
    print(f"Watching {len(watch)} stocks. Phone alerts: {'on' if topic else 'off (NTFY_TOPIC not set)'}.")
    if (topic or tg.configured()) and "hello" not in sent:                       # 2.9.67: one quiet "alerts are running" a day
        held = len((_PAGE or {}).get("positions") or [])
        sent.update(send_alerts([("hello", "PEAD live alerts running",
                                  f"Watching {len(watch)} stocks and {held} open trades every 5 minutes until 3:30 pm. "
                                  "Exit and entry alerts come here.", "low")], sent, topic))
    while True:
        now = datetime.now(IST)
        wait_open = seconds_to_open(now)
        if wait_open is not None:
            print(f"{now:%H:%M} IST: waiting {wait_open / 60:.0f} min for the 9:15 open.")
            time.sleep(wait_open)
            continue
        if not market_open(now):
            closing: dict = {}
            after_close = p.is_trading_day(now.date()) and (now.hour, now.minute) >= (15, 30)
            # 2.9.77: after the close, one summary of what the rule says for every trade
            if (topic or tg.configured()) and "close" not in sent and after_close:
                try:
                    closing = p.upstox_ltp(list(watch.items()))
                    msg = close_summary(_PAGE, closing)
                    if msg:
                        prio = "default" if msg[0].endswith("all hold") else "high"
                        sent.update(send_alerts([("close", msg[0], msg[1], prio)], sent, topic))
                        LIVE_PATH.write_text(json.dumps(snapshot(watch, closing, now, sent, darvas_setups, darvas_list),
                                                        separators=(",", ":")) + "\n", encoding="utf-8")   # 2.9.96: keep the Darvas results
                        push(now)
                except Exception as exc:
                    print(f"Close summary not sent: {type(exc).__name__}")
            # 2.9.96: today's bars from Upstox as a provisional EOD file, then a scan, so Radar and Darvas
            # show today's close by about 4 pm instead of after the exchange file (about 6:20 pm).
            if after_close and "eodprov" not in sent and (now.hour, now.minute) <= (16, 30):
                try:
                    wait = (now.replace(hour=15, minute=36, second=0) - now).total_seconds()
                    if 0 < wait <= 600:
                        time.sleep(wait)
                    closing = closing or p.upstox_ltp(list(watch.items()))
                    path = provisional_eod(watch, datetime.now(IST), closing)
                    if path:
                        sent.add("eodprov")
                        LIVE_PATH.write_text(json.dumps(snapshot(watch, closing, datetime.now(IST), sent, darvas_setups, darvas_list),
                                                        separators=(",", ":")) + "\n", encoding="utf-8")
                        push(datetime.now(IST), extra=(str(path.relative_to(ROOT)),))
                        print("Provisional EOD written; " + ("scan started." if start_scan() else "scan not started."))
                except PermissionError:
                    raise
                except Exception as exc:
                    print(f"Provisional EOD not written: {type(exc).__name__}: {exc}")
            # 2.9.98: after 3:15 the intraday day is final: log it (picks too, if the job missed 9:20)
            if p.is_trading_day(now.date()) and io_.done_bars(now) > io_.EXIT_BAR:
                try:
                    intraday_step(now)
                    logged = intraday_log_day()
                    save_intraday()
                    push(now, extra=("master/intraday_log.json",) if logged else ())
                except PermissionError:
                    raise
                except Exception as exc:
                    print(f"Intraday close: {type(exc).__name__}: {exc}")
            print(f"{now:%H:%M} IST: market closed, stopping.")
            return 0
        if time.time() - started > MAX_MINUTES * 60:
            # 2.9.91: 2 Dec the job started 9:29 and stopped at 2:59 pm, before the 3:08 Darvas check.
            print("Time limit reached; " + ("started the next live job." if start_next_live_job() else "could not start the next live job."))
            return 0
        if time.time() - loaded > 1800:                    # pick up new results from the engine's runs
            git("pull", "-q", "--rebase", "origin", os.getenv("GITHUB_REF_NAME", "main"))
            watch, loaded = watch_list() or watch, time.time()
        try:
            prices = p.upstox_ltp(list(watch.items()))
            fails, last_error = 0, ""
            extra = []
            if (DARVAS_LIST_WINDOW[0] <= (now.hour, now.minute) <= DARVAS_LIST_WINDOW[1] and "darvaslist" not in sent
                    and darvas_candidates(_PAGE)):                                   # 2.9.92
                try:
                    cands = darvas_candidates(_PAGE)
                    ohlc = p.upstox_ohlc([(r.get("symbol"), watch.get(str(r.get("symbol") or "").upper())) for r in cands],
                                         extra_keys=(p.UPSTOX_NIFTY500_KEY,))
                    msg, darvas_list = darvas_list_message(_PAGE, ohlc, p.UPSTOX_NIFTY500_KEY)
                    if msg:
                        extra.append(msg)
                except PermissionError:
                    raise
                except Exception as exc:
                    print(f"Darvas 3 pm list: {type(exc).__name__}: {exc}")
            if DARVAS_WINDOW[0] <= (now.hour, now.minute) <= DARVAS_WINDOW[1] and darvas_candidates(_PAGE):   # 2.9.89
                try:
                    cands = darvas_candidates(_PAGE)
                    ohlc = p.upstox_ohlc([(r.get("symbol"), watch.get(str(r.get("symbol") or "").upper())) for r in cands],
                                         extra_keys=(p.UPSTOX_NIFTY500_KEY,))
                    extra, found = darvas_live_alerts(_PAGE, ohlc, p.UPSTOX_NIFTY500_KEY)
                    darvas_setups.update(found)
                except PermissionError:
                    raise
                except Exception as exc:
                    print(f"Darvas 3:15 check: {type(exc).__name__}: {exc}")
            if BOARD_SHOW[0] <= (now.hour, now.minute) <= BOARD_SHOW[1]:           # 2.9.109 today's buy board
                try:
                    extra.extend(board_step(now, watch, prices))
                except PermissionError:
                    raise
                except Exception as exc:
                    print(f"Buy board: {type(exc).__name__}: {exc}")
            if NEWLIST_WINDOW[0] <= (now.hour, now.minute) <= NEWLIST_WINDOW[1]:     # 2.9.169 new-listing buy-stops
                try:
                    extra.extend(newlist_step(now, prices))
                except PermissionError:
                    raise
                except Exception as exc:
                    print(f"New listings: {type(exc).__name__}: {exc}")
            try:                                                                     # 2.9.98
                extra.extend(intraday_step(now))
                if io_.done_bars(now) > io_.EXIT_BAR:
                    intraday_log_day()
            except PermissionError:
                raise
            except Exception as exc:
                print(f"Intraday: {type(exc).__name__}: {exc}")
            if topic or tg.configured():
                new = send_alerts(alerts_for(_PAGE, prices) + extra + zone_alerts(prices) + health_messages(now, _PAGE, 0), sent, topic)
                if new:
                    sent.update(new)
                    print(f"{now:%H:%M} IST: alerts sent: {', '.join(new)}")
            if SETUP2_SHOW[0] <= (now.hour, now.minute) <= SETUP2_SHOW[1]:           # 2.9.168: after every alert has gone out
                try:
                    print(f"{now:%H:%M} IST: Setup 2: {setup2_step(now, watch, prices)} on the list")
                except Exception as exc:
                    print(f"Setup 2: {type(exc).__name__}")
            LIVE_PATH.write_text(json.dumps(snapshot(watch, prices, now, sent, darvas_setups, darvas_list), separators=(",", ":")) + "\n", encoding="utf-8")
            print(f"{now:%H:%M} IST: {len(prices)} prices")
            push(now)
        except PermissionError as exc:
            print(f"{exc}. Stopping.")
            report_once("health:upstox-token", "Live prices stopped: Upstox token rejected",
                        "Upstox refused the token (expired or revoked), so live prices and exit / entry alerts stopped. "
                        "Create a new token and update the UPSTOX_TOKEN secret.", topic)
            return 1
        except Exception as exc:
            print(f"{now:%H:%M} IST: {type(exc).__name__}: {exc}")
            fails, last_error = fails + 1, type(exc).__name__
            if topic or tg.configured():
                sent.update(send_alerts(health_messages(now, _PAGE, fails, last_error), sent, topic))
        wait_until = time.time() + max(30, EVERY - (time.time() - started) % EVERY)
        due = intraday_due(datetime.now(IST))                                        # 2.9.98: the 9:20 picks on time
        if due is not None:
            wait_until = min(wait_until, time.time() + due)
        while time.time() < wait_until:                     # 2.9.74: answer Telegram buttons within seconds
            if not tg.configured():
                time.sleep(max(1, wait_until - time.time()))
                break
            try:
                last = {s: q["price"] for s, q in (prices or {}).items()} if "prices" in locals() else {}
                if tg.poll(wait=int(min(25, max(1, wait_until - time.time()))), prices=last):
                    push(datetime.now(IST))
                    watch = watch_list() or watch
            except Exception as exc:
                print(f"Telegram poll: {type(exc).__name__}")
                time.sleep(10)


if __name__ == "__main__":
    sys.exit(main())
