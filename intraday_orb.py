#!/usr/bin/env python3
"""2.9.98 Intraday: the "stocks in play" 5-minute opening range breakout (owner, 3 Dec 2026, after the intraday
study: "Can we add this to our webpage?"). Paper-tracked by the live job; nothing is ordered.

The rules (backtested on 218 F&O stocks, 2 Dec 2025 - 2 Dec 2026, 5-minute candles; see research/):
  * At 9:20 rank the F&O stocks by the first 5-minute candle's volume as a share of the stock's average daily
    volume over the last 20 sessions. Take the top 3 ("stocks in play").
  * Green first candle: buy on a break above its high. Red: sell short on a break below its low. No body: no trade.
  * Stop: the other end of the first candle (never tighter; tight stops failed the test). A wide first candle
    means a smaller quantity for the same rupee risk, not a skip (the 5%+ candles were among the best trades).
  * 2.9.99 (owner, 3 Dec: "does the sector play a role?"): half the quantity when the stock's sector (the other
    F&O stocks of its sector, average move from yesterday's close to 9:20) moves AGAINST the trade by more than
    0.15%. Same way or flat: full size. NIFTY / market mood at 9:20 tested and has no value (see BACKTEST).
  * An order not filled by 10:15 is cancelled. Exit at 3:15 (close of the 3:10-3:15 candle) unless stopped.
    One trade per stock per day.
Tracked results are before costs (about 0.15% a round trip)."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

TOP_N = 3
AVG_DAYS = 20
MIN_AVG_DAYS = 15
PICK_AT = (9, 20, 10)            # the first candle (9:15-9:20) is complete
LAST_ENTRY_BAR = 11              # the 10:10-10:15 candle: orders not filled by 10:15 are cancelled
EXIT_BAR = 71                    # the 3:10-3:15 candle: exit at its close
FINAL = {"SKIP", "NOT_TRIGGERED", "STOPPED", "CLOSED"}
FLAT_BAND = 0.15                 # % : a sector within this of yesterday's close at 9:20 is flat
ALERTS = False                   # 2.9.100 (owner, 3 Dec 2026: "No need for intraday signals for now"): paper record only
CANDLE_URL = "https://api.upstox.com/v3/historical-candle/intraday/{key}/minutes/5"
PAST_URL = "https://api.upstox.com/v3/historical-candle/{key}/minutes/5/{day}/{day}"
LOG_PATH = Path(__file__).resolve().parent / "master" / "intraday_log.json"
BACKTEST = {"period": "2 Dec 2025 - 2 Dec 2026", "sessions": 247, "stocks": 218, "trades": 518, "winPct": 55,
            "avgR": 0.19, "avgPct": 0.45, "costPct": 0.15, "pf": 1.6, "monthsUp": "12 of 13", "maxDdR": 11.8,
            "firstHalfR": 0.19, "secondHalfR": 0.19, "redDaysPct": 44,
            # 2.9.99 sector / market tests (same year, same trades, 0.15% costs)
            "sectorSame": {"trades": 277, "winPct": 58, "avgR": 0.24}, "sectorFlat": {"trades": 72, "winPct": 60, "avgR": 0.26},
            "sectorAgainst": {"trades": 161, "winPct": 49, "avgR": 0.07},
            "fullSize": {"totalR": 97.2, "maxDdR": 11.8}, "halfAgainst": {"totalR": 91.8, "maxDdR": 10.1},
            "shortsSectorDown": {"trades": 143, "winPct": 71, "avgR": 0.42}}


def bar_index(stamp: str) -> int | None:
    """"2026-12-03T09:15:00+05:30" -> 0 (09:15-09:20), ..., 74 (15:25-15:30)."""
    try:
        hh, mm = int(stamp[11:13]), int(stamp[14:16])
    except (TypeError, ValueError):
        return None
    i = (hh * 60 + mm - 555) // 5
    return i if 0 <= i < 75 else None


def parse_candles(payload: Any, day: str | None = None) -> dict[int, list[float]]:
    """Upstox candle payload -> {bar: [open, high, low, close, volume]} for `day` (default: the newest day)."""
    rows = ((payload or {}).get("data") or {}).get("candles") or [] if isinstance(payload, dict) else []
    day = day or max((str(r[0])[:10] for r in rows if r), default=None)
    out: dict[int, list[float]] = {}
    for r in rows:
        try:
            if str(r[0])[:10] != day:
                continue
            i = bar_index(str(r[0]))
            o, h, l, c, v = (float(x) for x in r[1:6])
        except (TypeError, ValueError, IndexError):
            continue
        if i is not None and h >= max(o, c) and l <= min(o, c) and l > 0:
            out[i] = [o, h, l, c, v]
    return out


def fno_stocks(rows: list) -> dict[str, str]:
    """Upstox instrument rows -> {SYMBOL: NSE_EQ instrument key} for stocks with futures (the F&O list)."""
    out: dict[str, str] = {}
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("segment") == "NSE_FO" and r.get("instrument_type") == "FUT" \
                and r.get("underlying_type") == "EQUITY" and r.get("underlying_symbol") and r.get("underlying_key"):
            out[str(r["underlying_symbol"]).upper()] = str(r["underlying_key"])
    return out


def avg_volumes(eod_dir: Path, today: date, days: int = AVG_DAYS) -> dict[str, float]:
    """Average daily volume over the last `days` sessions before today, from master/eod (row[5] = volume)."""
    files = sorted(f for f in eod_dir.glob("*.json") if f.stem < today.isoformat())[-days:]
    vols: dict[str, list[float]] = {}
    for f in files:
        try:
            rows = (json.loads(f.read_text(encoding="utf-8")).get("nse") or {})
        except (OSError, ValueError):
            continue
        for sym, row in rows.items():
            try:
                v = float(row[5])
            except (TypeError, ValueError, IndexError):
                continue
            if v > 0:
                vols.setdefault(sym, []).append(v)
    return {s: sum(v) / len(v) for s, v in vols.items() if len(v) >= min(MIN_AVG_DAYS, len(files))}


def prev_closes(eod_dir: Path, today: date) -> dict[str, float]:
    """Yesterday's close for every stock (the last master/eod file before today, row[3])."""
    for f in sorted((f for f in eod_dir.glob("*.json") if f.stem < today.isoformat()), reverse=True):
        try:
            rows = json.loads(f.read_text(encoding="utf-8")).get("nse") or {}
        except (OSError, ValueError):
            continue
        out = {}
        for sym, row in rows.items():
            try:
                c = float(row[3])
            except (TypeError, ValueError, IndexError):
                continue
            if c > 0:
                out[sym] = c
        if out:
            return out
    return {}


def sector_view(sym: str, side: str | None, first: dict[str, list[float]], prev: dict[str, float],
                sectors: dict[str, str]) -> dict:
    """2.9.99: the other F&O stocks of the same sector, average move from yesterday's close to the 9:20 candle's
    close, and what it means for the trade: SAME / FLAT / AGAINST (beyond FLAT_BAND) -> FULL or HALF size."""
    sec = (sectors or {}).get(sym)
    peers = [x for x in first if x != sym and sec and (sectors or {}).get(x) == sec and (prev or {}).get(x)]
    if not sec or not peers:
        return {"sector": sec, "sectorPeers": 0, "sectorMovePct": None, "sectorWay": None, "size": "FULL"}
    move = sum(first[x][3] / prev[x] - 1 for x in peers) / len(peers) * 100
    s = 1 if side == "BUY" else (-1 if side == "SELL" else 0)
    way = None if not s else ("SAME" if s * move > FLAT_BAND else ("AGAINST" if s * move < -FLAT_BAND else "FLAT"))
    return {"sector": sec, "sectorPeers": len(peers), "sectorMovePct": round(move, 2), "sectorWay": way,
            "size": "HALF" if way == "AGAINST" else "FULL"}


def choose(first: dict[str, list[float]], avg: dict[str, float], keys: dict[str, str] | None = None,
           top: int = TOP_N, prev: dict[str, float] | None = None, sectors: dict[str, str] | None = None) -> list[dict]:
    """First candles {SYM: [o, h, l, c, v]} + average daily volume -> today's picks, highest share first
    (with the sector view when yesterday's closes and the sector names are given)."""
    ranked = []
    for sym, (o, h, l, c, v) in first.items():
        a = avg.get(sym)
        if a and a > 0 and v > 0 and h >= l > 0:
            ranked.append((v / a, sym, o, h, l, c, v))
    ranked.sort(key=lambda x: (-x[0], x[1]))
    out = []
    for share, sym, o, h, l, c, v in ranked[:top]:
        side = "BUY" if c > o else ("SELL" if c < o else None)
        level, stop = ((h, l) if side == "BUY" else (l, h)) if side else (None, None)
        out.append({"symbol": sym, "key": (keys or {}).get(sym), "share": round(share, 4),
                    "first": [o, h, l, c, v], "side": side, "level": level, "stop": stop,
                    "riskPct": round(abs(level - stop) / level * 100, 2) if side else None,
                    **sector_view(sym, side, first, prev or {}, sectors or {})})
    return out


def clock(bar: int, end: bool = False) -> str:
    m = 555 + 5 * bar + (5 if end else 0)
    return f"{m // 60}:{m % 60:02d}"


def done_bars(now: datetime) -> int:
    """How many 5-minute candles are complete (30 seconds' margin for the data to settle)."""
    m = (now.hour * 60 + now.minute + now.second / 60 - 0.5) - 555
    return max(0, min(75, int(m // 5)))


def track(pick: dict, candles: dict[int, list[float]], done: int) -> dict:
    """Replays today's candles with the backtest's fill rules. States: SKIP, WAITING, NOT_TRIGGERED, OPEN,
    STOPPED, CLOSED. Stop orders fill at the level (or the candle's open if it opens beyond it); on the entry
    candle the usual path is assumed (green O-L-H-C, red O-H-L-C), later candles check the stop first."""
    side = pick.get("side")
    if side not in ("BUY", "SELL"):
        return {"state": "SKIP"}
    s = 1 if side == "BUY" else -1
    lvl, stop = float(pick["level"]), float(pick["stop"])
    bars = sorted(i for i in candles if 1 <= i <= EXIT_BAR)
    last_bar = max(candles) if candles else None
    last = candles[last_bar][3] if last_bar is not None else None
    entry = entry_bar = None
    for i in bars:
        o, h, l, c, _ = candles[i]
        if entry is None:
            if i > LAST_ENTRY_BAR:
                break
            if (s > 0 and h > lvl) or (s < 0 and l < lvl):
                entry = max(o, lvl) if s > 0 else min(o, lvl)
                entry_bar = i
                if entry == o:                                    # opened beyond the level: the whole candle counts
                    hit = (s > 0 and l <= stop) or (s < 0 and h >= stop)
                else:
                    after = (c if c >= o else l) if s > 0 else (c if c <= o else h)
                    hit = (s > 0 and after <= stop) or (s < 0 and after >= stop)
                if hit:
                    return _done(pick, "STOPPED", entry, i, stop, i, s)
            continue
        if (s > 0 and l <= stop) or (s < 0 and h >= stop):
            return _done(pick, "STOPPED", entry, entry_bar, min(o, stop) if s > 0 else max(o, stop), i, s)
    if entry is None:
        return {"state": "NOT_TRIGGERED" if done > LAST_ENTRY_BAR else "WAITING", "last": last}
    if done > EXIT_BAR:                                           # 3:15: out at the 3:10-3:15 candle's close
        xb = max(bars)
        return _done(pick, "CLOSED", entry, entry_bar, candles[xb][3], xb, s)
    pnl = s * (last - entry) / entry * 100 if last else None
    risk = abs(entry - stop) / entry * 100
    return {"state": "OPEN", "entry": round(entry, 2), "entryAt": clock(entry_bar), "last": last,
            "lastAt": clock(last_bar, end=True) if last_bar is not None else None,
            "pnlPct": round(pnl, 2) if pnl is not None else None, "r": round(pnl / risk, 2) if pnl is not None and risk else None}


def _done(pick: dict, state: str, entry: float, entry_bar: int, exit_px: float, exit_bar: int, s: int) -> dict:
    pnl = s * (exit_px - entry) / entry * 100
    risk = abs(entry - float(pick["stop"])) / entry * 100
    return {"state": state, "entry": round(entry, 2), "entryAt": clock(entry_bar), "exit": round(exit_px, 2),
            "exitAt": clock(exit_bar, end=state == "CLOSED"),          # the candle it happened in; 3:15 for the exit
            "pnlPct": round(pnl, 2), "r": round(pnl / risk, 2) if risk else None}


def alert(picks: list[dict], late: bool = False) -> tuple[str, str, str, str]:
    lines = []
    for p in picks:
        share = f"{p['share'] * 100:.0f}% of a normal day's volume in 5 min"
        if p["side"]:
            word = "BUY above" if p["side"] == "BUY" else "SELL below"
            sec = ""
            if p.get("sectorWay"):
                sec = (f" Sector {p['sector']} {p['sectorMovePct']:+.2f}%: " +
                       {"SAME": "same way, full size.", "FLAT": "flat, full size.", "AGAINST": "AGAINST, HALF size."}[p["sectorWay"]])
            lines.append(f"{p['symbol']}: {word} ₹{p['level']:,.2f}, stop ₹{p['stop']:,.2f} ({p['riskPct']:.1f}%). {share}.{sec}")
        else:
            lines.append(f"{p['symbol']}: no trade (first candle has no body). {share}.")
    body = "\n".join(lines) + ("\nPicked late: check the page before placing orders." if late else "") + \
        "\nStop orders valid till 10:15; exit at 3:15. Risk the same rupees on each; quantity = risk / (entry - stop)."
    return ("intraday:picks", "Intraday 9:20: stocks in play", body, "high")


def record_rows(state: dict) -> list[dict]:
    """Today's final rows for master/intraday_log.json."""
    out = []
    for p in state.get("picks") or []:
        st = p.get("status") or {}
        out.append({"date": state.get("date"), "symbol": p["symbol"], "side": p.get("side"), "level": p.get("level"),
                    "stop": p.get("stop"), "riskPct": p.get("riskPct"), "share": p.get("share"), "state": st.get("state"),
                    "entry": st.get("entry"), "entryAt": st.get("entryAt"), "exit": st.get("exit"),
                    "exitAt": st.get("exitAt"), "pnlPct": st.get("pnlPct"), "r": st.get("r"),
                    "sector": p.get("sector"), "sectorMovePct": p.get("sectorMovePct"), "sectorWay": p.get("sectorWay"),
                    "size": p.get("size") or "FULL"})
    return out


def load_log(path: Path = LOG_PATH) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return doc if isinstance(doc.get("rows"), list) else {"rows": []}
    except (OSError, ValueError, AttributeError):
        return {"rows": []}


def append_day(state: dict, path: Path = LOG_PATH) -> bool:
    """Adds today's rows once, when every pick is final. Returns True when the file changed."""
    picks = state.get("picks") or []
    if not picks or any((p.get("status") or {}).get("state") not in FINAL for p in picks):
        return False
    doc = load_log(path)
    if any(r.get("date") == state.get("date") for r in doc["rows"]):
        return False
    doc["rows"].extend(record_rows(state))
    doc["rows"].sort(key=lambda r: (r.get("date") or "", r.get("symbol") or ""))
    doc["note"] = ("Paper record of the intraday stocks-in-play rule (intraday_orb.py), filled by the live job "
                   "from Upstox 5-minute candles. Before costs (about 0.15% a round trip).")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    return True


def summary(doc: dict, last: int = 30) -> dict:
    rows = doc.get("rows") or []
    traded = [r for r in rows if r.get("state") in ("STOPPED", "CLOSED") and r.get("r") is not None]
    days = sorted({r["date"] for r in rows if r.get("date")})
    tot = sum(r["r"] * (0.5 if r.get("size") == "HALF" else 1.0) for r in traded)    # at the rule's size
    return {"since": days[0] if days else None, "days": len(days), "trades": len(traded),
            "wins": sum(1 for r in traded if r["r"] > 0), "totalR": round(tot, 2),
            "avgR": round(tot / len(traded), 3) if traded else None,
            "avgPct": round(sum(r["pnlPct"] for r in traded) / len(traded), 2) if traded else None,
            "rows": rows[-last:], "backtest": BACKTEST}


# ---------------------------------------------------------------------------
# Upstox (network): the owner's read-only token, never printed
# ---------------------------------------------------------------------------
def fetch_candles(key: str, token: str, day: str | None = None, timeout: int = 20) -> dict[int, list[float]]:
    """Today's 5-minute candles (or a past day's, for finishing a day after a missed close)."""
    import requests
    url = PAST_URL.format(key=quote(key, safe=""), day=day) if day else CANDLE_URL.format(key=quote(key, safe=""))
    r = requests.get(url, timeout=timeout,
                     headers={"Accept": "application/json", "Authorization": f"Bearer {token}"})
    if r.status_code == 401:
        raise PermissionError("Upstox rejected the token (HTTP 401): it may have expired or been revoked")
    r.raise_for_status()
    return parse_candles(r.json(), day)


def first_candles(stocks: dict[str, str], token: str, workers: int = 4) -> dict[str, list[float]]:
    """{SYMBOL: first 5-minute candle} for every F&O stock (about 220 requests, 4 at a time)."""
    def one(item):
        sym, key = item
        try:
            c = fetch_candles(key, token)
        except PermissionError:
            raise
        except Exception:
            return sym, None
        return sym, c.get(0)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        got = list(pool.map(one, sorted(stocks.items())))
    return {s: c for s, c in got if c}
