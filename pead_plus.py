"""PEAD analytics layer (engine 2.4).

Pure functions on top of the persistent event store in pead_v2.py:

* extended price features  - EMAs, highest-volume-on-earnings flags, return
  since result, base integrity, forward outcomes, Q1 reaction replay, chart
* earnings strength + margin expansion
* Q1 -> Q2 PEAD buckets     - Confirmation / Re-PEAD / Fresh PEAD (Suresh K
  framework: "build the buckets, wait for results, follow earnings + price")
* trade plan                - early entry, pullback entry, box breakout,
  SL at the result base, TSL on 21/63 EMA, risk % and R-multiple
* liquidity, valuation view, sector tailwind (peer momentum + peer results),
  market regime and an outcome scorecard

Nothing here fetches data and nothing invents a value: every function returns
None when its inputs are missing, so the dashboard shows "—".
"""
from __future__ import annotations

import math
import re
from datetime import date, timedelta
from statistics import median
from typing import Any

try:
    import pandas as pd
except Exception:  # pragma: no cover
    pd = None

# Thresholds (kept together so they are easy to tune after the scorecard).
LIQ_TURNOVER_CR = 1.0          # ₹ Cr average daily traded value (20D)
LIQ_MIN_PRICE = 20.0           # ₹
STRONG_REV_YOY = 15.0
STRONG_PAT_YOY = 20.0
Q1_SETUP_RETURN = 4.0          # result-session return that made Q1 a "setup"
Q1_SETUP_RVOL = 1.5
EARLY_ENTRY_SESSIONS = 2       # sessions after the reaction day for an early entry
EARLY_MIN_RETURN = 4.0
EARLY_MIN_RVOL = 2.0
PULLBACK_BAND_PCT = 3.0        # price within this % above the 10/21 EMA
NEAR_TRIGGER_PCT = 3.0
EXTENDED_ABOVE_EMA21_PCT = 15.0
MAX_RISK_PCT = 10.0
SL_BUFFER_PCT = 1.0            # SL sits 1% under the result-day low / base
MODULE_VERSION = "2.9.182"
STARTER_FRACTION = 1 / 3       # position size taken before the concall


def _num(x: Any) -> float | None:
    try:
        if x is None or isinstance(x, bool):
            return None
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _r2(x: Any) -> float | None:
    v = _num(x)
    return round(v, 2) if v is not None else None


def _pct(new: Any, old: Any) -> float | None:
    a, b = _num(new), _num(old)
    if a is None or b in (None, 0):
        return None
    return (a / b - 1) * 100


# ---------------------------------------------------------------------------
# Price features
# ---------------------------------------------------------------------------

def _clean(frame: Any):
    if pd is None or frame is None or getattr(frame, "empty", True):
        return None
    f = frame.copy()
    f["Date"] = pd.to_datetime(f["Date"], errors="coerce")
    try:
        f["Date"] = f["Date"].dt.tz_localize(None)
    except (TypeError, AttributeError):
        pass
    for c in ("Open", "High", "Low", "Close", "Volume"):
        if c not in f.columns:
            f[c] = None
        f[c] = pd.to_numeric(f[c], errors="coerce")
    f = f.dropna(subset=["Date", "Close"]).sort_values("Date").drop_duplicates("Date", keep="last").reset_index(drop=True)
    return None if f.empty else f


def _idx_on_or_after(f, d: date | None) -> int | None:
    if d is None:
        return None
    hits = f.index[f["Date"].dt.date >= d].tolist()
    return hits[0] if hits else None


def _ema(series, n: int) -> float | None:
    s = series.dropna()
    if len(s) < max(5, n // 2):
        return None
    return _r2(s.ewm(span=n, adjust=False).mean().iloc[-1])


def _reaction_volume_flags(f, i: int) -> dict[str, Any]:
    vol = f["Volume"]
    v = _num(vol.iloc[i])
    out = {"hvq": None, "hvy": None, "hve": None, "hv_label": None}
    if v is None or v <= 0:
        return out

    def highest(lookback: int | None) -> bool | None:
        start = 0 if lookback is None else max(0, i - lookback)
        window = vol.iloc[start:i].dropna()
        need = 40 if lookback is None else min(lookback, 40)
        if len(window) < need:
            return None
        return bool(v >= window.max())

    out["hvq"] = highest(63)
    out["hvy"] = highest(250)
    # "Ever" needs a long history; with ~1 year of data it equals HVY, so only
    # claim HVE when more than 300 sessions precede the reaction day.
    out["hve"] = highest(None) if i > 300 else None
    out["hv_label"] = "HVE" if out["hve"] else "HVY" if out["hvy"] else "HVQ" if out["hvq"] else None
    return out


def _chart(f, reaction_idx: int | None, points: int = 75) -> dict[str, Any]:
    tail = f.tail(points)
    closes = [_r2(x) for x in tail["Close"].tolist()]
    ema21 = f["Close"].ewm(span=21, adjust=False).mean().tail(points).round(2).tolist()
    marker = None
    if reaction_idx is not None and reaction_idx >= len(f) - points:
        marker = reaction_idx - (len(f) - len(tail))
    vol = tail["Volume"].tolist() if "Volume" in tail else []
    vols = [int(v) if v is not None and v == v else None for v in vol]      # 2.9.23: volume bars
    d0 = tail["Date"].iloc[0].date()
    # 2.9.147 (owner, 13 Dec: "All three", the bigger chart): each EMA's value on the first chart session, so the
    # page can draw exact 10/20/50 EMA lines from the 75 closes (EMA_t = a*close_t + (1-a)*EMA_t-1). Display only.
    first = len(f) - len(tail)
    seed = {str(n): _r2(f["Close"].ewm(span=n, adjust=False).mean().iloc[first]) for n in (10, 20, 50)}
    # 2.9.62: day offsets from "from", so a session can be matched to its date (backtest)
    days = [(d.date() - d0).days for d in tail["Date"].tolist()]
    return {"from": d0.isoformat(), "to": tail["Date"].iloc[-1].date().isoformat(),
            "close": closes, "ema21": ema21, "reactionIndex": marker, "volume": vols, "days": days, "emaSeed": seed}


def strong_hands(f, ri: int, pre_close: Any) -> dict[str, Any] | None:
    """2.9.45: "strong hands" checklist for the sessions after a result reaction
    (how little the stock gives back when tested). DISPLAY ONLY: it does not
    change the plan, the grade or any ranking. `f` is a cleaned frame, `ri` the
    reaction session's index, `pre_close` the close before the reaction window."""
    n_after = len(f) - 1 - ri
    close = f["Close"]
    r_close, pre, last = _num(close.iloc[ri]), _num(pre_close), _num(close.iloc[-1])
    if r_close is None or pre is None or last is None:
        return None
    if n_after < 3:
        return {"label": None, "passed": 0, "known": 0, "sessions": int(n_after), "checks": [],
                "note": "Too early: needs 3 sessions after the result."}
    after = f.iloc[ri + 1:]
    checks: list[dict[str, Any]] = []

    def add(key: str, label: str, ok: bool | None, note: str) -> None:
        checks.append({"key": key, "label": label, "status": "na" if ok is None else ("ok" if ok else "bad"), "note": note})

    gain = r_close - pre
    low_close = _num(after["Close"].min())
    if gain > 0 and low_close is not None:
        kept = (low_close - pre) / gain * 100
        add("held", "Holds the gain", kept >= 50,
            f"Lowest close since the result kept {kept:.0f}% of the result-day gain (needs 50%).")
    else:
        add("held", "Holds the gain", None, "No result-day gain to hold.")

    ch = close.diff().iloc[ri + 1:]
    vol = f["Volume"].iloc[ri + 1:]
    ups, dns = vol[(ch > 0) & vol.notna()], vol[(ch < 0) & vol.notna()]
    if len(ups) and len(dns) and dns.mean() > 0:
        ratio = ups.mean() / dns.mean()
        add("volume", "Volume on up days", ratio > 1, f"Up days average {ratio:.1f}x the volume of down days since the result.")
    elif len(ups) and not len(dns):
        add("volume", "Volume on up days", True, "No down day since the result.")
    else:
        add("volume", "Volume on up days", None, "Not enough up and down days yet.")

    if close.notna().sum() >= 22:
        ema21 = close.ewm(span=21, adjust=False).mean()
        below = int((after["Close"] < ema21.iloc[ri + 1:]).sum())
        add("ema", "Respects the 21 EMA", below == 0,
            "No close below the 21 EMA since the result." if below == 0 else f"{below} close(s) below the 21 EMA since the result.")
    else:
        add("ema", "Respects the 21 EMA", None, "Not enough price history.")

    post_high = _num(f["Close"].iloc[ri:].max())
    if post_high:
        dd = (last / post_high - 1) * 100
        add("nearHigh", "Near its post-result high", dd >= -5, f"{abs(dd):.1f}% below its highest close since the result (needs within 5%).")

    win = after.tail(10)
    rng = win["High"] - win["Low"]
    okr = rng.notna() & (rng > 0)
    if int(okr.sum()) >= 3 and float((rng[okr] / win["Close"][okr]).median()) > 0.002:
        share = float((((win["Close"] - win["Low"]) / rng)[okr] >= 0.5).mean()) * 100
        add("closes", "Closes in the upper half", share >= 60, f"{share:.0f}% of the last {int(okr.sum())} sessions closed in the upper half of the day's range (needs 60%).")
    else:
        add("closes", "Closes in the upper half", None, "No daily high/low for these sessions.")

    if n_after >= 10:
        lows = f["Low"].where(f["Low"].notna(), close)
        recent, prior = _num(lows.iloc[-5:].min()), _num(lows.iloc[-10:-5].min())
        add("higherLows", "Higher lows", bool(recent > prior) if recent is not None and prior is not None else None,
            f"Low of the last 5 sessions {recent:,.2f} vs {prior:,.2f} for the 5 before.")
    else:
        add("higherLows", "Higher lows", None, "Needs 10 sessions after the result.")
    return _hands_total({"sessions": int(n_after), "checks": checks})


def _hands_total(h: dict[str, Any]) -> dict[str, Any]:
    known = [c for c in h["checks"] if c["status"] != "na"]
    passed = sum(1 for c in known if c["status"] == "ok")
    h["passed"], h["known"] = passed, len(known)
    h["label"] = (None if len(known) < 4 else "STRONG" if passed / len(known) >= 0.8
                  else "MIXED" if passed / len(known) >= 0.5 else "WEAK")
    return h


def hands_with_rs(hands: dict[str, Any] | None, rs: dict[str, Any] | None) -> dict[str, Any] | None:
    """2.9.45: adds "beats the index since the result" to the strong-hands list."""
    if not hands or not hands.get("checks"):
        return hands
    h = {**hands, "checks": [c for c in hands["checks"] if c.get("key") != "rs"]}
    rel = _num((rs or {}).get("relativePct"))
    h["checks"].append({"key": "rs", "label": "Beats the index", "status": "na" if rel is None else ("ok" if rel > 0 else "bad"),
                        "note": "Index data not current." if rel is None else
                        f"{rel:+.1f} pp against the NIFTY 500 since the result."})
    return _hands_total(h)


def trend_stage(close: Any) -> dict[str, Any] | None:
    """2.9.48 (owner: "love stocks in stage 2"): Weinstein-style stage from the
    50 / 150 / 200-day averages. Stage 2 = price above the 50 above the 150
    above the 200, with the 200 rising. Stage 4 = price and the 50 under a
    falling 200. Anything else is left unnamed (stage 1 or 3). Needs 220 sessions."""
    c = close.dropna()
    if len(c) < 220:
        return None
    last = _num(c.iloc[-1])
    s50, s150 = _num(c.tail(50).mean()), _num(c.tail(150).mean())
    s200, s200_prev = _num(c.tail(200).mean()), _num(c.iloc[-220:-20].mean())
    if None in (last, s50, s150, s200, s200_prev):
        return None
    rising = s200 > s200_prev
    if last > s50 > s150 > s200 and rising:
        stage, label = 2, "Stage 2"
        note = "Price above the 50-day, above the 150-day, above a rising 200-day average: an established uptrend."
    elif last < s200 and s50 < s200 and not rising:
        stage, label = 4, "Stage 4"
        note = "Price and the 50-day average are under a falling 200-day average: a downtrend."
    else:
        stage, label = None, "Not stage 2"
        note = ("The averages are not lined up: " + ("price is under the 200-day average" if last < s200 else
                "the 200-day average is not rising" if not rising else "the 50 / 150 / 200-day order is broken")
                + " (stage 1 or 3).")
    return {"stage": stage, "label": label, "note": note, "sma50": _r2(s50), "sma150": _r2(s150), "sma200": _r2(s200),
            "sma200Rising": rising}


RS_HIST_STEP, RS_HIST_POINTS = 5, 9      # 2.9.142: RS rating history, one point a week for 8 weeks

# 2.9.150 (owner, 14 Dec: "Top 3 and the check"): the RS line (close / NIFTY 500) and how often the stock beat the
# index, as other screeners show them. Display only: no rule reads them. The 13 Dec site backtest (Darvas 4% day,
# 0.6% cost) found both separate winners in 2019-23 and 2024-26. The engine hands the index in through INDEX_LOADER.
RSL_WINDOW, RSL_DAYS, RSL_MIN = 252, 20, 120
INDEX_LOADER = None
_INDEX: dict[str, Any] = {}


def reset_index_series() -> None:
    _INDEX.clear()


def _index_map() -> dict[str, float]:
    if "map" not in _INDEX:
        m: dict[str, float] = {}
        try:
            cache = INDEX_LOADER() if INDEX_LOADER else {}
            for d, c in zip(cache.get("dates") or [], cache.get("closes") or []):
                v = _num(c)
                if v and v > 0:
                    m[str(d)[:10]] = v
        except Exception:
            m = {}
        _INDEX["map"] = m
    return _INDEX["map"]


def daily_range_pct(highs: list[Any], lows: list[Any], n: int = 20) -> float | None:
    """2.9.153 (owner, 14 Dec: "Add the display"): average daily range (ADR), the mean of high / low - 1 over the last
    n sessions, in %. None with fewer than n usable sessions. Display only. The 14 Dec fast-move backtest found the
    live setups made +0.87R / +0.38R a trade (2019-23 / 2024-26, 0.6% cost) with ADR 4%+ vs +0.51R / +0.19R under 3%."""
    pairs = []
    for h, l in zip(highs[-n:], lows[-n:]):
        h, l = _num(h), _num(l)
        if h is not None and l is not None and l > 0 and h >= l:
            pairs.append(h / l - 1)
    if len(pairs) < n:
        return None
    return round(sum(pairs) / len(pairs) * 100, 2)


def rs_line_stats(dates: list[str], closes: list[Any], index: dict[str, float]) -> dict[str, Any] | None:
    """Pure. RS line = close / index close on the sessions both have, up to RSL_WINDOW of the stock's last
    sessions. high: the line's latest value is at its highest of the window (the window length is in win).
    days / daysN: sessions out of the last RSL_DAYS where the stock's daily move beat the index's.
    dn / dnN: of those sessions, the index's down days and how many the stock rose on. None when the index
    and the stock share fewer than RSL_MIN sessions (missing stays missing)."""
    pts = [(str(d)[:10], _num(c)) for d, c in zip(dates[-RSL_WINDOW:], closes[-RSL_WINDOW:])]
    pts = [(d, c, index[d]) for d, c in pts if c and c > 0 and d in index]
    if len(pts) < RSL_MIN:
        return None
    line = [c / ix for _, c, ix in pts]
    top = max(line[:-1])
    days = dn = dnn = 0
    tail = pts[-(RSL_DAYS + 1):]
    for (_, c0, i0), (_, c1, i1) in zip(tail, tail[1:]):
        sr, ir = c1 / c0 - 1, i1 / i0 - 1
        days += sr > ir
        if ir < 0:
            dnn += 1
            dn += sr > 0
    return {"high": line[-1] >= top, "win": len(pts), "offPct": _r2((line[-1] / max(top, line[-1]) - 1) * 100),
            "days": days, "daysN": len(tail) - 1, "dn": dn, "dnN": dnn, "asOf": pts[-1][0]}



def extended_features(frame: Any, reaction_date: date | None, *, released: bool,
                      q1_reaction_date: date | None = None, q2_boundary: date | None = None,
                      window_start: date | None = None, q1_window_start: date | None = None) -> dict[str, Any]:
    """Price-derived PEAD features. `reaction_date` is the Q2 reaction session
    (only used when the result is released and that session has traded);
    `q1_reaction_date` replays the previous quarter's reaction on the same chart."""
    f = _clean(frame)
    if f is None:
        return {}
    close = f["Close"]
    last = _num(close.iloc[-1])
    out: dict[str, Any] = {
        "ema10": _ema(close, 10), "ema21": _ema(close, 21), "ema63": _ema(close, 63),
        "ema20": _ema(close, 20),                       # 2.9.48: the owner's trail (10 EMA half, 20 EMA rest)
        "ema50": _ema(close, 50),                       # 2.9.105: after +3R the trail is the 20 EMA (half) / 50 EMA (rest)
        "stage": trend_stage(close),                    # 2.9.48: Stage 2 check
        # 2.9.21: the previous session, to recognise a breakout day out of the pullback zone
        "prev_close": _r2(close.iloc[-2]) if len(close) >= 2 else None,
        "prev_ema10": _ema(close.iloc[:-1], 10) if len(close) > 11 else None,
        "prev_ema21": _ema(close.iloc[:-1], 21) if len(close) > 22 else None,
        "ret_5d_pct": _r2(_pct(last, close.iloc[-6])) if len(f) > 6 else None,          # 2.9.23
        "d5_from": f["Date"].iloc[-6].date().isoformat() if len(f) > 6 else None,
        "d21_from": f["Date"].iloc[-22].date().isoformat() if len(f) > 22 else None,
        "ret_21d_pct": _r2(_pct(last, close.iloc[-22])) if len(f) > 22 else None,
        "ret_63d_pct": _r2(_pct(last, close.iloc[-64])) if len(f) > 64 else None,
        "ret_126d_pct": _r2(_pct(last, close.iloc[-127])) if len(f) > 127 else None,
        "high_52w": _r2(close.tail(252).max()),
        "low_52w": _r2(close.tail(252).min()),
        "last_session": f["Date"].iloc[-1].date().isoformat(),
        "adr20": None,                                  # 2.9.153: average daily range %, set below when highs / lows exist
    }
    # 2.9.142 (owner, 13 Dec: "start with all three"): the RS score (2 x 3-month + 6-month move) every
    # RS_HIST_STEP sessions back, newest first, so rs_ratings can rank each past week too. Display only.
    rs_scores = []
    for k in range(0, RS_HIST_STEP * RS_HIST_POINTS, RS_HIST_STEP):
        if len(f) > 127 + k:
            a, b = _pct(close.iloc[-1 - k], close.iloc[-64 - k]), _pct(close.iloc[-1 - k], close.iloc[-127 - k])
            c_ = _r2(2 * a + b) if a is not None and b is not None else None
            rs_scores.append(c_)
        else:
            break
    out["rs_scores"] = rs_scores
    try:                                                  # 2.9.150: RS line and RS days (display only)
        im = _index_map()
        if im:
            t = f.tail(RSL_WINDOW)
            out["rsl"] = rs_line_stats([d.date().isoformat() for d in t["Date"]], list(t["Close"]), im)
    except Exception:
        out["rsl"] = None
    has_hl = f["High"].notna().sum() > len(f) * 0.8 and f["Low"].notna().sum() > len(f) * 0.8
    if has_hl and len(f) > 15:
        prev = close.shift(1)
        tr = pd.concat([(f["High"] - f["Low"]), (f["High"] - prev).abs(), (f["Low"] - prev).abs()], axis=1).max(axis=1)
        out["atr14"] = _r2(tr.tail(14).mean())
        out["high_52w_hl"] = _r2(f["High"].tail(252).max())      # 2.9.105: the 8-year backtest's 52-week high (daily highs)
        out["adr20"] = daily_range_pct(list(f["High"]), list(f["Low"]))   # 2.9.153 (display only)
    elif len(f) > 15:
        out["atr14"] = _r2(close.diff().abs().tail(14).mean() * 1.25)   # close-only proxy (BSE data)

    ri = _idx_on_or_after(f, reaction_date) if released else None
    if ri is not None and (f["Date"].iloc[ri].date() - reaction_date).days > 5:
        ri = None                         # 2.9.6: reaction session missing from the data
    # Intraday filings: the reaction window starts on the filing day.
    wi = ri
    if ri is not None and window_start is not None and reaction_date is not None and window_start < reaction_date:
        w = _idx_on_or_after(f, window_start)
        wi = w if w is not None and w <= ri else ri
    chart_marker = wi
    if ri is not None and wi is not None and wi > 0:
        pre_close = _num(close.iloc[wi - 1])
        r_close = _num(close.iloc[ri])
        r_open = _num(f["Open"].iloc[wi])
        win = f.iloc[wi:ri + 1]
        r_low = _num(win["Low"].min()) if win["Low"].notna().any() else _num(win["Close"].min())
        r_high = _num(win["High"].max()) if win["High"].notna().any() else _num(win["Close"].max())
        r_low = r_low or r_close
        r_high = r_high or r_close
        after = f.iloc[wi:]
        vol_day = int(win["Volume"].idxmax()) if win["Volume"].notna().any() else ri
        out.update(_reaction_volume_flags(f, vol_day))
        out["reaction_window_sessions"] = int(ri - wi + 1)
        out.update({
            "reaction_close": _r2(r_close),
            "reaction_open": _r2(r_open),
            "gap_pct": _r2(_pct(r_open, pre_close)) if r_open is not None else None,
            "gap_held": (bool(r_close >= r_open) if r_open is not None and r_close is not None else None),
            "close_in_range_pct": (_r2((r_close - r_low) / (r_high - r_low) * 100)
                                   if r_close is not None and r_high is not None and r_low is not None and r_high > r_low else None),
            "sessions_since_reaction": int(len(f) - 1 - ri),
            "return_since_result_pct": _r2(_pct(last, pre_close)),
            "pre_result_session": f["Date"].iloc[wi - 1].date().isoformat(),
            "post_result_high": _r2(after["High"].max() if after["High"].notna().any() else after["Close"].max()),
            "post_result_low": _r2(after["Low"].min() if after["Low"].notna().any() else after["Close"].min()),
            "prev_session_high": _r2(f["High"].iloc[-1] if _num(f["High"].iloc[-1]) is not None else close.iloc[-1]),
        })
        if len(f) >= 2:
            h2 = _num(f["High"].iloc[-2]) or _num(close.iloc[-2])
            out["day_before_high"] = _r2(h2)
            out["reclaimed_prev_high"] = bool(last > h2) if h2 is not None and last is not None else None
        out["drawdown_from_post_high_pct"] = _r2(_pct(last, out["post_result_high"]))
        # Base integrity: has any later session closed below the result-day low?
        later = f.iloc[ri + 1:]
        out["base_broken"] = bool((later["Close"] < r_low * (1 - SL_BUFFER_PCT / 100)).any()) if not later.empty else False
        for n in (5, 20, 60):
            j = ri + n
            out[f"fwd_{n}d_pct"] = _r2(_pct(close.iloc[j], pre_close)) if j < len(f) else None
        try:                                       # 2.9.45 strong-hands checklist (display only)
            out["hands"] = strong_hands(f, ri, pre_close)
        except Exception:
            out["hands"] = None

    # Previous quarter (Q1) reaction replayed on this chart.
    qi = _idx_on_or_after(f, q1_reaction_date)
    # 2.9.4: an intraday Q1 filing has a two-session window, like Q2.
    qw = qi
    if qi is not None and q1_window_start is not None and q1_reaction_date is not None and q1_window_start < q1_reaction_date:
        w = _idx_on_or_after(f, q1_window_start)
        qw = w if w is not None and w <= qi else qi
    # 2.9.6: no Q1 replay across a hole in the price history (FAIRCHEMOR,
    # TIGERLOGS: the "Q1 reaction" was measured from a close months earlier).
    if qi is not None and qw is not None and qw > 0:
        d0, d1 = f["Date"].iloc[qw - 1], f["Date"].iloc[qi]
        q1_date = q1_reaction_date
        if q1_date is not None and (d1.date() - q1_date).days > 5:
            qi = None                     # first session found is far after the real reaction day
        elif (d1 - d0).days > 10 + (qi - qw + 1) * 3:
            qi = None
    if qi is not None and qw is not None and qw > 0:
        q_pre = _num(close.iloc[qw - 1])
        q_close = _num(close.iloc[qi])
        vol_prior = f["Volume"].iloc[max(0, qw - 20):qw].dropna()
        win_vol = f["Volume"].iloc[qw:qi + 1].dropna()
        q_vol = _num(win_vol.max()) if not win_vol.empty else None
        q_rvol = (q_vol / vol_prior.mean()) if len(vol_prior) >= 10 and vol_prior.mean() > 0 and q_vol else None
        # Sustain test is measured up to the Q2 result (or today when Q2 is pending).
        end_i = (_idx_on_or_after(f, q2_boundary) or len(f)) - 1
        end_i = max(qi, min(end_i, len(f) - 1))
        seg = close.iloc[qi:end_i + 1]
        out.update({
            "q1_reaction_date": f["Date"].iloc[qi].date().isoformat(),
            "q1_reaction_return_pct": _r2(_pct(q_close, q_pre)),
            "q1_reaction_rvol": _r2(q_rvol),
            "q1_return_to_q2_pct": _r2(_pct(close.iloc[end_i], q_pre)),
            "q1_max_gain_pct": _r2(_pct(seg.max(), q_pre)),
            "q1_sustained": bool(_num(close.iloc[end_i]) >= (q_close or 0)) if q_close else None,
        })
    out.update(favour_signals(f))                  # 2.9.20
    try:                                           # 2.9.28 weekly RSI divergence from the stored daily bars
        daily = [(d.date().isoformat(), _num(h), _num(l), _num(c)) for d, h, l, c in
                 zip(f["Date"], f["High"], f["Low"], f["Close"]) if _num(c) is not None]
        out["rsi_weekly"] = rsi_divergence(resample_bars(daily, "weekly"), "weekly")
    except Exception:
        out["rsi_weekly"] = None
    out["pressure"] = selling_pressure(f)          # 2.9.15
    out["chart"] = _chart(f, chart_marker)
    return out


# ---------------------------------------------------------------------------
# Earnings, margins, buckets
# ---------------------------------------------------------------------------

def earnings_strength(rev_yoy: Any, pat_yoy: Any, pat_trend: Any, margin_change_bps: Any = None) -> str | None:
    rev, pat, mbps = _num(rev_yoy), _num(pat_yoy), _num(margin_change_bps)
    trend = str(pat_trend or "").upper() or None
    if rev is None and pat is None and trend is None:
        return None
    pat_strong = trend == "TURNAROUND" or (pat is not None and pat >= STRONG_PAT_YOY)
    rev_strong = rev is not None and rev >= STRONG_REV_YOY
    weak = (trend in {"DETERIORATION", "LOSS_WIDENING", "PROFIT_DECLINE"}) or (rev is not None and rev < 0 and (pat is None or pat < 0))
    if weak:
        return "WEAK"
    if pat_strong and (rev_strong or (mbps is not None and mbps >= 100)):
        return "STRONG"
    if pat_strong or rev_strong:
        return "AVERAGE+"
    return "AVERAGE"


BUCKETS = {
    "CONFIRMATION": ("Confirmation", "Strong Q1 that held, confirmed again in Q2."),
    "RE_PEAD": ("Re-PEAD", "Q1 setup faded; Q2 confirms it was not a one-off."),
    "FRESH_PEAD": ("Fresh PEAD", "Average Q1, sudden Q2 earnings pivot."),
    "NO_CONFIRMATION": ("Not confirmed", "Q2 numbers did not confirm."),
    "WATCH_CONFIRM": ("Watch: Q1 held", "Q1 setup sustained. Needs Q2 confirmation."),
    "WATCH_REPEAD": ("Watch: re-PEAD", "Q1 setup faded. Strong Q2 could restart the drift."),
    "WATCH_FRESH": ("Watch: fresh", "No Q1 setup. Only a sudden Q2 pivot counts."),
    "PENDING": ("Q2 data pending", "Q2 numbers not verified yet."),
}


def q1_setup(q1_return: Any, q1_rvol: Any, q1_strength: str | None = None) -> bool | None:
    r, v = _num(q1_return), _num(q1_rvol)
    if q1_strength == "STRONG":
        return True
    if r is None:
        return None
    return bool(r >= Q1_SETUP_RETURN and (v is None or v >= Q1_SETUP_RVOL))


def classify_bucket(*, released: bool, q2_strength: str | None, setup: bool | None, sustained: bool | None,
                    q1_strength: str | None = "UNSPECIFIED", has_figures: bool | None = None) -> dict[str, str] | None:
    if not released:
        if setup is None:
            return None
        code = "WATCH_FRESH" if not setup else ("WATCH_CONFIRM" if sustained else "WATCH_REPEAD")
    elif q2_strength is None:
        code = "PENDING"
    elif q2_strength in {"WEAK", "AVERAGE"}:
        code = "NO_CONFIRMATION"
    elif setup is None:
        code = "FRESH_PEAD" if q2_strength == "STRONG" else "PENDING"
    elif setup and sustained:
        code = "CONFIRMATION"
    elif setup:
        code = "RE_PEAD"
    else:
        code = "FRESH_PEAD" if q2_strength == "STRONG" else "NO_CONFIRMATION"
    label, why = BUCKETS[code]
    # 2.9.2: "Average Q1" only when Q1's numbers are known (POONAWALLA's Q1
    # was unknown to the engine, yet the card said "Average Q1").
    if code == "FRESH_PEAD" and q1_strength is None:
        why = "Q1 numbers not verified and no Q1 price setup; Q2 earnings pivot."
    # 2.9.111: 248 liquid stocks had their Q2 figures read but no year-ago quarter (new listings, BSE tables without
    # the prior-year column); "Q2 numbers not verified yet" was wrong for them.
    if code == "PENDING" and has_figures:
        why = "Q2 figures read, but the year-ago quarter is missing, so the growth cannot be judged yet."
    return {"code": code, "label": label, "why": why}


# ---------------------------------------------------------------------------
# Trade plan
# ---------------------------------------------------------------------------

# 2.9.39: signals the Radar tab lists (live plans).
LIVE_PLAN_SIGNALS = {"ENTRY_EARLY", "ENTRY_PULLBACK", "ENTRY_BREAKOUT", "ENTRY_TRIGGERED", "NEAR_ENTRY", "PULLBACK_ZONE",
                     "WATCH", "RISK_TOO_WIDE", "EXTENDED", "WAIT_CONCALL"}
ACTIONABLE = {"ENTRY_EARLY", "ENTRY_PULLBACK", "ENTRY_BREAKOUT", "ENTRY_TRIGGERED", "NEAR_ENTRY", "PULLBACK_ZONE"}


BOX_SESSIONS = 5               # post-result box = reaction day + 5 sessions (pead_v2.price_metrics)


def _prev_in_pullback_zone(x: dict[str, Any]) -> bool:
    pc, e10, e21 = _num(x.get("prev_close")), _num(x.get("prev_ema10")), _num(x.get("prev_ema21"))
    if pc is None:
        return False
    band = 1 + PULLBACK_BAND_PCT / 100
    in21 = e21 is not None and e21 * 0.995 <= pc <= e21 * band
    in10 = e10 is not None and e10 * 0.995 <= pc <= e10 * band and (x.get("sessions_since_reaction") or 0) >= 4
    return in21 or in10


def trade_plan(*, released: bool, reaction_traded: bool, quality_ok: bool | None, x: dict[str, Any],
               last_price: Any, result_return: Any, rvol: Any, result_low: Any, result_high: Any,
               box_high: Any = None, concall: dict[str, Any] | None = None,
               red_flags: list[str] | None = None) -> dict[str, Any]:
    """Mechanical plan for one event. Levels are published only when the
    signal is actionable; otherwise the plan explains what it is waiting for.

    Concall handling (hybrid): while a call is pending, clean numbers allow a
    STARTER position (1/3 size) on a valid pattern; numbers with red flags
    wait for the call. After the call (or when no call is held) the plan is
    the FULL position."""
    last = _num(last_price)
    plan: dict[str, Any] = {"signal": None, "why": None, "entry": None, "sl": None, "riskPct": None,
                            "tslSwing": None, "tslPosition": None, "rNow": None, "style": None,
                            "stage": None, "sizeFraction": None, "redFlags": list(red_flags or [])}

    def done(signal: str, why: str) -> dict[str, Any]:
        plan["signal"], plan["why"] = signal, why
        return plan

    if not released:
        return done("WAIT_RESULT", "Results not declared yet.")
    if not reaction_traded:
        return done("WAIT_REACTION", "Waiting for the first trading session after the result.")
    if last is None or _num(result_low) is None:
        return done("DATA_PENDING", "Price history for the reaction session is not available yet.")
    if quality_ok is False:
        return done("NO_ENTRY", "Earnings weak/average or the price response was negative.")
    if quality_ok is None:
        return done("DATA_PENDING", "Earnings growth not verified yet: entry levels stay hidden until YoY numbers are available.")
    if x.get("base_broken"):
        return done("NO_ENTRY", "Price closed below the result-day low: the post-result base is broken.")
    pending = call_pending(concall)
    when = None
    if pending:
        when = concall.get("callDate")
        try:
            when = date.fromisoformat(when).strftime("%d %b") if when else None
        except ValueError:
            pass
        if red_flags:
            return done("WAIT_CONCALL", (f"Concall on {when}: " if when else "Concall announced: ")
                        + "the numbers need explaining (" + "; ".join(red_flags) + "), so wait for the call.")
    plan["stage"] = "STARTER" if pending else "FULL"
    plan["sizeFraction"] = STARTER_FRACTION if pending else 1.0

    sl = _r2(_num(result_low) * (1 - SL_BUFFER_PCT / 100))
    ema10, ema21, ema63 = _num(x.get("ema10")), _num(x.get("ema21")), _num(x.get("ema63"))
    sessions = x.get("sessions_since_reaction")
    ret, vol = _num(result_return), _num(rvol)
    r_close = _num(x.get("reaction_close"))
    trigger = None

    if sessions is not None and sessions <= EARLY_ENTRY_SESSIONS and (ret or 0) >= EARLY_MIN_RETURN and (vol or 0) >= EARLY_MIN_RVOL \
            and r_close is not None and last >= r_close * 0.99:
        trigger = _num(result_high) or r_close
        # 2.9.11: "above" the result-day high; a close AT the high (HCLTECH 13 Oct,
        # close 1326 = high 1326) is near entry, triggered on a move above it.
        signal = "ENTRY_EARLY" if last > trigger else "NEAR_ENTRY"
        why = "Strong reaction on high volume and the gap is holding: early entry above the result-day high."
        plan["style"] = "EARLY"
    elif _num(box_high) is not None and last > _num(box_high):
        # 2.9.17: strictly ABOVE the box high, like the early entry (2.9.11).
        # VIJIFIN 15 Oct closed AT its one-session box high (locked circuit).
        trigger, signal = _num(box_high), "ENTRY_BREAKOUT"
        why = "Closed above the post-result box high."
        plan["style"] = "BREAKOUT"
    elif ema21 is not None and ema21 * 0.995 <= last <= ema21 * (1 + PULLBACK_BAND_PCT / 100) \
            or (ema10 is not None and ema10 * 0.995 <= last <= ema10 * (1 + PULLBACK_BAND_PCT / 100) and (sessions or 0) >= 3):
        if x.get("reclaimed_prev_high") and _num(x.get("day_before_high")) is not None:
            trigger, signal = _num(x.get("day_before_high")), "ENTRY_PULLBACK"
            why = "Pullback to the 10/21 EMA held and price closed above the previous session high."
        else:
            trigger = max(_num(x.get("prev_session_high")) or last * 1.01, last)
            signal = "PULLBACK_ZONE"
            why = "Pulled back to the 10/21 EMA while the result base holds: enter on a move above today's high."
        plan["style"] = "PULLBACK"
    elif x.get("reclaimed_prev_high") and _num(x.get("day_before_high")) is not None and _prev_in_pullback_zone(x):
        # 2.9.21: yesterday sat in the pullback zone and today closed above
        # yesterday's high. A strong breakout day closes well clear of the
        # EMAs, so the zone test above misses it (PREMIERPOL 16 Oct: 111.51
        # vs 10 EMA 105.25 -> "no entry pattern yet").
        trigger, signal = _num(x.get("day_before_high")), "ENTRY_PULLBACK"
        why = "Pulled back to the 10/21 EMA, then closed above the pullback day's high."
        plan["style"] = "PULLBACK"
    elif ema21 is not None and last > ema21 * (1 + EXTENDED_ABOVE_EMA21_PCT / 100):
        return done("EXTENDED", f"More than {EXTENDED_ABOVE_EMA21_PCT:.0f}% above the 21 EMA: wait for a pullback.")
    elif _num(box_high) is not None and _pct(_num(box_high), last) is not None and _pct(_num(box_high), last) <= NEAR_TRIGGER_PCT:
        trigger, signal = _num(box_high), "NEAR_ENTRY"
        why = "Within 3% of the post-result box high."
        if sessions is not None and sessions < BOX_SESSIONS:
            # 2.9.21: the box is the reaction day + 5 sessions; until then a new
            # high raises the trigger (GROWW 200.80 -> 204.00 on 16 Oct).
            why += (f" The box is still forming (session {sessions + 1} of {BOX_SESSIONS + 1}): "
                    "a new high raises the trigger.")
        plan["style"] = "BREAKOUT"
    else:
        return done("WATCH", "Base intact; no entry pattern yet (early, pullback or breakout).")

    entry = _r2(trigger)
    if entry is not None and sl is not None and entry <= sl:
        # 2.9.38: a trigger under the stop is no plan (IOC 2 Nov: gapped up on
        # the reaction day, "pullback" trigger 130.15 from before the result,
        # stop 131.18 under the result-day low: risk -0.79%).
        plan["style"] = None
        return done("WATCH", f"Base intact; no valid entry yet: the trigger {entry:,.2f} is under the stop {sl:,.2f}.")
    risk = _pct(entry, sl)
    plan.update({"entry": entry, "sl": sl, "riskPct": _r2(risk)})
    if risk is not None and risk > MAX_RISK_PCT:
        plan.update({"entry": None, "sl": None})
        return done("RISK_TOO_WIDE", f"Stop under the result-day low is {risk:.1f}% away (max {MAX_RISK_PCT:.0f}%). Wait for a tighter base.")
    per_r = entry - sl if entry is not None and sl is not None else None
    if per_r and per_r > 0:
        plan["rNow"] = _r2((last - entry) / per_r) if last >= entry else None
        # Until the trade is +1R the initial SL stands; after +1R the stop moves
        # to cost and then trails the 21 EMA (swing) or 63 EMA (position).
        if last >= entry + per_r:
            plan["tslSwing"] = _r2(max(entry, ema21)) if ema21 is not None else entry
            plan["tslPosition"] = _r2(max(entry, ema63)) if ema63 is not None else entry
        else:
            plan["tslSwing"] = plan["tslPosition"] = sl
    plan["distancePct"] = _r2(_pct(entry, last))
    if pending:
        why = (f"Starter position (1/3 size) before the concall{' on ' + when if when else ''}; add the rest only if the call confirms. "
               + why)
    elif concall and concall.get("status") == "DONE":
        why = "Concall done: full position allowed. " + why
    return done(signal, why)


def liquidity(turnover_cr: Any, price: Any) -> dict[str, Any]:
    t, p = _num(turnover_cr), _num(price)
    if t is None and p is None:
        return {"pass": None, "label": "—"}
    ok = (t is None or t >= LIQ_TURNOVER_CR) and (p is None or p >= LIQ_MIN_PRICE)
    if t is not None and t < LIQ_TURNOVER_CR:
        label = "Illiquid: " + (f"₹{t:.2f} Cr/day" if t >= 0.01 else "under ₹1 lakh/day")
    elif p is not None and p < LIQ_MIN_PRICE:
        label = f"Penny price ₹{p:.2f}"
    else:
        label = f"₹{t:.1f} Cr/day" if t is not None else "OK"
    return {"pass": bool(ok), "label": label}


def valuation_view(pe: Any, sector_pe: Any, roe: Any, pat_yoy: Any, pb: Any = None) -> dict[str, Any]:
    pe_, spe, roe_, g = _num(pe), _num(sector_pe), _num(roe), _num(pat_yoy)
    # 2.9.4: exchanges send 0 for "not available" (NSE sector P/E for RALLIS,
    # BSE ROE for TIAANC); missing is not zero.
    spe = spe if spe is not None and spe > 0 else None
    roe_ = None if roe_ == 0 else roe_
    peg = _r2(pe_ / g) if pe_ and pe_ > 0 and g and g > 0 else None
    rel = _r2(pe_ / spe) if pe_ and pe_ > 0 and spe and spe > 0 else None
    if pe_ is None or pe_ <= 0:
        label = "LOSS-MAKING" if pe_ is not None else "UNVERIFIED"
    elif pe_ > 80 or (rel is not None and rel > 2):
        label = "EXPENSIVE"
    elif (rel is not None and rel <= 0.8) or (peg is not None and peg <= 1 and (roe_ is None or roe_ >= 12)):
        label = "ATTRACTIVE"
    else:
        label = "FAIR"
    # 2.5.3: ROE above 100% or P/B above 50 means a near-zero book value
    # (ONIXSOLAR: P/B 327, ROE 1,448%). The ratio is real but meaningless.
    pb_ = _num(pb)
    neg_book = (pb_ is not None and pb_ < 0) or (roe_ is not None and roe_ < -100)
    tiny_book = neg_book or (roe_ is not None and roe_ > 100)
    # 2.9.2: a P/E of 0 / negative is "loss-making", never a number to show.
    return {"label": label, "pe": _r2(pe_) if pe_ is not None and pe_ > 0 else None, "sectorPe": _r2(spe), "peVsSector": rel, "peg": peg, "roe": _r2(roe_), "pb": _r2(pb),
            "tinyBook": tiny_book, "bookNote": ("negative book value" if neg_book else "tiny book value") if tiny_book else None}


# ---------------------------------------------------------------------------
# Cross-sectional: sectors, regime, scorecard
# ---------------------------------------------------------------------------

def sector_stats(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Peer-based tailwind: momentum of tracked peers vs the whole universe,
    and how peers' Q2 results came out so far."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        key = it.get("sectorKey")
        if key:
            groups.setdefault(key, []).append(it)
    all_mom = [m for it in items if (m := _num(it.get("ret63"))) is not None]
    base = median(all_mom) if all_mom else None
    out = {}
    for key, rows in groups.items():
        mom = [m for r in rows if (m := _num(r.get("ret63"))) is not None]
        # 2.9.3 (owner): results of peers failing the liquidity test (untraded
        # shells) do not count towards how the sector's results came out.
        declared = [r for r in rows if r.get("released") and r.get("liquid") is not False]
        strong = [r for r in declared if r.get("strength") in {"STRONG", "AVERAGE+"}]
        reacts = [v for r in declared if (v := _num(r.get("reaction"))) is not None]
        med = median(mom) if len(mom) >= 3 else None
        rs = _r2(med - base) if med is not None and base is not None else None
        beat_share = len(strong) / len(declared) if len(declared) >= 2 else None
        score = 0
        if rs is not None:
            score += 2 if rs >= 8 else 1 if rs >= 3 else -1 if rs <= -5 else 0
        if beat_share is not None:
            score += 1 if beat_share >= 0.6 else -1 if beat_share <= 0.3 else 0
        label = None if rs is None and beat_share is None else ("STRONG" if score >= 2 else "POSITIVE" if score == 1 else "WEAK" if score < 0 else "NEUTRAL")
        out[key] = {
            "sector": key, "stocks": len(rows), "momentum63dMedian": _r2(med), "relativeToMarket": rs,
            "declared": len(declared), "strongResults": len(strong),
            "avgReaction": _r2(sum(reacts) / len(reacts)) if reacts else None,
            "tailwind": label,
        }
    return out


def market_regime(index_closes: list[float] | None) -> dict[str, Any]:
    closes = [c for c in (index_closes or []) if _num(c) is not None]
    if len(closes) < 55:
        return {"label": None, "note": "Index history unavailable"}
    last = closes[-1]
    dma50 = sum(closes[-50:]) / 50
    if len(closes) < 200:
        # Not enough history for a 200 DMA (was silently averaging ~70 days).
        ret20 = _pct(last, closes[-21])
        label = "RISK-ON" if last >= dma50 else "RISK-OFF"
        return {"label": label, "last": _r2(last), "dma50": _r2(dma50), "dma200": None, "ret20dPct": _r2(ret20),
                "ret63dPct": _r2(_pct(last, closes[-64])) if len(closes) >= 64 else None,
                "note": ("Index above its 50 DMA (200 DMA needs more history)." if label == "RISK-ON"
                         else "Index below its 50 DMA (200 DMA needs more history); size down.")}
    dma200 = sum(closes[-200:]) / 200
    ret20 = _pct(last, closes[-21])
    ret63 = _pct(last, closes[-64]) if len(closes) >= 64 else None
    if last >= dma50 and last >= dma200:
        label = "RISK-ON"
    elif last < dma50 and last < dma200:
        label = "RISK-OFF"
    else:
        label = "MIXED"
    return {"label": label, "last": _r2(last), "dma50": _r2(dma50), "dma200": _r2(dma200), "ret20dPct": _r2(ret20),
            "ret63dPct": _r2(ret63),
            "note": {"RISK-ON": "Index above 50 & 200 DMA: PEAD tends to work best.",
                     "MIXED": "Index between its 50 and 200 DMA: be selective.",
                     "RISK-OFF": "Index below 50 & 200 DMA: PEAD drifts fail more often; size down."}[label]}


def scorecard(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Forward returns of past setups, grouped by Q1 setup quality."""
    groups: dict[str, list[float]] = {"Q1 setup (≥4% on volume)": [], "No Q1 setup": []}
    for it in items:
        r, ret = it.get("q1Return"), it.get("q1ToQ2")
        if _num(ret) is None or _num(r) is None:
            continue
        key = "Q1 setup (≥4% on volume)" if it.get("q1Setup") else "No Q1 setup"
        groups[key].append(float(ret))
    rows = []
    for k, vals in groups.items():
        if not vals:
            rows.append({"group": k, "n": 0, "avg": None, "median": None, "winRate": None})
            continue
        rows.append({"group": k, "n": len(vals), "avg": _r2(sum(vals) / len(vals)), "median": _r2(median(vals)),
                     "winRate": _r2(sum(v > 0 for v in vals) / len(vals) * 100)})
    return {"metric": "Return from the day before the Q1 result to the Q2 result (or today)", "rows": rows}


RUNUP_BUCKETS = (("Below 0% (cool / pullback)", None, 0.0), ("0% to 10% (tight base)", 0.0, 10.0),
                 ("10% to 20% (warm)", 10.0, 20.0), ("Above 20% (extended)", 20.0, None))


def runup_scorecard(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """2.9.19: this quarter's declared results grouped by their 20-day run-up
    into the result. rows: {runup20, reaction, sinceResult, sessions, liquid}.
    Drift = close-to-close after the reaction session ((1 + since result) /
    (1 + reaction) - 1), only once at least one session has traded after it.
    Illiquid names and rows without a run-up or reaction are left out."""
    out = []
    for label, lo, hi in RUNUP_BUCKETS:
        reac, drift = [], []
        for r in rows:
            ru, rx = _num(r.get("runup20")), _num(r.get("reaction"))
            if ru is None or rx is None or r.get("liquid") is False or rx <= -100:
                continue
            if (lo is not None and ru < lo) or (hi is not None and ru >= hi):
                continue
            reac.append(rx)
            since, n = _num(r.get("sinceResult")), _num(r.get("sessions"))
            if since is not None and n is not None and n >= 1:
                drift.append(((1 + since / 100) / (1 + rx / 100) - 1) * 100)
        out.append({"group": label, "n": len(reac), "avgReaction": _r2(sum(reac) / len(reac)) if reac else None,
                    "nDrift": len(drift), "avgDrift": _r2(sum(drift) / len(drift)) if drift else None,
                    "medianDrift": _r2(median(drift)) if drift else None,
                    "winRate": _r2(sum(d > 0 for d in drift) / len(drift) * 100) if drift else None})
    return {"metric": "20-day run-up into the result vs the reaction and the drift after it (this quarter, liquid names)",
            "rows": out}


# ---------------------------------------------------------------------------
# Concalls (engine 2.5): "enter after the results AND the call"
# ---------------------------------------------------------------------------

import re as _re
from datetime import datetime as _dt, timedelta as _td, timezone as _tz

_CALL_WORDS = _re.compile(r"(con(ference)?[\s.\-]*call|earnings?\s+call|analysts?\s*/?\s*(institutional\s+)?investors?\s+meet|investor\s+call|analyst\s+meet|investors?\s+meet)", _re.I)
_TRANSCRIPT = _re.compile(r"transcript", _re.I)
_AUDIO = _re.compile(r"audio|recording|webcast\s+link|video\s+recording", _re.I)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def classify_call_filing(text: str) -> str | None:
    """NOTICE (call scheduled), TRANSCRIPT, AUDIO, or None for other filings."""
    t = text or ""
    if not _CALL_WORDS.search(t) and not _TRANSCRIPT.search(t):
        return None
    if _TRANSCRIPT.search(t):
        return "TRANSCRIPT"
    if _AUDIO.search(t):
        return "AUDIO"
    return "NOTICE"


def call_date_from_text(text: str, filed_on: date) -> date | None:
    """First date in the filing text that falls 0-21 days after it was filed
    (the scheduled call date). Returns None rather than guessing."""
    t = _re.sub(r"\s+", " ", text or "")
    found = []

    def add(y, m, d):
        try:
            y, m, d = int(y), int(m), int(d)
            y = y + 2000 if y < 100 else y
            c = date(y, m, d)
        except (TypeError, ValueError):
            return
        if filed_on <= c <= filed_on + _td(days=21):
            found.append(c)

    for d, m, y in _re.findall(r"(?<!\d)(\d{1,2})[./\-](\d{1,2})[./\-](\d{2,4})(?!\d)", t):
        add(y, m, d)
    for d, mon, y in _re.findall(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?[\s\-,]*(?:of\s+)?([A-Za-z]{3,9})[\s,.\-']*(\d{4})", t):
        if mon[:3].lower() in _MONTHS:
            add(y, _MONTHS[mon[:3].lower()], d)
    for mon, d, y in _re.findall(r"([A-Za-z]{3,9})[\s.\-]*(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{4})", t):
        if mon[:3].lower() in _MONTHS:
            add(y, _MONTHS[mon[:3].lower()], d)
    # A letter usually starts with its own date ("October 1, 2026"); prefer a
    # later date (the call) over the filing date itself.
    later = [c for c in found if c > filed_on]
    return min(later) if later else (min(found) if found else None)


def call_date_from_url(url: Any, filed_on: date) -> date | None:
    """2.9.6: the call date is often only in the attachment's file name
    (CRAMC "Investor_Meet_October_12_2026.pdf", "InvestorMeet_28092026.pdf").
    Only a date after the filing day counts (it is then the meeting date)."""
    if not url:
        return None
    name = str(url).rsplit("/", 1)[-1].rsplit(".", 1)[0]
    d = call_date_from_text(_re.sub(r"[_\-]+", " ", name), filed_on)
    if d is None:
        for tok in _re.findall(r"(?<!\d)(\d{8})(?!\d)", name):
            try:
                d = date(int(tok[4:]), int(tok[2:4]), int(tok[:2]))
                break
            except ValueError:
                continue
    if d is None or d <= filed_on or (d - filed_on).days > 60:
        return None
    return d


def concall_status(filings: list[dict[str, Any]], result_date: date | None, today: date) -> dict[str, Any]:
    """filings: [{"filedAt": datetime|date, "text": str, "url": str|None}] from
    NSE/BSE announcements around the result. Only filings from 20 days before
    the result onwards count."""
    notices, transcripts, audios = [], [], []
    start = (result_date - _td(days=20)) if result_date else None
    for f in filings or []:
        filed = f.get("filedAt")
        filed_d = filed.date() if isinstance(filed, _dt) else filed
        if not isinstance(filed_d, date) or (start and filed_d < start):
            continue
        kind = classify_call_filing(f.get("text") or "")
        rec = {"filedOn": filed_d.isoformat(), "url": f.get("url"), "callDate": None}
        if kind == "NOTICE":
            url_d = call_date_from_url(f.get("url"), filed_d)
            if url_d and result_date and url_d < result_date:
                continue   # 2.9.6: a meeting before the result (CRAMC 28 Sep investor meet)
            d = url_d or call_date_from_text(f.get("text") or "", filed_d)
            # A "call date" before the result day is almost always the letter
            # date or another date in the text, not the call: treat as undated.
            if d and result_date and d < result_date:
                d = None
            rec["callDate"] = d.isoformat() if d else None
            notices.append(rec)
        elif kind == "TRANSCRIPT":
            transcripts.append(rec)
        elif kind == "AUDIO":
            audios.append(rec)
    out: dict[str, Any] = {"status": "NONE_FOUND", "callDate": None, "noticeUrl": None,
                           "transcriptUrl": transcripts[-1]["url"] if transcripts else None,
                           "audioUrl": audios[-1]["url"] if audios else None, "checkedOn": today.isoformat()}
    if transcripts or audios:
        out["status"] = "DONE"
    dated = [n for n in notices if n["callDate"]]
    if dated:
        n = max(dated, key=lambda r: r["callDate"])
        out.update({"callDate": n["callDate"], "noticeUrl": n["url"]})
        if out["status"] != "DONE":
            out["status"] = "SCHEDULED" if date.fromisoformat(n["callDate"]) >= today else "DONE"
    elif notices and out["status"] != "DONE":
        n = max(notices, key=lambda r: r["filedOn"])   # 2.9.6: exchanges list newest first
        out["noticeUrl"] = n["url"]
        # Date not readable from the text. Companies usually file the notice a
        # week or more before the result and hold the call on or just after
        # the result day, so stay pending until 5 days after the notice AND
        # 2 days after the result, whichever is later (engine 2.5.3).
        until = date.fromisoformat(n["filedOn"]) + _td(days=5)
        if result_date:
            until = max(until, result_date + _td(days=2))
        out["status"] = "SCHEDULED" if until >= today else "DONE"
        out["pendingUntil"] = until.isoformat()
    return out


def recheck_concall(concall: dict[str, Any], result_date: date | None, today: date) -> dict[str, Any]:
    """An undated notice with no transcript/recording cannot prove the call
    happened; keep it pending until 2 days after the result."""
    c = dict(concall or {})
    if (c.get("status") == "DONE" and not c.get("callDate") and not c.get("transcriptUrl") and not c.get("audioUrl")
            and c.get("noticeUrl") and result_date):
        until = max(result_date + _td(days=2), date.fromisoformat(c["pendingUntil"]) if c.get("pendingUntil") else result_date)
        if until >= today:
            c.update({"status": "SCHEDULED", "pendingUntil": until.isoformat()})
    return c


def call_pending(concall: dict[str, Any] | None) -> bool:
    return bool(concall and concall.get("status") == "SCHEDULED")


def result_red_flags(*, rev_yoy: Any, pat_yoy: Any, pat_trend: Any, margin_change_bps: Any,
                     financial_status: str | None = None) -> list[str]:
    """Signs that profit may not be repeatable; any one sends the plan to
    WAIT_CONCALL when a call is pending."""
    rev, pat, mb = _num(rev_yoy), _num(pat_yoy), _num(margin_change_bps)
    flags = []
    if str(pat_trend or "").upper() == "TURNAROUND":
        flags.append("turnaround from a loss")
    if pat is not None and pat >= 50 and (rev is None or rev < 10):
        flags.append("profit growth without revenue growth")
    if mb is not None and mb >= 500 and (rev is None or rev < 10):
        flags.append("margin jump without revenue growth")
    if financial_status == "FLAGGED":
        flags.append("figures flagged for review")
    return flags


def drop_stale_trade_log(log: dict[str, Any] | None, result_low: Any) -> dict[str, Any] | None:
    """2.9.52 (13 Nov 2026): an entry logged while the result-day range was
    wrong (BSE close-only prices) keeps its fake stop for ever through
    hold_triggered_entry (PRINCEPIPE: stop 294.82 logged, real result-day low
    274.55; 26 such plans once the daily files supplied the real range). The
    stop is always 1% under the result-day low, so a logged stop more than
    0.5% away from that was built on another range: the entry is dropped and
    the plan is worked out afresh."""
    low = _num(result_low)
    if not log or low is None or low <= 0:
        return log
    want = low * (1 - SL_BUFFER_PCT / 100)
    out = {k: t for k, t in log.items()
           if not (isinstance(t, dict) and _num(t.get("sl")) is not None and abs(_num(t["sl"]) / want - 1) > 0.005)}
    return out or None


def update_trade_log(log: dict[str, Any] | None, plan: dict[str, Any], last_price: Any, today: date) -> dict[str, Any]:
    """Record the first triggered STARTER and FULL entries of an event and
    follow them (lowest price seen, stop hits, current return) so the
    scorecard can compare entering on the result with entering after the call."""
    log = dict(log or {})
    last = _num(last_price)
    sig = str(plan.get("signal") or "")
    stage = plan.get("stage")
    triggered = sig.startswith("ENTRY_") and stage in {"STARTER", "FULL"} and plan.get("entry") is not None
    # 2.9.17: plans use closing prices, so every run on one day reaches the same
    # verdict. An entry recorded TODAY that this run no longer triggers came
    # from a superseded verdict (VIJIFIN's at-the-high "breakout"): withdraw it.
    for key in ("starter", "full"):
        t = log.get(key)
        if t and t.get("date") == today.isoformat() and not triggered:
            log.pop(key)
        # 2.9.38: an entry logged with its stop at or above it was never a trade.
        elif t and _num(t.get("entry")) is not None and _num(t.get("sl")) is not None and _num(t["entry"]) <= _num(t["sl"]):
            log.pop(key)
    if triggered:
        key = stage.lower()
        if key not in log:
            log[key] = {"date": today.isoformat(), "entry": plan["entry"], "sl": plan["sl"], "signal": sig, "minSeen": last}
    for key in ("starter", "full"):
        t = log.get(key)
        if not t or last is None:
            continue
        t["minSeen"] = min(x for x in (t.get("minSeen"), last) if x is not None)
        t["maxSeen"] = max(x for x in (t.get("maxSeen"), t.get("entry"), last) if x is not None)
        t["last"] = last
        if not t.get("stopped") and t.get("sl") is not None and t["minSeen"] <= t["sl"]:
            t["stopped"], t["stoppedOn"] = True, today.isoformat()
        exit_px = t["sl"] if t.get("stopped") else last
        t["returnPct"] = _r2(_pct(exit_px, t["entry"]))
        # 2.9.94: a price 5x above or below the logged entry is another price series, not a trade result
        if _num(t.get("entry")) and not (0.2 <= last / _num(t["entry"]) <= 5):
            t["dataMismatch"] = True
    return log


def hold_triggered_entry(plan: dict[str, Any], log: dict[str, Any] | None, last_price: Any, x: dict[str, Any],
                         concall: dict[str, Any] | None, today: date) -> dict[str, Any]:
    """2.9.21: once an entry has triggered (trade log) and its stop has not
    been hit, the plan keeps that entry instead of hunting for a new pattern
    (HCLTECH's 13 Oct early entry turned into "risk too wide, wait for a
    tighter base" on 16 Oct). A fresh ENTRY_* signal today still wins.
    Stop: the entry's own stop until a close at +1R, then cost / 21 EMA
    (swing) and cost / 63 EMA (position), as in the plan."""
    last = _num(last_price)
    if str(plan.get("signal") or "").startswith("ENTRY_") or not log or last is None:
        return plan
    # 2.9.156 (owner approved 15 Dec 2026, "Build it"): a fresh pullback to the
    # 10/21 EMA after an earlier entry is a new buy zone, not part of the old
    # trade. Holding the old entry hid it all day (LENSKART, LALPATHLAB 15 Dec
    # read "missed: buying now is late" at 3:15 pm and turned ENTRY_PULLBACK
    # only at the close), so the zone and its trigger are published for the
    # session, with the earlier entry kept for reference.
    if plan.get("signal") == "PULLBACK_ZONE" and _num(plan.get("entry")) is not None and _num(plan.get("sl")) is not None:
        for key in ("full", "starter"):
            c = log.get(key)
            if c and not c.get("stopped") and _num(c.get("entry")) is not None:
                out = dict(plan)
                out["earlierEntry"] = {"date": c.get("date"), "entry": _r2(_num(c.get("entry"))),
                                       "sl": _r2(_num(c.get("sl"))), "signal": c.get("signal"), "stage": key.upper()}
                try:
                    on = date.fromisoformat(str(c.get("date"))[:10]).strftime("%d %b")
                except ValueError:
                    on = str(c.get("date"))
                out["why"] = (f"{plan.get('why') or ''} A new buy zone: the earlier entry ({on} above "
                              f"{_num(c.get('entry')):,.2f}) is not counted.").strip()
                return out
        return plan
    t = None
    for key in ("full", "starter"):
        c = log.get(key)
        if c and not c.get("stopped") and _num(c.get("entry")) is not None and _num(c.get("sl")) is not None:
            t, stage = c, key.upper()
            break
    if t is None:
        return plan
    entry, sl = _num(t["entry"]), _num(t["sl"])
    if last <= sl or entry <= sl:
        return plan
    per_r = entry - sl
    best = max(x_ for x_ in (_num(t.get("maxSeen")), last, entry) if x_ is not None)
    one_r = best >= entry + per_r
    e21, e63 = _num(x.get("ema21")), _num(x.get("ema63"))
    tsl_s = _r2(max(entry, e21) if e21 is not None else entry) if one_r else sl
    tsl_p = _r2(max(entry, e63) if e63 is not None else entry) if one_r else sl
    try:
        on = date.fromisoformat(str(t.get("date"))[:10]).strftime("%d %b")
    except ValueError:
        on = str(t.get("date"))
    kind = {"ENTRY_EARLY": "early", "ENTRY_PULLBACK": "pullback", "ENTRY_BREAKOUT": "breakout"}.get(t.get("signal"), "")
    where = ("above the entry" if last >= entry else f"below the entry ({_pct(last, entry):+.1f}%) but above the stop")
    why = (f"{'Starter (1/3) ' if stage == 'STARTER' else ''}{kind + ' ' if kind else ''}entry triggered on {on} above "
           f"{entry:,.2f}; now {where}. Hold while the close stays above "
           + (f"the trail {tsl_s:,.2f} (+1R reached)." if one_r else f"the stop {sl:,.2f}; +1R at {entry + per_r:,.2f}."))
    if stage == "STARTER" and (concall or {}).get("status") == "DONE":
        why += " Concall done: the rest can be added on the next entry signal."
    elif stage == "STARTER":
        why += " Add the rest only if the concall confirms."
    held = dict(plan)
    held.update({"signal": "ENTRY_TRIGGERED", "why": why, "entry": _r2(entry), "sl": _r2(sl),
                 "riskPct": _r2(_pct(entry, sl)), "tslSwing": tsl_s, "tslPosition": tsl_p,
                 "rNow": _r2((last - entry) / per_r), "distancePct": _r2(_pct(entry, last)),
                 "stage": stage, "sizeFraction": STARTER_FRACTION if stage == "STARTER" else 1.0,
                 "triggeredOn": t.get("date"), "triggeredBy": t.get("signal"), "oneRHit": one_r})
    return held


def entry_timing_scorecard(logs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for key, label in (("starter", "Entered on the result (before concall)"), ("full", "Entered after the concall / no call")):
        trades = [lg[key] for lg in logs if lg and lg.get(key) and _num(lg[key].get("returnPct")) is not None
                  and not lg[key].get("dataMismatch")]
        rets = [float(t["returnPct"]) for t in trades]
        rows.append({"group": label, "n": len(rets),
                     "avg": _r2(sum(rets) / len(rets)) if rets else None,
                     "median": _r2(median(rets)) if rets else None,
                     "winRate": _r2(sum(r > 0 for r in rets) / len(rets) * 100) if rets else None,
                     "stopped": sum(bool(t.get("stopped")) for t in trades)})
    return rows


# ---------------------------------------------------------------------------
# Corporate actions (2.5.4): exchange price history is NOT split/bonus
# adjusted. CORDELIA's 1:10 split looked like a -90% crash (fake 52-week
# distance, broken EMAs and returns).
# ---------------------------------------------------------------------------

_SPLIT_FACTORS = (1 / 2, 1 / 3, 2 / 3, 1 / 4, 3 / 4, 1 / 5, 2 / 5, 1 / 10, 1 / 20, 1 / 25, 1 / 50, 1 / 100, 4 / 5, 3 / 5)


# 2.9.155: share consolidation (reverse split): CCAVENUE 10:1 on 19 Oct 2026, 13.83 -> open 135.65, close 130.05.
_CONSOLIDATION_FACTORS = (5, 10, 20, 25, 50, 100)


def consolidation_factor(prev, close, open_=None, low=None):
    """5, 10, 20 ... when a session's price sits on a consolidation ratio of the previous close, else None. The close
    or the open must be within 6% of the ratio (the first session can move up to its band on the new base) and the
    whole session must trade at least 3x the old close. No ordinary move does that; a relisting at some other
    multiple (MELSTAR 81x) is not adjusted."""
    num = lambda v: float(v) if v is not None and v == v and float(v) > 0 else None
    prev, close, open_, low = num(prev), num(close), num(open_), num(low)
    if not prev or not close or close < prev * 3 or (low is not None and low < prev * 3):
        return None
    for price in (close, open_):
        if price:
            best = min(_CONSOLIDATION_FACTORS, key=lambda k: abs(price / prev / k - 1))
            if abs(price / prev / best - 1) <= 0.06:
                return best
    return None


def adjust_corporate_actions(frame):
    """Detect overnight price steps that match a split/bonus ratio and divide
    all earlier prices by it (volumes multiplied). A step counts only when the
    close drops by >=35% to within 6% of a standard ratio AND the whole new
    session trades below the old close (gap, not an intraday collapse).
    2.9.155: a share consolidation is the mirror (consolidation_factor)."""
    if frame is None or getattr(frame, "empty", True) or len(frame) < 2:
        return frame
    f = frame.sort_values("Date").reset_index(drop=True).copy()
    closes = f["Close"].astype(float).tolist()
    highs = f["High"].tolist() if "High" in f else [None] * len(f)
    opens = f["Open"].tolist() if "Open" in f else [None] * len(f)
    lows = f["Low"].tolist() if "Low" in f else [None] * len(f)
    factor_after = [1.0] * len(f)
    events = []
    for i in range(1, len(f)):
        prev, cur = closes[i - 1], closes[i]
        if not prev or not cur or prev <= 0:
            continue
        r = cur / prev
        if r > 0.65:
            up = consolidation_factor(prev, cur, opens[i], lows[i])
            if up:
                events.append((i, float(up)))
            continue
        hi = highs[i]
        if hi is not None and hi == hi and float(hi) > prev * 0.8:
            continue
        best = min(_SPLIT_FACTORS, key=lambda k: abs(r / k - 1))
        if abs(r / best - 1) <= 0.06:
            events.append((i, best))
            continue
        # 2.9.43: the first session after a split can move up to its 20% band
        # on the new base, so the close misses the ratio (GNRL 10:1 on 5 Nov:
        # 106.16 -> open 10.99, close 12.20). The open still sits on it.
        op = opens[i]
        if op is not None and op == op and float(op) > 0:
            ro = float(op) / prev
            best = min(_SPLIT_FACTORS, key=lambda k: abs(ro / k - 1))
            if ro <= 0.65 and abs(ro / best - 1) <= 0.06:
                events.append((i, best))
    if not events:
        return f
    mult = [1.0] * len(f)
    for i, k in events:
        for j in range(i):
            mult[j] *= k
    for col in ("Open", "High", "Low", "Close"):
        if col in f:
            f[col] = [None if v is None or v != v else v * m for v, m in zip(f[col].tolist(), mult)]
    if "Volume" in f:
        f["Volume"] = [None if v is None or v != v else v / m for v, m in zip(f["Volume"].tolist(), mult)]
    f.attrs["corporateActions"] = [{"index": i, "factor": round(k, 4), "date": str(f["Date"].iloc[i])[:10]} for i, k in events]
    return f


# ---------------------------------------------------------------------------
# One sector taxonomy (2.5.4): NSE's ~22 "Sector" groups. Exchange, legacy
# BSE industry and Yahoo labels were mixed ("Finance" vs "Financial
# Services", "Computers - Software" vs "Information Technology").
# ---------------------------------------------------------------------------

NSE_SECTORS = (
    "Automobile and Auto Components", "Capital Goods", "Chemicals", "Construction", "Construction Materials",
    "Consumer Durables", "Consumer Services", "Diversified", "Fast Moving Consumer Goods", "Financial Services",
    "Forest Materials", "Healthcare", "Information Technology", "Media, Entertainment & Publication",
    "Metals & Mining", "Oil, Gas & Consumable Fuels", "Power", "Realty", "Services", "Telecommunication",
    "Textiles", "Utilities",
)
_SECTOR_RULES = (
    # (keywords, sector) - first match wins; order matters
    (("telecom",), "Telecommunication"),
    (("industrial gas",), "Chemicals"),
    (("bank", "financ", "nbfc", "insurance", "capital market", "asset management", "stockbrok", "fintech",
      "investment", "broking", "credit", "lending", "wealth", "exchange", "depositor"), "Financial Services"),
    (("software", "computers", "it -", "it services", "information technology", "technology", "it enabled",
      "data processing"), "Information Technology"),
    (("pharma", "health", "hospital", "medical", "diagnost", "drug", "biotech"), "Healthcare"),
    (("tyre", "auto", "2 and 3 wheel", "4 wheel", "tractor", "commercial vehicle"), "Automobile and Auto Components"),
    (("cement", "construction material", "ceramic", "granite", "sanitary", "glass"), "Construction Materials"),
    (("real estate", "realty", "residential", "commercial projects"), "Realty"),
    (("construction", "infrastructure", "civil", "engineering & construction", "epc"), "Construction"),
    (("refiner", "oil", "gas", "lubricant", "coal", "petroleum", "energy"), "Oil, Gas & Consumable Fuels"),
    (("power", "electric utilit", "solar", "renewable"), "Power"),
    (("utilit", "water supply"), "Utilities"),
    (("steel", "metal", "alumin", "copper", "zinc", "mining", "ferrous", "iron", "ferro alloy"), "Metals & Mining"),
    (("paint", "durable", "airconditioner", "air conditioner", "gems", "jewel", "watch", "household appliance",
      "electronics - consumer", "consumer electronics", "luxury", "footwear", "furniture", "plywood"), "Consumer Durables"),
    (("fertili", "pesticide", "agrochem", "chemical", "plastic", "petrochem", "industrial gas", "dyes", "pigment",
      "basic materials", "specialty"), "Chemicals"),
    (("brew", "distill", "beverage", "food", "tea", "coffee", "sugar", "personal care", "personal product",
      "fmcg", "fast moving", "consumer defensive", "tobacco", "cigarette", "dairy", "edible oil", "household product",
      "agricultur", "packaged"), "Fast Moving Consumer Goods"),
    (("textile", "apparel", "yarn", "garment", "fabric", "cotton", "spinning"), "Textiles"),
    (("media", "entertainment", "printing", "publishing", "broadcast", "film", "advertis"), "Media, Entertainment & Publication"),
    (("hotel", "leisure", "retail", "tour", "travel", "education", "amusement", "restaurant", "consumer services",
      "e-commerce", "consumer cyclical", "recreation"), "Consumer Services"),
    (("electrical", "cable", "diesel engine", "compressor", "pump", "electrode", "industrial product",
      "industrial manufactur", "capital goods", "engineering", "ship build", "electronics - industrial",
      "defence", "aerospace", "machinery", "bearing", "industrials", "heavy electrical", "castings", "forgings"), "Capital Goods"),
    (("shipping", "logistic", "trading", "commercial service", "distributor", "transport", "rental", "airline",
      "aviation", "ports", "port &", "port services", "courier", "services"), "Services"),
    (("paper", "forest", "wood", "timber"), "Forest Materials"),
    (("diversified",), "Diversified"),
)


def canonical_sector(*labels) -> str | None:
    """Map exchange / legacy BSE / Yahoo labels to one NSE sector name."""
    for label in labels:
        v = str(label or "").strip()
        if not v or v in {"—", "-", "NA", "Miscellaneous", "Others"}:
            continue
        for s in NSE_SECTORS:
            if v.lower() == s.lower():
                return s
        low = v.lower()
        for keys, sector in _SECTOR_RULES:
            if any(_re.search(r"(?<![a-z])" + _re.escape(k), low) for k in keys):
                return sector
    return None


# ---------------------------------------------------------------------------
# Self-audit (2.6.1): the engine checks its own published output every run, so
# problems show up on the Data health tab (and logs/self_audit.json) instead
# of being found later on a screenshot.
# ---------------------------------------------------------------------------

AUDIT_MIN_MCAP_CR = 1000.0      # 2.9.111: the screener's market-cap rule (MIN_MCAP_CR in the engine)
AUDIT_MIN_TURNOVER_CR = 5.0     # 2.9.111: with no market cap known, a possible trade trades Rs 5 Cr+ a day


def self_audit(items: list[dict[str, Any]], regime: dict[str, Any], health: dict[str, Any], today: date) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, bad: list[str], *, fail: bool = False, note: str = "", warn_if_any: bool = True):
        status = "OK" if not bad else ("FAIL" if fail else ("WARN" if warn_if_any else "OK"))
        checks.append({"check": name, "status": status, "count": len(bad), "examples": bad[:8], "note": note})

    def d(v):
        try:
            return date.fromisoformat(str(v)[:10])
        except Exception:
            return None

    ic = health.get("installCheck") or {}
    add("All files from the same release", [] if ic.get("ok", True) else [f"pead_plus {ic.get('pead_plus')} vs engine {ic.get('engine')}"], fail=True)
    # 2.9.83: an incompatible install (nse 1.1.0) broke every NSE call for a day.
    nl = ic.get("nseLibrary") or {}
    add("NSE library installed with the methods the engine uses",
        [] if nl.get("ok", True) else [f"nse {nl.get('version')} lacks {', '.join(nl.get('missing') or [])}"],
        fail=True, note="Check the pip pins in scan.yml (nse / httpx).")
    # 2.9.4: a run that ran out of time or lost a source still publishes; say so.
    rg = health.get("runGuard") or {}
    guard_bad = ([f"stopped after {rg.get('budgetMin')} min"] if rg.get("budgetHit") else []) + \
        [f"{h} switched off ({why})" for h, why in (rg.get("sourcesDown") or {}).items()]
    add("Last run finished in time with every source answering", guard_bad,
        note="Data already stored is kept; skipped companies are refreshed next hour.")
    ef = health.get("eodFile") or {}                                  # 2.9.161: a cut-off file passed as a full one
    add("End-of-day file complete", [] if ef.get("ok", True) else [f"{ef.get('date')}: {ef.get('nse')} stocks, usually {ef.get('typical')}"],
        fail=True, note="Asked for again every run until the full file replaces it.")
    loss_states = {"TURNAROUND", "DETERIORATION", "LOSS_NARROWING", "LOSS_WIDENING", "LOSS_FLAT"}
    loss_pct = [it.get("symbol") for it in items
                if (it.get("patYoY") is not None and it.get("patYoYStatus") in loss_states)
                or ((((it.get("plus") or {}).get("margins") or {}).get("patQoQ") is not None)
                    and (((it.get("plus") or {}).get("margins") or {}).get("patQoQStatus") in loss_states))]
    add("No profit % shown across a loss", loss_pct, fail=True)
    as_of = d(regime.get("asOf"))
    add("Market index data is current", [] if as_of and (today - as_of).days <= 4 else [str(regime.get("asOf"))], fail=True)

    seen: dict[tuple, list[str]] = {}
    for it in items:
        key = (it.get("symbol"), _re.sub(r"[^a-z0-9]", "", str(it.get("name") or "").lower().replace("limited", "").replace("ltd", "")))
        seen.setdefault(key, []).append(it.get("eventId"))
    add("Each company listed once", [k[0] for k, v in seen.items() if len(v) > 1], fail=True)

    future_reaction = [it["symbol"] for it in items if not it.get("resultsReleased")
                       and (it.get("priceContext") or {}).get("resultDayPct") is not None]
    add("No reaction data before a result", future_reaction, fail=True)

    def not_trading(it):
        last = d((((it.get("plus") or {}).get("price") or {}).get("last_session")))
        return last is not None and (today - last).days > 20
    idle = [it["symbol"] for it in items if it.get("resultsReleased") and not_trading(it)]
    checks.append({"check": "Declared results of stocks that are not trading", "status": "OK", "count": len(idle),
                   "examples": idle[:8], "note": "No trades in 20+ days: no reaction or entry is possible."})
    declared = [it for it in items if it.get("resultsReleased") and not not_trading(it)]
    no_fin_old, no_fin_new, no_yoy, half, suspect = [], [], [], [], []
    for it in declared:
        rd = d(it.get("resultDate"))
        age = (today - rd).days if rd else 0
        fs = it.get("fundamentalSnapshot") or {}
        if fs.get("revenueCr") is None:
            if it.get("halfYearOnly"):
                half.append(it["symbol"])
                continue
            if set(it.get("financialIssues") or []) & {"UNIT_SUSPECT", "EXTREME_REVENUE_YOY", "NEGATIVE_REVENUE", "PERIOD_MISMATCH",
                                                        "QUARTER_EQUALS_YTD"}:
                suspect.append(it["symbol"])   # 2.9.6: read, then withheld on purpose
                continue
            (no_fin_old if age >= 2 else no_fin_new).append(it["symbol"])
        elif it.get("revenueYoY") is None and it.get("patYoYStatus") is None:
            no_yoy.append(it["symbol"])
    # 2.9.11: red only for stocks that could be trade candidates; unpriced or
    # illiquid scrips (TYPHOON: BSE XT group, no price history) are a warning.
    def candidate(sym):
        it = by_sym.get(sym) or {}
        pl = it.get("plus") or {}
        if not (bool(pl.get("price")) and (pl.get("liquidity") or {}).get("pass") is not False):
            return False
        # 2.9.111: under the Rs 1,000 Cr rule, or no market cap at all and under Rs 5 Cr a day (BSE-only micro-caps:
        # VEERHEALTH, TITANBIO, MOBAVENUE, ASGARD, for which BSE posts no quarter table), it cannot become a trade.
        mc, to = _num(it.get("marketCapCr")), _num(it.get("avgTurnover20dCr"))
        if mc is not None and mc < AUDIT_MIN_MCAP_CR:
            return False
        return not (mc is None and (to is None or to < AUDIT_MIN_TURNOVER_CR))
    by_sym = {it.get("symbol"): it for it in declared}
    minor_fin = [x for x in no_fin_old if not candidate(x)]
    no_fin_old = [x for x in no_fin_old if candidate(x)]
    add("Declared results have revenue/profit (filed 2+ days ago)", no_fin_old, fail=True,
        note="Exchange filing not parsed; check the NSE_XBRL / BSE_RESULTS_SNAPSHOT fetch errors.")
    add("Illiquid or unpriced results not parsed (2+ days)", minor_fin,
        note="Not trade candidates (no price history, below the liquidity test, under Rs 1,000 Cr, or no market cap "
             "and under Rs 5 Cr a day); filled in when the exchange posts the table.")
    add("Declared results have revenue/profit (filed in last 2 days)", no_fin_new,
        note="Normal for a few hours after filing; the engine re-checks every run.")
    add("Declared results withheld as suspect figures", suspect,
        note="Read from the filing but held back (looks like a unit error or an impossible jump); check the filing.")
    checks.append({"check": "Declared results with only half-year figures", "status": "OK", "count": len(half),
                   "examples": half[:8], "note": "The filing has no quarter-only numbers; nothing to parse."})
    add("Declared results have year-on-year figures", no_yoy,
        note="Shown as quarter-on-quarter until the year-ago figures are found.")

    overdue = []
    for it in declared:
        rs = d(it.get("reactionSession"))
        if rs and rs < today and (it.get("priceContext") or {}).get("resultDayPct") is None:
            overdue.append(it["symbol"])
    add("Stop below entry on every published plan",
        [it.get("symbol") for it in items if _num(it.get("entry")) is not None and _num(it.get("sl")) is not None
         and _num(it["sl"]) >= _num(it["entry"])], fail=True)
    add("Reaction measured once the session has closed", [x for x in overdue if candidate(x)], fail=True)
    add("Reaction not measurable (no price history or illiquid)", [x for x in overdue if not candidate(x)],
        note="No usable prices for the reaction session; not a trade candidate.")

    no_price = [it["symbol"] for it in items if not (it.get("plus") or {}).get("price")]
    add("Every company has price history", no_price, note="Filled in rotation, new companies first.")
    stale = []
    for it in items:
        rd = d(it.get("resultDate"))
        last = d(((it.get("plus") or {}).get("price") or {}).get("last_session"))
        if rd and 0 <= (rd - today).days <= 7 and last and (today - last).days > 4:
            stale.append(it["symbol"])
    add("Prices fresh for companies reporting within 7 days", stale)
    # 2.9.39: a live plan judged on an old close is not a live plan. 163 of 196
    # on 3 Nov (JSWSTEEL "in trade" on its 28 Oct close, CARERATING graded A on
    # 30 Oct). More than 2 weekdays behind: today's close can still be pending.
    def weekdays_behind(last):
        n, cur = 0, last
        while cur < today:
            cur += _td(days=1)
            n += 1 if cur.weekday() < 5 else 0
        return n
    old_live = []
    for it in declared:
        pl = it.get("plus") or {}
        last = d((pl.get("price") or {}).get("last_session"))
        if (str((pl.get("plan") or {}).get("signal") or it.get("entrySignal") or "") in LIVE_PLAN_SIGNALS
                and (pl.get("liquidity") or {}).get("pass") is not False and last and weekdays_behind(last) > 2):
            old_live.append(it["symbol"])
    add("Live plans priced on a recent close", old_live,
        note="Updated in rotation; the card and Radar row show the close's date. Read it before acting on a trigger.")
    # 2.9.40: a tradable company whose date has passed with no filing read
    # (HDFCBANK sat 18 days as "awaiting result"; no check saw it).
    overdue = [it for it in items if not it.get("resultsReleased") and d(it.get("resultDate"))
               and (today - d(it.get("resultDate"))).days > 2
               and ((it.get("plus") or {}).get("liquidity") or {}).get("pass") is not False]
    overdue.sort(key=lambda it: -(it.get("marketCapCr") or 0))
    add("Result date passed, no filing read (2+ days)", [it["symbol"] for it in overdue],
        note="Shown as awaiting result. The company's NSE listing is re-read every few hours; a postponed meeting stays here until a new date is filed.")
    no_sector = [it["symbol"] for it in items if not (it.get("plus") or {}).get("sectorKey")]
    share = len(no_sector) / max(1, len(items))
    checks.append({"check": "Sector known", "status": "OK" if share <= 0.10 else "WARN", "count": len(no_sector),
                   "examples": no_sector[:8], "note": f"{(1 - share) * 100:.0f}% known; exchange data is fetched in rotation."})

    odd = [it["symbol"] for it in items if (_num((it.get("priceContext") or {}).get("resultDayPct")) or 0) and abs(_num(it["priceContext"]["resultDayPct"])) > 40]
    odd += [it["symbol"] for it in declared if (_num(it.get("revenueYoY")) or 0) > 1000]
    # 2.9.23: an operating margin outside +/-100% (AURUM 8150%, DLF 193%) is a unit
    # or other-income artefact; it must be hidden (n/m), never ranked.
    odd += [it["symbol"] for it in items if any(abs(_num(((it.get("plus") or {}).get("margins") or {}).get(k)) or 0) > MARGIN_LIMIT_PCT
                                                for k in ("opm", "opmTtm"))]
    add("No implausible values (>40% reaction, >1000% revenue growth, margin beyond 100%)", odd, note="Usually a split or a unit error in the filing.")

    status = "FAIL" if any(c["status"] == "FAIL" for c in checks) else ("WARN" if any(c["status"] == "WARN" for c in checks) else "OK")
    return {"status": status, "checkedOn": today.isoformat(), "checks": checks}



MARGIN_LIMIT_PCT = 100.0


def plausible_margin(value: Any) -> tuple[float | None, str | None]:
    """2.9.23: (margin, note). Beyond +/-100% the figure is not meaningful
    (other income, unit or denominator mismatch): returns (None, 'n/m ...')."""
    v = _num(value)
    if v is None:
        return None, None
    if abs(v) > MARGIN_LIMIT_PCT:
        return None, f"n/m (exchange figure {v:,.1f}%: other income or a unit mismatch)"
    return v, None


# ---------------------------------------------------------------------------
# Engine 2.7.0: earnings acceleration, relative strength, live entry status
# ---------------------------------------------------------------------------

ACCEL_PP = 5.0   # percentage-point change in YoY growth that counts as speeding up / slowing down


def earnings_acceleration(rev_yoy: Any, pat_yoy: Any, prev_rev_yoy: Any, prev_pat_yoy: Any,
                          pat_trend: Any = None) -> dict[str, Any]:
    """Is YoY growth faster this quarter than last quarter? Uses revenue and
    profit growth; profit counts only when both quarters have an ordinary YoY
    (no turnaround / loss quarters)."""
    r, p, pr, pp = _num(rev_yoy), _num(pat_yoy), _num(prev_rev_yoy), _num(prev_pat_yoy)
    rd = _r2(r - pr) if r is not None and pr is not None else None
    pdl = _r2(p - pp) if p is not None and pp is not None and str(pat_trend or "").upper() != "TURNAROUND" else None
    deltas = [d for d in (rd, pdl) if d is not None]
    if not deltas:
        return {"label": None, "revenueDeltaPp": rd, "profitDeltaPp": pdl, "prevRevenueYoY": pr, "prevProfitYoY": pp}
    growing = (r is None or r > 0) and (p is None or p > 0)
    if all(d >= ACCEL_PP for d in deltas) and growing:
        label = "ACCELERATING"
    elif all(d <= -ACCEL_PP for d in deltas):
        label = "DECELERATING"
    else:
        label = "STEADY"
    return {"label": label, "revenueDeltaPp": rd, "profitDeltaPp": pdl, "prevRevenueYoY": pr, "prevProfitYoY": pp}


def relative_strength(stock_return_pct: Any, start: Any, end: Any, dates: list[str] | None,
                      closes: list[float] | None) -> dict[str, Any]:
    """Stock return since the result vs NIFTY 500 over the same sessions
    (close before the result -> latest close)."""
    sr = _num(stock_return_pct)
    if sr is None or not start or not end or not dates or not closes:
        return {"indexReturnPct": None, "relativePct": None}
    idx = {d: c for d, c in zip(dates, closes)}
    s0 = max((d for d in idx if d <= str(start)), default=None)
    s1 = max((d for d in idx if d <= str(end)), default=None)
    if not s0 or not s1 or s1 < s0:
        return {"indexReturnPct": None, "relativePct": None}
    ir = _pct(idx[s1], idx[s0])
    return {"indexReturnPct": _r2(ir), "relativePct": _r2(sr - ir) if ir is not None else None, "indexAsOf": s1}


NEAR_ENTRY_PCT = 2.0


def live_quote_current(live_at: Any, last_session: str | None, now: Any) -> bool:
    """2.9.13: an intraday quote is the latest price only until the day's close
    is stored. It must be from today (IST); after 15:45 IST, a stored session
    on or after the quote's day supersedes it (HCLTECH 14 Oct: a 15:19 quote
    1,327.80 was shown at 20:21 next to the 1,327.00 close)."""
    if not live_at or now is None:
        return False
    try:
        at = live_at if isinstance(live_at, _dt) else _dt.fromisoformat(str(live_at).replace("Z", "+00:00"))
        if at.tzinfo is not None and now.tzinfo is not None:
            at = at.astimezone(now.tzinfo)
    except (TypeError, ValueError):
        return False
    qd = at.date()
    if qd != now.date():
        return False
    closed = (now.hour, now.minute) >= (15, 45)
    return not (closed and last_session and str(last_session)[:10] >= qd.isoformat())


def live_entry_status(plan: dict[str, Any] | None, live: dict[str, Any] | None) -> dict[str, Any] | None:
    """Intraday price against the plan's entry trigger (for the 3 pm alert)."""
    if not live or _num(live.get("price")) is None:
        return None
    price = _num(live["price"])
    entry = _num((plan or {}).get("entry"))
    out = {"price": _r2(price), "at": live.get("at"), "entry": _r2(entry), "distancePct": None, "state": None}
    if entry:
        dist = (price - entry) / entry * 100
        out["distancePct"] = _r2(dist)
        out["state"] = "ABOVE_TRIGGER" if dist >= 0 else ("NEAR_TRIGGER" if dist >= -NEAR_ENTRY_PCT else "BELOW_TRIGGER")
    return out


# ---------------------------------------------------------------------------
# Engine 2.8.0: peers ("who moved, who lags") and the top-down checklist
# (market -> sector -> peers -> trend -> momentum -> valuation).
# ---------------------------------------------------------------------------

MIN_PEERS = 4


def _liquid_peer(m: dict[str, Any]) -> bool:
    """2.9.3 (owner's decision): a peer that fails the liquidity test (₹1 Cr/day,
    ₹20) is not evidence of how the sector's results are received."""
    return ((m.get("plus") or {}).get("liquidity") or {}).get("pass") is not False


def peer_context(items: list[dict[str, Any]], regime: dict[str, Any] | None) -> None:
    """Adds plus.peers and plus.topDown to every item (in place). Uses only
    published fields: sector, 3-month return, reactions of peers that already
    reported, EMAs, relative strength and valuation."""
    by_sector: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        key = (it.get("plus") or {}).get("sectorKey")
        if key:
            by_sector.setdefault(key, []).append(it)

    def ret63(it):
        return _num(((it.get("plus") or {}).get("price") or {}).get("ret_63d_pct"))

    for key, members in by_sector.items():
        ranked = sorted([m for m in members if ret63(m) is not None], key=ret63, reverse=True)
        med = median([ret63(m) for m in ranked]) if ranked else None
        reported = [m for m in members if m.get("resultsReleased") and _liquid_peer(m)
                    and _num((m.get("priceContext") or {}).get("resultDayPct")) is not None]
        reported.sort(key=lambda m: str(m.get("resultDate") or ""), reverse=True)
        for it in members:
            plus = it.setdefault("plus", {})
            r = ret63(it)
            role, rank = None, None
            if r is not None and len(ranked) >= MIN_PEERS:
                rank = next(i for i, m in enumerate(ranked) if m is it) + 1
                third = len(ranked) / 3
                role = "LEADER" if rank <= third else ("LAGGARD" if rank > len(ranked) - third else "MIDDLE")
            others = [m for m in reported if m is not it]
            reactions = [_num(m["priceContext"]["resultDayPct"]) for m in others]
            plus["peerFundamentals"] = peer_fundamentals(it, members)
            plus["peers"] = {
                "sector": key, "count": len(ranked), "rank": rank, "role": role,
                "ret63": _r2(r), "sectorMedian63": _r2(med),
                "leaders": [{"symbol": m.get("symbol"), "ret63": _r2(ret63(m))} for m in ranked[:3] if m is not it],
                "laggards": [{"symbol": m.get("symbol"), "ret63": _r2(ret63(m))} for m in ranked[-3:][::-1] if m is not it],
                "reported": [{"symbol": m.get("symbol"), "reaction": _r2(_num(m["priceContext"]["resultDayPct"])),
                              "date": m.get("resultDate"), "strength": (m.get("plus") or {}).get("strength")} for m in others[:4]],
                "reportedCount": len(others),
                "reportedAvgReaction": _r2(sum(reactions) / len(reactions)) if reactions else None,
            }
    for it in items:
        it.setdefault("plus", {})["topDown"] = top_down(it, regime)


def top_down(it: dict[str, Any], regime: dict[str, Any] | None) -> dict[str, Any]:
    plus = it.get("plus") or {}
    px = plus.get("price") or {}
    checks = []

    def add(key, label, status, note):
        checks.append({"key": key, "label": label, "status": status, "note": note})

    lab = (regime or {}).get("label")
    extra = []
    br = ((regime or {}).get("breadth") or {}).get("above63Pct")
    if br is not None:
        extra.append(f"{br:.0f}% of tracked stocks above their 63-day average")
    fl = (regime or {}).get("flows") or {}
    if fl.get("fiiStreak"):
        extra.append(f"FIIs net {'buyers' if fl['fiiStreak'] > 0 else 'sellers'} {abs(fl['fiiStreak'])} day(s) running")
    add("market", "Market", {"RISK-ON": "ok", "MIXED": "warn", "RISK-OFF": "bad"}.get(lab, "na"),
        {"RISK-ON": "NIFTY 500 above its 50 & 200 DMA", "MIXED": "NIFTY 500 between its 50 & 200 DMA",
         "RISK-OFF": "NIFTY 500 below its 50 & 200 DMA"}.get(lab, "Index data pending") + ("; " + "; ".join(extra) if extra else ""))
    tail = (plus.get("sector") or {}).get("tailwind")
    add("sector", "Sector", {"STRONG": "ok", "POSITIVE": "ok", "NEUTRAL": "warn", "WEAK": "bad"}.get(tail, "na"),
        f"Sector tailwind {tail.lower()}" if tail else "Sector not known yet")
    pe = plus.get("peers") or {}
    role, avg = pe.get("role"), _num(pe.get("reportedAvgReaction"))
    if role is None:
        add("peers", "Peers", "na", "Not enough tracked peers")
    elif avg is not None and avg < 0:
        add("peers", "Peers", "bad", f"Peers that reported fell {avg:+.1f}% on average")
    elif role == "LAGGARD":
        add("peers", "Peers", "ok", f"Laggard ({pe.get('rank')} of {pe.get('count')}): room to catch up")
    elif role == "LEADER":
        add("peers", "Peers", "warn", f"Leader ({pe.get('rank')} of {pe.get('count')}): already moved")
    else:
        add("peers", "Peers", "ok" if avg is not None and avg > 0 else "warn",
            f"Middle of the pack ({pe.get('rank')} of {pe.get('count')})")
    last = _num((it.get("priceContext") or {}).get("lastClose"))
    e21, e63 = _num(px.get("ema21")), _num(px.get("ema63"))
    if last is None or e21 is None or e63 is None:
        add("trend", "Trend", "na", "Price history pending")
    elif last > e21 > e63:
        add("trend", "Trend", "ok", "Uptrend: price above 21 and 63 EMA")
    elif last < e21 < e63:
        add("trend", "Trend", "bad", "Downtrend: price below 21 and 63 EMA")
    else:
        add("trend", "Trend", "warn", "Sideways: price between its averages")
    rs = _num((plus.get("relativeStrength") or {}).get("relativePct"))
    r21 = _num(px.get("ret_21d_pct"))
    if rs is not None:
        add("momentum", "Momentum", "ok" if rs > 0 else "bad", f"{rs:+.1f}% vs NIFTY 500 since the result")
    elif r21 is not None:
        add("momentum", "Momentum", "ok" if r21 > 0 else ("bad" if r21 < -5 else "warn"), f"{r21:+.1f}% over 1 month")
    else:
        add("momentum", "Momentum", "na", "Price history pending")
    v = plus.get("valuation") or {}
    vl = v.get("label")
    add("valuation", "Valuation", {"ATTRACTIVE": "ok", "FAIR": "ok", "EXPENSIVE": "bad", "LOSS-MAKING": "bad"}.get(vl, "na"),
        {"ATTRACTIVE": "Cheap vs sector / growth", "FAIR": "Reasonable vs sector",
         "EXPENSIVE": "Expensive vs sector", "LOSS-MAKING": "Loss-making"}.get(vl, "P/E not available"))
    ok = sum(c["status"] == "ok" for c in checks)
    known = sum(c["status"] != "na" for c in checks)
    return {"checks": checks, "passed": ok, "known": known}



# ---------------------------------------------------------------------------
# Engine 2.9.0: market internals (breadth, FII/DII) and peer fundamentals
# ---------------------------------------------------------------------------

def market_internals(items: list[dict[str, Any]], internals: dict[str, Any] | None, today: date) -> dict[str, Any]:
    """Breadth from the tracked universe (share of stocks above their 21 / 63
    day EMA), NIFTY 500 advances/declines today, and FII/DII cash flows."""
    above21 = above63 = n = 0
    for it in items:
        px = (it.get("plus") or {}).get("price") or {}
        last = _num((it.get("priceContext") or {}).get("lastClose"))
        e21, e63 = _num(px.get("ema21")), _num(px.get("ema63"))
        if last is None or e21 is None or e63 is None:
            continue
        try:   # 2.9.6: untraded scrips (last session months ago) are not market breadth
            if (today - date.fromisoformat(str(px.get("last_session"))[:10])).days > 20:
                continue
        except ValueError:
            pass
        n += 1
        above21 += last > e21
        above63 += last > e63
    out: dict[str, Any] = {"breadth": {"n": n, "above21Pct": _r2(above21 / n * 100) if n else None,
                                       "above63Pct": _r2(above63 / n * 100) if n else None}}
    internals = internals or {}
    ad = internals.get("advanceDecline") or {}
    at = str(ad.get("at") or "")[:10]
    if ad and at and (today - date.fromisoformat(at)).days <= 3:
        tot = (ad.get("advances") or 0) + (ad.get("declines") or 0)
        out["advanceDecline"] = {**ad, "advancePct": _r2(ad["advances"] / tot * 100) if tot else None}
    flows = [f for f in internals.get("flows") or [] if isinstance(f, dict) and f.get("date")]
    flows.sort(key=lambda f: f["date"])
    if flows and (today - date.fromisoformat(flows[-1]["date"])).days <= 5:
        last5 = flows[-5:]
        fii = [_num(f.get("fiiNetCr")) for f in flows if _num(f.get("fiiNetCr")) is not None]
        streak = 0
        if fii:
            sign = 1 if fii[-1] > 0 else -1
            for v in reversed(fii):
                if (v > 0) == (sign > 0) and v != 0:
                    streak += 1
                else:
                    break
            streak *= sign
        out["flows"] = {"date": flows[-1]["date"], "fiiNetCr": flows[-1].get("fiiNetCr"), "diiNetCr": flows[-1].get("diiNetCr"),
                        "fii5dCr": _r2(sum(_num(f.get("fiiNetCr")) or 0 for f in last5)),
                        "dii5dCr": _r2(sum(_num(f.get("diiNetCr")) or 0 for f in last5)),
                        "days": len(last5), "fiiStreak": streak}
    return out


def _rank_block(value: Any, values: list[float], higher_is_better: bool = True) -> dict[str, Any] | None:
    v = _num(value)
    vals = [x for x in values if x is not None]
    if v is None or len(vals) < 3:
        return None
    ordered = sorted(vals, reverse=higher_is_better)
    return {"value": _r2(v), "median": _r2(median(vals)), "rank": ordered.index(v) + 1, "of": len(vals)}


def peer_fundamentals(it: dict[str, Any], members: list[dict[str, Any]]) -> dict[str, Any]:
    """This company's growth, margin and ROE against its sector peers.
    Growth compares companies that have reported THIS quarter; margin (TTM
    operating margin) and ROE compare every peer with exchange data."""
    def g(m, key):
        return _num(m.get(key))
    reported = [m for m in members if m.get("resultsReleased") and (m is it or _liquid_peer(m))]
    def opm(m):
        mg = (m.get("plus") or {}).get("margins") or {}
        return _num(mg.get("opmTtm")) if _num(mg.get("opmTtm")) is not None else _num(mg.get("opm"))
    def roe(m):
        v = (m.get("plus") or {}).get("valuation") or {}
        return None if v.get("tinyBook") else _num(v.get("roe"))
    out = {
        "revenueYoY": _rank_block(g(it, "revenueYoY"), [g(m, "revenueYoY") for m in reported]) if it.get("resultsReleased") else None,
        "patYoY": _rank_block(g(it, "patYoY"), [g(m, "patYoY") for m in reported]) if it.get("resultsReleased") else None,
        "margin": _rank_block(opm(it), [opm(m) for m in members]),
        "roe": _rank_block(roe(it), [roe(m) for m in members]),
    }
    return {k: v for k, v in out.items() if v is not None}


# ---------------------------------------------------------------------------
# 2.9.8: QoQ / YoY / YTD lens and the sector checklist (after @SureshKBN's
# "When to use QoQ, YoY and YTD" and 5-point sector checklist). Display only:
# conviction score and entry rules are unchanged.
# ---------------------------------------------------------------------------
_LOSS_STATES = {"TURNAROUND", "DETERIORATION", "LOSS_NARROWING", "LOSS_WIDENING", "LOSS_FLAT"}


def growth_lens(rev_qoq: Any, rev_yoy: Any, rev_ytd: Any, pat_qoq: Any, pat_yoy: Any, pat_ytd: Any,
                pat_yoy_status: Any = None) -> dict[str, Any] | None:
    """QoQ detects the change, YoY confirms the growth, YTD validates execution.
    Returns the three readings per line plus plain-language notes."""
    rq, ry, rt, pq, py, pt = (_num(v) for v in (rev_qoq, rev_yoy, rev_ytd, pat_qoq, pat_yoy, pat_ytd))
    if all(v is None for v in (rq, ry, rt, pq, py, pt)):
        return None
    notes: list[str] = []
    for name, q, y, t in (("Revenue", rq, ry, rt), ("Profit", pq, py, pt)):
        if y is not None and y > 100 and q is not None and q < 25:
            notes.append(f"{name} {y:+.0f}% vs last year is mostly a low base: only {q:+.1f}% vs last quarter.")
        elif y is not None and t is not None:
            if y >= t + 5:
                notes.append(f"{name} growth is speeding up: this quarter {y:+.1f}% vs {t:+.1f}% for the year so far.")
            elif y <= t - 5:
                notes.append(f"{name} growth is slowing: this quarter {y:+.1f}% vs {t:+.1f}% for the year so far.")
    if rq is not None and pq is not None:
        if rq > 0 and pq > 0:
            notes.append("Improving now: revenue and profit both up on last quarter.")
        elif rq < 0 and pq < 0:
            notes.append("Both revenue and profit fell from last quarter (check if the business is seasonal).")
    if ry is not None and rt is not None and py is not None and pt is not None and min(ry, rt, py, pt) > 0 \
            and abs(ry - rt) < 5 and abs(py - pt) < 5 and py <= 100:
        notes.append("Consistent: this quarter's growth matches the year so far.")
    return {"revenue": {"qoq": rq, "yoy": ry, "ytd": rt}, "profit": {"qoq": pq, "yoy": py, "ytd": pt},
            "profitStatus": pat_yoy_status if pat_yoy_status in _LOSS_STATES else None, "notes": notes[:3]}


def _median(vals: list[float]) -> float | None:
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def sector_checklists(items: list[dict[str, Any]], sectors: dict[str, dict[str, Any]], today: date) -> None:
    """Five questions per sector: demand, investment & orders, earnings, peer
    confirmation, market strength. Uses liquid companies that have reported
    this quarter; with fewer than 3 a question is 'not enough reports yet'.
    Orders/capex have no free source and are left to the reader. Adds
    sectors[name]['checklist'] and, per declared company, plus.execution
    (its own growth against the sector's median)."""
    by: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        key = (it.get("plus") or {}).get("sectorKey")
        if key:
            by.setdefault(key, []).append(it)

    def liquid(it):
        return ((it.get("plus") or {}).get("liquidity") or {}).get("pass") is not False

    def grew(x, status):
        return (x is not None and x > 0) or status == "TURNAROUND"

    for name, members in by.items():
        rep = [it for it in members if it.get("resultsReleased") and liquid(it) and _num(it.get("revenueYoY")) is not None]
        n = len(rep)
        checks: list[dict[str, Any]] = []
        few = f"only {n} liquid {'company has' if n == 1 else 'companies have'} reported"

        # 1 Demand: is revenue growth accelerating across the sector?
        pairs = [(_num(it.get("revenueYoY")), _num(((it.get("plus") or {}).get("growth") or {}).get("prevRevenueYoY")))
                 for it in rep]
        pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
        if len(pairs) >= 3:
            now, before = _median([a for a, _ in pairs]), _median([b for _, b in pairs])
            d = now - before
            st = "ok" if d >= 2 else "bad" if d <= -2 else "warn"
            checks.append({"key": "demand", "label": "Demand", "status": st,
                           "note": f"Median revenue growth {now:+.1f}% vs {before:+.1f}% last quarter ({len(pairs)} companies)."})
        else:
            checks.append({"key": "demand", "label": "Demand", "status": "na", "note": f"Not enough reports yet ({few})."})

        # 2 Investment and orders: no reliable free data.
        checks.append({"key": "orders", "label": "Orders & capex", "status": "na",
                       "note": "No free source for order books or capex; read the results presentations and concalls."})

        # 3 Earnings: revenue, profit and margins improving?
        if n >= 3:
            both = sum(_num(it.get("revenueYoY")) > 0 and grew(_num(it.get("patYoY")), it.get("patYoYStatus")) for it in rep)
            mg = [_num(((it.get("plus") or {}).get("margins") or {}).get("changeBps")) for it in rep]
            mg = [m for m in mg if m is not None]
            share = both / n
            st = "ok" if share >= 0.6 and (not mg or sum(m > 0 for m in mg) >= len(mg) / 2) else "bad" if share <= 0.4 else "warn"
            checks.append({"key": "earnings", "label": "Earnings", "status": st,
                           "note": f"{both} of {n} grew revenue and profit"
                                   + (f"; margins up at {sum(m > 0 for m in mg)} of {len(mg)}." if mg else ".")})
        else:
            checks.append({"key": "earnings", "label": "Earnings", "status": "na", "note": f"Not enough reports yet ({few})."})

        # 4 Peer confirmation: several companies showing the same trend?
        if n >= 3:
            up = sum(_num(it.get("revenueYoY")) > 0 for it in rep)
            st = "ok" if up >= max(3, 2 * n / 3) else "bad" if (n - up) >= max(3, 2 * n / 3) else "warn"
            checks.append({"key": "peers", "label": "Peer confirmation", "status": st,
                           "note": f"{up} of {n} reported higher revenue than last year."})
        else:
            checks.append({"key": "peers", "label": "Peer confirmation", "status": "na", "note": f"Not enough reports yet ({few})."})

        # 5 Market strength: money flowing in and stocks showing relative strength?
        rel = _num((sectors.get(name) or {}).get("relativeToMarket"))
        above = tot = 0
        for it in members:
            px = (it.get("plus") or {}).get("price") or {}
            last, e63 = _num((it.get("priceContext") or {}).get("lastClose")), _num(px.get("ema63"))
            try:
                fresh = (today - date.fromisoformat(str(px.get("last_session"))[:10])).days <= 20
            except ValueError:
                fresh = False
            if last is not None and e63 is not None and fresh:
                tot += 1
                above += last > e63
        if rel is None or tot < 4:
            checks.append({"key": "market", "label": "Market strength", "status": "na", "note": "Too few priced stocks."})
        else:
            share = above / tot * 100
            st = "ok" if rel > 0 and share >= 50 else "bad" if rel < 0 and share < 50 else "warn"
            checks.append({"key": "market", "label": "Market strength", "status": st,
                           "note": f"3-month move {rel:+.1f}% vs market; {share:.0f}% of {tot} stocks above their 63-day average."})

        measured = [c for c in checks if c["status"] != "na"]
        cl = {"score": sum(c["status"] == "ok" for c in measured), "measured": len(measured), "of": 5,
              "reported": n, "checks": checks,
              "medianRevenueYoY": _r2(_median([_num(it.get("revenueYoY")) for it in rep])),
              "medianProfitYoY": _r2(_median([_num(it.get("patYoY")) for it in rep if it.get("patYoYStatus") not in _LOSS_STATES]))}
        if name in sectors:
            sectors[name]["checklist"] = cl

        # Company execution vs the sector (tailwind is not execution).
        for it in members:
            if not it.get("resultsReleased"):
                continue
            ry, py = _num(it.get("revenueYoY")), _num(it.get("patYoY"))
            mr, mp = cl["medianRevenueYoY"], cl["medianProfitYoY"]
            peers = [x for x in rep if x is not it]
            if len(peers) < 2 or (ry is None and py is None):
                ex = {"label": None, "note": "Not enough sector peers have reported to judge execution."}
            else:
                beats = [(ry - mr) if ry is not None and mr is not None else None,
                         (py - mp) if py is not None and mp is not None and it.get("patYoYStatus") not in _LOSS_STATES else None]
                b = [x for x in beats if x is not None]
                lab = "AHEAD" if b and all(x > 0 for x in b) else "BEHIND" if b and all(x < 0 for x in b) else "MIXED"
                bits = []
                if beats[0] is not None:
                    bits.append(f"revenue {ry:+.1f}% vs sector median {mr:+.1f}%")
                if beats[1] is not None:
                    bits.append(f"profit {py:+.1f}% vs {mp:+.1f}%")
                ex = {"label": lab, "note": "; ".join(bits) + "."}
            ex["sectorScore"] = f"{cl['score']}/{cl['measured']}" if cl["measured"] else None
            it.setdefault("plus", {})["execution"] = ex


# ---------------------------------------------------------------------------
# 2.9.12: open positions (My trades tab). Same rules as the trade plan:
# stop = 1% under the result-day low until +1R, then cost, then trail the
# 21 EMA (swing) / 63 EMA (position). A stop never moves down. Close basis.
# ---------------------------------------------------------------------------

FAVOUR_LABELS = {"IN_FAVOUR": "In favour", "NEUTRAL": "Neutral", "OUT_OF_FAVOUR": "Out of favour (fundamentals fine)",
                 "DETERIORATING": "Fundamentals deteriorating", "NOT_ENOUGH": "Not enough data"}


SECTOR_BENCH_MIN = 30   # liquid priced stocks needed to use the market median as the yardstick


def sector_favour(items: list[dict[str, Any]], sectors: dict[str, dict[str, Any]], regime: dict[str, Any] | None,
                  today: date) -> None:
    """2.9.20, after @SureshKBN's "How to know when a sector is out of favour".
    Five price signals per sector (liquid stocks with prices <= 20 days old):
    1 relative weakness (median 1M / 3M move vs NIFTY 500), 2 good results,
    poor reaction (STRONG reporters whose result-day move was <= 0), 3 failed
    breakouts (new 3-month high in the last 20 sessions, now > 5% under the
    peak), 4 participation (52-week highs now vs the 20 sessions before; share
    above the 63-day EMA), 5 valuation compression proxy (median profit growth
    > 10% while the median 3-month move is negative; real P/E history has no
    free source). Fundamentals from the sector checklist (median revenue /
    profit YoY). Status: OUT_OF_FAVOUR (prices weak, fundamentals fine or
    unknown) / DETERIORATING (prices and results weak) when two signals are
    bad, or three are bad/warn including relative strength; IN_FAVOUR when
    relative strength is ok and at most one other warns; else NEUTRAL.
    Adds sectors[name]["favour"] and plus.favour per company. Display only."""
    reg = regime or {}
    idx1, idx3 = _num(reg.get("ret20dPct")), _num(reg.get("ret63dPct"))
    by: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        key = (it.get("plus") or {}).get("sectorKey")
        if key:
            by.setdefault(key, []).append(it)

    def fresh(it):
        px = (it.get("plus") or {}).get("price") or {}
        try:
            return (today - date.fromisoformat(str(px.get("last_session"))[:10])).days <= 20
        except ValueError:
            return False

    def liquid(it):
        return ((it.get("plus") or {}).get("liquidity") or {}).get("pass") is not False

    # 2.9.50 (13 Nov 2026): every sector read "out of favour". Relative strength
    # compared the MEDIAN stock of a sector with the cap-weighted NIFTY 500, which
    # a few heavyweights had lifted +8.3% in a month while the median liquid stock
    # was -3.0%: no sector's median could keep up. The yardstick is now the median
    # liquid stock across all sectors (same universe, same price dates), so about
    # half the sectors lead and half lag. The index is the fallback for small sets.
    _px = lambda it: (it.get("plus") or {}).get("price") or {}
    universe = [it for it in items if liquid(it) and fresh(it)]
    u1 = [v for v in (_num(_px(it).get("ret_21d_pct")) for it in universe) if v is not None]
    u3 = [v for v in (_num(_px(it).get("ret_63d_pct")) for it in universe) if v is not None]
    bench = "the median liquid stock" if len(u1) >= SECTOR_BENCH_MIN else "NIFTY 500"
    if len(u1) >= SECTOR_BENCH_MIN:
        idx1, idx3 = _median(u1), (_median(u3) if len(u3) >= SECTOR_BENCH_MIN else None)

    for name, members in by.items():
        priced = [it for it in members if liquid(it) and fresh(it)]
        px = lambda it: (it.get("plus") or {}).get("price") or {}
        sig: list[dict[str, Any]] = []

        # 1 Relative weakness
        m1 = _median([_num(px(it).get("ret_21d_pct")) for it in priced])
        m3 = _median([_num(px(it).get("ret_63d_pct")) for it in priced])
        if len(priced) >= 4 and m1 is not None and m3 is not None and idx1 is not None:
            r1 = m1 - idx1
            r3 = (m3 - idx3) if idx3 is not None else None
            lag = [x for x in (r1, r3) if x is not None]
            st = "bad" if all(x <= -3 for x in lag) else "warn" if any(x <= -2 for x in lag) else "ok"
            sig.append({"key": "relative", "label": "Relative strength", "status": st,
                        "note": f"Median move 1M {m1:+.1f}% vs {bench} {idx1:+.1f}%"
                                + (f"; 3M {m3:+.1f}% vs {idx3:+.1f}%." if r3 is not None else ".")})
        else:
            sig.append({"key": "relative", "label": "Relative strength", "status": "na", "note": "Too few priced stocks or no index data."})

        # 2 Good results, poor reaction
        strong = [it for it in members if it.get("resultsReleased") and liquid(it)
                  and (it.get("plus") or {}).get("strength") == "STRONG"
                  and _num((it.get("priceContext") or {}).get("resultDayPct")) is not None]
        if len(strong) >= 3:
            weak = [it for it in strong if _num(it["priceContext"]["resultDayPct"]) <= 0]
            sh = len(weak) / len(strong)
            st = "bad" if sh >= 0.5 else "warn" if sh >= 0.34 else "ok"
            sig.append({"key": "reaction", "label": "Reaction to good results", "status": st,
                        "note": f"{len(weak)} of {len(strong)} companies with strong results fell or stayed flat on the result day"
                                + (f" ({', '.join(str(it.get('symbol')) for it in weak[:4])})." if weak else ".")})
        else:
            sig.append({"key": "reaction", "label": "Reaction to good results", "status": "na",
                        "note": f"Only {len(strong)} liquid compan{'y has' if len(strong) == 1 else 'ies have'} strong results with a measured reaction."})

        # 3 Failed breakouts
        bos = [it for it in priced if px(it).get("breakout_recent")]
        if len(bos) >= 3:
            failed = [it for it in bos if px(it).get("breakout_failed")]
            sh = len(failed) / len(bos)
            st = "bad" if sh >= 0.5 else "warn" if sh >= 0.34 else "ok"
            sig.append({"key": "breakouts", "label": "Breakouts holding", "status": st,
                        "note": f"{len(failed)} of {len(bos)} stocks that made a new 3-month high in the last 20 sessions are now more than 5% below their peak."})
        else:
            sig.append({"key": "breakouts", "label": "Breakouts holding", "status": "na",
                        "note": f"Only {len(bos)} new 3-month high{'s' if len(bos) != 1 else ''} in the last 20 sessions."})

        # 4 Participation
        long_hist = [it for it in priced if px(it).get("nh52_recent") is not None]
        above = [it for it in priced if _num(px(it).get("ema63")) is not None
                 and _num((it.get("priceContext") or {}).get("lastClose")) is not None]
        if len(above) >= 4:
            share = sum(_num(it["priceContext"]["lastClose"]) > _num(px(it)["ema63"]) for it in above) / len(above) * 100
            now = sum(bool(px(it).get("nh52_recent")) for it in long_hist)
            before = sum(bool(px(it).get("nh52_prior")) for it in long_hist)
            shrinking = before >= 3 and now < before * 0.5
            st = "bad" if shrinking or share < 30 else "warn" if (before >= 3 and now < before) or share < 50 else "ok"
            sig.append({"key": "participation", "label": "Participation", "status": st,
                        "note": f"{now} at 52-week highs in the last 20 sessions vs {before} in the 20 before; "
                                f"{share:.0f}% of {len(above)} above their 63-day average."})
        else:
            sig.append({"key": "participation", "label": "Participation", "status": "na", "note": "Too few priced stocks."})

        # 5 Valuation compression (proxy)
        cl = (sectors.get(name) or {}).get("checklist") or {}
        mp, mr = _num(cl.get("medianProfitYoY")), _num(cl.get("medianRevenueYoY"))
        reported = cl.get("reported") or 0
        if reported >= 3 and mp is not None and m3 is not None:
            st = "bad" if mp > 10 and m3 <= -8 else "warn" if mp > 10 and m3 < 0 else "ok"
            sig.append({"key": "valuation", "label": "Paying for growth", "status": st,
                        "note": f"Median profit growth {mp:+.1f}% while the median 3-month move is {m3:+.1f}%"
                                + (" (investors paying less for the same growth)." if st != "ok" else ".")
                                + " Rough proxy: no free P/E history."})
        else:
            sig.append({"key": "valuation", "label": "Paying for growth", "status": "na",
                        "note": "Not enough reports yet. Rough proxy only: no free P/E history."})

        # Fundamentals
        if reported >= 3 and mr is not None and mp is not None:
            fund = "weak" if (mr < 0 or mp < 0) else "ok"
            fnote = f"Median revenue {mr:+.1f}%, profit {mp:+.1f}% YoY ({reported} liquid reporters)."
        else:
            fund, fnote = "na", "Results not known yet (fewer than 3 liquid reporters)."

        measured = [x for x in sig if x["status"] != "na"]
        bad = sum(x["status"] == "bad" for x in measured)
        warn = sum(x["status"] == "warn" for x in measured)
        rel_st = sig[0]["status"]
        if len(measured) < 2:
            status = "NOT_ENOUGH"
        elif bad >= 2 or (bad + warn >= 3 and rel_st in ("warn", "bad")):
            # Relative weakness has to agree unless two signals are clearly bad.
            status = "DETERIORATING" if fund == "weak" else "OUT_OF_FAVOUR"
        elif bad == 0 and warn <= 1 and rel_st == "ok":
            status = "IN_FAVOUR" if fund != "weak" else "NEUTRAL"
        else:
            status = "NEUTRAL"
        if status == "OUT_OF_FAVOUR":
            note = ("Prices are losing favour while results still grow: sentiment, not fundamentals; can turn into an opportunity later."
                    if fund == "ok" else "Prices are losing favour; results not known yet.")
        elif status == "DETERIORATING":
            note = "Prices and results are both weakening: higher risk."
        elif status == "IN_FAVOUR":
            note = "No sign of the sector losing favour."
        elif status == "NOT_ENOUGH":
            note = "Not enough data to judge."
        else:
            note = "Some signs of fading interest; watch how stocks react to good news."
        fav = {"status": status, "label": FAVOUR_LABELS[status], "note": note, "bad": bad, "warn": warn,
               "measured": len(measured), "fundamentals": fund, "fundamentalsNote": fnote, "signals": sig}
        if name in sectors:
            sectors[name]["favour"] = fav
        for it in members:
            it.setdefault("plus", {})["favour"] = {"status": status, "label": FAVOUR_LABELS[status], "note": note,
                                                   "sector": name, "bad": bad, "warn": warn, "measured": len(measured)}

WIDE_TRAIL_AT_R = 3.0       # 2.9.105: from a close at +3R the PEAD trail is the 20 EMA (half) / 50 EMA (rest)
TIME_STOP_SESSIONS = 15     # 2.9.58: advisory flag after this many sessions ...
TIME_STOP_MAX_R = 0.5       # ... while the trade is under +0.5R and never reached +1R


def sessions_held(entry_date: Any, last_session: Any) -> int | None:
    """Trading sessions after the entry day up to the last session (weekdays;
    exchange holidays are not known here, so it can be one or two high)."""
    try:
        a = date.fromisoformat(str(entry_date)[:10])
        b = date.fromisoformat(str(last_session)[:10])
    except ValueError:
        return None
    if b <= a:
        return 0
    n, d = 0, a + timedelta(days=1)
    while d <= b:
        n += d.weekday() < 5
        d += timedelta(days=1)
    return n


def rejudge_half(pos: dict[str, Any], state: dict[str, Any] | None, plus: dict[str, Any] | None) -> dict[str, Any] | None:
    """2.9.105 (owner, 5 Dec): from a close at +3R the half line is the 20 EMA, not the 10 EMA. A half-sell signal
    recorded under the old line after the trade had already closed at +3R is judged again on the 20 EMA of that day
    (THELEELA: +3R on 2 Dec at 717.45; 3 Dec closed 690.00 under the 10 EMA 695.60 but above the 20 EMA 681.23, so
    under the owner's rule now no half was due). Runs once per signal date (2.9.108: a signal re-given on a later day,
    while the stored prices still had no 50 EMA, is judged too); returns the updated state."""
    st = dict(state or {})
    at = st.get("halfHitAt") if isinstance(st.get("halfHitAt"), dict) else None
    if not at or st.get("halfJudgedOn") == str(at.get("date")) or pos.get("partialExits") \
            or str(pos.get("strategy") or "PEAD").upper() != "PEAD":
        return st
    entry, stop = _num(pos.get("entryPrice")), _num(pos.get("stop"))
    dates, closes = _chart_series(plus or {})
    if entry is None or stop is None or entry <= stop or not dates or str(at.get("date")) not in dates:
        return st
    k = dates.index(str(at.get("date")))
    k0 = next((i for i, d in enumerate(dates) if d >= str(pos.get("entryDate") or "")[:10]), None)
    if k0 is None or k0 > k:
        return st
    st["halfJudgedOn"] = str(at.get("date"))
    if k == k0:
        return st
    peak = max(closes[k0:k])                          # closes before the signal day
    e20 = _ema_series(closes, 20)[k]
    if peak >= entry + WIDE_TRAIL_AT_R * (entry - stop) and _num(at.get("close")) is not None and _num(at.get("close")) >= e20:
        st["halfHit"] = False
        st["halfRejudgedFrom"] = {**at, "ema20": _r2(e20), "why": "already past +3R: the half line was the 20 EMA"}
        st.pop("halfHitAt", None)
    return st


def ema50_from_chart(plus: dict[str, Any] | None) -> float | None:
    """2.9.108: the 50 EMA from the stored chart (60+ sessions) for price features computed before 2.9.105."""
    dates, closes = _chart_series(plus or {})
    return _r2(_ema_series(closes, 50)[-1]) if len(closes) >= 60 else None


def position_view(pos: dict[str, Any], item: dict[str, Any] | None, state: dict[str, Any] | None,
                  today: date) -> tuple[dict[str, Any], dict[str, Any]]:
    """Returns (view for the page, updated state to persist)."""
    st = dict(state or {})
    entry = _num(pos.get("entryPrice"))
    it = item or {}
    pl = it.get("plus") or {}
    px = pl.get("price") or {}
    plan = pl.get("plan") or {}
    low = _num(it.get("resultDayLow"))
    stop0 = _num(pos.get("stop")) or _num(plan.get("sl")) or (_r2(low * (1 - SL_BUFFER_PCT / 100)) if low else None)
    close = _num((it.get("priceContext") or {}).get("lastClose"))
    live = pl.get("live") or {}
    last = _num(live.get("price")) or close
    view: dict[str, Any] = {"symbol": pos.get("symbol"), "entryDate": pos.get("entryDate"), "entryPrice": entry,
                            "setup": pos.get("setup"), "initialStop": stop0, "resultDayLow": low,
                            "signalPrice": _num(pos.get("signalPrice")), "entryKind": pos.get("entryKind"),   # 2.9.125 fill vs signal
                            "avgPrice": _num(pos.get("avgPrice")),   # 2.9.145 broker average (adds): P&L only, R stays on entryPrice
                            "last": last, "lastClose": close, "live": bool(live.get("price")), "at": live.get("at"),
                            "ema21": _num(px.get("ema21")), "ema63": _num(px.get("ema63")), "status": "NO_DATA",
                            "note": "Waiting for prices."}
    if isinstance(pos.get("partialExits"), list):                    # 2.9.68: e.g. half sold on the 10 EMA rule
        view["partialExits"] = [{k: x.get(k) for k in ("date", "price", "fraction", "note")} for x in pos["partialExits"] if isinstance(x, dict)]
    if entry is None or stop0 is None or entry <= stop0:
        view["note"] = "Entry or stop missing."
        return view, st
    risk = entry - stop0
    one_r = entry + risk
    sess = str(px.get("last_session") or "")[:10]
    if close is not None and sess and sess >= str(pos.get("entryDate") or ""):   # only closes after buying
        st["peakClose"] = max(_num(st.get("peakClose")) or close, close)
    one_r_hit = bool(st.get("oneRHit")) or ((_num(st.get("peakClose")) or 0) >= one_r)
    st["oneRHit"] = one_r_hit
    # 2.9.48 (owner's rule, 12 Nov 2026; replaces "+2R book half" and the 21 / 63
    # EMA trail): the stop stands until a close reaches +1R, then it moves to
    # cost. From there, a close below the 10 EMA sells half and a close below
    # the 20 EMA (or below cost) sells the rest. Daily closes only.
    # 2.9.105 (owner, 5 Dec: "let the winners run"): once a close reaches +3R the trail widens: half goes on a
    # close below the 20 EMA and the rest below the 50 EMA (or cost). 8-year backtest: +0.31R -> +0.40R a trade.
    e10, e20, e50 = _num(px.get("ema10")), _num(px.get("ema20")), _num(px.get("ema50"))
    three_r = entry + WIDE_TRAIL_AT_R * risk
    three_r_hit = bool(st.get("threeRHit")) or ((_num(st.get("peakClose")) or 0) >= three_r)
    st["threeRHit"] = three_r_hit
    wide = bool(three_r_hit and e50 is not None)
    fast, slow = (e20, e50) if wide else (e10, e20)
    fast_name, slow_name = ("20 EMA", "50 EMA") if wide else ("10 EMA", "20 EMA")
    rest = stop0
    if one_r_hit:
        rest = max(entry, slow) if slow is not None else entry
    half = max(rest, fast) if (one_r_hit and fast is not None) else None
    below_half = bool(one_r_hit and half is not None and close is not None and close < half)
    half_hit = bool(st.get("halfHit")) or below_half
    if one_r_hit:
        st["halfHit"] = half_hit
        if below_half and not st.get("halfHitAt") and sess:                       # 2.9.94: when the half-sell signal came
            st["halfHitAt"] = {"date": sess, "close": _r2(close), "level": _r2(half)}
    st["swingStop"], st["positionStop"] = _r2(rest), _r2(rest)
    r_now = (last - entry) / risk if last is not None else None
    # 2.9.56: remember the latest closing-basis exit signal (SEJALLTD closed under
    # cost on 19 Nov, bounced on 20 Nov and the card no longer mentioned it).
    exit_now = bool(close is not None and close < rest)
    exit_what = (f"the {slow_name}" if slow is not None and rest == slow else "cost") if one_r_hit else "the stop"
    if exit_now and sess and sess >= str(pos.get("entryDate") or ""):
        st["exitHit"] = {"date": sess, "close": _r2(close), "level": _r2(rest),
                         "what": exit_what.replace("the ", "")}
    exit_hit = st.get("exitHit") if isinstance(st.get("exitHit"), dict) else None
    view["exitHit"] = exit_hit
    view.update({"riskPerShare": _r2(risk), "riskPct": _r2(risk / entry * 100), "oneR": _r2(one_r),
                 "twoR": _r2(entry + 2 * risk), "swingStop": _r2(rest), "positionStop": _r2(rest),
                 "halfStop": _r2(half), "restStop": _r2(rest), "ema10": e10, "ema20": e20, "ema50": e50, "halfHit": half_hit,
                 "threeR": _r2(three_r), "threeRHit": three_r_hit, "wideTrail": wide,
                 "halfLine": fast_name if one_r_hit else None,
                 "restLine": (slow_name if slow is not None and rest == slow else "cost") if one_r_hit else "stop",
                 "rNow": _r2(r_now), "pnlPct": _r2(_pct(last, _num(pos.get("avgPrice")) or entry)) if last is not None else None,
                 "peakClose": _r2(_num(st.get("peakClose"))), "oneRHit": one_r_hit,
                 "halfHitAt": st.get("halfHitAt") if half_hit and not pos.get("partialExits") else None})
    view["strategy"] = str(pos.get("strategy") or "PEAD").upper()
    if view["strategy"] == "DARVAS":
        # 2.9.78 Darvas trades follow the owner's Darvas rules: stop below the reversal-candle low,
        # trailed with the 10 EMA (daily close): exit on a close below the higher of the two.
        # 2.9.89 rules v2: half sells at +2R (a limit order); the rest keeps the stop until a close at +0.5R,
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
                   f"Stop {trail:,.2f} until a close at +0.5R ({entry + DARVAS_ARM_R * risk:,.2f}); then the 10 EMA trail starts."))
        view["sessionsHeld"], view["timeStop"] = sessions_held(pos.get("entryDate"), sess), False
        return view, st
    if last is None:
        view["note"] = "No price for this stock yet."
    elif close is not None and close < rest:
        what = (f"the {slow_name}" if slow is not None and rest == slow else "cost") if one_r_hit else "the stop"
        view["status"], view["note"] = "EXIT", (f"Closed at {close:,.2f}, below {what} {rest:,.2f}: the plan says sell "
                                                + ("everything that is left." if one_r_hit else "the whole position."))
    elif below_half:
        view["status"], view["note"] = "SELL_HALF", (f"Closed at {close:,.2f}, below the {fast_name} {half:,.2f}: sell half. "
                                                     f"The rest goes on a close below {rest:,.2f} "
                                                     f"({slow_name if slow is not None and rest == slow else 'cost'}).")
    elif one_r_hit and half is not None and half <= rest:
        view["status"], view["note"] = "TRAILING", (f"{'+3R reached: wide trail' if wide else '+1R reached: stop at cost'}. The {fast_name} is not above "
                                                    f"{'the ' + slow_name if slow is not None and rest == slow else 'your cost'} yet, "
                                                    f"so a close below {rest:,.2f} sells everything.")
    elif one_r_hit:
        view["status"], view["note"] = "TRAILING", (
            (f"+3R reached ({three_r:,.2f}): the trail is wider now. " if wide else "+1R reached: stop at cost. ")
            + f"Sell half on a close below the {fast_name} ({half:,.2f}) and the rest on a close "
            f"below {rest:,.2f} ({slow_name if slow is not None and rest == slow else 'cost'})."
            + (f" Half was due earlier on a close below the {'10 EMA' if not wide else 'trail'}." if half_hit else "")
            + ("" if wide else f" At +3R ({three_r:,.2f}) the trail widens to the 20 / 50 EMA.")) if half is not None else (
            f"+1R reached: stop at cost {rest:,.2f}.")
    elif last is not None and last < entry:
        view["status"], view["note"] = "BELOW_ENTRY", (f"Below entry; the stop {stop0:,.2f} (1% under the result-day "
                                                       f"low {low:,.2f}) stands until +1R at {one_r:,.2f}."
                                                       if low and abs(stop0 / (low * 0.99) - 1) <= 0.005 else
                                                       f"Below entry; stop {stop0:,.2f} stands until +1R at {one_r:,.2f}.")
    else:
        view["status"], view["note"] = "HOLD", (f"Hold. Stop {stop0:,.2f} until a close at +1R ({one_r:,.2f}); then the stop "
                                                f"moves to cost, half goes on a close below the 10 EMA and the rest below the 20 EMA "
                                                f"(from +3R, {three_r:,.2f}: the 20 / 50 EMA).")
    # 2.9.58 time stop (owner-approved 23 Nov 2026): ADVISORY only. A trade that
    # after TIME_STOP_SESSIONS sessions has never closed at +1R and is under
    # +TIME_STOP_MAX_R is tying up money that a fresh setup could use. It never
    # moves the stop and never says "sell".
    held = sessions_held(pos.get("entryDate"), sess)
    view["sessionsHeld"] = held
    view["timeStop"] = bool(held is not None and held >= TIME_STOP_SESSIONS and not one_r_hit
                            and r_now is not None and r_now < TIME_STOP_MAX_R and view.get("status") in ("HOLD", "BELOW_ENTRY"))
    if view["timeStop"]:
        view["note"] += (f" Time stop: {held} sessions without reaching +1R ({r_now:+.1f}R now). Not a sell signal: "
                         f"worth asking whether this money would work harder in a fresh setup.")
    if exit_hit and not exit_now and view.get("status") != "NO_DATA":
        try:
            d = date.fromisoformat(str(exit_hit.get("date"))[:10])
            when = f"{d.day} {d.strftime('%b')}"
        except ValueError:
            when = str(exit_hit.get("date"))
        view["note"] += (f" An exit was due on {when} (close {_num(exit_hit.get('close')):,.2f} below "
                         f"{exit_hit.get('what')} {_num(exit_hit.get('level')):,.2f}); if you still hold, the plan's signal was given then.")
    return view, st


# ---------------------------------------------------------------------------
# 2.9.15 Holdings watch: exchange filings, deals, selling pressure, global
# markets and headlines for the owner's open trades. Display only: no entry
# or exit rule reads any of this.
# ---------------------------------------------------------------------------

# (kind, tone, pattern) - first match wins. Tone is keyword-based and only a
# hint; the filing itself is the source.
_ANN_RULES = (
    # 2.9.19: corrections first (SEJALLTD "Corrigendum To Standalone Financial
    # Results" was a plain results tag), then exchange surveillance queries
    # (NSE "Spurt in Volume" text says "The Exchange, in order to ensure..."
    # and was tagged ORDER / pos for PREMIERPOL).
    ("CORRECTION", "warn", r"corrigendum|\berrat(?:a|um)\b|restat(?:ed|ement)|revised (?:financial )?results|"
                           r"(?:qualified|modified|adverse) (?:audit )?opinion"),
    ("PLEDGE", "neg", r"\bpledg|encumbr|invocation"),
    ("PLEDGE", "pos", r"release of (?:pledge|encumbrance)|revocation of pledge"),
    ("INSIDER", "info", r"\bSAST\b|Regulation 29|Reg(?:ulation)?\.? ?7\(2\)|Regulation 31|insider trading|\bPIT\b|"
                        r"acquisition of shares|disposal of shares|change in (?:promoter )?shareholding"),
    ("DEAL", "info", r"bulk deal|block deal"),
    ("LEGAL", "neg", r"tax demand|show cause|penalt|litigation|\bGST\b|income tax|search (?:and|&) seizure|\bsurvey\b|\bfine\b|"
                     r"adjudicat|arbitrat|\bSEBI order|court|tribunal|\bNCLT\b"),
    ("QUERY", "info", r"spurt in (?:volume|price)|significant increase in (?:volume|price)|"
                      r"(?:price|volume) movement|movement in (?:the )?(?:price|volume)|clarification"),
    ("ORDER", "pos", r"(?<!in )\border(?:s)?\b(?! to\b| of the| dated| passed| under| of hon| from the (?:hon|court|tribunal))|"
                     r"\bcontract\b|letter of (?:intent|award)|\bLoI\b|\bLoA\b|bagging|awarded|\bwins?\b|purchase order"),
    ("RATING", "info", r"credit rating|\brating\b"),
    ("MGMT", "neg", r"resign|cessation|step(?:s|ped)? down"),
    ("CORP", "info", r"buy-?back|dividend|bonus|split|merger|amalgamat|acqui|demerger|scheme of|fund ?rais|"
                     r"preferential|\bQIP\b|rights issue|capacity|commission|plant|expansion|joint venture|"
                     r"\bJV\b|agreement|MoU|partnership|launch"),
    ("MGMT", "info", r"appoint|re-?designat|change in (?:key )?management|\bKMP\b|director"),
    ("RESULT", "info", r"financial result|outcome of board|earnings call|analyst|investor (?:meet|presentation)|"
                       r"conference call|transcript|press release|recording"),
)
_ANN_RX = [(k, t, _re.compile(p, _re.I)) for k, t, p in _ANN_RULES]


def classify_announcement(text: str) -> tuple[str, str]:
    """(kind, tone) for an exchange announcement: ORDER / DEAL / INSIDER /
    PLEDGE / RATING / LEGAL / MGMT / CORP / RESULT / OTHER; tone pos / neg / info."""
    t = _re.sub(r"\s+", " ", text or "")
    # Release of a pledge reads as "pledge" too: check it first.
    if _re.search(r"release of (?:pledge|encumbrance)|revocation of pledge", t, _re.I):
        return "PLEDGE", "pos"
    for kind, tone, rx in _ANN_RX:
        if rx.search(t):
            return kind, tone
    return "OTHER", "info"


def holding_filings(rows: list[dict[str, Any]], limit: int = 12) -> list[dict[str, Any]]:
    """rows: {filedAt (datetime), text, url} -> newest first, classified,
    trading-window / routine compliance filings dropped."""
    out = []
    routine = _re.compile(r"trading window|loss of share certificate|duplicate share|newspaper (?:publication|advertisement)|"
                          r"certificate under regulation 74|regulation 74\(5\)|compliance certificate|"
                          r"\bESOP\b|allotment of .*(?:esop|employee)|copy of newspaper", _re.I)
    for r in rows or []:
        at = r.get("filedAt")
        text = _re.sub(r"\s+", " ", str(r.get("text") or "")).strip()
        if at is None or not text or routine.search(text):
            continue
        kind, tone = classify_announcement(text)
        out.append({"at": at.isoformat() if hasattr(at, "isoformat") else str(at), "kind": kind, "tone": tone,
                    "text": text[:280], "url": r.get("url")})
    out.sort(key=lambda x: x["at"], reverse=True)
    seen, uniq = set(), []
    for x in out:
        k = (x["at"][:10], x["text"][:80])
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    return uniq[:limit]


def parse_deal_rows(rows: list[dict[str, Any]], kind: str, symbols: set[str] | None) -> list[dict[str, Any]]:
    """NSE bulk / block / short-selling report rows for the given symbols."""
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        sym = str(r.get("BD_SYMBOL") or r.get("SS_SYMBOL") or r.get("symbol") or "").strip().upper()
        if not sym or (symbols is not None and sym not in symbols):      # None = every stock (2.9.64)
            continue
        raw_d = str(r.get("BD_DT_DATE") or r.get("SS_DATE") or r.get("date") or "")
        try:
            d = _dt.strptime(raw_d.title(), "%d-%b-%Y").date().isoformat()
        except ValueError:
            continue
        if kind == "SHORT":
            out.append({"symbol": sym, "date": d, "kind": kind, "qty": _num(r.get("SS_QTY"))})
        else:
            out.append({"symbol": sym, "date": d, "kind": kind,
                        "client": str(r.get("BD_CLIENT_NAME") or "").strip() or None,
                        "side": str(r.get("BD_BUY_SELL") or "").strip().upper() or None,
                        "qty": _num(r.get("BD_QTY_TRD")), "price": _num(r.get("BD_TP_WATP"))})
    return out


def favour_signals(f: Any) -> dict[str, Any]:
    """2.9.20 per-stock inputs for the sector favour check (closing prices):
    breakout_recent: a close above the previous 63 sessions' highest close
      within the last 20 sessions; breakout_failed: since then the last close
      is > 5% below the highest close after that breakout.
    nh52_recent / nh52_prior: a close at a 52-week (252-session) high in the
      last 20 sessions / in the 20 before those (needs >= 160 sessions)."""
    out: dict[str, Any] = {"breakout_recent": None, "breakout_failed": None, "nh52_recent": None, "nh52_prior": None}
    if f is None or len(f) < 84:
        return out
    c = [_num(x) for x in f["Close"].tolist()]
    n = len(c)
    bo = None
    for i in range(max(63, n - 20), n):
        prior = [x for x in c[i - 63:i] if x is not None]
        if c[i] is not None and prior and c[i] > max(prior):
            bo = i
            break
    out["breakout_recent"] = bo is not None
    if bo is not None:
        peak = max(x for x in c[bo:] if x is not None)
        out["breakout_failed"] = bool(c[-1] is not None and c[-1] < peak * 0.95)
    if n >= 160:
        def at_high(i):
            w = [x for x in c[max(0, i - 251):i + 1] if x is not None]
            return c[i] is not None and w and c[i] >= max(w)
        out["nh52_recent"] = any(at_high(i) for i in range(n - 20, n))
        out["nh52_prior"] = any(at_high(i) for i in range(n - 40, n - 20))
    return out


def selling_pressure(frame: Any, lookback: int = 25) -> dict[str, Any] | None:
    """Volume behaviour over the last `lookback` sessions:
    distribution day = close down >= 0.2% on volume >= 1.2x the prior 20-session
    average; accumulation day = close up >= 0.2% on such volume; up/down volume ratio
    over 20 sessions; where the last close sits in its day's range.
    Label: HEAVY_SELLING / SELLING / NEUTRAL / ACCUMULATION (screener heuristic)."""
    f = _clean(frame)
    if f is None or len(f) < 22 or not f["Volume"].notna().any():
        return None
    close, vol = f["Close"], f["Volume"]
    chg = close.pct_change() * 100
    vup = vol >= vol.shift(1).rolling(20, min_periods=10).mean() * 1.2   # heavy volume vs the prior 20 sessions
    tail = slice(len(f) - lookback, len(f)) if len(f) > lookback else slice(1, len(f))
    dist = int(((chg <= -0.2) & vup).iloc[tail].sum())
    acc = int(((chg >= 0.2) & vup).iloc[tail].sum())
    last20 = f.iloc[-20:]
    c20 = chg.iloc[-20:]
    upv = float(last20["Volume"][c20 > 0].sum())
    dnv = float(last20["Volume"][c20 < 0].sum())
    udr = _r2(upv / dnv) if dnv > 0 else None
    hi, lo, last = _num(f["High"].iloc[-1]), _num(f["Low"].iloc[-1]), _num(close.iloc[-1])
    cir = _r2((last - lo) / (hi - lo) * 100) if hi is not None and lo is not None and last is not None and hi > lo else None
    avg20 = _num(vol.iloc[-21:-1].mean())
    last_rvol = _r2(_num(vol.iloc[-1]) / avg20) if avg20 else None
    if dist >= 5 and dist >= acc + 3 and (udr is None or udr < 0.8):
        label = "HEAVY_SELLING"
    elif dist >= 3 and dist > acc and (udr is None or udr < 1.0):
        label = "SELLING"
    elif acc >= dist + 2 and (udr or 0) >= 1.3:
        label = "ACCUMULATION"
    else:
        label = "NEUTRAL"
    return {"label": label, "distributionDays": dist, "accumulationDays": acc, "sessions": min(lookback, len(f) - 1),
            "upDownVolume": udr, "lastCloseInRangePct": cir, "lastDownOnVolume": bool(chg.iloc[-1] <= -0.2 and (last_rvol or 0) >= 1.5),
            "lastRvol": last_rvol, "asOf": f["Date"].iloc[-1].date().isoformat()}


# Global context per sector: listed peers / commodities whose overnight move
# tends to show up in Indian prices. Tickers are Yahoo symbols.
GLOBAL_MARKETS = (
    ("^GSPC", "S&P 500", "index"), ("^IXIC", "Nasdaq", "index"), ("^N225", "Nikkei 225", "index"),
    ("^HSI", "Hang Seng", "index"), ("^VIX", "US VIX", "risk"), ("^TNX", "US 10Y yield", "rates"),
    ("DX-Y.NYB", "Dollar index", "fx"), ("USDINR=X", "USD/INR", "fx"), ("BZ=F", "Brent crude", "commodity"),
    ("GC=F", "Gold", "commodity"),
)
SECTOR_GLOBAL_PEERS = {
    "Information Technology": (("ACN", "Accenture"), ("CTSH", "Cognizant"), ("EPAM", "EPAM"), ("INFY", "Infosys ADR"),
                               ("WIT", "Wipro ADR"), ("IBM", "IBM")),
    # 2.9.19: Capital Goods without a known industry gets broad industrials;
    # the power-equipment names moved to the electrical-equipment industry group.
    "Capital Goods": (("XLI", "US industrials ETF"), ("CAT", "Caterpillar"), ("ABBN.SW", "ABB")),
    "Power": (("GEV", "GE Vernova"), ("NEE", "NextEra"), ("ENR.DE", "Siemens Energy"), ("HG=F", "Copper")),
    "Healthcare": (("XLV", "US healthcare ETF"), ("TEVA", "Teva"), ("VTRS", "Viatris"), ("DRREDDY.NS", "Dr Reddy's")),
    "Metals & Mining": (("HG=F", "Copper"), ("ALI=F", "Aluminium"), ("FCX", "Freeport"), ("BHP", "BHP"), ("VALE", "Vale")),
    "Oil, Gas & Consumable Fuels": (("BZ=F", "Brent crude"), ("NG=F", "Natural gas"), ("XOM", "Exxon"), ("SHEL", "Shell")),
    "Chemicals": (("DOW", "Dow"), ("LYB", "LyondellBasell"), ("BZ=F", "Brent crude")),
    "Automobile and Auto Components": (("TM", "Toyota"), ("GM", "GM"), ("F", "Ford"), ("APTV", "Aptiv")),
    "Financial Services": (("XLF", "US financials ETF"), ("HDB", "HDFC Bank ADR"), ("IBN", "ICICI Bank ADR")),
    "Fast Moving Consumer Goods": (("XLP", "US staples ETF"), ("UL", "Unilever"), ("NSRGY", "Nestle")),
    "Textiles": (("CT=F", "Cotton"), ("XRT", "US retail ETF")),
    "Consumer Durables": (("XLY", "US discretionary ETF"), ("GC=F", "Gold")),
    "Telecommunication": (("VZ", "Verizon"), ("T", "AT&T")),
}
# Macro headline searches per sector (Yahoo news search); the market-wide one is always added.
SECTOR_MACRO_QUERY = {      # short keyword searches (Yahoo search matches few words), tried in order
    "Information Technology": ("H-1B visa", "IT services tariff", "Accenture"),
    "Capital Goods": ("India capex", "industrial production India"),
    "Power": ("power grid", "GE Vernova"),
    "Healthcare": ("pharma tariff", "FDA warning letter"),
    "Metals & Mining": ("steel tariff", "copper price", "aluminium price"),
    "Oil, Gas & Consumable Fuels": ("OPEC", "crude oil price"),
    "Chemicals": ("anti-dumping duty", "chemical prices China"),
    "Automobile and Auto Components": ("auto tariffs", "EV sales"),
    "Textiles": ("textile tariff", "cotton prices"),
    "Financial Services": ("RBI policy", "Indian banks"),
}
MARKET_MACRO_QUERY = ("Trump tariff", "India stocks", "FII selling", "Federal Reserve")


# 2.9.19: peers by NSE basic industry before the broad sector. NSE puts
# Premier Polyfilm (Plastic Products - Industrial) and Sejal Glass (Glass -
# Industrial) in Capital Goods, whose list was all power-grid names, and
# Groww (Stockbroking & Allied) in Financial Services, whose list is banks.
# (pattern on the industry label, group, global peers, headline searches);
# first match wins; no match -> the sector lists above.
INDUSTRY_PEER_GROUPS = (
    (r"stock ?brok|exchange and data|depositor|clearing|asset management|financial products distributor|"
     r"fintech|financial technology|wealth|capital market",
     "Capital markets", (("HOOD", "Robinhood"), ("SCHW", "Charles Schwab"), ("IBKR", "Interactive Brokers"),
                         ("ICE", "ICE (exchanges)")), ("SEBI", "India IPO", "demat accounts")),
    (r"insurance", "Insurance", (("MET", "MetLife"), ("PRU", "Prudential"), ("AIG", "AIG")), ("IRDAI", "insurance India")),
    (r"heavy electrical|electrical equipment|cables|transformer|switchgear|power equipment",
     "Electrical equipment", (("GEV", "GE Vernova"), ("ETN", "Eaton"), ("HUBB", "Hubbell"), ("ENR.DE", "Siemens Energy"),
                              ("SU.PA", "Schneider"), ("HG=F", "Copper")),
     ("transformer shortage", "grid equipment", "GE Vernova")),
    (r"plastic|packaging|polymer|films",
     "Plastics & packaging", (("AMCR", "Amcor"), ("DOW", "Dow"), ("LYB", "LyondellBasell"), ("BZ=F", "Brent crude")),
     ("PVC prices", "polymer prices")),
    (r"glass|ceramic|sanitaryware|plywood|laminate|other construction materials",
     "Glass & building products", (("SGO.PA", "Saint-Gobain"), ("OC", "Owens Corning"), ("APOG", "Apogee")),
     ("India real estate", "housing demand India")),
    (r"aerospace|defen[cs]e|ship ?building",
     "Aerospace & defence", (("ITA", "US aerospace & defense ETF"), ("LMT", "Lockheed Martin"), ("RTX", "RTX")),
     ("defence order", "defense budget")),
    (r"iron & steel|\bsteel\b|castings|forgings",
     "Steel", (("HG=F", "Copper"), ("ALI=F", "Aluminium"), ("NUE", "Nucor"), ("MT", "ArcelorMittal")),
     ("steel tariff", "steel prices")),
)
_INDUSTRY_PEER_RX = [(_re.compile(p, _re.I), g, peers, q) for p, g, peers, q in INDUSTRY_PEER_GROUPS]


def peer_group_for(sector: str | None, industry: str | None = None) -> tuple[str | None, tuple, tuple]:
    """(group label, global peers, headline searches): industry group first,
    else the sector's lists (label = sector), else nothing."""
    ind = str(industry or "")
    if ind:
        for rx, g, peers, q in _INDUSTRY_PEER_RX:
            if rx.search(ind):
                return g, peers, q
    if sector and (sector in SECTOR_GLOBAL_PEERS or sector in SECTOR_MACRO_QUERY):
        return sector, SECTOR_GLOBAL_PEERS.get(sector, ()), SECTOR_MACRO_QUERY.get(sector, ())
    return None, (), ()


def global_peers_for(sector: str | None, industry: str | None = None) -> tuple[tuple[str, str], ...]:
    return peer_group_for(sector, industry)[1]


def macro_queries_for(sector: str | None, industry: str | None = None) -> tuple[str, ...]:
    return peer_group_for(sector, industry)[2]


def summarize_series(closes: list[tuple[str, float]]) -> dict[str, Any] | None:
    """[(iso date, close)] oldest first -> last, 1-session and 5-session % change."""
    pts = [(d, _num(c)) for d, c in closes if _num(c) is not None]
    if not pts:
        return None
    d, last = pts[-1]
    prev = pts[-2][1] if len(pts) >= 2 else None
    prev5 = pts[-6][1] if len(pts) >= 6 else None
    return {"date": d, "last": _r2(last), "chg1dPct": _r2(_pct(last, prev)) if prev else None,
            "chg5dPct": _r2(_pct(last, prev5)) if prev5 else None}


# 2.9.182: stock-pick lists for US readers, not market news ("AMD Was an $11 Stock 10 Years Ago")
NEWS_SKIP = {"motley fool", "the motley fool", "24/7 wall st.", "24/7 wall st", "zacks", "insider monkey", "investorplace", "gurufocus.com"}


def normalize_news(items: Any, limit: int = 6) -> list[dict[str, Any]]:
    """Yahoo news items (old flat and new nested 'content' shapes) -> headline,
    publisher, time, link. Titles and links only; never article text."""
    out = []
    for n in items or []:
        if not isinstance(n, dict):
            continue
        c = n.get("content") if isinstance(n.get("content"), dict) else n
        title = str(c.get("title") or "").strip()
        url = ((c.get("canonicalUrl") or {}).get("url") if isinstance(c.get("canonicalUrl"), dict) else None) \
            or ((c.get("clickThroughUrl") or {}).get("url") if isinstance(c.get("clickThroughUrl"), dict) else None) \
            or c.get("link") or c.get("url")
        pub = (c.get("provider") or {}).get("displayName") if isinstance(c.get("provider"), dict) else c.get("publisher")
        at = c.get("pubDate") or c.get("displayTime") or c.get("at")
        if at is None and _num(c.get("providerPublishTime")):
            at = _dt.fromtimestamp(int(_num(c["providerPublishTime"])), _tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if not title or not url or not str(url).startswith("http") or str(pub or "").strip().lower() in NEWS_SKIP:
            continue
        out.append({"title": title[:200], "publisher": pub, "at": str(at) if at else None, "url": url})
    out.sort(key=lambda x: x["at"] or "", reverse=True)
    seen, uniq = set(), []
    for x in out:
        k = x["title"].lower()[:70]
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    return uniq[:limit]


def balanced_news(per_source: list[list[dict[str, Any]]], limit: int = 6) -> list[dict[str, Any]]:
    """Up to 2 newest headlines from each source first (so one busy source
    cannot crowd out the rest), then the remainder; deduplicated, at most
    `limit`, shown newest first."""
    lists = [normalize_news(lst, limit=20) for lst in per_source]
    order = [n for lst in lists for n in lst[:2]] + [n for lst in lists for n in lst[2:]]
    seen, out = set(), []
    for n in order:
        k = n["title"].lower()[:70]
        if k not in seen:
            seen.add(k)
            out.append(n)
        if len(out) >= limit:
            break
    return sorted(out, key=lambda x: x["at"] or "", reverse=True)


def holding_watch_view(symbol: str, watch: dict[str, Any] | None, deals: list[dict[str, Any]],
                       pressure: dict[str, Any] | None, delivery_pct: Any, global_rows: dict[str, Any],
                       sector: str | None, today: date, industry: str | None = None,
                       rsi_weekly_local: dict[str, Any] | None = None) -> dict[str, Any]:
    """What the My trades card shows under 'News & pressure'."""
    w = watch or {}
    mine = [d for d in deals or [] if d.get("symbol") == symbol]
    mine.sort(key=lambda d: d["date"], reverse=True)
    peers = []
    group = peer_group_for(sector, industry)[0]
    for t, name in global_peers_for(sector, industry):
        g = global_rows.get(t)
        if g:
            peers.append({"ticker": t, "name": name, **g})
    sells = [d for d in mine if d.get("side") == "SELL" or d.get("kind") == "SHORT"]
    flags = []
    if pressure and pressure.get("label") in ("SELLING", "HEAVY_SELLING"):
        flags.append(f"{pressure['distributionDays']} distribution days in {pressure['sessions']} sessions")
    if pressure and pressure.get("lastDownOnVolume"):
        flags.append(f"last session fell on {pressure['lastRvol']}x volume")
    if any(d.get("kind") in ("BULK", "BLOCK") and d.get("side") == "SELL" for d in mine):
        flags.append("bulk/block selling filed")
    # 2.9.28: RSI(14) divergence, weekly (longer Yahoo history first, else the stored
    # NSE daily bars) and monthly (Yahoo only: needs years of history)
    yr = w.get("rsi") or {}
    rsi_view = {"weekly": yr.get("weekly") if (yr.get("weekly") or {}).get("rsi") is not None else rsi_weekly_local,
                "monthly": yr.get("monthly"), "source": yr.get("source")}
    for tf in ("monthly", "weekly"):
        if (rsi_view.get(tf) or {}).get("divergence") == "BEARISH":
            flags.append(f"{tf} RSI bearish divergence")
    neg = [f for f in w.get("filings") or [] if classify_announcement(f.get("text") or "")[1] == "neg"]
    if neg:
        flags.append(f"{len(neg)} negative-sounding filing(s)")
    if any(classify_announcement(f.get("text") or "")[0] == "CORRECTION" for f in w.get("filings") or []):
        flags.append("correction / corrigendum filed")
    peer_moves = [p["chg1dPct"] for p in peers if p.get("chg1dPct") is not None]
    peer_avg = _r2(sum(peer_moves) / len(peer_moves)) if peer_moves else None
    if peer_avg is not None and peer_avg <= -1.5:
        flags.append(f"global peers {peer_avg:+.1f}% last session")
    # 2.9.19: re-label stored filings with the current rules (tags were fixed
    # at fetch time, so the old "Order" tag on a volume query stayed 2 h).
    filings = [{**f, **dict(zip(("kind", "tone"), classify_announcement(f.get("text") or "")))}
               for f in w.get("filings") or [] if isinstance(f, dict)]
    return {"filings": filings, "filingsAt": w.get("filingsAt"), "peerGroup": group,
            "deals": mine[:8], "dealsSelling": len(sells), "pressure": pressure,
            "deliveryPct": _r2(_num(delivery_pct)), "peers": peers, "peerAvg1dPct": peer_avg,
            "news": w.get("news") or [], "sectorNews": w.get("sectorNews") or [], "newsAt": w.get("newsAt"),
            "rsi": rsi_view, "flags": flags}


# ---------------------------------------------------------------------------
# 2.9.23 Relative strength vs the stock's sector index (1 week / 1 month),
# the "RS vs sector index" table. Display only.
# ---------------------------------------------------------------------------

SECTOR_INDEX_FOR = {   # canonical sector -> NSE index when the quote gives none (or only NIFTY 500)
    "Information Technology": "NIFTY IT", "Financial Services": "NIFTY FINANCIAL SERVICES",
    "Automobile and Auto Components": "NIFTY AUTO", "Fast Moving Consumer Goods": "NIFTY FMCG",
    "Healthcare": "NIFTY PHARMA", "Metals & Mining": "NIFTY METAL", "Realty": "NIFTY REALTY",
    "Media, Entertainment & Publication": "NIFTY MEDIA", "Oil, Gas & Consumable Fuels": "NIFTY OIL & GAS",
    "Power": "NIFTY ENERGY", "Construction": "NIFTY INFRASTRUCTURE", "Construction Materials": "NIFTY INFRASTRUCTURE",
    "Consumer Durables": "NIFTY CONSUMER DURABLES", "Chemicals": "NIFTY CHEMICALS", "Capital Goods": "NIFTY INDIA MANUFACTURING",
    "Consumer Services": "NIFTY INDIA CONSUMPTION", "Services": "NIFTY SERVICES SECTOR",
    "Telecommunication": "NIFTY 500",      # no telecom index: compare with the market
}


def sector_index_for(identity: dict[str, Any] | None, sector: str | None) -> str:
    ident = identity or {}
    si = str(ident.get("sectorIndex") or "").strip().upper()
    if si and si != "NIFTY 500":
        return si
    ind = f"{ident.get('industry') or ''} {ident.get('basicIndustry') or ''}".lower()
    if "bank" in ind:
        return "NIFTY BANK"
    return SECTOR_INDEX_FOR.get(sector or "", "NIFTY 500")


def _index_close_on_or_before(series: dict[str, Any], day: str | None) -> float | None:
    dates, closes = series.get("dates") or [], series.get("closes") or []
    best = None
    for d, c in zip(dates, closes):
        if day and d <= day:
            best = c
    return _num(best)


def rs_vs_sector_index(px: dict[str, Any], index: str, series: dict[str, Any] | None) -> dict[str, Any] | None:
    """Stock return over its last 5 / 21 sessions minus the sector index's
    return over the same dates (close-to-close)."""
    if not series or not series.get("dates"):
        return None
    end = str(px.get("last_session") or "")[:10]
    s1, s21 = _num(px.get("ret_5d_pct")), _num(px.get("ret_21d_pct"))
    i_end = _index_close_on_or_before(series, end)
    if not end or i_end is None or end > series["dates"][-1] and (date.fromisoformat(end) - date.fromisoformat(series["dates"][-1])).days > 4:
        return None
    out = {"index": index, "asOf": min(end, series["dates"][-1])}
    for key, sret, frm in (("1w", s1, px.get("d5_from")), ("1m", s21, px.get("d21_from"))):
        i0 = _index_close_on_or_before(series, frm)
        ir = _pct(i_end, i0) if i0 else None
        out[f"stock{key}"] = sret
        out[f"index{key}"] = _r2(ir)
        out[f"rs{key}"] = _r2(sret - ir) if sret is not None and ir is not None else None
    if out["rs1w"] is None and out["rs1m"] is None:
        return None
    return out


def index_returns(series: dict[str, Any] | None) -> dict[str, Any] | None:
    closes = [c for c in ((series or {}).get("closes") or []) if _num(c) is not None]
    if len(closes) < 6:
        return None
    return {"ret1w": _r2(_pct(closes[-1], closes[-6])), "ret1m": _r2(_pct(closes[-1], closes[-22])) if len(closes) >= 22 else None,
            "asOf": (series.get("dates") or [None])[-1]}


def index_strip(series_by_index: dict[str, dict[str, Any]], names: Any) -> list[dict[str, Any]]:
    """2.9.142 (owner, 13 Dec): last close, 1-day, 1-week and 1-month move of the market strip's broad
    indices (NIFTY 50 / Midcap / Smallcap). Display only. An index with under 6 sessions is left out."""
    out = []
    for name in names:
        s = series_by_index.get(name) or {}
        pts = [(d, _num(c)) for d, c in zip(s.get("dates") or [], s.get("closes") or []) if _num(c) is not None]
        if len(pts) < 6:
            continue
        r = index_returns({"dates": [d for d, _ in pts], "closes": [c for _, c in pts]}) or {}
        out.append({"name": name, "last": _r2(pts[-1][1]), "chg1dPct": _r2(_pct(pts[-1][1], pts[-2][1])),
                    "ret1w": r.get("ret1w"), "ret1m": r.get("ret1m"), "asOf": pts[-1][0]})
    return out


def apply_sector_index_rs(items: list[dict[str, Any]], sectors: dict[str, dict[str, Any]],
                          series_by_index: dict[str, dict[str, Any]]) -> None:
    """plus.rsSector per company; sectors[name]['index'] = the index most of
    its members use, with that index's 1W / 1M return."""
    use: dict[str, dict[str, int]] = {}
    for it in items:
        pl = it.get("plus") or {}
        idx = sector_index_for(pl.get("identity"), pl.get("sectorKey"))
        ser = series_by_index.get(idx)
        if ser is None and idx != "NIFTY 500":
            idx, ser = "NIFTY 500", series_by_index.get("NIFTY 500")
        rs = rs_vs_sector_index(pl.get("price") or {}, idx, ser)
        if rs:
            pl["rsSector"] = rs
        if pl.get("sectorKey") and ser is not None:
            use.setdefault(pl["sectorKey"], {}).setdefault(idx, 0)
            use[pl["sectorKey"]][idx] += 1
    for name, counts in use.items():
        idx = max(counts, key=counts.get)
        r = index_returns(series_by_index.get(idx))
        if name in sectors and r:
            sectors[name]["index"] = {"name": idx, **r}


# ---------------------------------------------------------------------------
# 2.9.25 Radar grade: best to worst for the owner who takes only a few PEAD
# trades. Display only: it orders the Radar and explains why; no entry or
# exit rule reads it.
# ---------------------------------------------------------------------------

RADAR_TIERS = (("A", "Best: take on the trigger"), ("B", "Good: wait for the trigger"),
               ("C", "Watch only"), ("D", "Weak: skip for now"))
FRESH_ENTRY = {"ENTRY_EARLY", "ENTRY_PULLBACK", "ENTRY_BREAKOUT"}
NO_TRADE_SIGNALS = {"NO_ENTRY", "BELOW_MCAP", "SURVEILLANCE"}   # 2.9.94
MAX_CHASE_PCT = 3.0            # owner's rule: buy no more than 3% above the trigger
READY = {"NEAR_ENTRY", "PULLBACK_ZONE"}


GRADE_CLOSE_TOP_PCT = 70.0   # result day closed in the top 30% of its range
GRADE_NEAR_HIGH_PCT = 10.0   # within 10% of the 52-week high
GRADE_FAR_HIGH_PCT = 25.0    # 25% or more below it
GRADE_RUNUP_PCT = 10.0       # 20-day rise into the result


def radar_grade(item: dict[str, Any], *, min_mcap_cr: float = 1000.0, last_price: Any = None) -> dict[str, Any]:
    """Score 0-100 and tier A-D with the reasons for and against."""
    pl = item.get("plus") or {}
    plan = pl.get("plan") or {}
    px = pl.get("price") or {}
    pc = item.get("priceContext") or {}
    sig = str(plan.get("signal") or "")
    last = _num(last_price) or _num(pc.get("lastClose"))
    entry, sl = _num(plan.get("entry")), _num(plan.get("sl"))
    pros: list[str] = []
    cons: list[str] = []
    score = 0.0

    # 1 How ready the setup is
    if sig in FRESH_ENTRY:
        score += 30; pros.append("entry triggered")
    elif sig in READY:
        score += 22; pros.append("close to its trigger")
    elif sig == "ENTRY_TRIGGERED":
        score += 12; cons.append("entry triggered earlier: buying now is late")
    elif sig == "WATCH":
        score += 8; cons.append("no entry pattern yet")
    elif sig == "WAIT_CONCALL":
        score += 6; cons.append("waiting for the concall")
    elif sig == "EXTENDED":
        score += 4; cons.append("extended above the 21 EMA")
    elif sig == "RISK_TOO_WIDE":
        cons.append("stop too far away")

    # 2 Earnings quality
    st = pl.get("strength")
    if st == "STRONG":
        score += 20; pros.append("strong earnings")
    elif st == "AVERAGE+":
        score += 8; cons.append("earnings only average")
    bucket = (pl.get("bucket") or {}).get("code")
    if bucket in ("CONFIRMATION", "RE_PEAD"):
        score += 8; pros.append("second strong quarter")
    elif bucket == "FRESH_PEAD":
        score += 4

    # 3 Risk from today's price to the stop
    risk_now = None
    if sl is not None and last is not None and last > sl:
        basis = max(last, entry) if entry is not None else last
        risk_now = (basis - sl) / basis * 100
        if risk_now <= 5:
            score += 15; pros.append(f"tight risk {risk_now:.1f}%")
        elif risk_now <= 8:
            score += 8
        elif risk_now <= 10:
            score += 2; cons.append(f"risk {risk_now:.1f}%")
        else:
            score -= 5; cons.append(f"risk {risk_now:.1f}% from here")

    # 4 Reaction on the result
    ret, vol = _num(pc.get("resultDayPct")), _num(pc.get("relativeVolume"))
    if ret is not None and vol is not None and ret >= 4 and vol >= 2:
        score += 5; pros.append(f"reaction {ret:+.1f}% on {vol:.1f}x volume")
    elif ret is not None and ret < 0:
        score -= 5; cons.append(f"fell {abs(ret):.1f}% on the result")

    # 4b (2.9.46, owner-approved 12 Nov 2026) What separated movers from
    # non-movers this quarter: where the result day closed, distance from the
    # 52-week high, climax volume and a run-up into the result.
    cir = _num(px.get("close_in_range_pct"))
    if cir is not None and cir >= GRADE_CLOSE_TOP_PCT and ret is not None and ret > 0:
        score += 6; pros.append("closed near the result-day high")
    d52 = _num(pc.get("distanceFrom52wHighPct"))
    if d52 is not None:
        if d52 >= -GRADE_NEAR_HIGH_PCT:
            score += 6; pros.append("near its 52-week high")
        elif d52 <= -GRADE_FAR_HIGH_PCT:
            score -= 6; cons.append(f"{abs(d52):.0f}% below its 52-week high")
    if px.get("hv_label") in ("HVY", "HVE"):
        score -= 6; cons.append("climax volume on the result (highest in a year)")
    runup = _num(pc.get("pre20dPct"))
    if runup is not None and runup >= GRADE_RUNUP_PCT:
        score -= 6; cons.append(f"ran up {runup:.0f}% before the result")
    stage = (px.get("stage") or {}).get("stage")          # 2.9.48: the owner prefers stage 2
    if stage == 2:
        score += 6; pros.append("stage 2 uptrend")
    elif stage == 4:
        score -= 6; cons.append("stage 4 downtrend")

    # 5 Volume behaviour since
    pr = (px.get("pressure") or {}).get("label")
    if pr == "ACCUMULATION":
        score += 6; pros.append("accumulation")
    elif pr == "SELLING":
        score -= 8; cons.append("selling pressure")
    elif pr == "HEAVY_SELLING":
        score -= 15; cons.append("heavy selling")

    # 6 Strength vs its own sector index
    rs = _num((pl.get("rsSector") or {}).get("rs1m"))
    if rs is not None:
        if rs >= 3:
            score += 6; pros.append(f"beats its sector index by {rs:.1f} pp")
        elif rs <= -3:
            score -= 6; cons.append(f"lags its sector index by {abs(rs):.1f} pp")

    # 7 Sector favour
    fav = (pl.get("favour") or {}).get("status")
    if fav == "IN_FAVOUR":
        score += 6; pros.append("sector in favour")
    elif fav == "OUT_OF_FAVOUR":
        score -= 4; cons.append("sector out of favour")
    elif fav == "DETERIORATING":
        score -= 10; cons.append("sector deteriorating")

    # 8 Red flags, concall, size
    flags = plan.get("redFlags") or []
    if flags:
        score -= min(20, 10 * len(flags)); cons.append("; ".join(flags))
    if plan.get("stage") == "STARTER":
        score -= 3; cons.append("concall pending: 1/3 size only")
    mcap = _num(item.get("marketCapCr"))
    small = mcap is None or mcap < min_mcap_cr
    if small:
        score -= 15; cons.append("below the market-cap minimum" if mcap is not None else "market cap unknown")

    score = max(0.0, min(100.0, score))
    actionable = sig in FRESH_ENTRY or sig in READY
    if actionable and score >= 70 and not flags and not small and (risk_now is None or risk_now <= 8):
        tier = "A"
    elif score >= 55 and not small:
        tier = "B"
    elif score >= 40:
        tier = "C"
    else:
        tier = "D"
    # 2.9.94: more than 3% above the trigger is past the owner's buy limit (ARIS 34% above, METROPOLIS 4%, graded B)
    chase = (last / entry - 1) * 100 if (last is not None and entry and (sig in FRESH_ENTRY or sig == "ENTRY_TRIGGERED")) else None
    if chase is not None and chase > MAX_CHASE_PCT and tier in ("A", "B"):
        tier = "C"
        cons.insert(0, f"{chase:.1f}% above the trigger (buy limit {MAX_CHASE_PCT:.0f}%): wait for a pullback")
    # 2.9.94: a stock the plan rules out is never graded "Good" (SANATHAN, EIMCOELECO: base broken, still B)
    if sig in NO_TRADE_SIGNALS:
        tier = "D"
        cons.insert(0, "no entry: " + str(plan.get("why") or sig).rstrip("."))
    elif sig == "DATA_PENDING" and tier in ("A", "B"):
        tier = "C"
        cons.insert(0, "earnings not verified yet")
    return {"score": round(score), "tier": tier, "label": dict(RADAR_TIERS)[tier], "riskNowPct": _r2(risk_now),
            "pros": pros[:6], "cons": cons[:6]}


# ---------------------------------------------------------------------------
# 2.9.28 Closed trades and RSI divergence (weekly / monthly) for open trades.
# Display only.
# ---------------------------------------------------------------------------

def closed_trade_view(pos: dict[str, Any]) -> dict[str, Any] | None:
    """R multiple, % and days held of a closed trade (no quantities: public repo)."""
    e, x, s = _num(pos.get("entryPrice")), _num(pos.get("exitPrice")), _num(pos.get("stop"))
    if e is None or x is None:
        return None
    # 2.9.94: a part sold earlier counts at its own price (GROWW: 43% at 216.73, rest at 225.48 = +1.74R, not +2.05R)
    parts = [(_num(p_.get("fraction")), _num(p_.get("price"))) for p_ in pos.get("partialExits") or [] if isinstance(p_, dict)]
    parts = [(f_, px) for f_, px in parts if f_ and px and 0 < f_ < 1]
    sold = sum(f_ for f_, _ in parts)
    avg_x = x
    if parts and sold < 1:
        avg_x = sum(f_ * px for f_, px in parts) + (1 - sold) * x
    r = (avg_x - e) / (e - s) if s is not None and e > s else None
    try:
        days = (date.fromisoformat(str(pos.get("exitDate"))[:10]) - date.fromisoformat(str(pos.get("entryDate"))[:10])).days
    except ValueError:
        days = None
    return {"symbol": pos.get("symbol"), "entryDate": pos.get("entryDate"), "entryPrice": e, "exitDate": pos.get("exitDate"),
            "exitPrice": x, "avgExit": _r2(avg_x) if parts else None, "stop": s, "r": _r2(r), "pnlPct": _r2(_pct(avg_x, e)), "days": days,
            "setup": pos.get("setup"), "exitNote": pos.get("exitNote")}


def closed_summary(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    rs = [_num(r.get("r")) for r in rows if _num(r.get("r")) is not None]
    if not rows:
        return None
    wins = [r for r in rs if r > 0]
    flat = [r for r in rs if r == 0]          # 2.9.94: AUROPHARMA sold at cost (0.00R) is not a loss
    return {"trades": len(rows), "wins": len(wins), "losses": len(rs) - len(wins) - len(flat), "flat": len(flat),
            "totalR": _r2(sum(rs)) if rs else None, "avgR": _r2(sum(rs) / len(rs)) if rs else None}


# ---------------------------------------------------------------------------
# 2.9.78 Darvas radar (owner, 23 Nov 2026): the owner's second strategy, moved
# from its own dashboard into this page. The 4% screen is the owner's Chartink
# scan (8 conditions, transcribed 18 Oct 2026); the signals are the owner's
# 10 EMA rules from the Darvas daily update. Computed from the engine's own
# daily prices, so no Chartink, TradingView or laptop is needed.
# ---------------------------------------------------------------------------
DARVAS_KEEP_SESSIONS = 8        # a screener hit stays on the radar this many sessions
DARVAS_ZONE_PCT = 2.5           # 10 EMA zone: within 2.5% (owner, 10 Dec 2026: was 2%)
DARVAS_MAX_RISK_PCT = 5.0       # entry only when PDH-to-stop risk is at most 5%
DARVAS_MIN_MCAP_CR = 1000.0


def darvas_hit(o, h, l, c, v, i: int) -> bool:
    """The 4% screen on session i (lists of open/high/low/close/volume, oldest first)."""
    if i < 20 or None in (o[i], h[i], l[i], c[i], v[i], c[i - 1], o[i - 1], v[i - 1]):
        return False
    hi20 = max(x for x in h[i - 20:i] if x is not None)
    sma50 = sum(c[i - 49:i + 1]) / 50 if i >= 49 and None not in c[i - 49:i + 1] else None
    return (c[i] >= c[i - 1] * 1.04                       # 1 up 4% or more
            and v[i] > v[i - 1]                             # 2 volume above yesterday
            and v[i] > 100000                               # 3 at least 1 lakh shares
            and c[i] >= h[i] - (h[i] - l[i]) * 0.25         # 4 closes in the top quarter of the range
            and c[i - 1] <= o[i - 1]                        # 5 yesterday red or flat
            and c[i] >= hi20                                # 6 at or above the prior 20-day high
            and sma50 is not None and c[i] > sma50)         # 7 above the 50-day average (8: market cap, by the caller)


def darvas_signal(o, h, l, c, i: int) -> dict[str, Any] | None:
    """The owner's 10 EMA classification of session i."""
    if i < 21 or None in (h[i], l[i], c[i], h[i - 1]):
        return None
    e10, e20 = _ema_series(c[:i + 1], 10)[-1], _ema_series(c[:i + 1], 20)[-1]
    sma = lambda n: sum(c[i - n + 1:i + 1]) / n if i >= n - 1 else None
    s50, s200 = sma(50), sma(200)
    stage2 = bool(s50 and c[i] > s50 and (s200 is None or s50 > s200))
    dist = (c[i] / e10 - 1) * 100
    upper = c[i] >= l[i] + (h[i] - l[i]) / 2
    tagged = l[i] <= e10 * (1 + DARVAS_ZONE_PCT / 100)
    if not stage2 or c[i] < e20:
        sig = "FAILED"
    elif tagged and upper and c[i] > h[i - 1] and dist > DARVAS_ZONE_PCT:
        sig = "BREAKOUT"
    elif -DARVAS_ZONE_PCT <= dist <= DARVAS_ZONE_PCT and tagged and c[i] >= e10 and upper:
        sig = "REVERSAL"
    elif dist > DARVAS_ZONE_PCT:
        sig = "CAUTION"
    else:
        sig = "WATCH"
    stop = l[i] * 0.998
    risk = (h[i] - stop) / h[i] * 100 if h[i] else None
    return {"signal": sig, "close": _r2(c[i]), "high": _r2(h[i]), "low": _r2(l[i]), "ema10": _r2(e10), "ema20": _r2(e20),
            "sma50": _r2(s50), "sma200": _r2(s200), "distPct": _r2(dist), "stage2": stage2, "pdh": _r2(h[i]),
            "stop": _r2(stop), "riskPct": _r2(risk), "trail": _r2(e10), "newListing": s200 is None}


def darvas_radar(stock: dict[str, Any], dates: list[str], o, h, l, c, v) -> dict[str, Any] | None:
    """One stock's radar row when the 4% screen hit within the last DARVAS_KEEP_SESSIONS sessions."""
    n = len(c)
    if n < 22:
        return None
    idx = [i for i in range(max(21, n - DARVAS_KEEP_SESSIONS), n) if darvas_hit(o, h, l, c, v, i)]
    if not idx:
        return None
    hits = [dates[i] for i in idx]
    # 2.9.79: what each hit day looked like (the scan's own numbers), for the per-session lists
    hit_days = [{"date": dates[i], "close": _r2(c[i]), "changePct": _r2((c[i] / c[i - 1] - 1) * 100),
                 "volX": _r2(v[i] / v[i - 1]) if v[i - 1] else None} for i in idx]
    now, prev = darvas_signal(o, h, l, c, n - 1), darvas_signal(o, h, l, c, n - 2)
    if not now:
        return None
    triggered = bool(prev and prev["signal"] == "REVERSAL" and h[n - 1] > h[n - 2])
    r21 = (c[-1] / c[-22] - 1) * 100 if n >= 22 and c[-22] else None
    return {**stock, **now, "hits": hits, "hitDays": hit_days, "lastHit": hits[-1], "asOf": dates[-1], "ret1mPct": _r2(r21),
            "triggered": triggered, "triggerOf": _r2(h[n - 2]) if triggered else None,
            "triggerStop": _r2(l[n - 2] * 0.998) if triggered else None}


def darvas_sector_rs(heat: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Sector strength against the whole market: median 1-week and 1-month move of the
    sector's liquid stocks minus the median across sectors. Strong / Positive / Mixed / Weak."""
    w = [r["w1"] for r in heat if r.get("w1") is not None]
    m = [r["m1"] for r in heat if r.get("m1") is not None]
    if not w or not m:
        return {}
    mw, mm = median(w), median(m)
    out = {}
    for r in heat:
        if r.get("w1") is None or r.get("m1") is None:
            continue
        dw, dm = r["w1"] - mw, r["m1"] - mm
        label = "STRONG" if dw > 1 and dm > 2 else "POSITIVE" if dw > 0 and dm > 0 else "WEAK" if dw < 0 and dm < 0 else "MIXED"
        out[r["sector"]] = {"label": label, "w1Rel": _r2(dw), "m1Rel": _r2(dm)}
    return out


def darvas_finish(rows: list[dict[str, Any]], sector_rs: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Sector label, entry (REVERSAL with risk <= 5% and sector not weak) and sort order."""
    order = {"REVERSAL": 0, "BREAKOUT": 1, "WATCH": 2, "CAUTION": 3, "FAILED": 4}
    for r in rows:
        rs = sector_rs.get(r.get("sector") or "") or {}
        r["sectorRs"] = rs.get("label")
        ok = r["signal"] == "REVERSAL" and r.get("riskPct") is not None and r["riskPct"] <= DARVAS_MAX_RISK_PCT and rs.get("label") != "WEAK"
        r["entry"] = r["pdh"] if ok else None
    rows.sort(key=lambda r: (not r.get("triggered"), order.get(r["signal"], 9), -(r.get("ret1mPct") or -999)))
    return rows


# ---------------------------------------------------------------------------
# 2.9.76 Earnings quality (owner, 23 Nov 2026): from the same exchange XBRL
# the result was read from. Display only: no grade or plan rule uses it.
#   other income share of pre-tax profit, one-off (exceptional) items,
#   cash conversion (half-year operating cash flow / half-year profit),
#   receivables growth since March against revenue growth.
# ---------------------------------------------------------------------------
QUALITY_OTHER_INCOME_MAX = 30.0     # % of pre-tax profit
QUALITY_ONE_OFF_MAX = 15.0          # % of pre-tax profit (either sign)
QUALITY_CASH_MIN = 0.5              # operating cash flow / profit, half year
QUALITY_RECEIVABLES_GAP = 20.0      # receivables growth above revenue growth, points


def xbrl_quality_facts(doc: bytes, period_end: date) -> dict[str, Any] | None:
    """Quarter, half-year and balance-sheet facts needed for the quality check (crore).
    Non-dimensional contexts only. Returns None for an unreadable document."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(doc)
    except Exception:
        return None
    loc = lambda t: t.rsplit("}", 1)[-1].split(":")[-1]
    ctx, facts, basis = {}, [], ""
    for el in root.iter():
        name = loc(el.tag)
        if name == "context":
            info = {"start": None, "end": None, "instant": None, "dim": False}
            for x in el.iter():
                n = loc(x.tag)
                if n in ("startDate", "endDate", "instant"):
                    try:
                        info[{"startDate": "start", "endDate": "end", "instant": "instant"}[n]] = date.fromisoformat((x.text or "").strip()[:10])
                    except ValueError:
                        pass
                elif n in ("explicitMember", "typedMember"):
                    info["dim"] = True
            ctx[el.attrib.get("id")] = info
            continue
        cref = el.attrib.get("contextRef")
        if not cref:
            continue
        if "NatureOfReport" in name or "StandaloneConsolidated" in name:
            basis = (el.text or "").strip().upper()
            continue
        if el.attrib.get("unitRef") is None:
            continue
        try:
            v = float((el.text or "").replace(",", "").strip())
        except ValueError:
            continue
        facts.append((name, cref, v))

    def pick(names, kind):
        for nm in names:
            for n, c, v in facts:
                info = ctx.get(c) or {}
                if n != nm or info.get("dim"):
                    continue
                if kind == "q" and info.get("start") and info.get("end") and 80 <= (info["end"] - info["start"]).days <= 100 \
                        and abs((info["end"] - period_end).days) <= 3:
                    return v / 1e7
                if kind == "h" and info.get("start") and info.get("end") and 170 <= (info["end"] - info["start"]).days <= 190 \
                        and abs((info["end"] - period_end).days) <= 3:
                    return v / 1e7
                if kind == "now" and info.get("instant") and abs((info["instant"] - period_end).days) <= 3:
                    return v / 1e7
                if kind == "mar" and info.get("instant") and info["instant"].month == 3 and info["instant"].day == 31 \
                        and 150 <= (period_end - info["instant"]).days <= 280:
                    return v / 1e7
        return None

    def recv(kind):
        cur, non, tot = pick(["TradeReceivablesCurrent"], kind), pick(["TradeReceivablesNoncurrent"], kind), pick(["TradeReceivables"], kind)
        return tot if tot is not None else (cur + (non or 0) if cur is not None else None)

    return {"basis": "CONSOLIDATED" if "CONSOLIDATED" in basis else "STANDALONE" if "STANDALONE" in basis else None,
            "otherIncome": pick(["OtherIncome"], "q"), "exceptional": pick(["ExceptionalItemsBeforeTax", "ExceptionalItems"], "q"),
            "pbt": pick(["ProfitBeforeTax"], "q"), "pat": pick(["ProfitLoss"], "q"),
            "cfoH1": pick(["CashFlowsFromUsedInOperatingActivities", "CashFlowsFromUsedInOperatingActivitiesBeforeExtraordinaryItems"], "h"),
            "patH1": pick(["ProfitLoss"], "h"), "pbtH1": pick(["ProfitBeforeTax"], "h"),
            "recvNow": recv("now"), "recvMar": recv("mar")}


def earnings_quality(f: dict[str, Any] | None, revenue_yoy: Any = None) -> dict[str, Any] | None:
    """Flags and a label (CLEAN / WATCH / WEAK) from xbrl_quality_facts. Missing parts stay missing."""
    if not f:
        return None
    pbt, flags, checks = _num(f.get("pbt")), [], {}
    if pbt is not None and pbt > 0:
        oi, ex = _num(f.get("otherIncome")), _num(f.get("exceptional"))
        if oi is not None:
            checks["otherIncomePct"] = _r2(oi / pbt * 100)
            if checks["otherIncomePct"] > QUALITY_OTHER_INCOME_MAX:
                flags.append(f"Other income is {checks['otherIncomePct']:.0f}% of pre-tax profit")
        if ex is not None and ex != 0:
            checks["oneOffPct"] = _r2(ex / pbt * 100)
            if abs(checks["oneOffPct"]) > QUALITY_ONE_OFF_MAX:
                flags.append(f"One-off items {'add' if ex > 0 else 'cut'} {abs(checks['oneOffPct']):.0f}% of pre-tax profit")
    cfo, ph = _num(f.get("cfoH1")), _num(f.get("patH1"))
    if cfo is not None and ph is not None and ph > 0:
        checks["cashConversion"] = _r2(cfo / ph)
        if cfo < 0:
            flags.append("Operating cash flow negative for the half year while profitable")
        elif checks["cashConversion"] < QUALITY_CASH_MIN:
            flags.append(f"Only {checks['cashConversion'] * 100:.0f}% of half-year profit came in as cash")
    rn, rm, ry = _num(f.get("recvNow")), _num(f.get("recvMar")), _num(revenue_yoy)
    if rn is not None and rm and rm > 0:
        checks["receivablesGrowthPct"] = _r2((rn / rm - 1) * 100)
        if ry is not None and checks["receivablesGrowthPct"] > max(25.0, ry + QUALITY_RECEIVABLES_GAP):
            flags.append(f"Receivables up {checks['receivablesGrowthPct']:.0f}% since March against revenue {ry:+.0f}%")
    if not checks:
        return None
    hard = any("negative" in x for x in flags)
    label = "WEAK" if hard or len(flags) >= 2 else "WATCH" if flags else "CLEAN"
    return {"label": label, "flags": flags, "basis": f.get("basis"), **checks}


# ---------------------------------------------------------------------------
# 2.9.73 Peer read-through (owner, 23 Nov 2026): for a company still to
# report, how its industry peers' results and reactions went this quarter.
# Display only.
# ---------------------------------------------------------------------------
def peer_readthrough(items: list[dict[str, Any]], min_reported: int = 2) -> int:
    """plus.readThrough on every unreported item whose industry has >= min_reported reporters.
    STRONG when half or more of the reporters had strong earnings and the median reaction is positive;
    WEAK when under a quarter were strong and the median reaction is negative. Returns how many were set."""
    by: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        ind = str(it.get("industry") or "").strip()
        if ind and it.get("resultsReleased"):
            by.setdefault(ind, []).append(it)
    n = 0
    for it in items:
        if it.get("resultsReleased") or not isinstance(it.get("plus"), dict):
            continue
        ind = str(it.get("industry") or "").strip()
        rep = [r for r in by.get(ind, []) if r.get("symbol") != it.get("symbol")]
        if len(rep) < min_reported:
            it["plus"]["readThrough"] = None
            continue
        reacts = [_num((r.get("priceContext") or {}).get("resultDayPct")) for r in rep]
        reacts = [x for x in reacts if x is not None]
        strong = sum(1 for r in rep if (r.get("plus") or {}).get("strength") == "STRONG")
        med = _r2(median(reacts)) if reacts else None
        share = strong / len(rep)
        label = ("STRONG" if share >= 0.5 and med is not None and med > 0 else
                 "WEAK" if share < 0.25 and med is not None and med < 0 else "MIXED")
        top = sorted(rep, key=lambda r: -(_num((r.get("priceContext") or {}).get("resultDayPct")) or -999))[:4]
        it["plus"]["readThrough"] = {"industry": ind, "reported": len(rep), "strong": strong, "medianReaction": med, "label": label,
                                     "peers": [{"symbol": r.get("symbol"), "reaction": _r2(_num((r.get("priceContext") or {}).get("resultDayPct"))),
                                                "strength": (r.get("plus") or {}).get("strength")} for r in top]}
        n += 1
    return n


# ---------------------------------------------------------------------------
# 2.9.72 Insider and promoter trades (owner, 23 Nov 2026): SEBI PIT
# disclosures (NSE corporates-pit). Promoters, promoter group, directors and
# key managers; open-market buys and sells and pledges. Display only.
# ---------------------------------------------------------------------------
INSIDER_PEOPLE = ("promoter", "director", "key managerial", "kmp", "designated person")


def _pit_date(*vals: Any) -> str | None:
    """First parseable date among the PIT fields ("19-Nov-2026", "19-Nov-2026 18:02", "2026-11-19")."""
    for v in vals:
        head = str(v or "").strip().split(" ")[0]
        for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d"):
            try:
                return _dt.strptime(head, fmt).date().isoformat()
            except ValueError:
                continue
    return None


def parse_insider_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """NSE PIT rows -> {symbol, date, person, role, kind BUY|SELL|PLEDGE|REVOKE, qty, value, afterPct}.
    ESOP allotments, gifts and inter-se transfers are left out: they say nothing about the price."""
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        sym = str(r.get("symbol") or "").strip().upper()
        role = str(r.get("personCategory") or r.get("acqCategory") or "").strip()
        mode = str(r.get("acqMode") or "").strip().lower()
        tx = str(r.get("tdpTransactionType") or r.get("transactionType") or "").strip().lower()
        if not sym or not any(k in role.lower() for k in INSIDER_PEOPLE):
            continue
        if "pledge" in tx or "pledge" in mode:
            kind = "REVOKE" if ("revok" in tx or "release" in tx or "revok" in mode) else "PLEDGE"
        elif "market" in mode and ("buy" in tx or "acqui" in tx or "purchase" in mode):
            kind = "BUY"
        elif "market" in mode and ("sell" in tx or "sale" in tx or "dispos" in tx or "sale" in mode):
            kind = "SELL"
        else:
            continue
        d = _pit_date(r.get("acqtoDt"), r.get("acqfromDt"), r.get("intimDt"), r.get("date"))
        if not d:
            continue
        out.append({"symbol": sym, "date": d, "person": str(r.get("acqName") or "").strip() or None, "role": role,
                    "kind": kind, "qty": _num(r.get("secAcq")), "value": _num(r.get("secVal")),
                    "afterPct": _num(r.get("afterAcqSharesPer"))})
    return out


_PIT_FACT = _re.compile(r'<(?:[\w.-]+:)?(\w+)\b[^>]*?contextRef="([^"]+)"[^>]*>([^<]*)</')


def parse_insider_xbrl(text: str, symbol: str | None = None) -> list[dict[str, Any]]:
    """2.9.80: one NSE insider-trading XBRL filing (Reg 7(2), filed since May 2026) -> rows in the
    old corporates-pit shape, so parse_insider_rows reads both. One row per disclosure context.
    The holding % after the trade is left out: the XBRL gives it as a ratio that filers fill in
    inconsistently (0.001 can mean 0.1% or 0.001%)."""
    ctx: dict[str, dict[str, str]] = {}
    for tag, ref, val in _PIT_FACT.findall(text or ""):
        ctx.setdefault(ref, {})[tag] = val.strip()
    main = next((c for c in ctx.values() if c.get("Symbol")), {})
    sym = str(symbol or main.get("Symbol") or "").strip().upper()
    out = []
    for c in ctx.values():
        if "CategoryOfPerson" not in c:
            continue
        if "equity" not in str(c.get("TypeOfInstrument") or "equity").lower():
            continue
        out.append({"symbol": sym, "personCategory": c.get("CategoryOfPerson"), "acqName": c.get("NameOfThePerson"),
                    "acqMode": c.get("ModeOfAcquisitionOrDisposal"),
                    "tdpTransactionType": c.get("SecuritiesAcquiredOrDisposedTransactionType"),
                    "secAcq": c.get("SecuritiesAcquiredOrDisposedNumberOfSecurity"),
                    "secVal": c.get("SecuritiesAcquiredOrDisposedValueOfSecurity"),
                    "acqfromDt": c.get("DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyFromDate"),
                    "acqtoDt": c.get("DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyToDate"),
                    "intimDt": c.get("DateOfIntimationToCompany")})
    return out


def insider_view(rows: list[dict[str, Any]], days: int = 45) -> dict[str, Any] | None:
    if not rows:
        return None
    rows = sorted(rows, key=lambda d: str(d.get("date")), reverse=True)
    val = lambda k: sum(_num(d.get("value")) or 0 for d in rows if d["kind"] == k)
    buy, sell = val("BUY"), val("SELL")
    pledged = any(d["kind"] == "PLEDGE" for d in rows)
    label = "BUYING" if buy > sell else "SELLING" if sell > buy else None
    return {"label": label, "buyValue": _r2(buy) if buy else None, "sellValue": _r2(sell) if sell else None,
            "pledge": pledged, "rows": rows[:6]}


# ---------------------------------------------------------------------------
# 2.9.71 Shadow portfolio (owner, 23 Nov 2026): every entry the screener logs
# is remembered with the grade it had THAT day (master/shadow_log.json), then
# run through the owner's exit rule. Grade A is the "follow the screener
# perfectly" book. Evidence only.
# ---------------------------------------------------------------------------
def shadow_update(log: dict[str, Any], items: list[dict[str, Any]], today: date) -> int:
    """Adds today's newly logged entries with today's grade. Never rewrites an
    older row (the grade at entry must not drift). Returns how many were added."""
    added = 0
    for it in items:
        plus = it.get("plus") or {}
        tl, g = plus.get("tradeLog") or {}, plus.get("grade") or {}
        t = tl.get("full") or tl.get("starter")
        if not isinstance(t, dict) or t.get("date") != today.isoformat() or not g.get("tier"):
            continue
        key = f"{str(it.get('symbol') or '').upper()}|{t['date']}"
        if key in log:
            continue
        log[key] = {"symbol": str(it.get("symbol") or "").upper(), "date": t["date"], "entry": _num(t.get("entry")),
                    "sl": _num(t.get("sl")), "signal": t.get("signal"), "tier": g.get("tier"), "score": g.get("score")}
        added += 1
    return added


def shadow_view(log: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Each logged entry replayed on its chart; rows by grade at entry, plus the A-grade trades."""
    if not log:
        return None
    by_sym = {str(i.get("symbol") or "").upper(): i for i in items}
    trades = []
    for row in log.values():
        it = by_sym.get(row.get("symbol"))
        if not it:
            continue
        ev = {"symbol": row["symbol"], "plus": {"chart": (it.get("plus") or {}).get("chart"),
                                                "liquidity": (it.get("plus") or {}).get("liquidity"),
                                                "tradeLog": {"full": {"date": row["date"], "entry": row["entry"], "sl": row["sl"], "signal": row.get("signal")}}}}
        for t in backtest_trades([ev]):
            trades.append({**t, "tier": row.get("tier"), "score": row.get("score")})
    out = {"since": min(r["date"] for r in log.values()), "logged": len(log), "measured": len(trades), "rows": []}
    for tier in ("A", "B"):
        rows = (backtest_rules([t for t in trades if t["tier"] == tier]) or {}).get("rows") or []
        if rows:
            out["rows"].append({**rows[0], "group": f"Grade {tier} at entry"})
    out["trades"] = sorted([{k: t.get(k) for k in ("symbol", "entryDate", "signal", "tier", "score", "r", "open", "oneR", "how", "exitOn")}
                            for t in trades if t["tier"] == "A"], key=lambda t: str(t.get("entryDate")), reverse=True)[:40]
    return out


def grade_at_entry(log: dict[str, Any], items: list[dict[str, Any]]) -> int:
    """2.9.110 (owner, 5 Dec: the grade is "a buy today?", so a winner falls from A to C once it runs past the buy
    point): plus.gradeAtEntry = the grade the stock had on the day its entry for THIS result first triggered (from
    master/shadow_log.json, kept since 23 Nov 2026; older entries have no grade and get none). Display only."""
    rows: dict[str, list[dict[str, Any]]] = {}
    for r in (log or {}).values():
        if isinstance(r, dict) and r.get("symbol") and r.get("date") and r.get("tier"):
            rows.setdefault(str(r["symbol"]).upper(), []).append(r)
    n = 0
    for it in items:
        plus = it.get("plus")
        if not isinstance(plus, dict):
            continue
        plus.pop("gradeAtEntry", None)
        since = str(it.get("reactionSession") or "")[:10]
        mine = sorted((r for r in rows.get(str(it.get("symbol") or "").upper(), []) if since and str(r["date"]) >= since),
                      key=lambda r: str(r["date"]))
        if not mine:
            continue
        first, last = mine[0], _num((it.get("priceContext") or {}).get("lastClose"))
        e = _num(first.get("entry"))
        plus["gradeAtEntry"] = {"date": first["date"], "tier": first["tier"], "score": first.get("score"), "entry": e,
                                "signal": first.get("signal"), "times": len(mine),
                                "sincePct": _r2((last / e - 1) * 100) if last and e else None}
        n += 1
    return n


# ---------------------------------------------------------------------------
# 2.9.69 Market regime change push (owner: 23 Nov 2026). Advisory only.
# ---------------------------------------------------------------------------
def regime_alert(old: Any, regime: dict[str, Any] | None) -> tuple[str, str, str] | None:
    """(title, body, ntfy priority) when the label changes into or out of RISK-OFF."""
    new = (regime or {}).get("label")
    if not new or not old or new == old or "RISK-OFF" not in (old, new):
        return None
    r20 = _num((regime or {}).get("ret20dPct"))
    idx = (regime or {}).get("index") or "NIFTY 500"
    tail = f" {idx} {r20:+.1f}% over 20 days." if r20 is not None else ""
    if new == "RISK-OFF":
        return ("Market turned risk-off", f"{(regime or {}).get('note') or 'Index below its averages.'}{tail} "
                "Size new trades smaller (0.5% risk) or skip them; open trades follow their own stops.", "high")
    return (f"Market back to {new.lower()}", f"{(regime or {}).get('note') or ''}{tail} Normal sizing can resume.".strip(), "default")


# ---------------------------------------------------------------------------
# 2.9.66 Concall verdict (owner: "go for all", 23 Nov 2026): the evening check
# reads the call (transcript or outcome filing) and writes
# master/concall_notes.json {"symbols": {SYM: {date, verdict, summary, points,
# guidance, source}}}. Display only: no grade or plan rule uses it.
# ---------------------------------------------------------------------------
CONCALL_VERDICTS = ("POSITIVE", "MIXED", "NEGATIVE")


def concall_verdict(note: Any, result_date: Any) -> dict[str, Any] | None:
    """A note counts only for this quarter's call: dated on or after the result."""
    if not isinstance(note, dict) or note.get("verdict") not in CONCALL_VERDICTS:
        return None
    d, rd = str(note.get("date") or "")[:10], str(result_date or "")[:10]
    if not d or (rd and d < rd):
        return None
    return {"date": d, "verdict": note["verdict"], "summary": note.get("summary"),
            "points": [str(x) for x in (note.get("points") or [])][:5], "guidance": note.get("guidance"),
            "source": note.get("source")}


# ---------------------------------------------------------------------------
# 2.9.64 Smart money (owner: "go for all", 23 Nov 2026): delivery % on the
# result session against the stock's usual, and bulk / block deals. Display
# and filter only.
# ---------------------------------------------------------------------------
HIGH_DELIVERY_X = 1.3        # result-session delivery at least 1.3x the usual ...
HIGH_DELIVERY_MIN = 50.0     # ... and at least half the traded shares


def smart_money(symbol: Any, reaction: Any, deliv: dict[str, dict[str, float]],
                deals: list[dict[str, Any]]) -> dict[str, Any] | None:
    sym, rd = str(symbol or "").upper(), str(reaction or "")[:10]
    series = [(d, m[sym]) for d, m in sorted(deliv.items()) if sym in m]
    react = next((v for d, v in series if d == rd), None)
    before = [v for d, v in series if d < rd] if rd else []
    usual = _r2(median(before)) if len(before) >= 3 else None
    recent = [v for _, v in series[-5:]]
    buys = [d for d in deals if d.get("side") in ("BUY", "B")]
    sells = [d for d in deals if d.get("side") in ("SELL", "S")]
    net = sum(_num(d.get("qty")) or 0 for d in buys) - sum(_num(d.get("qty")) or 0 for d in sells)
    if react is None and not recent and not deals:
        return None
    high = bool(react is not None and usual and react >= usual * HIGH_DELIVERY_X and react >= HIGH_DELIVERY_MIN)
    label = ("BUYING" if (high or net > 0) and net >= 0 else "SELLING" if net < 0 else None)
    return {"reactionDelivPct": _r2(react), "usualDelivPct": usual, "recentDelivPct": _r2(median(recent)) if recent else None,
            "highDelivery": high, "deals": sorted(deals, key=lambda d: str(d.get("date")), reverse=True)[:6],
            "netDealQty": net if deals else None, "label": label}


# ---------------------------------------------------------------------------
# 2.9.63 RS rating and sector rotation (owner: "go for all", 23 Nov 2026).
# Display and filter only: no grade or plan rule uses them.
# ---------------------------------------------------------------------------
def rs_ratings(items: list[dict[str, Any]]) -> int:
    """RS rating 1-99: percentile rank of 2 x the 3-month return plus the
    6-month return (the latest quarter counts twice), across every stock with
    both. A stock missing either gets none. Returns how many were rated.
    2.9.142: also fills plus.rsHist (rs_history)."""
    scored = []
    for it in items:
        px = (it.get("plus") or {}).get("price") or {}
        r63, r126 = _num(px.get("ret_63d_pct")), _num(px.get("ret_126d_pct"))
        if r63 is not None and r126 is not None:
            scored.append((2 * r63 + r126, it))
        elif isinstance(it.get("plus"), dict):
            it["plus"]["rsRating"] = None
    scored.sort(key=lambda t: t[0])
    n = len(scored)
    for i, (_, it) in enumerate(scored):
        it["plus"]["rsRating"] = max(1, min(99, int(i / (n - 1) * 98) + 1)) if n > 1 else None
    rs_history(items, n)
    return n


def rs_history(items: list[dict[str, Any]], rated: int) -> int:
    """2.9.142 (owner, 13 Dec): the RS rating as it stood each week for the last 8 weeks, ranked the
    same way across every stock that has that week's score. plus.rsHist is oldest first and ends
    with today's rsRating; None where a week has no score. A past week is ranked only when at least
    RS_HIST_MIN_SHARE of today's rated stocks have its score (the price rebuild fills them over a
    run or two). Display only: no grade, plan or size rule reads it. Returns how many got a history."""
    cols: list[list[tuple[float, dict[str, Any]]]] = [[] for _ in range(RS_HIST_POINTS)]
    for it in items:
        sc = ((it.get("plus") or {}).get("price") or {}).get("rs_scores") or []
        for j, v in enumerate(sc[:RS_HIST_POINTS]):
            if j and _num(v) is not None:
                cols[j].append((_num(v), it))
    ranks: list[dict[int, int]] = [{} for _ in range(RS_HIST_POINTS)]
    for j in range(1, RS_HIST_POINTS):
        col = sorted(cols[j], key=lambda t: t[0])
        m = len(col)
        if m < 2 or m < RS_HIST_MIN_SHARE * max(rated, 1):
            continue
        for i, (_, it) in enumerate(col):
            ranks[j][id(it)] = max(1, min(99, int(i / (m - 1) * 98) + 1))
    done = 0
    for it in items:
        pl = it.get("plus")
        if not isinstance(pl, dict):
            continue
        now = _num(pl.get("rsRating"))
        past = [ranks[j].get(id(it)) for j in range(RS_HIST_POINTS - 1, 0, -1)]
        if now is None or not any(v is not None for v in past):
            pl["rsHist"] = None
            continue
        pl["rsHist"] = past + [int(now)]
        done += 1
    return done


RS_HIST_MIN_SHARE = 0.8


RS_HALF_BELOW = 50          # 2.9.103: half size when the RS rating is under this


def rs_size(items: list[dict[str, Any]], today: str) -> int:
    """2.9.103 (owner, 4 Dec): every PEAD plan with an entry carries the RS rating; under RS_HALF_BELOW the size is
    halved (logged entries 4 Dec: RS 50+ won 65%, +0.96R a trade; under 50 won 44%, +0.14R). Nothing is skipped.
    Also stamps the rating on entries logged today (for a later scorecard row). Returns how many plans were halved."""
    n = 0
    for it in items:
        plus = it.get("plus") or {}
        plan, rating = plus.get("plan") or {}, _num(plus.get("rsRating"))
        if _num(plan.get("entry")) is not None and _num(plan.get("sl")) is not None and "rsHalf" not in plan:
            half = rating is not None and rating < RS_HALF_BELOW
            plan["rsRating"], plan["rsHalf"] = rating, half
            if half and _num(plan.get("sizeFraction")) is not None:
                plan["sizeFraction"] = _r2(_num(plan["sizeFraction"]) * 0.5)
                n += 1
        for t in (plus.get("tradeLog") or {}).values():
            if isinstance(t, dict) and t.get("date") == today and "rs" not in t:
                t["rs"] = rating
    return n


# ---------------------------------------------------------------------------
# 2.9.103 (owner, 4 Dec: "the gap-up result-day entry on paper only"): Qullamaggie / Stockbee's Episodic Pivot.
# Buy the result day's close when it gapped up 5%+ on 3x+ volume and closed in the upper half of its range, stop
# 1% under that day's low (risk at most 12%); the owner's exit rule. Backtest 4 seasons: 107 trades, positive in
# all four, median +0.23R (average +0.76R, carried by a few big winners). Paper only: no alert, no rule uses it.
# ---------------------------------------------------------------------------
EP_GAP_PCT, EP_RVOL, EP_MAX_RISK_PCT, EP_SINCE = 5.0, 3.0, 12.0, "2026-10-01"


def ep_candidate(it: dict[str, Any]) -> dict[str, Any] | None:
    plus = it.get("plus") or {}
    px, pc = plus.get("price") or {}, it.get("priceContext") or {}
    day = str(it.get("reactionSession") or "")[:10]
    gap, rvol, cir = _num(px.get("gap_pct")), _num(pc.get("relativeVolume")), _num(px.get("close_in_range_pct"))
    o, c, low = _num(px.get("reaction_open")), _num(px.get("reaction_close")), _num(it.get("resultDayLow"))
    if not day or None in (gap, rvol, cir, o, c, low) or (it.get("marketCapCr") or 0) < 1000:
        return None
    if not (gap >= EP_GAP_PCT and rvol >= EP_RVOL and cir >= 50 and c >= o * 0.99):
        return None
    stop = low * 0.99
    risk = (c - stop) / c * 100 if c > stop else None
    if risk is None or risk > EP_MAX_RISK_PCT:
        return None
    return {"symbol": it.get("symbol"), "date": day, "entry": _r2(c), "stop": _r2(stop), "riskPct": _r2(risk),
            "gapPct": _r2(gap), "rvol": _r2(rvol), "rangePct": _r2(cir), "strength": plus.get("strength"),
            "rsRating": plus.get("rsRating"), "liquid": (plus.get("liquidity") or {}).get("pass")}


def _chart_series(plus: dict[str, Any]) -> tuple[list[str], list[float]]:
    ch = plus.get("chart") or {}
    try:
        d0 = date.fromisoformat(str(ch.get("from"))[:10])
    except ValueError:
        return [], []
    dates = [(d0 + timedelta(days=int(k))).isoformat() for k in ch.get("days") or []]
    closes = [_num(x) for x in ch.get("close") or []]
    if len(dates) != len(closes) or any(x is None for x in closes):
        return [], []
    return dates, closes


def ep_refresh(log: dict[str, Any], items: list[dict[str, Any]], today: str) -> tuple[bool, dict[str, Any]]:
    """Adds new gap-up result days, replays every open paper trade with the owner's exit rule. Rows logged on the
    day itself are "live"; rows found later (this season's back-fill) are "replayed". Closed results are frozen."""
    rows = log.setdefault("rows", [])
    have = {(r.get("symbol"), r.get("date")) for r in rows}
    changed = False
    by_sym = {str(it.get("symbol") or ""): it for it in items}
    for it in items:
        cand = ep_candidate(it)
        if cand and cand["date"] >= EP_SINCE and (cand["symbol"], cand["date"]) not in have:
            rows.append({**cand, "logged": today, "replayed": cand["date"] < today})
            have.add((cand["symbol"], cand["date"]))
            changed = True
    view = []
    for r in rows:
        if not r.get("closed"):
            it = by_sym.get(r.get("symbol")) or {}
            dates, closes = _chart_series(it.get("plus") or {})
            sim = simulate_exit_rule(dates, closes, r["date"], r["entry"], r["stop"]) if dates else None
            if sim:
                cost = EP_COST_PCT / 100 * r["entry"] / (r["entry"] - r["stop"])
                cur = {"r": _r2(sim["r"] - cost), "how": sim.get("how"), "exitOn": sim.get("exitOn"),
                       "last": _r2(closes[-1]), "asOf": dates[-1]}
                if not sim["open"]:
                    r.update(closed=True, **cur)
                    changed = True
                else:
                    r.update(**{k: v for k, v in cur.items()})
        view.append(r)
    done = [r for r in view if r.get("r") is not None]
    closed = [r for r in done if r.get("closed")]
    rs = [r["r"] for r in done]
    summary = {"trades": len(done), "closed": len(closed), "open": len(done) - len(closed),
               "won": sum(1 for x in rs if x > 0), "totalR": _r2(sum(rs)) if rs else None,
               "avgR": _r2(sum(rs) / len(rs)) if rs else None,
               "medianR": _r2(sorted(rs)[len(rs) // 2]) if rs else None,
               "live": sum(1 for r in view if not r.get("replayed")), "since": EP_SINCE}
    return changed, {"summary": summary, "rows": sorted(view, key=lambda r: (r.get("date") or "", r.get("symbol") or ""), reverse=True)[:60],
                     "rules": {"gapPct": EP_GAP_PCT, "rvol": EP_RVOL, "maxRiskPct": EP_MAX_RISK_PCT, "costPct": EP_COST_PCT}}


EP_COST_PCT = 0.25


# ---------------------------------------------------------------------------
# 2.9.105 (owner, 5 Dec: "go for 1 2 and 3"): paper tests of the earlier entries from the 8-year backtest
# (2019-26, 1,402 stocks, true BSE / NSE result days, 0.25% costs). Paper only: no alert, no rule uses them.
#  PEAD_DAY0  buy the result-reaction day's close (3:15-3:25 pm) when it closed +2% or more and within 10% of the
#             52-week high; stop 1% under that day's low (at least 1 ATR); risk <= 10%. Backtest +0.64R a trade,
#             positive in every year 2019-2026.
#  PEAD_DAY1  the same, bought on day 2's close when it holds at or above the reaction close: +0.68R, 59% won.
#  DV_4PCT    Darvas: buy the 4% screen day itself (Stage 2, NIFTY 500 above its 50 EMA), stop under that day's
#             low (at least 1 ATR), risk <= 6%: +0.34R a trade vs +0.20R for the 10 EMA pullback; as a portfolio
#             +20% a year vs +12.6% (worst fall 17% vs 29%).
# PEAD rows use the owner's exit rule (with the +3R wide trail); Darvas rows the Darvas v2 exit.
# ---------------------------------------------------------------------------
EARLY_SINCE = "2026-10-01"
EARLY_MIN_REACT_PCT = 2.0
EARLY_PEAD_MAX_RISK_PCT = 10.0
EARLY_DV_MAX_RISK_PCT = 6.0
EARLY_MIN_TURNOVER_CR = 5.0
EARLY_COST_PCT = 0.25
EARLY_KINDS = {"PEAD_DAY0": "PEAD: result-day close", "PEAD_DAY1": "PEAD: day-2 close", "DV_4PCT": "Darvas: the 4% day"}


# ---------------------------------------------------------------------------
# 2.9.109 (owner, 5 Dec: "yes to all"): market gauge, "Today's buys" board, regime sizing, bull-market playbook.
# 8-year study (2019-26): PEAD as it trades made +0.52R a trade when 60%+ of liquid stocks were above their 50-day
# average and +0.06R in mixed markets; one account with the early entries made +25% a year (worst fall 19%) vs +11%
# (33%) for the old rules; sizing 1.5% / 0.75% / no new trades by regime: +26.5%, 2024-26 +19% a year.
# ---------------------------------------------------------------------------
GAUGE_BULL_ABOVE50 = 55.0                      # % of liquid Rs 1,000 Cr+ stocks above their 50-day average
GAUGE_RISK_FACTOR = {"BULL": 1.5, "MIXED": 0.75, "BEAR": 0.0}    # x the risk per trade set on the page (1% default)
GAUGE_MAX_TRADES = {"BULL": 8, "MIXED": 5, "BEAR": 5}            # BEAR: no new trades; open ones are still managed
PEAD_WAIT_FACTOR = {"BULL": 1.5, "MIXED": 0.5, "BEAR": 0.0}      # the waiting PEAD entries (pullback / breakout plans):
                                                                 # full playbook size in a bull market, half the normal
                                                                 # size in a mixed one (+0.06R a trade there), none in a bear
GAUGE_LABEL = {"BULL": "Bull", "MIXED": "Mixed", "BEAR": "Bear"}


def breadth_acc() -> dict[str, dict[str, float]]:
    return {}


def breadth_add(acc: dict[str, dict[str, float]], dates: list[str], o, h, l, c, v, last: int = 11) -> None:
    """Adds one stock's last `last` sessions to the breadth counts (per date: liquid, up4, dn4, above50, hi, lo)."""
    n = len(c)
    for k in range(max(1, n - last), n):
        if None in (c[k], c[k - 1], v[k], v[k - 1]) or c[k - 1] < 20:
            continue
        to = _turnover_cr(c, v, k - 1)
        if to is None or to < EARLY_MIN_TURNOVER_CR:
            continue
        a = acc.setdefault(dates[k], {"liquid": 0, "up4": 0, "dn4": 0, "above50": 0, "hi": 0, "lo": 0, "with50": 0})
        a["liquid"] += 1
        r = c[k] / c[k - 1] - 1
        if r >= 0.04 and v[k] > v[k - 1]:
            a["up4"] += 1
        if r <= -0.04 and v[k] > v[k - 1]:
            a["dn4"] += 1
        if k >= 49 and None not in c[k - 49:k + 1]:
            a["with50"] += 1
            a["above50"] += c[k] > sum(c[k - 49:k + 1]) / 50
        if k >= 250:
            hs = [x for x in h[k - 250:k] if x is not None]
            ls = [x for x in l[k - 250:k] if x is not None]
            if hs and c[k] >= max(hs):
                a["hi"] += 1
            if ls and c[k] <= min(ls):
                a["lo"] += 1


def market_gauge(acc: dict[str, dict[str, float]], index_dates: list[str], index_closes: list[float],
                 base_risk_pct: float = 1.0) -> dict[str, Any] | None:
    """BULL: NIFTY 500 above its 200-day and 50-day averages and 55%+ of liquid stocks above their 50-day;
    BEAR: the index under both averages; MIXED otherwise (the 8-year study's definition)."""
    days = sorted(d for d, a in acc.items() if a["liquid"] >= 100)
    if not days or len(index_closes) < 200:
        return None
    day = days[-1]
    a = acc[day]
    k = max((i for i, d in enumerate(index_dates) if str(d)[:10] <= day), default=None)
    if k is None or k < 199:
        return None
    close = index_closes[k]
    e50 = _ema_series(index_closes[:k + 1], 50)[-1]
    s200 = sum(index_closes[k - 199:k + 1]) / 200
    above50 = a["above50"] / a["with50"] * 100 if a["with50"] else None
    last10 = days[-10:]
    up10, dn10 = sum(acc[d]["up4"] for d in last10), sum(acc[d]["dn4"] for d in last10)
    hi10, lo10 = sum(acc[d]["hi"] for d in last10), sum(acc[d]["lo"] for d in last10)
    ab_e, ab_s = close > e50, close > s200
    if ab_e and ab_s and above50 is not None and above50 >= GAUGE_BULL_ABOVE50:
        reg = "BULL"
    elif not ab_e and not ab_s:
        reg = "BEAR"
    else:
        reg = "MIXED"
    need = []
    if reg != "BULL":
        if not ab_s:
            need.append(f"the NIFTY 500 back above its 200-day average ({s200:,.0f})")
        if not ab_e:
            need.append(f"the NIFTY 500 back above its 50-day EMA ({e50:,.0f})")
        if above50 is None or above50 < GAUGE_BULL_ABOVE50:
            need.append(f"{GAUGE_BULL_ABOVE50:.0f}% of stocks above their 50-day average (now {above50:.0f}%)" if above50 is not None
                        else f"{GAUGE_BULL_ABOVE50:.0f}% of stocks above their 50-day average")
    risk = round(base_risk_pct * GAUGE_RISK_FACTOR[reg], 2)
    note = {"BULL": "Breakouts and result moves work best now: full size, up to 8 trades, let winners run.",
            "MIXED": "Some setups work, many fail: smaller size, 5 trades at most, the early entries first.",
            "BEAR": "Most breakouts fail: no new trades; manage the open ones."}[reg]
    return {"asOf": day, "regime": reg, "label": GAUGE_LABEL[reg], "riskFactor": GAUGE_RISK_FACTOR[reg], "riskPct": risk,
            "maxTrades": GAUGE_MAX_TRADES[reg], "newTrades": reg != "BEAR", "peadWaitFactor": PEAD_WAIT_FACTOR[reg],
            "above50Pct": _r2(above50), "liquid": a["liquid"], "up4_10d": up10, "dn4_10d": dn10,
            "ratio10": _r2(up10 / max(dn10, 1)), "highs10d": hi10, "lows10d": lo10,
            "index": {"close": _r2(close), "ema50": _r2(e50), "sma200": _r2(s200), "aboveEma50": ab_e, "aboveSma200": ab_s},
            "note": note, "toBull": need, "bullAbove50": GAUGE_BULL_ABOVE50}


def regime_size(items: list[dict[str, Any]], gauge: dict[str, Any] | None) -> int:
    """The waiting PEAD plans (entry and stop set) carry the market's size: plan.regime, plan.regimeFactor (x the risk
    per trade set on the page: 1.5 bull, 0.5 mixed, 0 bear) and plan.regimeBlock in a bear market. sizeFraction (RS
    half, starter) is left as it is; the page multiplies both. Returns how many plans got a factor below 1."""
    if not gauge or gauge.get("regime") not in PEAD_WAIT_FACTOR:
        return 0
    reg = gauge["regime"]
    f = PEAD_WAIT_FACTOR[reg]
    n = 0
    for it in items:
        plan = ((it.get("plus") or {}).get("plan")) or {}
        if _num(plan.get("entry")) is None or _num(plan.get("sl")) is None:
            continue
        plan.update(regime=reg, regimeFactor=f, regimeBlock=f == 0)
        n += f < 1
    return n


def gauge_alert(prev: str | None, gauge: dict[str, Any] | None) -> tuple[str, str, str] | None:
    """(title, body, prio) when the market gauge moves to another regime (none on the first reading)."""
    if not gauge or not prev or prev == gauge.get("regime"):
        return None
    reg = gauge["regime"]
    a50 = gauge.get("above50Pct")
    facts = (f"{a50:.0f}% of liquid stocks above their 50-day average; " if a50 is not None else "") + \
        f"NIFTY 500 {'above' if gauge['index']['aboveSma200'] else 'below'} its 200-day and " \
        f"{'above' if gauge['index']['aboveEma50'] else 'below'} its 50-day EMA."
    body = {"BULL": "Bull market: risk 1.5% a trade, up to 8 trades; the PEAD waiting entries are back at full size. ",
            "MIXED": "Mixed market: risk 0.75% a trade on the three early entries, the PEAD waiting entries at half size, "
                     "5 trades at most. ",
            "BEAR": "Bear market: no new trades. Manage the open ones with their stops. "}[reg] + facts
    return f"Market gauge: {GAUGE_LABEL[prev] if prev in GAUGE_LABEL else prev} -> {GAUGE_LABEL[reg]}", body, \
        "high" if reg == "BEAR" or prev == "BEAR" else "default"


# ---------------------------------------------------------------------------
# 2.9.112 (owner, 5 Dec: "go for whichever you want, but should help"): the EVIDENCE score. The A/B/C/D grade
# was built by judgement; this is built from what made money in the 8-year test (2019-26, true result days,
# the PEAD exit rule, 0.25% costs). Chosen on 2019-2023, checked on 2024-2026 (not used to choose it):
#   waiting PEAD entries   score 2+ : +0.13R a trade   0..1 : +0.01R   below 0 : -0.15R (negative in each year)
#   day-2 entries          score 2+ : +0.31R           0..1 : +0.23R   below 0 : -0.08R
#   result-day close       score 2+ : +0.21R           0..1 : +0.11R   below 0 : -0.09R
# One account (8 trades in a bull market, 5 otherwise, regime sizing): the live set +15.6% a year (worst fall 24%,
# 2024-26 +7.5%); board entries with evidence 0+ taken best first, waiting PEAD only at 2+ and last in line
# +26.7% (19%; 2024-26 +22.2%); with the swap rule below +31.4% (17%; 2024-26 +27.6%).
# ---------------------------------------------------------------------------
EVIDENCE_A_MIN = 2              # an A grade, and a waiting PEAD entry that is traded, needs evidence +2 or more
EVIDENCE_BOARD_MIN = 0          # day-2 and gap entries need evidence 0 or more
SWAP_MIN_SESSIONS, SWAP_MAX_R = 10, 0.5   # at the trade limit: sell the weakest trade held 10+ sessions under +0.5R


def industry_ranks(items: list[dict[str, Any]]) -> dict[str, float]:
    """Industry percentile 0-100 (100 = strongest): median of 2 x 3-month + 6-month return of its liquid members,
    ranked among industries with 3+ members (the 8-year test's industry RS)."""
    by: dict[str, list[float]] = {}
    for it in items:
        px = (it.get("plus") or {}).get("price") or {}
        r63, r126, ind = _num(px.get("ret_63d_pct")), _num(px.get("ret_126d_pct")), it.get("industry")
        if ind and r63 is not None and r126 is not None and ((it.get("plus") or {}).get("liquidity") or {}).get("pass"):
            by.setdefault(str(ind), []).append(2 * r63 + r126)
    ms = sorted((sorted(v)[len(v) // 2], k) for k, v in by.items() if len(v) >= 3)
    n = len(ms)
    return {k: 100.0 * i / max(1, n - 1) for i, (_, k) in enumerate(ms)}


IND_TRAIL_OFFSETS = (30, 15, 5, 0)   # 2.9.165: sessions back for the industry rank trail (multiples of RS_HIST_STEP)


def industry_rank_trail(items: list[dict[str, Any]], as_of: Any = None) -> dict[str, Any]:
    """2.9.165 (owner, 21 Dec: "All four"): each industry's rank (1 = strongest) 30, 15 and 5 sessions ago and today,
    on the same measure as industry_ranks (median of 2 x 3-month + 6-month return of its liquid members, 3+ members).
    Past points use the stored RS scores (plus.price.rs_scores, one every RS_HIST_STEP sessions); a past point is ranked
    only when RS_HIST_MIN_SHARE of today's members have its score. Display only: no grade, plan or size rule reads it."""
    by: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        ind = it.get("industry")
        if ind and ((it.get("plus") or {}).get("liquidity") or {}).get("pass"):
            by.setdefault(str(ind), []).append(it)

    def score(it: dict[str, Any], off: int) -> float | None:
        px = (it.get("plus") or {}).get("price") or {}
        if off == 0:
            r63, r126 = _num(px.get("ret_63d_pct")), _num(px.get("ret_126d_pct"))
            if r63 is not None and r126 is not None:
                return 2 * r63 + r126
        sc, j = px.get("rs_scores") or [], off // RS_HIST_STEP
        return _num(sc[j]) if off % RS_HIST_STEP == 0 and j < len(sc) else None

    cols: list[dict[str, int]] = []
    counts: list[int | None] = []
    base = None
    for off in IND_TRAIL_OFFSETS[::-1]:                 # today first, so its member count is the base
        meds, have = [], 0
        for ind, lst in by.items():
            vals = sorted(v for v in (score(it, off) for it in lst) if v is not None)
            have += len(vals)
            if len(vals) >= 3:
                meds.append((vals[len(vals) // 2], ind))
        if base is None:
            base = have
        if not meds or have < RS_HIST_MIN_SHARE * max(base, 1):
            cols.append({})
            counts.append(None)
            continue
        meds.sort()                                     # same order as industry_ranks (ties by name), strongest last
        cols.append({ind: len(meds) - i for i, (_, ind) in enumerate(meds)})
        counts.append(len(meds))
    cols, counts = cols[::-1], counts[::-1]
    names = sorted(set().union(*cols)) if cols else []
    return {"asOf": str(as_of)[:10] if as_of else None, "offsets": list(IND_TRAIL_OFFSETS), "n": counts,
            "ranks": {k: [c.get(k) for c in cols] for k in names}}


TREND_SESSIONS = 120        # 2.9.165: sessions of the equal-weight index used for the trend age
TREND_WARM = 20             # first sessions only warm the EMAs up; a cross is looked for after them
TREND_MIN_MEMBERS = 3


def group_trend(groups: dict[str, list[dict[str, float]]], min_members: int = TREND_MIN_MEMBERS,
                length: int = TREND_SESSIONS) -> dict[str, dict[str, Any]]:
    """2.9.165 (owner, 21 Dec: "All four"): trend age of each industry or sector. groups maps a name to its liquid
    members' closes by date. Index = equal-weight average daily return of the members that traded both sessions; the
    10 and 20 EMAs of that index; age = sessions since the 10 EMA last crossed the 20 EMA (0 = at the last close).
    up = the 10 EMA is above the 20 EMA now. atLeast = no cross after the warm-up, so the age is a lower bound.
    Display only: no rule reads it."""
    cnt: dict[str, int] = {}
    for members in groups.values():
        for m in members:
            for d in m:
                cnt[d] = cnt.get(d, 0) + 1
    if not cnt:
        return {}
    top = max(cnt.values())
    cal = sorted(d for d, k in cnt.items() if k >= 0.5 * top)[-length:]
    if len(cal) < TREND_WARM + 10:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for name, members in groups.items():
        if len(members) < min_members:
            continue
        idx = [100.0]
        for a, b in zip(cal, cal[1:]):
            rets = [m[b] / m[a] - 1 for m in members if m.get(a) and m.get(b)]
            idx.append(idx[-1] * (1 + sum(rets) / len(rets)) if len(rets) >= 2 else idx[-1])
        e10, e20 = _ema_series(idx, 10), _ema_series(idx, 20)
        up = [e10[i] > e20[i] for i in range(len(idx))]
        last = len(idx) - 1
        cross = next((i for i in range(last, TREND_WARM, -1) if up[i] != up[i - 1]), None)
        out[name] = {"up": up[last], "age": last - (cross if cross is not None else TREND_WARM),
                     "since": cal[cross] if cross is not None else None, "atLeast": cross is None,
                     "n": len(members), "gapPct": _r2((e10[last] / e20[last] - 1) * 100) if e20[last] else None,
                     "asOf": cal[-1]}
    return out


def evidence_parts(dates: list[str], h, c, r: int, rs_rating: Any, industry_pct: Any) -> dict[str, Any] | None:
    """The five checks at session r (the result-reaction day for a PEAD entry)."""
    if r < 61 or c[r] is None or c[r - 1] is None or c[r - 61] is None:
        return None
    hs = [x for x in h[max(0, r - 251):r + 1] if x is not None]
    cs = [x for x in c[:r + 1]]
    checks = []
    if hs:
        below = (1 - c[r] / max(hs)) * 100
        checks.append({"key": "near", "pts": 1 if below <= 10 else -1 if below > 25 else 0,
                       "text": f"{below:.1f}% below the 52-week high" + (" (+1: within 10%)" if below <= 10 else " (-1: 25%+ below)" if below > 25 else "")})
    if r >= 220 and None not in cs[r - 219:]:
        s50, s150, s200 = sum(cs[r - 49:]) / 50, sum(cs[r - 149:]) / 150, sum(cs[r - 199:]) / 200
        s200p = sum(cs[r - 219:r - 19]) / 200
        st2 = cs[r] > s50 > s150 > s200 and s200 > s200p
        checks.append({"key": "stage2", "pts": 1 if st2 else 0, "text": "Stage 2 uptrend (+1)" if st2 else "not in a Stage 2 uptrend"})
    rs = _num(rs_rating)
    if rs is not None:
        checks.append({"key": "rs", "pts": 1 if rs >= 80 else -1 if rs < 50 else 0,
                       "text": f"RS rating {rs:.0f}" + (" (+1: 80+)" if rs >= 80 else " (-1: under 50)" if rs < 50 else "")})
    m60 = (c[r - 1] / c[r - 61] - 1) * 100
    checks.append({"key": "m60", "pts": -1 if m60 < 0 else 0,
                   "text": f"{m60:+.1f}% over the 60 sessions before" + (" (-1: falling)" if m60 < 0 else "")})
    ip = _num(industry_pct)
    if ip is not None:
        checks.append({"key": "industry", "pts": -1 if ip < 33.4 else 0,
                       "text": f"industry ranks {ip:.0f} of 100" + (" (-1: bottom third)" if ip < 33.4 else "")})
    return {"score": sum(x["pts"] for x in checks), "known": len(checks), "of": 5, "asOf": dates[r], "checks": checks}


def apply_evidence(items: list[dict[str, Any]], ev: dict[str, dict[str, Any]]) -> dict[str, int]:
    """plus.evidence from the scan; the grade is capped by it (A needs +2, B needs 0+, otherwise C at best) and a
    waiting PEAD plan below +2 is watch only (plan.evidenceBlock: no size, no alert). Returns counts."""
    out = {"withEvidence": 0, "capped": 0, "blocked": 0}
    for it in items:
        plus = it.get("plus")
        if not isinstance(plus, dict):
            continue
        e = (ev or {}).get(str(it.get("symbol") or "").upper())
        if not e or str(e.get("asOf") or "") != str(it.get("reactionSession") or "")[:10]:
            plus.pop("evidence", None)
            continue
        plus["evidence"] = e
        out["withEvidence"] += 1
        g, sc = plus.get("grade"), e["score"]
        if isinstance(g, dict) and g.get("tier") in ("A", "B"):
            cap = "A" if sc >= EVIDENCE_A_MIN else "B" if sc >= 0 else "C"
            if "ABCD".index(g["tier"]) < "ABCD".index(cap):
                g["evidenceCap"] = g["tier"]
                g["tier"], g["label"] = cap, dict(RADAR_TIERS)[cap]
                g.setdefault("cons", []).insert(0, f"evidence {sc:+d}: an A needs +{EVIDENCE_A_MIN}" if cap == "B"
                                                else f"evidence {sc:+d}: what made money in 8 years is missing")
                out["capped"] += 1
        plan = plus.get("plan") or {}
        if _num(plan.get("entry")) is not None and _num(plan.get("sl")) is not None:
            plan["evidence"] = sc
            plan["evidenceBlock"] = sc < EVIDENCE_A_MIN
            out["blocked"] += sc < EVIDENCE_A_MIN
    return out


def apply_hands(items: list[dict[str, Any]]) -> int:
    """2.9.113 (owner, 5 Dec: "do what is better"): WEAK strong-hands = a waiting PEAD plan is watch only
    (plan.handsBlock) and an A grade drops to B. 8-year test (1,974 waiting entries with a label): weak +0.17R a
    trade vs +0.36R strong / +0.47R mixed; at evidence +2 in 2024-26 weak -0.27R vs strong +0.44R / mixed +0.14R;
    this season's logged entries weak +0.23R (won 46%) vs +0.5R. Strong is no better than mixed, so only weak counts.
    One account with the live rules: +33.5% a year without the weak ones vs +31.4% (2024-26 +31.6% vs +27.6%)."""
    n = 0
    for it in items:
        plus = it.get("plus")
        if not isinstance(plus, dict):
            continue
        weak = (plus.get("hands") or {}).get("label") == "WEAK"
        plan = plus.get("plan") or {}
        if _num(plan.get("entry")) is not None and _num(plan.get("sl")) is not None:
            plan["handsBlock"] = weak
            n += weak
        g = plus.get("grade")
        if weak and isinstance(g, dict) and g.get("tier") == "A":
            g["handsCap"] = "A"
            g["tier"], g["label"] = "B", dict(RADAR_TIERS)["B"]
            g.setdefault("cons", []).insert(0, "weak hands since the result: an A needs hands that are not weak")
    return n


def swap_candidate(positions: list[dict[str, Any]], prices: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The open trade to sell when a better signal needs its place: held SWAP_MIN_SESSIONS+ sessions and under
    SWAP_MAX_R now (lowest R first). 8-year test: +31-33% a year vs +26% for holding (every setting from 8 to 12
    sessions and 0 to +1R helped)."""
    best = None
    for p in positions or []:
        e, s0 = _num(p.get("entryPrice")), _num(p.get("initialStop"))
        held = _num(p.get("sessionsHeld"))
        last = _num(((prices or {}).get(str(p.get("symbol") or "").upper()) or {}).get("price")) or _num(p.get("lastClose"))
        if None in (e, s0, held, last) or e <= s0 or held < SWAP_MIN_SESSIONS:
            continue
        r = (last - e) / (e - s0)
        if r < SWAP_MAX_R and (best is None or r < best["r"]):
            best = {"symbol": p.get("symbol"), "held": int(held), "r": _r2(r), "price": _r2(last)}
    return best


def add_rule_exits(rows: list[dict[str, Any]], items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """2.9.112: each closed PEAD trade with what the exit rule would have done from the same entry and stop (daily
    closes from the stock's chart; nothing when the chart does not cover the entry). Returns the totals."""
    by = {}
    for it in items or []:
        by.setdefault(str(it.get("symbol") or "").upper(), it)
    you = rule = 0.0
    n = 0
    for r in rows or []:
        it = by.get(str(r.get("symbol") or "").upper())
        e, st = _num(r.get("entryPrice")), _num(r.get("stop"))
        if not it or e is None or st is None or e <= st or "DARVAS" in str(r.get("setup") or "").upper():
            continue
        dates, closes = _chart_series(it.get("plus") or {})
        if not dates or str(r.get("entryDate")) < dates[0]:
            continue
        sim = simulate_exit_rule(dates, closes, str(r.get("entryDate")), e, st)
        if not sim:
            continue
        r["rule"] = {"r": _r2(sim["r"]), "how": sim.get("how"), "exitOn": sim.get("exitOn"), "open": bool(sim.get("open"))}
        if _num(r.get("r")) is not None:
            you += _num(r["r"])
            rule += sim["r"]
            n += 1
    return {"trades": n, "youR": _r2(you), "ruleR": _r2(rule)} if n else None


BOARD_REPLAY_KIND = {"d2": "PEAD_DAY1", "peg": "PEAD_DAY0", "dv4": "DV_4PCT"}   # which exit rule replays it


def board_log_merge(log: dict[str, Any], board: dict[str, Any] | None) -> int:
    """2.9.112: today's buy board as the live job saw it (live.json "board".log) -> master/board_log.json. Only the
    entries that still qualified at 3:15 pm or later (a buy was possible) become rows, at that first price."""
    if not board or not board.get("date") or not isinstance(board.get("log"), dict):
        return 0
    rows = log.setdefault("rows", [])
    have = {(r.get("date"), r.get("symbol"), r.get("kind")) for r in rows}
    n = 0
    for e in board["log"].values():
        key = (board["date"], e.get("symbol"), e.get("kind"))
        if key in have or e.get("buyPrice") is None or e.get("buyStop") is None or e.get("kind") not in BOARD_REPLAY_KIND:
            continue
        rows.append({"date": board["date"], "symbol": e["symbol"], "kind": e["kind"], "entry": e["buyPrice"], "stop": e["buyStop"],
                     "at": e.get("buyAt"), "first": e.get("first"), "evidence": e.get("evidence"), "alerted": e.get("alerted"),
                     "held": e.get("held"), "regime": board.get("regime")})
        have.add(key)
        n += 1
    return n


def board_log_refresh(log: dict[str, Any], bars: dict[str, tuple]) -> dict[str, Any]:
    """Replays the open rows with the matching exit rule and returns the page view."""
    for r in log.get("rows") or []:
        b = bars.get(r.get("symbol"))
        if r.get("closed") or not b or r.get("asOf") == b[0][-1]:
            continue
        tmp = {"kind": BOARD_REPLAY_KIND[r["kind"]], "date": r["date"], "entry": r["entry"], "stop": r["stop"]}
        _early_replay(tmp, b)
        r.update({k: tmp.get(k) for k in ("r", "how", "exitOn", "halfOn", "last", "asOf", "closed") if k in tmp})
    return board_log_view(log)


def board_log_view(log: dict[str, Any]) -> dict[str, Any]:
    rows = [r for r in log.get("rows") or [] if r.get("r") is not None]
    def summ(g):
        rs = [r["r"] for r in g]
        return {"trades": len(g), "closed": sum(1 for r in g if r.get("closed")), "won": sum(1 for x in rs if x > 0),
                "totalR": _r2(sum(rs)) if rs else None, "avgR": _r2(sum(rs) / len(rs)) if rs else None}
    return {"since": (log.get("since") or min((r["date"] for r in log.get("rows") or []), default=None)),
            "logged": len(log.get("rows") or []), "all": summ(rows),
            "kinds": {k: summ([r for r in rows if r["kind"] == k]) for k in BOARD_REPLAY_KIND},
            "rows": sorted(rows, key=lambda r: (r["date"], r["symbol"]), reverse=True)[:30],
            "costPct": EARLY_COST_PCT}


def board_evidence_base(dates: list[str], h, c, rs_rating: Any, industry_pct: Any) -> dict[str, Any] | None:
    """For a live gap tomorrow: everything but the near-high check (done live with tomorrow's price)."""
    n = len(c)
    e = evidence_parts(dates, h, c, n - 1, rs_rating, industry_pct)
    if not e:
        return None
    hs = [x for x in h[max(0, n - 252):] if x is not None]
    base = sum(x["pts"] for x in e["checks"] if x["key"] != "near")
    return {"base": base, "hi52": max(hs) if hs else None}


def evidence_live(base: dict[str, Any] | None, price: Any) -> int | None:
    p = _num(price)
    if not base or p is None or not base.get("hi52"):
        return None
    below = (1 - p / base["hi52"]) * 100
    return base["base"] + (1 if below <= 10 else -1 if below > 25 else 0)


def d2_candidate(symbol: str, dates: list[str], o, h, l, c, v, reaction_day: str, latest: str | None = None) -> dict[str, Any] | None:
    """Tomorrow's PEAD day-2 entry when today (the last bar) was the result-reaction day: +2%+, within 10% of the
    52-week high, liquid. Bought tomorrow at 3:15-3:25 pm if the price holds at or above today's close."""
    if not dates or dates[-1] != reaction_day or (latest and dates[-1] != latest):     # 2.9.162: a frozen history ends in the past
        return None
    r = len(c) - 1
    if r < 21 or None in (c[r], c[r - 1], h[r], l[r]) or c[r - 1] <= 0:
        return None
    react = (c[r] / c[r - 1] - 1) * 100
    to = _turnover_cr(c, v, r - 1)
    hi = max((x for x in h[max(0, r - 249):r + 1] if x is not None), default=None)
    below = (1 - c[r] / hi) * 100 if hi else None
    atr = _tr_mean(h, l, c, r)
    if react < EARLY_MIN_REACT_PCT or to is None or to < EARLY_MIN_TURNOVER_CR or c[r - 1] < 20 or below is None \
            or below > NEAR_HIGH_PCT or not atr:
        return None
    return {"symbol": symbol, "kind": "D2", "reactionDate": reaction_day, "reactionClose": _r2(c[r]), "reactionLow": _r2(l[r]),
            "stopBase": _r2(l[r] * 0.99), "atr": _r2(atr), "reactPct": _r2(react), "belowHighPct": _r2(max(0.0, below)),
            "stopAtClose": _r2(min(l[r] * 0.99, c[r] - atr)), "riskAtClosePct": _r2((c[r] - min(l[r] * 0.99, c[r] - atr)) / c[r] * 100)}


def d2_live(cand: dict[str, Any], price: float | None) -> dict[str, Any] | None:
    if price is None or price < cand["reactionClose"]:
        return None
    stop = min(cand["stopBase"], price - cand["atr"])
    risk = (price - stop) / price * 100
    if not 0 < risk <= EARLY_PEAD_MAX_RISK_PCT:
        return None
    return {"price": _r2(price), "stop": _r2(stop), "riskPct": _r2(risk)}


def dv4_state(symbol: str, dates: list[str], o, h, l, c, v) -> dict[str, Any] | None:
    """A stock that can give the Darvas 4% day TOMORROW: today red or flat, Stage 2, liquid. The live check needs only
    tomorrow's candle (dv4_live repeats the 4% screen and the Stage 2 test with tomorrow's price)."""
    n = len(c)
    i = n - 1
    if n < 222 or None in c[i - 220:] or None in (o[i], h[i], l[i], v[i]) or c[i] < 20 or c[i] > o[i]:
        return None
    s50, s150 = sum(c[i - 49:i + 1]) / 50, sum(c[i - 149:i + 1]) / 150
    s200, s200p = sum(c[i - 199:i + 1]) / 200, sum(c[i - 219:i - 19]) / 200
    if not (c[i] > s50 > s150 > s200 and s200 > s200p):
        return None
    to, atr = _turnover_cr(c, v, i), _tr_mean(h, l, c, i)
    if to is None or to < EARLY_MIN_TURNOVER_CR or not atr:
        return None
    hs = [x for x in h[i - 19:i + 1] if x is not None]
    trs = [max(h[k] - l[k], abs(h[k] - c[k - 1]), abs(l[k] - c[k - 1])) for k in range(i - 12, i + 1)
           if None not in (h[k], l[k], c[k - 1])]
    return {"symbol": symbol, "kind": "DV4", "asOf": dates[i], "prevClose": c[i], "prevVolume": v[i],
            "hi20": max(hs), "sum49": round(sum(c[i - 48:i + 1]), 4), "sum149": round(sum(c[i - 148:i + 1]), 4),
            "sum199": round(sum(c[i - 198:i + 1]), 4), "s200prev": round(sum(c[i - 218:i - 18]) / 200, 4),
            "atr": _r2(atr), "tr13": round(sum(trs), 4), "trN": len(trs)}


def dv4_live(st: dict[str, Any], q: dict[str, Any], market_ok: bool | None) -> dict[str, Any] | None:
    """Today's candle so far against the 4% screen (rules 1-7) + Stage 2; the buy is at the close (3:15-3:25 pm)."""
    price, hi, lo, vol = _num(q.get("price")), _num(q.get("high")), _num(q.get("low")), _num(q.get("volume"))
    if None in (price, hi, lo, vol) or market_ok is False:
        return None
    s50, s150, s200 = (st["sum49"] + price) / 50, (st["sum149"] + price) / 150, (st["sum199"] + price) / 200
    ok = (price >= st["prevClose"] * 1.04 and vol > st["prevVolume"] and vol > 100000
          and price >= hi - (hi - lo) * 0.25 and price >= st["hi20"] and price > s50
          and price > s50 > s150 > s200 and s200 > st["s200prev"] and hi - lo >= 0.01 * price)
    if not ok:
        return None
    tr = max(hi - lo, abs(hi - st["prevClose"]), abs(lo - st["prevClose"]))
    atr = (st["tr13"] + tr) / (st["trN"] + 1) if st.get("trN") else st["atr"]   # the 14-day ATR including today
    stop = min(lo * 0.995, price - atr)
    risk = (price - stop) / price * 100
    if not 0 < risk <= EARLY_DV_MAX_RISK_PCT:
        return None
    return {"price": _r2(price), "stop": _r2(stop), "riskPct": _r2(risk), "upPct": _r2((price / st["prevClose"] - 1) * 100),
            "halfTarget": _r2(price + DARVAS_HALF_AT_R * (price - stop))}


PEG_GAP_PCT, PEG_RVOL, PEG_MAX_RISK_PCT = 5.0, 3.0, 12.0


def peg_live(q: dict[str, Any], prev_close: float | None, avg_volume: float | None) -> dict[str, Any] | None:
    """Power earnings gap on the result-reaction day: opened 5%+ above the previous close, 3x+ its 50-day volume so
    far, price in the upper half of the day's range; stop 1% under the day's low, risk <= 12%. 8 years: +0.78R a
    trade, positive in every year 2019-2026 (the gap-up paper test's rule)."""
    o, price, hi, lo, vol = (_num(q.get(k)) for k in ("open", "price", "high", "low", "volume"))
    if None in (o, price, hi, lo, vol, prev_close, avg_volume) or prev_close <= 0 or avg_volume <= 0 or hi <= lo:
        return None
    gap = (o / prev_close - 1) * 100
    if gap < PEG_GAP_PCT or vol < PEG_RVOL * avg_volume or (price - lo) / (hi - lo) < 0.5 or hi - lo < 0.01 * price:
        return None
    stop = lo * 0.99
    risk = (price - stop) / price * 100
    if not 0 < risk <= PEG_MAX_RISK_PCT:
        return None
    return {"price": _r2(price), "stop": _r2(stop), "riskPct": _r2(risk), "gapPct": _r2(gap), "rvol": _r2(vol / avg_volume)}


def _tr_mean(h, l, c, i: int, n: int = 14) -> float | None:
    trs = []
    for k in range(max(1, i - n + 1), i + 1):
        if None in (h[k], l[k], c[k - 1]):
            continue
        trs.append(max(h[k] - l[k], abs(h[k] - c[k - 1]), abs(l[k] - c[k - 1])))
    return sum(trs) / len(trs) if trs else None


def _turnover_cr(c, v, i: int, n: int = 20) -> float | None:
    xs = [c[k] * v[k] for k in range(max(0, i - n + 1), i + 1) if c[k] is not None and v[k] is not None]
    return sum(xs) / len(xs) / 1e7 if xs else None


def early_pead_signals(symbol: str, dates: list[str], o, h, l, c, v, reaction_day: str) -> list[dict[str, Any]]:
    """Paper entries for one result whose reaction session is reaction_day (a date in `dates`)."""
    if reaction_day not in dates:
        return []
    r = dates.index(reaction_day)
    if r < 21 or None in (c[r], c[r - 1], h[r], l[r]) or c[r - 1] <= 0:
        return []
    react = (c[r] / c[r - 1] - 1) * 100
    to = _turnover_cr(c, v, r - 1)
    if react < EARLY_MIN_REACT_PCT or to is None or to < EARLY_MIN_TURNOVER_CR or c[r - 1] < 20:
        return []
    hi = max((x for x in h[max(0, r - 249):r + 1] if x is not None), default=None)
    below = (1 - c[r] / hi) * 100 if hi else None
    if below is None or below > NEAR_HIGH_PCT:
        return []
    base = {"symbol": symbol, "signalDate": reaction_day, "reactPct": _r2(react), "belowHighPct": _r2(max(0.0, below))}
    out = []
    atr0 = _tr_mean(h, l, c, r - 1)
    if atr0 and h[r] - l[r] >= 0.01 * c[r]:                      # locked at the upper circuit: no sellers
        e = c[r]
        sl = min(l[r] * 0.99, e - atr0)
        risk = (e - sl) / e * 100
        if 0 < risk <= EARLY_PEAD_MAX_RISK_PCT:
            out.append({**base, "kind": "PEAD_DAY0", "date": reaction_day, "entry": _r2(e), "stop": _r2(sl), "riskPct": _r2(risk)})
    if r + 1 < len(c) and c[r + 1] is not None and c[r + 1] >= c[r]:
        atr1 = _tr_mean(h, l, c, r)
        if atr1:
            e = c[r + 1]
            sl = min(l[r] * 0.99, e - atr1)
            risk = (e - sl) / e * 100
            if 0 < risk <= EARLY_PEAD_MAX_RISK_PCT:
                out.append({**base, "kind": "PEAD_DAY1", "date": dates[r + 1], "entry": _r2(e), "stop": _r2(sl), "riskPct": _r2(risk)})
    return out


def early_darvas_signals(symbol: str, dates: list[str], o, h, l, c, v, market_ok: dict[str, bool],
                         since: str = EARLY_SINCE) -> list[dict[str, Any]]:
    """Every 4% screen day since `since` that the DV_4PCT paper rule would buy."""
    out = []
    for i in range(220, len(c)):
        if dates[i] < since or not market_ok.get(dates[i]):
            continue
        try:
            if not darvas_hit(o, h, l, c, v, i):
                continue
        except TypeError:
            continue
        if h[i] - l[i] < 0.01 * c[i] or c[i] < 20 or None in c[i - 219:i + 1]:
            continue
        s50, s150 = sum(c[i - 49:i + 1]) / 50, sum(c[i - 149:i + 1]) / 150
        s200, s200p = sum(c[i - 199:i + 1]) / 200, sum(c[i - 219:i - 19]) / 200
        if not (c[i] > s50 > s150 > s200 and s200 > s200p):
            continue
        to, atr = _turnover_cr(c, v, i), _tr_mean(h, l, c, i)
        if to is None or to < EARLY_MIN_TURNOVER_CR or not atr:
            continue
        sl = min(l[i] * 0.995, c[i] - atr)
        risk = (c[i] - sl) / c[i] * 100
        if not 0 < risk <= EARLY_DV_MAX_RISK_PCT:
            continue
        v50 = [x for x in v[i - 50:i] if x]
        out.append({"symbol": symbol, "kind": "DV_4PCT", "date": dates[i], "signalDate": dates[i], "entry": _r2(c[i]),
                    "stop": _r2(sl), "riskPct": _r2(risk), "gapPct": _r2((o[i] / c[i - 1] - 1) * 100) if o[i] else None,
                    "volX": _r2(v[i] / (sum(v50) / len(v50))) if v50 else None})
    return out


def darvas_exit_sim(dates: list[str], h, c, entry_date: str, entry: float, stop: float) -> dict[str, Any] | None:
    """Darvas v2 exit on daily bars: half at +2R (a limit order on the high), the rest keeps the stop until a close
    at +0.5R, then trails max(stop, 10 EMA); out on the first close below. Open parts marked to the last close."""
    if entry_date not in dates or entry is None or stop is None or entry <= stop:
        return None
    k = dates.index(entry_date)
    cc, last = [], None
    for x in c:
        last = x if x is not None else last
        cc.append(last)
    if cc[k] is None:
        return None
    e10 = _ema_series([x if x is not None else cc[k] for x in cc], 10)
    R, best, got, left, half_on, exit_on, how = entry - stop, entry, 0.0, 1.0, None, None, None
    for i in range(k + 1, len(cc)):
        if left == 1.0 and h[i] is not None and h[i] >= entry + DARVAS_HALF_AT_R * R:
            got, left, half_on = got + 0.5 * DARVAS_HALF_AT_R, 0.5, dates[i]
        best = max(best, cc[i])
        armed = best >= entry + DARVAS_ARM_R * R
        line = max(stop, e10[i]) if armed else stop
        if cc[i] < line:
            got, left, exit_on, how = got + left * (cc[i] - entry) / R, 0.0, dates[i], ("TRAIL" if armed else "STOP")
            break
    r = got + left * (cc[-1] - entry) / R
    return {"r": _r2(r), "open": left > 0, "exitOn": exit_on, "how": how, "halfOn": half_on}


def _early_replay(row: dict[str, Any], bars: tuple) -> bool:
    """Updates an open paper row from the stock's bars; True when it just closed."""
    dates, o, h, l, c, v = bars
    if row["kind"] == "DV_4PCT":
        sim = darvas_exit_sim(dates, h, c, row["date"], row["entry"], row["stop"])
    else:
        cc, last = [], None
        for x in c:
            last = x if x is not None else last
            cc.append(last)
        k0 = next((i for i, x in enumerate(cc) if x is not None), None)
        sim = simulate_exit_rule(dates[k0:], cc[k0:], row["date"], row["entry"], row["stop"]) if k0 is not None else None
        if sim:
            sim = {"r": sim["r"], "open": sim["open"], "exitOn": sim.get("exitOn"), "how": sim.get("how"), "halfOn": sim.get("halfOn")}
    if not sim:
        return False
    cost = EARLY_COST_PCT / 100 * row["entry"] / (row["entry"] - row["stop"])
    row.update({"r": _r2(sim["r"] - cost), "how": sim.get("how"), "exitOn": sim.get("exitOn"), "halfOn": sim.get("halfOn"),
                "last": _r2(next((x for x in reversed(c) if x is not None), None)), "asOf": dates[-1]})
    if not sim["open"]:
        row["closed"] = True
        return True
    return False


def early_refresh(log: dict[str, Any], signals: list[dict[str, Any]], bars: dict[str, tuple], today: str) -> tuple[bool, dict[str, Any]]:
    """Adds new paper signals (one open Darvas paper trade per stock at a time), replays open rows, freezes closed ones.
    Rows first seen after their day (this season's back-fill) are "replayed"; rows seen on the day are "live"."""
    rows = log.setdefault("rows", [])
    have = {(r.get("kind"), r.get("symbol"), r.get("date")) for r in rows}
    changed = False
    for sig in sorted(signals, key=lambda x: (x.get("date") or "", x.get("symbol") or "")):
        key = (sig.get("kind"), sig.get("symbol"), sig.get("date"))
        if key in have or str(sig.get("date")) < EARLY_SINCE:
            continue
        if sig["kind"] == "DV_4PCT" and any(r.get("kind") == "DV_4PCT" and r.get("symbol") == sig["symbol"]
                                            and r.get("date", "") < sig["date"]
                                            and (not r.get("closed") or str(r.get("exitOn") or "") >= sig["date"]) for r in rows):
            continue                                                  # still holding the earlier paper trade
        row = {**sig, "logged": today, "replayed": str(sig["date"]) < today}
        if sig["symbol"] in bars:
            _early_replay(row, bars[sig["symbol"]])
        rows.append(row)
        have.add(key)
        changed = True
    for r in rows:
        if not r.get("closed") and r.get("symbol") in bars and r.get("asOf") != bars[r["symbol"]][0][-1]:
            _early_replay(r, bars[r["symbol"]])
            changed = True
    return changed, early_view(log)


def early_view(log: dict[str, Any]) -> dict[str, Any]:
    rows = log.get("rows") or []
    out = {"since": EARLY_SINCE, "kinds": {}, "costPct": EARLY_COST_PCT,
           "rules": {"minReactPct": EARLY_MIN_REACT_PCT, "nearHighPct": NEAR_HIGH_PCT, "peadMaxRiskPct": EARLY_PEAD_MAX_RISK_PCT,
                     "dvMaxRiskPct": EARLY_DV_MAX_RISK_PCT}}
    for kind, label in EARLY_KINDS.items():
        g = [r for r in rows if r.get("kind") == kind and r.get("r") is not None]
        rs = sorted(r["r"] for r in g)
        out["kinds"][kind] = {
            "label": label, "trades": len(g), "closed": sum(1 for r in g if r.get("closed")),
            "open": sum(1 for r in g if not r.get("closed")), "won": sum(1 for x in rs if x > 0),
            "totalR": _r2(sum(rs)) if rs else None, "avgR": _r2(sum(rs) / len(rs)) if rs else None,
            "medianR": _r2(rs[len(rs) // 2]) if rs else None, "live": sum(1 for r in g if not r.get("replayed")),
            "rows": sorted(g, key=lambda r: (r.get("date") or "", r.get("symbol") or ""), reverse=True)[:40]}
    return out


def sector_heat(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Median 1-week, 1-month and 3-month return and median RS rating per
    sector, liquid stocks only, sectors with 3 or more such stocks."""
    by: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        plus = it.get("plus") or {}
        if (plus.get("liquidity") or {}).get("pass") is not True:
            continue
        k = str(plus.get("sectorKey") or it.get("sector") or "").strip()
        if k and k not in ("-", "—", "Unknown"):                   # no sector is not a sector
            by.setdefault(k, []).append(it)

    def med(vals):
        v = [x for x in vals if x is not None]
        return _r2(median(v)) if v else None

    rows = []
    for k, its in by.items():
        if len(its) < 3:
            continue
        px = [(i.get("plus") or {}).get("price") or {} for i in its]
        rows.append({"sector": k, "n": len(its), "w1": med([_num(x.get("ret_5d_pct")) for x in px]),
                     "m1": med([_num(x.get("ret_21d_pct")) for x in px]), "m3": med([_num(x.get("ret_63d_pct")) for x in px]),
                     "rs": med([_num((i.get("plus") or {}).get("rsRating")) for i in its])})
    rows.sort(key=lambda r: (r["rs"] is None, -(r["rs"] or 0)))
    return rows


# ---------------------------------------------------------------------------
# 2.9.62 Backtest (owner: "go for all", 23 Nov 2026): every entry the screener
# logged (tradeLog) replayed through the owner's exit rule on daily closes.
# Evidence only: it changes no rule.
# ---------------------------------------------------------------------------
SIGNAL_NAMES = {"ENTRY_EARLY": "Early entry (result day)", "ENTRY_PULLBACK": "Pullback entry",
                "ENTRY_BREAKOUT": "Box breakout"}


def backtest_trades(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One trade per event: the full entry, else the starter. Needs the chart's
    session dates (2.9.62); an event without them is skipped, never guessed."""
    out = []
    for ev in events:
        plus = ev.get("plus") or {}
        log, ch = plus.get("tradeLog") or ev.get("tradeLog") or {}, plus.get("chart") or {}
        t = log.get("full") or log.get("starter")
        if not isinstance(t, dict) or not ch.get("days") or not ch.get("from"):
            continue
        try:
            d0 = date.fromisoformat(ch["from"])
        except ValueError:
            continue
        closes = ch.get("close") or []
        dates = [(d0 + timedelta(days=int(k))).isoformat() for k in ch["days"]]
        if len(dates) != len(closes) or any(c is None for c in closes):
            continue
        sim = simulate_exit_rule(dates, [float(c) for c in closes], t.get("date"), _num(t.get("entry")), _num(t.get("sl")))
        if sim:
            out.append({"symbol": ev.get("symbol"), "signal": t.get("signal"), "entryDate": t.get("date"),
                        "liquid": (plus.get("liquidity") or {}).get("pass"), "edge": t.get("edge"), **sim})
    return out


def _ema_series(closes: list[float], n: int) -> list[float]:
    k, out = 2 / (n + 1), []
    for c in closes:
        out.append(c if not out else out[-1] + k * (c - out[-1]))
    return out


def simulate_exit_rule(dates: list[str], closes: list[float], entry_date: str, entry: float, sl: float) -> dict[str, Any] | None:
    """The owner's exit rule on daily closes: the initial stop holds until a
    close at +1R, then the stop is cost; after +1R a close under the 10 EMA
    sells half and a close under the 20 EMA (or cost) sells the rest; from a
    close at +3R (2.9.105) those lines are the 20 EMA and the 50 EMA. Exits
    fill at that close. Open parts are marked to the last close."""
    if not dates or len(dates) != len(closes) or entry is None or sl is None or entry <= sl:
        return None
    start = next((i for i, d in enumerate(dates) if d >= str(entry_date)[:10]), None)
    # 2.9.94: the price series must be the one the entry was logged on. MELSTAR: logged at 4.25 on 22 Oct,
    # its stored chart starts 4 Nov at 346.50 (relisted series): one trade showed +10,667R in the scorecard.
    if start is not None:
        try:
            gap = (date.fromisoformat(dates[start]) - date.fromisoformat(str(entry_date)[:10])).days
        except ValueError:
            gap = 0
        if gap > 5 or abs(closes[start] / entry - 1) > 0.25:
            return None
    if start is None:
        return None
    risk, e10, e20, e50 = entry - sl, _ema_series(closes, 10), _ema_series(closes, 20), _ema_series(closes, 50)
    left, got, one_r, half_on, exit_on, how, best = 1.0, 0.0, False, None, None, None, entry
    for i in range(start, len(closes)):
        c = closes[i]
        best = max(best, c)
        if not one_r:
            if c < sl:
                got, left, exit_on, how = got + (c - entry) / risk, 0.0, dates[i], "STOP"
                break
            if c >= entry + risk:
                one_r = True
            continue
        wide = best >= entry + WIDE_TRAIL_AT_R * risk
        fast, slow = (e20[i], e50[i]) if wide else (e10[i], e20[i])
        if c < entry or c < slow:
            got, exit_on, how = got + left * (c - entry) / risk, dates[i], "COST" if c < entry else ("EMA50" if wide else "EMA20")
            left = 0.0
            break
        if left == 1.0 and c < fast:
            got, left, half_on = got + 0.5 * (c - entry) / risk, 0.5, dates[i]
    r = got + left * (closes[-1] - entry) / risk
    # For comparison: the initial stop only, no trailing (first close under it, else today)
    hit = next((c for c in closes[start:] if c < sl), None)
    plain = (hit if hit is not None else closes[-1]) - entry
    return {"r": _r2(r), "open": left > 0, "oneR": one_r, "halfOn": half_on, "exitOn": exit_on, "how": how,
            "stopOnlyR": _r2(plain / risk),
            "sessions": len(closes) - start}


def backtest_rules(trades: list[dict[str, Any]]) -> dict[str, Any] | None:
    """trades: {signal, liquid, r, open, oneR, stopOnlyR}. Rows by signal type."""
    if not trades:
        return None

    def row(label, ts):
        rs = [t["r"] for t in ts if t.get("r") is not None]
        if not rs:
            return None
        wins, losses = [r for r in rs if r > 0], [r for r in rs if r < 0]          # 2.9.94: 0.00R is flat
        so = [t["stopOnlyR"] for t in ts if t.get("stopOnlyR") is not None]
        return {"group": label, "n": len(rs), "closed": sum(not t["open"] for t in ts), "open": sum(bool(t["open"]) for t in ts),
                "winRate": _r2(len(wins) / len(rs) * 100), "avgR": _r2(sum(rs) / len(rs)),
                "totalR": _r2(sum(rs)), "profitFactor": _r2(sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else None,
                "reached1R": _r2(sum(bool(t["oneR"]) for t in ts) / len(ts) * 100),
                "stopOnlyAvgR": _r2(sum(so) / len(so)) if so else None}

    rows = [row("All logged entries", trades), row("Liquid only", [t for t in trades if t.get("liquid")])]
    for k in (3, 2, 1, 0):                                            # 2.9.90 edge score at entry (display only)
        rows.append(row(f"Edge score {k} of 3", [t for t in trades if t.get("liquid") and t.get("edge") == k]))
    for sig in sorted({t.get("signal") or "?" for t in trades}):
        rows.append(row(SIGNAL_NAMES.get(sig, sig), [t for t in trades if (t.get("signal") or "?") == sig]))
    return {"metric": "Each entry the screener logged this quarter, run through your exit rule on daily closes (R = one planned risk)",
            "rows": [r for r in rows if r and r["n"] >= 1]}


# ---------------------------------------------------------------------------
# 2.9.61 Trade journal (owner-approved 23 Nov 2026): the owner's own numbers
# and the habits that cost money, from master/positions.json (no quantities:
# the page multiplies by the quantity kept on the phone).
# ---------------------------------------------------------------------------
MISTAKES = {
    "SOLD_EARLY": "Sold before the stop with no exit signal",
    "EXIT_BELOW_STOP": "Exit well below the stop",
    "HELD_AFTER_SIGNAL": "Held after a closing exit signal",
    "BOUGHT_EARLY": "Bought before the close confirmed the trigger",
}


def trade_journal(raw: list[dict[str, Any]], state: dict[str, Any], last_price: dict[str, float],
                  open_views: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Stats over closed trades, and mistake tags for closed and open trades.
    Costs are in R (one planned risk), measured, never guessed: an early sale
    is compared with today's price, an exit below the stop with the stop, a
    late exit with the close that gave the signal."""
    closed, rows, mistakes = [], [], []
    views = {str(v.get("symbol") or "").upper(): v for v in (open_views or [])}
    for pos in raw or []:
        if not isinstance(pos, dict):
            continue
        sym = str(pos.get("symbol") or "").upper()
        e, s0 = _num(pos.get("entryPrice")), _num(pos.get("stop"))
        if e is None or s0 is None or e <= s0:
            continue
        risk = e - s0
        st = state.get(f"{sym}|{pos.get('entryDate')}") or {}
        tags = []
        if pos.get("entryTiming") == "before-confirmation":
            tags.append({"code": "BOUGHT_EARLY", "costR": None})
        hit = st.get("exitHit") if isinstance(st.get("exitHit"), dict) else None
        if str(pos.get("status") or "OPEN").upper() == "CLOSED":
            v = closed_trade_view(pos)
            if not v:
                continue
            x = _num(pos.get("exitPrice"))
            signal = bool(hit and str(hit.get("date") or "") <= str(pos.get("exitDate") or ""))
            if x is not None and x < s0 and (s0 - x) / s0 > 0.01:
                tags.append({"code": "EXIT_BELOW_STOP", "costR": _r2((s0 - x) / risk)})
            elif x is not None and x > s0 and not st.get("oneRHit") and not signal:
                now = _num(last_price.get(sym))
                tags.append({"code": "SOLD_EARLY", "costR": _r2((now - x) / risk) if now is not None else None,
                             "since": _r2(_pct(now, x)) if now is not None else None})
            if signal and str(hit.get("date")) < str(pos.get("exitDate") or ""):
                tags.append({"code": "HELD_AFTER_SIGNAL", "costR": _r2((_num(hit.get("close")) - x) / risk) if x is not None else None,
                             "since": hit.get("date")})
            v["mistakes"], v["riskPerShare"] = tags, _r2(risk)
            v["strategy"] = str(pos.get("strategy") or "PEAD").upper()        # 2.9.78
            closed.append(v)
        else:
            vw = views.get(sym) or {}
            now = _num(vw.get("last")) or _num(last_price.get(sym))
            if hit and now is not None and vw.get("status") != "NO_DATA":
                tags.append({"code": "HELD_AFTER_SIGNAL", "costR": _r2((_num(hit.get("close")) - now) / risk), "since": hit.get("date"),
                             "open": True})
            if tags:
                rows.append({"symbol": sym, "entryDate": pos.get("entryDate"), "open": True, "mistakes": tags, "riskPerShare": _r2(risk)})
    for t in closed + rows:
        for m in t.get("mistakes") or []:
            mistakes.append({"symbol": t["symbol"], "entryDate": t.get("entryDate"), "open": bool(t.get("open")), "riskPerShare": t.get("riskPerShare"), **m,
                             "label": MISTAKES[m["code"]]})
    def stats_of(cs):
        rs = [_num(c.get("r")) for c in cs if _num(c.get("r")) is not None]
        wins, losses = [r for r in rs if r > 0], [r for r in rs if r <= 0]
        days = [c["days"] for c in cs if isinstance(c.get("days"), int)]
        return {"trades": len(cs), "wins": len(wins), "losses": len(losses), "flat": len(rs) - len(wins) - len(losses),
                "winRate": _r2(len(wins) / len(rs) * 100) if rs else None,
                "avgWinR": _r2(sum(wins) / len(wins)) if wins else None,
                "avgLossR": _r2(sum(losses) / len(losses)) if losses else None,
                "expectancyR": _r2(sum(rs) / len(rs)) if rs else None,
                "totalR": _r2(sum(rs)) if rs else None,
                "profitFactor": _r2(sum(wins) / abs(sum(losses))) if wins and losses and sum(losses) else None,
                "avgDays": _r2(sum(days) / len(days)) if days else None}
    by = {k: stats_of([c for c in closed if c.get("strategy") == k]) for k in sorted({c.get("strategy") for c in closed})}
    return {"stats": stats_of(closed), "byStrategy": by, "mistakes": mistakes}


def rsi_series(closes: list[float], n: int = 14) -> list[float | None]:
    """Wilder RSI; None until n changes are available."""
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0); losses += max(-d, 0)
    ag, al = gains / n, losses / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def _pivots(vals: list[float], kind: str, w: int = 2) -> list[int]:
    idx = []
    for i in range(w, len(vals)):
        left = vals[i - w:i]
        right = vals[i + 1:i + 1 + w]
        v = vals[i]
        if kind == "high":
            if all(v >= x for x in left) and all(v > x for x in right):
                idx.append(i)
        else:
            if all(v <= x for x in left) and all(v < x for x in right):
                idx.append(i)
    return idx


def rsi_divergence(bars: list[tuple[str, float, float, float]], timeframe: str, n: int = 14,
                   lookback: int = 40, recent: int = 4) -> dict[str, Any]:
    """bars: [(date, high, low, close)] oldest first (weekly or monthly).
    Bearish divergence: the latest swing high (within the last `recent` bars,
    the current bar counts) is a higher price high than the previous swing high
    in the lookback window while RSI(14) at it is lower by >= 2 points. Bullish:
    the mirror on swing lows. Returns {timeframe, rsi, divergence, note}."""
    closes = [_num(b[3]) for b in bars]
    if len(bars) < n + 6 or any(c is None for c in closes):
        return {"timeframe": timeframe, "rsi": None, "divergence": None,
                "note": f"Not enough {timeframe} history ({len(bars)} bars; needs {n + 6})."}
    rsi = rsi_series(closes, n)
    highs = [_num(b[1]) or closes[i] for i, b in enumerate(bars)]
    lows = [_num(b[2]) or closes[i] for i, b in enumerate(bars)]
    start = max(n, len(bars) - lookback)
    out = {"timeframe": timeframe, "rsi": _r2(rsi[-1]), "divergence": None, "note": None, "asOf": bars[-1][0]}

    def check(vals, kind):
        piv = [i for i in _pivots(vals, kind) if i >= start and rsi[i] is not None]
        last = len(vals) - 1
        # the current bar counts as a pending swing point when it is the extreme of the last 3 bars
        if rsi[last] is not None and (vals[last] >= max(vals[-3:]) if kind == "high" else vals[last] <= min(vals[-3:])):
            if not piv or piv[-1] != last:
                piv.append(last)
        if len(piv) < 2 or piv[-1] < last - recent:
            return None
        b, a = piv[-1], None
        for j in reversed(piv[:-1]):
            if b - j >= 3:
                a = j
                break
        if a is None:
            return None
        if kind == "high" and vals[b] > vals[a] and rsi[b] <= rsi[a] - 2:
            return ("BEARISH", f"price made a higher high ({vals[b]:,.2f} on {bars[b][0][:7]} vs {vals[a]:,.2f} on {bars[a][0][:7]}) "
                               f"but RSI made a lower high ({rsi[b]:.0f} vs {rsi[a]:.0f}): momentum is fading")
        if kind == "low" and vals[b] < vals[a] and rsi[b] >= rsi[a] + 2:
            return ("BULLISH", f"price made a lower low ({vals[b]:,.2f} vs {vals[a]:,.2f}) but RSI a higher low "
                               f"({rsi[b]:.0f} vs {rsi[a]:.0f}): selling is losing force")
        return None

    hit = check(highs, "high") or check(lows, "low")
    if hit:
        out["divergence"], out["note"] = hit
    else:
        r = rsi[-1]
        out["note"] = ("Overbought (RSI above 70)." if r >= 70 else "Oversold (RSI below 30)." if r <= 30
                       else "No divergence.")
    return out


def resample_bars(daily: list[tuple[str, float, float, float]], period: str) -> list[tuple[str, float, float, float]]:
    """Daily (date, high, low, close) -> weekly (ISO week) or monthly bars."""
    out: dict[str, list] = {}
    for d, h, l, c in daily:
        dt = date.fromisoformat(d[:10])
        key = f"{dt.isocalendar()[0]}-W{dt.isocalendar()[1]:02d}" if period == "weekly" else d[:7]
        b = out.get(key)
        if b is None:
            out[key] = [d[:10], h, l, c]
        else:
            b[0] = d[:10]
            b[1] = max(x for x in (b[1], h) if x is not None) if (b[1] is not None or h is not None) else None
            b[2] = min(x for x in (b[2], l) if x is not None) if (b[2] is not None or l is not None) else None
            b[3] = c
    return [tuple(v) for v in out.values()]


# ---------------------------------------------------------------------------
# 2.9.30 Theme tags (owner: "just tag them"): master/themes.json lists themes
# and their NSE symbols. Display only.
# ---------------------------------------------------------------------------

def theme_tags(items: list[dict[str, Any]], themes: list[dict[str, Any]] | None) -> int:
    """Adds plus.themes [names] to every item whose symbol is in a theme. Returns how many were tagged."""
    by_sym: dict[str, list[str]] = {}
    for t in themes or []:
        name = str((t or {}).get("name") or "").strip()
        for sym in (t or {}).get("symbols") or []:
            if name and sym:
                by_sym.setdefault(str(sym).strip().upper(), []).append(name)
    n = 0
    for it in items:
        names = by_sym.get(str(it.get("symbol") or "").upper())
        if names:
            it.setdefault("plus", {})["themes"] = names
            n += 1
    return n


# ---------------------------------------------------------------------------
# 2.9.54 Slim browser copy (owner report 17 Nov 2026: "Webpage not working")
#
# intelligence.json grew from 31 MB (5 Nov) to 53 MB (17 Nov): full charts,
# peers and checklists for all ~5,200 companies, two thirds of which fail the
# liquidity test and can never be traded. A phone has to download, unpack and
# parse all of it on every visit. page.json is what the page loads instead:
# the same items, with price analytics cut to the fields the page reads and,
# for illiquid stocks you do not hold, no chart / peers / checklists. The full
# intelligence.json is still published for the alerts and the checks.
# ---------------------------------------------------------------------------
PAGE_PRICE_KEEP = ("rsl", "adr20", "stage", "ret_21d_pct", "ret_63d_pct", "ret_126d_pct", "base_broken", "return_since_result_pct", "hv_label",
                   "ema10", "ema20", "ema21", "ema50",       # 2.9.142: ema50 for the EMA-distance chips "last_session", "close_in_range_pct", "sessions_since_reaction",
                   "q1_reaction_return_pct", "q1_reaction_rvol", "q1_return_to_q2_pct")
PAGE_ILLIQUID_DROP_PLUS = ("chart", "peers", "topDown", "hands", "links", "identity", "lens", "margins",
                           "concall", "favour", "peerFundamentals", "valuation", "execution")
PAGE_ILLIQUID_DROP_TOP = ("resultReality", "valuationReality", "fundamentalSnapshot")


def industry_movers(items: list[dict[str, Any]], days: list[dict[str, Any]], top: int = 8, bottom: int = 5,
                    leaders: int = 3, min_stocks: int = 3, min_mcap_cr: float = 1000.0) -> dict[str, Any] | None:
    """2.9.102 (owner, 4 Dec: "he knows which sector is moving ... we lag behind"): industries ranked by the median
    1-week move (5 sessions) of their liquid Rs 1,000 Cr+ stocks, with the 1-month move (21 sessions) and the week's
    leaders. Display only: in the 4 Dec backtest Darvas trades in the month's hottest industries made about 0R."""
    if len(days) < 22:
        return None
    now, w1d, m1d = days[-1], days[-6], days[-22]
    def close(day, sym):
        row = (day.get("nse") or {}).get(sym)
        try:
            c = float(row[3])
        except (TypeError, ValueError, IndexError):
            return None
        return c if c > 0 else None
    groups: dict[str, list[dict[str, Any]]] = {}
    allw, allm = [], []
    for it in items:
        sym = str(it.get("symbol") or "").upper()
        ind = it.get("industry")
        if not ind or (it.get("marketCapCr") or 0) < min_mcap_cr or (((it.get("plus") or {}).get("liquidity") or {}).get("pass")) is not True:
            continue
        c0, c5, c21 = close(now, sym), close(w1d, sym), close(m1d, sym)
        if not c0 or not c5:
            continue
        w = (c0 / c5 - 1) * 100
        m = (c0 / c21 - 1) * 100 if c21 else None
        allw.append(w)
        if m is not None:
            allm.append(m)
        groups.setdefault(ind, []).append({"symbol": sym, "w1": round(w, 1), "m1": round(m, 1) if m is not None else None,
                                           "sector": it.get("sector")})
    med = lambda xs: sorted(xs)[len(xs) // 2] if len(xs) % 2 else (sorted(xs)[len(xs) // 2 - 1] + sorted(xs)[len(xs) // 2]) / 2
    rows = []
    for ind, g in groups.items():
        if len(g) < min_stocks:
            continue
        ms = [x["m1"] for x in g if x["m1"] is not None]
        secs = [x["sector"] for x in g if x["sector"]]
        rows.append({"industry": ind, "sector": max(set(secs), key=secs.count) if secs else None, "stocks": len(g),
                     "w1": round(med([x["w1"] for x in g]), 1), "m1": round(med(ms), 1) if ms else None,
                     "up": sum(1 for x in g if x["w1"] > 0),
                     "leaders": [{k: x[k] for k in ("symbol", "w1", "m1")} for x in sorted(g, key=lambda x: -x["w1"])[:leaders]],
                     "laggards": [{k: x[k] for k in ("symbol", "w1", "m1")} for x in sorted(g, key=lambda x: x["w1"])[:leaders]]})
    if not rows:
        return None
    rows.sort(key=lambda r: (-r["w1"], r["industry"]))
    asof = lambda d: d["date"].isoformat() if hasattr(d.get("date"), "isoformat") else str(d.get("date"))[:10]
    return {"asOf": asof(now), "from1w": asof(w1d), "from1m": asof(m1d), "industries": len(rows),
            "market": {"w1": round(med(allw), 1) if allw else None, "m1": round(med(allm), 1) if allm else None},
            "top": rows[:top], "bottom": list(reversed(rows[-bottom:])) if len(rows) > top else []}


def page_payload(intel: dict[str, Any], held: set[str] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """The browser copy of intelligence.json, in two parts (see above): page.json
    with every liquid stock and every stock you hold, shown at once, and
    page-more.json with the illiquid rest, fetched after the page is up. Never
    changes a value; only leaves fields out. A stock you hold keeps everything."""
    held = held or {str(x.get("symbol") or "").upper() for x in intel.get("positions") or []}
    main, rest = [], []
    for it in intel.get("items") or []:
        plus = dict(it.get("plus") or {})
        px = plus.get("price")
        if isinstance(px, dict):
            plus["price"] = {k: px[k] for k in PAGE_PRICE_KEEP if k in px}
        pc = it.get("priceContext")
        if isinstance(pc, dict) and "trail" in pc:              # the page never reads the price trail
            it = {**it, "priceContext": {k: v for k, v in pc.items() if k != "trail"}}
        liquid = (plus.get("liquidity") or {}).get("pass") is True
        if not liquid and str(it.get("symbol") or "").upper() not in held:
            for k in PAGE_ILLIQUID_DROP_PLUS:
                plus.pop(k, None)
            it = {k: v for k, v in it.items() if k not in PAGE_ILLIQUID_DROP_TOP}
            plus["slim"] = True
            rest.append({**it, "plus": plus})
        else:
            main.append({**it, "plus": plus})
    head = {**intel, "items": main, "pageCopy": True, "moreFile": "page-more.json", "moreCount": len(rest),
            "allCount": len(main) + len(rest)}
    return head, {"generatedAt": intel.get("generatedAt"), "version": intel.get("version"), "items": rest}


# ---------------------------------------------------------------------------
# 2.9.87 (owner: "1, 2 and 4"): exchange surveillance and price bands, system
# health alerts, and the next result date of a held stock.
# ---------------------------------------------------------------------------
_ROMAN = {"0": 0, "I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6}


def _stage(text: Any) -> int | None:
    """'Stage II' / 'LTASM - II (14)' -> 2."""
    m = _re.search(r"(?:stage\s*|-\s*)(0|IV|VI|V|I{1,3})\b", str(text or ""), _re.I)
    return _ROMAN.get(m.group(1).upper()) if m else None


def parse_surveillance(asm: Any = None, gsm: Any = None, esm: Any = None, sec_list: str | None = None) -> dict[str, dict[str, Any]]:
    """NSE's surveillance lists (reportASM {longterm, shortterm}, reportGSM, reportESM) and the
    daily security list (sec_list.csv: Symbol, Series, Security Name, Band, Remarks) -> one
    record a symbol. Only notable symbols are kept: on a list, a 2% / 5% band, or BE / BZ series."""
    out: dict[str, dict[str, Any]] = {}

    def rec(sym: Any) -> dict[str, Any] | None:
        s = str(sym or "").strip().upper()
        return out.setdefault(s, {}) if s else None

    def rows(x):
        if isinstance(x, dict):
            x = x.get("data", x)
        return [r for r in (x or []) if isinstance(r, dict)] if isinstance(x, list) else []

    for kind, part in (("LT", (asm or {}).get("longterm") if isinstance(asm, dict) else None),
                       ("ST", (asm or {}).get("shortterm") if isinstance(asm, dict) else None)):
        for r in rows(part):
            d = rec(r.get("symbol"))
            st = _stage(r.get("asmSurvIndicator")) or _stage(r.get("survCode"))
            if d is not None and (d.get("asmStage") or 0) <= (st or 0):
                d.update(asm=kind, asmStage=st, asmDesc=r.get("survDesc"))
    for r in rows(gsm):
        d = rec(r.get("symbol"))
        if d is not None:
            m = _re.search(r"GSM\s*(?:stage\s*)?-?\s*(0|IV|VI|V|I{1,3})\b", str(r.get("survCode") or ""), _re.I)
            d.update(gsm=True, gsmStage=_ROMAN.get(m.group(1).upper()) if m else None, gsmDesc=r.get("survDesc"),
                     ibc="IBC" in str(r.get("survCode") or "").upper())
    for r in rows(esm):
        d = rec(r.get("symbol"))
        if d is not None:
            d.update(esm=True, esmStage=_stage(r.get("esmSurvIndicator")) or _stage(r.get("survCode")), esmDesc=r.get("survDesc"))
    if sec_list:
        import csv as _csv, io as _io
        best: dict[str, tuple[int, str]] = {}
        for r in _csv.DictReader(_io.StringIO(sec_list)):
            r = {str(k or "").strip().lower(): str(v or "").strip() for k, v in r.items()}
            sym, series, band = r.get("symbol", "").upper(), r.get("series", "").upper(), r.get("band", "")
            if not sym or series not in ("EQ", "BE", "BZ"):
                continue
            b = int(band) if band.isdigit() else 100                     # 'No Band' = no limit
            if sym not in best or (series == "EQ") > (best[sym][1] == "EQ"):
                best[sym] = (b, series)
        for sym, (b, series) in best.items():
            if b <= 5 or series in ("BE", "BZ"):
                rec(sym).update(band=b if b <= 20 else None, series=series)
    return {k: v for k, v in out.items() if v}


def parse_price_bands(sec_list: str | None) -> dict[str, int]:
    """2.9.157 (owner, 16 Dec: "Build all 7"): every symbol's daily price band (circuit limit) from
    NSE's sec_list.csv, for display: 2 / 5 / 10 / 20, or 0 for no band. EQ series wins over BE / BZ.
    Display only; the entry block still reads parse_surveillance (2% band, BZ)."""
    if not sec_list:
        return {}
    import csv as _csv, io as _io
    best: dict[str, tuple[int, str]] = {}
    for r in _csv.DictReader(_io.StringIO(sec_list)):
        r = {str(k or "").strip().lower(): str(v or "").strip() for k, v in r.items()}
        sym, series, band = r.get("symbol", "").upper(), r.get("series", "").upper(), r.get("band", "")
        if not sym or series not in ("EQ", "BE", "BZ"):
            continue
        b = int(band) if band.isdigit() else 0
        if sym not in best or (series == "EQ") > (best[sym][1] == "EQ"):
            best[sym] = (b, series)
    return {sym: b for sym, (b, _s) in best.items()}


def bands_view(bands: dict[str, int], symbols: Any) -> dict[str, list[str]]:
    """2.9.157: {band: [symbols]} for the page (compact; '0' = no band), only these symbols."""
    want = {str(x or "").upper() for x in symbols or []}
    out: dict[str, list[str]] = {}
    for sym in sorted(want & set(bands)):
        out.setdefault(str(bands[sym]), []).append(sym)
    return out


def surveillance_view(rec: dict[str, Any] | None) -> dict[str, Any] | None:
    """One record (parse_surveillance) -> {level: BLOCK | WARN, tags, text}. BLOCK (no new
    entry; owner-approved 30 Nov 2026): any GSM or ESM stage, long-term / short-term ASM
    stage II+, a 2% price band, BZ series. WARN: ASM stage I, a 5% band, BE series."""
    if not rec:
        return None
    block, warn = [], []
    if rec.get("gsm"):
        block.append("GSM" + (f" stage {rec['gsmStage']}" if rec.get("gsmStage") is not None else "") + (" (insolvency)" if rec.get("ibc") else ""))
    if rec.get("esm"):
        block.append("ESM" + (f" stage {rec['esmStage']}" if rec.get("esmStage") else ""))
    if rec.get("asm"):
        st = rec.get("asmStage") or 1
        (block if st >= 2 else warn).append(f"{'Long' if rec['asm'] == 'LT' else 'Short'}-term ASM stage {st}")
    band = rec.get("band")
    if band is not None and band <= 2:
        block.append(f"{band}% price band")
    elif band is not None and band <= 5:
        warn.append(f"{band}% price band")
    if rec.get("series") == "BZ":
        block.append("BZ series (trade-for-trade, non-compliant)")
    elif rec.get("series") == "BE":
        warn.append("BE series (trade-for-trade: delivery only)")
    if not block and not warn:
        return None
    tags = block + warn
    if block:
        text = (f"Exchange surveillance: {', '.join(tags)}. Higher margins, trade-for-trade or a tight daily "
                "limit: a stop may not fill if it locks at the lower limit. No new entry.")
    else:
        text = (f"Exchange caution: {', '.join(tags)}. A tight daily limit or extra margin: "
                "a stop can take more than a day to fill.")
    return {"level": "BLOCK" if block else "WARN", "tags": tags, "text": text}


CORE_SOURCES = ("NSE", "BSE", "NSE_PRICE", "NSE_INDEX", "NSE_XBRL", "BSE_PRICE")
SOURCE_MIN_CALLS = 20
SOURCE_MIN_OK_SHARE = 0.2


def system_problems(health: dict[str, Any], regime: dict[str, Any] | None, today: date) -> dict[str, str]:
    """Problems that mean the system itself is broken (not a data gap in one company):
    key -> plain message. Read from the run's health block."""
    out: dict[str, str] = {}
    ic = health.get("installCheck") or {}
    if ic.get("ok") is False:
        out["release"] = f"Files from different releases (pead_plus {ic.get('pead_plus')}, engine {ic.get('engine')})."
    nl = ic.get("nseLibrary") or {}
    if nl.get("ok") is False:
        out["nselib"] = f"NSE library {nl.get('version')} lacks {', '.join(nl.get('missing') or [])}: NSE data stops."
    for name in CORE_SOURCES:
        s = (health.get("sources") or {}).get(name) or {}
        ok, bad = int(s.get("ok") or 0), int(s.get("failed") or 0)
        if ok + bad >= SOURCE_MIN_CALLS and ok / (ok + bad) < SOURCE_MIN_OK_SHARE:
            out[f"source:{name}"] = f"{name} calls failing: {ok} worked, {bad} failed in the last run."
    for name, why in ((health.get("runGuard") or {}).get("sourcesDown") or {}).items():
        out.setdefault(f"down:{name}", f"{name} switched off during the run ({why}).")
    as_of = None
    try:
        as_of = date.fromisoformat(str((regime or {}).get("asOf"))[:10])
    except Exception:
        pass
    if as_of is None or (today - as_of).days > 4:
        out["index"] = f"Market index data is old (last {(regime or {}).get('asOf') or 'none'}): regime and RS are stale."
    return out


HEALTH_CONFIRM_RUNS = 2      # a problem must show in 2 runs in a row before a message (no alert on a one-off blip)


def health_alert_step(state: dict[str, Any] | None, problems: dict[str, str], now_iso: str) -> tuple[list[tuple[str, str, str]], dict[str, Any]]:
    """Pure: (state from the last run, this run's problems) -> ([(title, body, prio)], new state).
    A problem is reported once, after it shows in HEALTH_CONFIRM_RUNS runs in a row; a reported
    problem that is gone gets one 'fixed' message."""
    state = {k: dict(v) for k, v in (state or {}).items() if isinstance(v, dict)}
    msgs: list[tuple[str, str, str]] = []
    for key, text in problems.items():
        s = state.setdefault(key, {"since": now_iso, "runs": 0, "sent": False})
        s["runs"] = int(s.get("runs") or 0) + 1
        s["text"] = text
        if not s.get("sent") and s["runs"] >= HEALTH_CONFIRM_RUNS:
            msgs.append(("PEAD system problem", f"{text} Since {str(s.get('since'))[:16].replace('T', ' ')} UTC. "
                         "The page keeps the last good data; check before trading on it.", "high"))
            s["sent"] = True
    for key in [k for k in state if k not in problems]:
        if state[key].get("sent"):
            msgs.append(("PEAD system fixed", f"Working again: {state[key].get('text') or key}", "default"))
        del state[key]
    return msgs, state


def next_result_view(rdate: Any, today: date, sessions_to: int | None) -> dict[str, Any] | None:
    """A held stock's next announced result: {date, days, sessions, warn} (warn within 5 sessions)."""
    try:
        d = date.fromisoformat(str(rdate)[:10])
    except Exception:
        return None
    if d < today:
        return None
    return {"date": d.isoformat(), "days": (d - today).days, "sessions": sessions_to,
            "warn": sessions_to is not None and sessions_to <= 5}


# ---------------------------------------------------------------------------
# 2.9.88 (owner: "1 and 2" for Darvas): a track record from the owner's exact rules,
# and the same safety checks as PEAD (surveillance, results soon).
# ---------------------------------------------------------------------------
DARVAS_MAX_CHASE_PCT = 3.0      # no fill more than 3% above the reversal candle's high
DARVAS_RESULT_BLOCK_SESSIONS = 5


def darvas_backtest_stock(symbol: str, dates: list[str], o, h, l, c, v, trail_from_r: float | None = None) -> list[dict[str, Any]]:
    """Replays the owner's Darvas rules on one stock's daily bars, oldest first:
    a 4% screen hit within the last DARVAS_KEEP_SESSIONS sessions, then a REVERSAL candle
    (darvas_signal, 200-day average known) with risk to its stop at most DARVAS_MAX_RISK_PCT;
    next session, a buy when the high passes the candle's high (fill = the higher of the
    open and that high; skipped if above it by more than DARVAS_MAX_CHASE_PCT); then out on
    the first CLOSE below the trail = max(stop, 10 EMA) (as My trades judges a Darvas trade).
    Not replayed (no history kept): the sector filter, surveillance, upcoming results."""
    n = len(c)
    if n < 60 or any(x is None for x in c):
        return []
    e10 = _ema_series(c, 10)
    hits = [darvas_hit(o, h, l, c, v, i) for i in range(n)]
    trades: list[dict[str, Any]] = []
    pend, pos = None, None
    for i in range(21, n):
        if pos is None and pend is not None:
            s, pdh = pend, pend["pdh"]
            pend = None
            if h[i] is not None and pdh and h[i] > pdh:
                fill = max(o[i] or pdh, pdh)
                if fill <= pdh * (1 + DARVAS_MAX_CHASE_PCT / 100) and fill > s["stop"]:
                    pos = {"symbol": symbol, "signalDate": dates[i - 1], "entryDate": dates[i], "entry": _r2(fill),
                           "stop": s["stop"], "risk": fill - s["stop"], "i": i}
        if pos is not None:
            if trail_from_r is not None and c[i] >= pos["entry"] + trail_from_r * pos["risk"]:
                pos["armed"] = True
            # trail_from_r (what-if only): the 10 EMA trail starts after a close at +trail_from_r R
            trail = max(pos["stop"], e10[i]) if trail_from_r is None or pos.get("armed") else pos["stop"]
            if c[i] < trail:
                r = (c[i] - pos["entry"]) / pos["risk"]
                trades.append({k: pos[k] for k in ("symbol", "signalDate", "entryDate", "entry", "stop")}
                              | {"exitDate": dates[i], "exit": _r2(c[i]), "r": _r2(r), "sessions": i - pos["i"],
                                 "pct": _r2((c[i] / pos["entry"] - 1) * 100)})
                pos = None
            continue
        if any(hits[j] for j in range(max(21, i - DARVAS_KEEP_SESSIONS + 1), i + 1)):
            s = darvas_signal(o, h, l, c, i)
            if (s and s["signal"] == "REVERSAL" and s.get("sma200") is not None and s.get("riskPct") is not None
                    and s["riskPct"] <= DARVAS_MAX_RISK_PCT):
                pend = s
    if pos is not None:
        r = (c[-1] - pos["entry"]) / pos["risk"]
        trades.append({k: pos[k] for k in ("symbol", "signalDate", "entryDate", "entry", "stop")}
                      | {"exitDate": None, "exit": None, "last": _r2(c[-1]), "r": _r2(r), "sessions": n - 1 - pos["i"],
                         "pct": _r2((c[-1] / pos["entry"] - 1) * 100), "open": True})
    return trades


def darvas_backtest_summary(trades: list[dict[str, Any]], recent: int = 25) -> dict[str, Any]:
    """Closed trades -> win rate, average R, profit factor, holding time, worst losing streak
    (in exit-date order); open ones are listed apart."""
    closed = sorted([t for t in trades if not t.get("open")], key=lambda t: (t["exitDate"], t["symbol"]))
    open_ = sorted([t for t in trades if t.get("open")], key=lambda t: t["entryDate"], reverse=True)
    rs = [t["r"] for t in closed if t.get("r") is not None]
    wins, losses = [x for x in rs if x > 0], [x for x in rs if x <= 0]
    streak = worst = 0
    for x in rs:
        streak = streak + 1 if x <= 0 else 0
        worst = max(worst, streak)
    first = min((t["entryDate"] for t in trades), default=None)
    months: dict[str, list[float]] = {}
    for t in closed:
        months.setdefault(t["exitDate"][:7], []).append(t["r"])
    return {
        "trades": len(rs), "from": first, "to": max((t["exitDate"] for t in closed), default=None),
        "winRate": _r2(len(wins) / len(rs) * 100) if rs else None,
        "avgR": _r2(sum(rs) / len(rs)) if rs else None,
        "avgWinR": _r2(sum(wins) / len(wins)) if wins else None,
        "avgLossR": _r2(sum(losses) / len(losses)) if losses else None,
        "profitFactor": _r2(sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else None,
        "totalR": _r2(sum(rs)) if rs else None,
        "bigWins": sum(1 for x in rs if x >= 2),
        "avgSessions": _r2(sum(t["sessions"] for t in closed) / len(closed)) if closed else None,
        "worstStreak": worst,
        "byMonth": [{"month": m, "trades": len(v), "avgR": _r2(sum(v) / len(v)), "winRate": _r2(sum(1 for x in v if x > 0) / len(v) * 100)}
                    for m, v in sorted(months.items())],
        "recent": list(reversed(closed[-recent:])),
        "open": open_[:recent], "openCount": len(open_),
    }


def darvas_no_entry(row: dict[str, Any]) -> list[str]:
    """Why a Darvas row must not be bought now (safety checks, same as PEAD's)."""
    out = []
    sv = row.get("surveillance") or {}
    if sv.get("level") == "BLOCK":
        out.append("exchange surveillance: " + ", ".join(sv.get("tags") or []))
    nr = row.get("nextResult") or {}
    if nr.get("sessions") is not None and nr["sessions"] <= DARVAS_RESULT_BLOCK_SESSIONS:
        out.append(f"results on {nr['date']} ({nr['sessions']} session{'s' if nr['sessions'] != 1 else ''} away)")
    return out


# ---------------------------------------------------------------------------
# 2.9.89 Darvas rules v2 (owner: "Keep the best version", 30 Nov 2026), chosen from the
# backtest study the same evening (55 trades 23 Mar - 25 Nov 2026, +0.28R a trade after
# costs, positive in both halves):
#   setup  = a 4% screen hit within DARVAS_KEEP_SESSIONS sessions; Stage 2 as before (above
#            the 50-day, 50-day above the 200-day when known); close >= 20 EMA; the day's low
#            touches the 10 EMA (within 2.5%; 2% until 10 Dec 2026); closes in the upper half, at or above the 10 EMA
#            and at most 2.5% above it; within 15% of the 52-week high; NIFTY 500 above its
#            50 EMA. Buy at the close (3:15-3:25 pm) of that day.
#   stop   = the lower of the candle's low (-0.2%) and the 20 EMA -1%; risk at most 5%.
#   exits  = sell half when the price reaches +2R; the rest keeps the stop until a close at
#            +0.5R, then trails max(stop, 10 EMA): out on a close below. No sector filter
#            (it made the tested version worse).
# ---------------------------------------------------------------------------
DARVAS_NEAR_HIGH_PCT = 15.0
DARVAS_HALF_AT_R = 2.0
DARVAS_ARM_R = 0.5
DARVAS_COST_PCT = 0.25          # round-trip costs, % of the entry (track record only)


def darvas_v2_setup(e10: float, e20: float, s50: float | None, s200: float | None, hi250: float | None,
                    o: float | None, h: float, l: float, c: float, hit_recent: bool, market_ok: bool | None) -> dict[str, Any]:
    """One candle against the v2 setup. Returns {ok, why (what failed), stop, riskPct, distPct}.
    The same function serves the end-of-day radar, the 3:15 pm live check and the track record."""
    why = []
    if not hit_recent:
        why.append("no 4% screen hit in the last 8 sessions")
    if s50 is None or not (c > s50 and (s200 is None or s50 > s200)):
        why.append("not Stage 2")
    if c < e20:
        why.append("below the 20 EMA")
    dist = (c / e10 - 1) * 100 if e10 else None
    if not (l <= e10 * (1 + DARVAS_ZONE_PCT / 100)):
        why.append("low did not touch the 10 EMA")
    if not (h > l and c >= l + (h - l) / 2):
        why.append("closed in the lower half")
    if c < e10:
        why.append("closed below the 10 EMA")
    elif dist is not None and dist > DARVAS_ZONE_PCT:
        why.append(f"{dist:.1f}% above the 10 EMA (max {DARVAS_ZONE_PCT:g}%)")
    hi = max(x for x in (hi250, h) if x is not None)
    if c < hi * (1 - DARVAS_NEAR_HIGH_PCT / 100):
        why.append(f"more than {DARVAS_NEAR_HIGH_PCT:.0f}% below the 52-week high")
    if market_ok is False:
        why.append("NIFTY 500 below its 50 EMA")
    elif market_ok is None:
        why.append("market state unknown")
    stop = min(l * 0.998, e20 * 0.99)
    risk = (c - stop) / c * 100 if c > stop else None
    if risk is None or risk > DARVAS_MAX_RISK_PCT:
        why.append(f"risk {risk:.1f}% to the stop (max {DARVAS_MAX_RISK_PCT:.0f}%)" if risk is not None else "stop above the price")
    return {"ok": not why, "why": why, "stop": _r2(stop), "riskPct": _r2(risk), "distPct": _r2(dist)}


def darvas_v2_state(dates: list[str], o, h, l, c, v) -> dict[str, Any] | None:
    """End-of-day state a stock carries into tomorrow's 3:15 pm check: yesterday's EMAs and
    the sums that let today's live price finish them."""
    n = len(c)
    if n < 22 or any(x is None for x in c[-50:]):
        return None
    e10, e20 = _ema_series(c, 10)[-1], _ema_series(c, 20)[-1]
    hits_next = any(darvas_hit(o, h, l, c, v, i) for i in range(max(21, n - DARVAS_KEEP_SESSIONS + 1), n))
    s200 = sum(c[-200:]) / 200 if n >= 200 else None
    return {"asOf": dates[-1], "ema10": _r2(e10), "ema20": _r2(e20), "sum49": _r2(sum(c[-49:])) if n >= 49 else None,
            "sma200": _r2(s200), "hi250": _r2(max(x for x in h[-249:] if x is not None)), "hitWindow": hits_next}


def darvas_live_setup(state: dict[str, Any], o: float | None, h: float, l: float, price: float, market_ok: bool | None) -> dict[str, Any] | None:
    """The v2 setup on today's candle so far (live open / high / low, last price as the close)."""
    if not state or state.get("ema10") is None or state.get("ema20") is None or state.get("sum49") is None:
        return None
    e10 = state["ema10"] + 2 / 11 * (price - state["ema10"])
    e20 = state["ema20"] + 2 / 21 * (price - state["ema20"])
    s50 = (state["sum49"] + price) / 50
    out = darvas_v2_setup(e10, e20, s50, state.get("sma200"), state.get("hi250"), o, h, l, price,
                          bool(state.get("hitWindow")), market_ok)
    out.update(ema10=_r2(e10), ema20=_r2(e20), price=_r2(price), halfTarget=_r2(price + DARVAS_HALF_AT_R * (price - out["stop"])) if out.get("stop") else None)
    return out


def darvas_buy_zone(state: dict[str, Any], o: float | None, h: float, l: float, price: float,
                    market_ok: bool | None, steps: int = 120) -> dict[str, Any] | None:
    """2.9.92 (owner: "give me a buyable list at 3 pm"): the prices at which today's candle would pass the
    v2 setup if the stock closed there (today's high / low stretch to that price). Uses darvas_live_setup
    itself on a grid from 4% below to 4% above the live 10 EMA. -> {low, high, stop, riskPct, now, inZone} or None."""
    if not state or state.get("ema10") is None or not price:
        return None
    e10 = state["ema10"] + 2 / 11 * (price - state["ema10"])
    lo_p, hi_p = e10 * 0.96, e10 * 1.04
    ok = []
    for k in range(steps + 1):
        p = lo_p + (hi_p - lo_p) * k / steps
        s = darvas_live_setup(state, o, max(h, p), min(l, p), p, market_ok)
        if s and s.get("ok"):
            ok.append((p, s))
    if not ok:
        return None
    a, b = ok[0], ok[-1]
    now = darvas_live_setup(state, o, h, l, price, market_ok) or {}
    return {"low": _r2(a[0]), "high": _r2(b[0]), "stop": a[1]["stop"], "riskPct": _r2(max(a[1]["riskPct"] or 0, b[1]["riskPct"] or 0)),
            "now": _r2(price), "inZone": bool(now.get("ok")), "touched": l <= e10 * (1 + DARVAS_ZONE_PCT / 100)}


def darvas_backtest_v2(symbol: str, dates: list[str], o, h, l, c, v, market_ok: dict[str, bool]) -> list[dict[str, Any]]:
    """The v2 rules replayed on one stock's daily bars (after costs); market_ok: date -> NIFTY 500 above its 50 EMA."""
    n = len(c)
    if n < 60 or any(x is None for x in c) or any(x is None for x in h) or any(x is None for x in l):
        return []
    e10, e20 = _ema_series(c, 10), _ema_series(c, 20)
    hits = [darvas_hit(o, h, l, c, v, i) for i in range(n)]
    trades, pos = [], None
    for i in range(21, n):
        if pos is not None:
            e, R = pos["entry"], pos["risk"]
            if pos["half"] is None and h[i] >= e + DARVAS_HALF_AT_R * R:
                pos["half"] = DARVAS_HALF_AT_R
            pos["best"] = max(pos["best"], c[i])
            armed = pos["best"] >= e + DARVAS_ARM_R * R
            line = max(pos["stop"], e10[i]) if armed else pos["stop"]
            if c[i] < line:
                r = (c[i] - e) / R
                if pos["half"] is not None:
                    r = 0.5 * pos["half"] + 0.5 * r
                r -= DARVAS_COST_PCT / 100 * e / R
                trades.append({"symbol": symbol, "signalDate": pos["d"], "entryDate": pos["d"], "entry": _r2(e), "stop": _r2(pos["stop"]),
                               "exitDate": dates[i], "exit": _r2(c[i]), "r": _r2(r), "sessions": i - pos["i"],
                               "halfAt2R": pos["half"] is not None, "pct": _r2((c[i] / e - 1) * 100)})
                pos = None
            continue
        if dates[i] not in market_ok:
            continue
        s50 = sum(c[i - 49:i + 1]) / 50 if i >= 49 else None
        s200 = sum(c[i - 199:i + 1]) / 200 if i >= 199 else None
        hit = any(hits[j] for j in range(max(21, i - DARVAS_KEEP_SESSIONS + 1), i + 1))
        if not hit:
            continue
        s = darvas_v2_setup(e10[i], e20[i], s50, s200, max(h[max(0, i - 249):i]) if i else None, o[i], h[i], l[i], c[i],
                            True, market_ok.get(dates[i]))
        if s["ok"]:
            pos = {"entry": c[i], "stop": s["stop"], "risk": c[i] - s["stop"], "i": i, "d": dates[i], "best": c[i], "half": None}
    if pos is not None:
        trades.append({"symbol": symbol, "signalDate": pos["d"], "entryDate": pos["d"], "entry": _r2(pos["entry"]), "stop": _r2(pos["stop"]),
                       "exitDate": None, "exit": None, "last": _r2(c[-1]), "r": _r2((c[-1] - pos["entry"]) / pos["risk"]),
                       "sessions": n - 1 - pos["i"], "halfAt2R": pos["half"] is not None, "pct": _r2((c[-1] / pos["entry"] - 1) * 100), "open": True})
    return trades


def market_ok_by_date(dates: list[str], closes: list[float]) -> dict[str, bool]:
    """NIFTY 500 above its 50 EMA on each date (from the 50th session on)."""
    e = _ema_series(closes, 50)
    return {str(d)[:10]: closes[i] > e[i] for i, d in enumerate(dates) if i >= 49}


DARVAS_WATCH_DIST_PCT = 6.0     # a close within 6% above the 10 EMA can tag it tomorrow


def darvas_next_zone(state: dict[str, Any], market_ok: bool | None, steps: int = 160) -> dict[str, Any]:
    """2.9.96 (owner, 2 Dec: "Darvas is confusing: just below this, above this; give proper analysis"):
    the next session's buy zone from the v2 rule itself. For each possible 3:15 pm price p (8% below to 8%
    above the 10 EMA) the day is taken at its best case for the rule - the low dips exactly to the 10 EMA,
    the close is the day's high - and darvas_live_setup decides. -> {ok, low, high, touch, stop, riskPct}
    or {ok: False, why: [reasons at the 10 EMA]}. The 3 pm alert gives the exact levels on the day."""
    if not state or state.get("ema10") is None or state.get("ema20") is None or state.get("sum49") is None:
        return {"ok": False, "why": ["not enough price history"]}
    base = state["ema10"]
    good = []
    for k in range(steps + 1):
        p = base * (0.92 + 0.16 * k / steps)
        e10p = state["ema10"] + 2 / 11 * (p - state["ema10"])
        s = darvas_live_setup(state, min(p, max(e10p, p * 0.98)), p, min(p, e10p), p, market_ok)
        if s and s.get("ok"):
            good.append((p, s))
    if not good:
        p = base * 1.005
        e10p = state["ema10"] + 2 / 11 * (p - state["ema10"])
        s = darvas_live_setup(state, p, p, e10p, p, market_ok) or {}
        return {"ok": False, "why": list(s.get("why") or ["no price passes the rule"])}
    (a, sa), (b, sb) = good[0], good[-1]
    return {"ok": True, "low": _r2(a), "high": _r2(b), "touch": _r2(sa["ema10"] * (1 + DARVAS_ZONE_PCT / 100)),
            "stop": _r2(min(sa["stop"], sb["stop"])), "riskPct": _r2(max(sa.get("riskPct") or 0, sb.get("riskPct") or 0))}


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


# ---------------------------------------------------------------------------
# 2.9.90 PEAD edge score (owner: "Display only", 30 Nov 2026). From the study of
# this season's logged entries (110 in the owner's universe, R after 10 sessions):
# beating the NIFTY 500 over 1 month 74% won / +1.17R (vs 52% / +0.41R); result-day
# volume under 3x 72% / +1.23R (vs 49% / +0.18R); risk to the stop <= 6% +0.93R
# (vs +0.25R). 3 of 3: 86% / +2.19R (n=14); 2+: 69% / +1.30R (n=65); 0: -0.08R.
# Display only: no plan, grade or alert threshold uses it.
# ---------------------------------------------------------------------------
EDGE_VOL_MAX = 3.0
EDGE_RISK_MAX_PCT = 6.0


def trend_template(stage: Any, last: Any, high_52w: Any, low_52w: Any) -> bool | None:
    """2.9.103 Minervini's trend template: Stage 2 (price over the 50 / 150 / rising 200-day averages, trend_stage)
    and the price at least 30% over its 52-week low and within 25% of its 52-week high."""
    st, c, hi, lo = (stage or {}).get("stage") if isinstance(stage, dict) else None, _num(last), _num(high_52w), _num(low_52w)
    if not isinstance(stage, dict) or c is None or hi is None or lo is None:
        return None
    return bool(st == 2 and c >= 1.3 * lo and c >= 0.75 * hi)


NEAR_HIGH_PCT = 10.0        # 2.9.105: edge when the price is within 10% of the 52-week high


def near_high(last: Any, high_52w: Any) -> dict[str, Any] | None:
    """{ok, pct}: the price within NEAR_HIGH_PCT of its 52-week high (pct = how far below it, %)."""
    c, hi = _num(last), _num(high_52w)
    if c is None or hi is None or hi <= 0:
        return None
    below = max(0.0, (1 - c / hi) * 100)
    return {"ok": below <= NEAR_HIGH_PCT, "pct": _r2(below)}


def edge_score(stock_ret21: Any, index_ret21: Any, rvol: Any, entry: Any, sl: Any,
               stage2: bool | None = None, rev_qoq: Any = None, pat_qoq: Any = None,
               near: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """{score, known, of, checks: [{key, ok (True / False / None), text}]}; None when nothing is known.
    2.9.103 (owner, 4 Dec): two more checks from the famous-trader backtest: Minervini's trend template
    ("stage2") and revenue and profit both up on the last quarter ("accel"). Logged entries keep the
    original three (the scorecard groups by them).
    2.9.105 (owner, 5 Dec): a sixth, "nearHigh": within 10% of the 52-week high. 8-year backtest (2019-26,
    true BSE / NSE result days): current entries near the high +0.43R a trade vs +0.17R for stocks 25%+ below it."""
    s, i, v, e, l = _num(stock_ret21), _num(index_ret21), _num(rvol), _num(entry), _num(sl)
    checks = []
    if s is not None and i is not None:
        checks.append({"key": "rs", "ok": s > i, "text": f"1 month {s:+.1f}% vs NIFTY 500 {i:+.1f}%"})
    else:
        checks.append({"key": "rs", "ok": None, "text": "1-month move vs NIFTY 500 not known"})
    if v is not None:
        checks.append({"key": "vol", "ok": v < EDGE_VOL_MAX, "text": f"result-day volume {v:.1f}x normal (edge under {EDGE_VOL_MAX:.0f}x)"})
    else:
        checks.append({"key": "vol", "ok": None, "text": "result-day volume not known"})
    if e is not None and l is not None and e > l:
        r = (e - l) / e * 100
        checks.append({"key": "risk", "ok": r <= EDGE_RISK_MAX_PCT, "text": f"risk {r:.1f}% to the stop (edge at {EDGE_RISK_MAX_PCT:.0f}% or less)"})
    else:
        checks.append({"key": "risk", "ok": None, "text": "no entry and stop yet"})
    checks.append({"key": "stage2", "ok": stage2,
                   "text": "Stage 2 trend template (above rising 50 / 150 / 200-day averages, near the 52-week high)"
                   if stage2 else "not in a Stage 2 trend template" if stage2 is False else "trend template not known"})
    rq, pq = _num(rev_qoq), _num(pat_qoq)
    checks.append({"key": "accel", "ok": (rq > 0 and pq > 0) if rq is not None and pq is not None else None,
                   "text": f"vs last quarter: revenue {rq:+.1f}%, profit {pq:+.1f}% (edge when both are up)"
                   if rq is not None and pq is not None else "growth vs last quarter not known"})
    if near is not None:
        checks.append({"key": "nearHigh", "ok": near["ok"],
                       "text": (f"{near['pct']:.1f}% below the 52-week high (edge within {NEAR_HIGH_PCT:.0f}%)" if near["pct"] > 0
                                else "at the 52-week high")})
    else:
        checks.append({"key": "nearHigh", "ok": None, "text": "52-week high not known"})
    known = sum(c["ok"] is not None for c in checks)
    if not known:
        return None
    return {"score": sum(c["ok"] is True for c in checks), "known": known, "of": len(checks), "checks": checks}


def ret_on(dates: list[str], closes: list[float], day: str, n: int = 21) -> float | None:
    """% change over the n sessions up to the last session on or before day."""
    k = None
    for i, d in enumerate(dates):
        if str(d)[:10] <= str(day)[:10]:
            k = i
        else:
            break
    if k is None or k < n or not closes[k - n]:
        return None
    return _r2((closes[k] / closes[k - n] - 1) * 100)



# ---------------------------------------------------------------------------
# 2.9.120 (owner, 8 Dec: "he goes through all the news ... that is very easy for you to also do"): the exchange's
# company announcements, read every run, kept when they are a business catalyst (an order, guidance or an investor
# meet, expansion, a deal, a rating upgrade, a buyback or fund raise). Information for the owner's judgement and a
# live record; NOT an entry signal (8-year test: buying any non-result 3x-volume up day lost in 2024-26, PF 0.92).
CATALYST_KEEP_DAYS = 7
_CAT_RULES = (
    # the frequent "Analysts/Institutional Investor Meet/Con. Call Updates" schedules are routine and skipped below
    ("GUIDANCE", r"guidance|outlook|investor (?:day|presentation)|business update|projection"),
    ("ORDER", r"(?<!in )\border(?:s)?\b(?! to\b| of the| dated| passed| under| of hon| from the (?:hon|court|tribunal))|"
              r"\bcontract\b|letter of (?:intent|award)|\bLoI\b|\bLoA\b|bagging|awarded|purchase order|\bwins?\b"),
    ("EXPANSION", r"capacity|commission|commercial (?:production|operation)|new plant|expansion|capex|greenfield|brownfield|launch"),
    ("DEAL", r"acqui|merger|amalgamat|joint venture|\bJV\b|\bMoU\b|partnership|strategic (?:alliance|investment|agreement)|collaborat"),
    ("RATING", r"(?:rating|outlook).{0,60}(?:upgrade|revised (?:upward|to positive))|upgrade.{0,40}rating"),
    ("CAPITAL", r"buy-?back|bonus|stock split|sub-?division|fund ?rais|\bQIP\b|preferential (?:issue|allotment)|rights issue"),
)
_CAT_RX = [(k, _re.compile(p, _re.I)) for k, p in _CAT_RULES]
_CAT_SKIP = _re.compile(r"trading window|newspaper|duplicate share|loss of share|regulation 74|compliance certificate|\bESOP\b|"
                        r"closure of|record date|book closure|intimation of (?:board meeting|record)|financial results?\b|"
                        r"audio recording|transcript|scrutini[sz]er|voting results|postal ballot|change in (?:director|auditor)|"
                        r"analysts?/institutional investor meet|con\. ?call updates|schedule of (?:analyst|investor)", _re.I)


def catalyst_kind(text: str) -> str | None:
    """The catalyst kind of an announcement headline, or None for routine filings."""
    t = _re.sub(r"\s+", " ", text or "")
    if not t or _CAT_SKIP.search(t):
        return None
    if _re.search(r"credit rating|\brating\b", t, _re.I):            # only an upgrade counts; "outlook stable" is not guidance
        return "RATING" if _re.search(r"upgrade|revised (?:upward|to positive)", t, _re.I) else None
    for kind, rx in _CAT_RX:
        if rx.search(t):
            return kind
    return None


def catalyst_merge(old: list[dict[str, Any]], new: list[dict[str, Any]], today: date,
                   keep_days: int = CATALYST_KEEP_DAYS) -> list[dict[str, Any]]:
    """Old + new rows (de-duplicated by id, newest first), only the last keep_days days."""
    cut = (today - timedelta(days=keep_days)).isoformat()
    seen, out = set(), []
    for r in sorted((old or []) + (new or []), key=lambda x: str(x.get("at") or ""), reverse=True):
        k = r.get("id") or (str(r.get("at"))[:16], str(r.get("text"))[:80])
        if k in seen or str(r.get("at") or "")[:10] < cut:
            continue
        seen.add(k)
        out.append(r)
    return out


def catalyst_view(rows: list[dict[str, Any]], isin_sym: dict[str, str], limit: int = 120) -> list[dict[str, Any]]:
    """Rows for stocks on the page (ISIN -> NSE symbol), newest first."""
    out = []
    for r in rows or []:
        sym = isin_sym.get(str(r.get("isin") or "").upper())
        if sym:
            out.append({"symbol": sym, "at": r.get("at"), "kind": r.get("kind"), "text": r.get("text"), "url": r.get("url")})
    return out[:limit]



# ---------------------------------------------------------------------------
# 2.9.122 (owner, 8 Dec: "if DXY goes down it is good for metals; Shanti Gold moves with gold ... you are not
# identifying them"): global drivers. Their daily history is kept (master/drivers.json); which NSE stocks move with
# which driver is MEASURED from the data (master/driver_links.json), not assumed.
DRIVERS = (
    ("GC=F", "Gold"), ("SI=F", "Silver"), ("HG=F", "Copper"), ("ALI=F", "Aluminium"), ("BZ=F", "Brent crude"),
    ("NG=F", "Natural gas"), ("DX-Y.NYB", "Dollar index"), ("USDINR=X", "USD/INR"), ("^TNX", "US 10Y yield"),
    ("CT=F", "Cotton"), ("SB=F", "Sugar"),
)


def driver_moves(hist: dict[str, list], names: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Latest close and the move vs the close before (and over 5 sessions) for each driver with 2+ closes."""
    out = []
    for t, rows in (hist or {}).items():
        rows = [r for r in rows or [] if r and r[1] is not None]
        if len(rows) < 2:
            continue
        last, prev = rows[-1], rows[-2]
        five = rows[-6] if len(rows) >= 6 else rows[0]
        out.append({"ticker": t, "name": (names or {}).get(t, t), "date": last[0], "close": last[1],
                    "chgPct": round((last[1] / prev[1] - 1) * 100, 2) if prev[1] else None,
                    "chg5Pct": round((last[1] / five[1] - 1) * 100, 2) if five[1] else None})
    return out


# 2.9.127 (owner, 9 Dec: "in the sector list, show the pattern: Humble, Ziddi, Darvas, pullback or PEAD").
# Display only. Humble / Ziddi follow Sumit Gupta's swing setups as the owner described them, coded the same way as
# the 9 Dec lab (scratchpad s8/sumit_lab.py): tested 2019-26 they made money in 2019-23 and lost in 2024-26, so they
# are shown for reference and never reach the Buy list or alerts.
PATTERN_LOOKBACK = 30          # sessions since the qualifying box breakout
PATTERN_MAX_RISK_PCT = 10.0


def _sma_at(c: list[float], i: int, n: int) -> float | None:
    return sum(c[i - n + 1:i + 1]) / n if i >= n - 1 else None


def pattern_state(dates: list[str], o, h, l, c, v=None) -> list[dict[str, Any]]:
    """Humble / Ziddi state on the last session: 'today' (the entry closed today), 'recent' (triggered in the last
    3 sessions) or 'forming' (setting up; buy only above the trigger). Rules: Stage 2 (close > 150 > 200 SMA,
    50 > 150), RSI(14) >= 60 at the breakout, classic Darvas boxes (top = a high not beaten for 3 sessions, bottom =
    the lowest low after it that holds 3 sessions), a close under the 50 SMA resets the count and the first breakout
    after a reset is skipped. HUMBLE: 3-20 sessions after the breakout the low comes to the 10 EMA and it closes
    above the previous high; stop 1% under the pullback low. ZIDDI: 6-30 sessions after, a 5-session flat range
    (<= 6%) with the 10 EMA within 2% of its low, then a close above the range; stop 1% under the range."""
    n0 = len(c)
    k = n0
    while k > 0 and None not in (h[k - 1], l[k - 1], c[k - 1]):
        k -= 1
    h, l, c, dates = list(h[k:]), list(l[k:]), list(c[k:]), list(dates[k:])
    n = len(c)
    if n < 220:
        return []
    e10, rsi = _ema_series(c, 10), rsi_series(c, 14)
    cs = [0.0]
    for x in c:
        cs.append(cs[-1] + x)
    sma = lambda i, m: (cs[i + 1] - cs[i + 1 - m]) / m if i >= m - 1 else None
    def st2(i):
        s50, s150, s200 = sma(i, 50), sma(i, 150), sma(i, 200)
        return None not in (s50, s150, s200) and c[i] > s150 > s200 and s50 > s150
    count, top, bot, ti, bks, i = 0, None, None, 0, [], 200
    while i < n:
        s50 = sma(i, 50)
        if s50 is not None and c[i] < s50:
            count, top, bot = 0, None, None
        if top is None:
            if i + 3 < n and h[i] >= h[i - 1] and all(h[i + j] < h[i] for j in (1, 2, 3)):
                top, ti, bot = h[i], i, None
            i += 1
            continue
        if bot is None:
            if h[i] > top:
                top = None
                continue
            if i + 3 < n and i > ti and all(l[i + j] >= l[i] for j in (1, 2, 3)):
                bot = min(l[ti:i + 1])
            i += 1
            continue
        if c[i] > top:
            count += 1
            if count >= 2 and st2(i) and (rsi[i] or 0) >= 60:
                bks.append((i, count))
            top = bot = None
            i += 1
            continue
        if l[i] < bot:
            top = bot = None
        i += 1
    last = n - 1
    best: dict[str, dict[str, Any]] = {}
    rank = {"today": 3, "recent": 2, "forming": 1}
    for b, no in bks:                       # every qualifying breakout still in its window (a Ziddi breakout can be a box breakout too)
        if last - b > PATTERN_LOOKBACK:
            continue
        for r in _pattern_rows(dates, h, l, c, e10, sma, b, no, last):
            cur = best.get(r["pattern"])
            if cur is None or rank[r["state"]] > rank[cur["state"]]:
                best[r["pattern"]] = r
    return [best[k] for k in ("Humble", "Ziddi") if k in best]


def _pattern_rows(dates, h, l, c, e10, sma, b: int, no: int, last: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    n = last + 1
    def row(kind, state, trig, stop, j=None):
        risk = (trig - stop) / trig * 100 if trig else None
        if risk is None or risk <= 0 or risk > PATTERN_MAX_RISK_PCT:
            return None
        return {"pattern": kind, "state": state, "trigger": _r2(trig), "stop": _r2(stop), "riskPct": _r2(risk),
                "breakout": dates[b], "breakoutNo": no, "date": dates[j] if j is not None else None, "asOf": dates[last]}
    # HUMBLE
    hit = None
    for j in range(b + 3, min(b + 21, n)):
        s50 = sma(j, 50)
        if s50 is not None and c[j] < s50:
            hit = -1
            break
        if l[j] <= e10[j] * 1.01 and c[j] >= e10[j] * 0.99 and c[j] > h[j - 1]:
            hit = j
            break
    if hit is not None and hit >= 0 and last - hit <= 3:
        r = row("Humble", "today" if hit == last else "recent", c[hit], min(l[b:hit + 1]) * 0.99, hit)
        if r:
            out.append(r)
    elif hit is None and b + 3 <= last <= b + 20 and l[last] <= e10[last] * 1.03 and c[last] >= e10[last] * 0.97:
        r = row("Humble", "forming", h[last], min(l[b:last + 1]) * 0.99)
        if r:
            out.append(r)
    # ZIDDI
    hit = None
    for j in range(b + 6, min(b + 31, n)):
        hi, lo = max(h[j - 5:j]), min(l[j - 5:j])
        if hi / lo - 1 <= 0.06 and abs(e10[j - 1] / lo - 1) <= 0.02 and c[j] > hi:
            hit = j
            break
    if hit is not None and last - hit <= 3:
        r = row("Ziddi", "today" if hit == last else "recent", c[hit], min(l[hit - 5:hit]) * 0.99, hit)
        if r:
            out.append(r)
    elif hit is None and b + 5 <= last <= b + 30:
        hi, lo = max(h[last - 4:last + 1]), min(l[last - 4:last + 1])
        if hi / lo - 1 <= 0.06 and abs(e10[last] / lo - 1) <= 0.02:
            r = row("Ziddi", "forming", hi, lo * 0.99)
            if r:
                out.append(r)
    return out


# 2.9.133 (owner, 9 Dec: "when the sector leader is locked in UC the others get attention: can we make something like
# that?"). Display and logging only. A SPARK is a liquid stock up 10%+ on 3x its 20-day volume, or locked in its upper
# circuit (close at the day's high, up 4.9%+) on 3x volume. Its industry is "heating" for 10 sessions. Research (9 Dec,
# s8/sympathy.py, spark_trade.py, 2024-26): buying the spark stock next morning -0.07R; buying peers on spark day about
# break-even; a peer's Darvas pullback within 10 sessions with RS 90+ +0.85R (19 trades only). So it is a where-to-look
# flag; the buy stays the normal Darvas pullback.
HEAT_SPARK_PCT = 10.0
HEAT_CIRCUIT_PCT = 4.9
HEAT_VOLX = 3.0
HEAT_KEEP_SESSIONS = 10
HEAT_LOG_MAX = 600


def heat_stock_state(dates: list[str], o, h, l, c, v) -> dict[str, Any] | None:
    """Today's move, volume multiple, distance from the 10 EMA and any sparks in the last HEAT_KEEP_SESSIONS sessions."""
    n = len(c)
    if n < 25 or None in c[-22:] or None in v[-22:] or None in h[-22:]:
        return None
    e10 = _ema_series([x for x in c if x is not None][-60:], 10)[-1]
    sparks = []
    for i in range(max(21, n - HEAT_KEEP_SESSIONS), n):
        if not c[i - 1] or not v[i]:
            continue
        chg = (c[i] / c[i - 1] - 1) * 100
        base = sum(v[i - 20:i]) / 20
        volx = v[i] / base if base else None
        circuit = chg >= HEAT_CIRCUIT_PCT and h[i] and c[i] >= h[i] * 0.9995
        if volx and volx >= HEAT_VOLX and (chg >= HEAT_SPARK_PCT or circuit):
            sparks.append({"date": dates[i], "chgPct": _r2(chg), "volX": _r2(volx), "circuit": bool(circuit)})
    return {"chgPct": _r2((c[-1] / c[-2] - 1) * 100) if c[-2] else None, "close": _r2(c[-1]),
            "dist10": _r2((c[-1] / e10 - 1) * 100) if e10 else None, "sparks": sparks}


def industry_heat(states: dict[str, dict[str, Any]], industry: dict[str, str]) -> list[dict[str, Any]]:
    """Industries with a spark in the last HEAT_KEEP_SESSIONS sessions, newest first, with every liquid peer."""
    by: dict[str, list[str]] = {}
    for s, ind in industry.items():
        if ind and s in states:
            by.setdefault(ind, []).append(s)
    out = []
    for ind, syms in by.items():
        sp = [{"symbol": s, **x} for s in syms for x in states[s]["sparks"]]
        if not sp:
            continue
        sp.sort(key=lambda x: (x["date"], x["chgPct"]), reverse=True)
        sp = [x for k, x in enumerate(sp) if all(y["symbol"] != x["symbol"] for y in sp[:k])]   # newest spark per stock
        peers = [{"symbol": s, "chgPct": states[s]["chgPct"], "dist10": states[s]["dist10"], "close": states[s]["close"],
                  "spark": any(x["symbol"] == s for x in sp)} for s in syms]
        out.append({"industry": ind, "lastSpark": sp[0]["date"], "sparks": sp[:6], "peers": peers})
    out.sort(key=lambda x: (x["lastSpark"], len(x["sparks"])), reverse=True)
    return out


def heat_log_merge(log: list[dict[str, Any]], heat: list[dict[str, Any]], rs: dict[str, Any]) -> tuple[bool, list[dict[str, Any]]]:
    """Append each new spark once (date + symbol) with a snapshot of its peers, for the February check."""
    seen = {(x.get("date"), x.get("symbol")) for x in log}
    changed = False
    for h in heat:
        for sp in h["sparks"]:
            if (sp["date"], sp["symbol"]) in seen:
                continue
            seen.add((sp["date"], sp["symbol"]))
            changed = True
            log.append({"date": sp["date"], "symbol": sp["symbol"], "industry": h["industry"], "chgPct": sp["chgPct"],
                        "volX": sp["volX"], "circuit": sp["circuit"],
                        "peers": [{"symbol": p["symbol"], "dist10": p["dist10"], "close": p["close"], "rs": rs.get(p["symbol"])}
                                  for p in h["peers"] if p["symbol"] != sp["symbol"]][:30]})
    return changed, log[-HEAT_LOG_MAX:]


# 2.9.136 (owner, 10 Dec: "he goes through the news and knows which sector is next; why aren't you doing the same?").
# Light version, display and logging only: policy headlines from official feeds and trade news, matched by keyword to a
# theme, each theme mapped to the industries it moves; plus a calendar of known market events. Research context (9-10 Dec,
# s8): news-spike buys lost in 2024-26, peers after a sector spark were break-even, a trending sector added nothing, so
# this is a where-to-look aid. Every match is logged (master/policy_log.json) for the February check.
POLICY_FEEDS = [
    ("PIB", "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3"),
    ("RBI", "https://www.rbi.org.in/pressreleases_rss.xml"),
    ("SEBI", "https://www.sebi.gov.in/sebirss.xml"),
    ("News", "https://news.google.com/rss/search?q=India+(tariff+OR+%22free+trade%22+OR+%22trade+deal%22+OR+PLI+OR+"
             "%22anti-dumping%22+OR+%22customs+duty%22+OR+%22export+ban%22+OR+%22repo+rate%22)+when:2d&hl=en-IN&gl=IN&ceid=IN:en"),
]
POLICY_KEEP_DAYS = 21
POLICY_THEME_KEEP = 40                          # 2.9.182: newest headlines kept per theme
POLICY_THEMES = [
    {"key": "trade", "label": "Trade deal / tariffs",
     "rx": r"free trade|\bfta\b|\bcepa\b|trade (deal|pact|agreement)|tariff|customs duty|duty cut|import duty|export duty",
     "ind": r"textile|apparel|garment|yarn|leather|footwear|gems|jewel|seafood|marine|aquaculture|auto comp|chemical",
     "note": "Exporters gain from lower duties abroad; domestic makers can lose from cheaper imports."},
    {"key": "dumping", "label": "Anti-dumping / safeguard duty",
     "rx": r"anti-dumping|safeguard duty|countervailing",
     "ind": r"steel|iron|aluminium|chemical|glass|solar|paper|tyre",
     "note": "Usually helps the Indian makers of the protected product."},
    {"key": "defence", "label": "Defence orders / policy",
     "rx": r"(defen[cs]e|\bdac\b|armed forces|drdo|navy|army|air force|missile).*(procure|acquisition|contract|order|approv|export|indigen)|(procure|acquisition|contract|order|approv|export|indigen).*(defen[cs]e|armed forces|drdo|navy|army|air force|missile)",
     "ind": r"aerospace|defen[cs]e|shipbuild",
     "note": "Order wins and approvals move defence stocks; the order size matters."},
    {"key": "pli", "label": "PLI / manufacturing incentive",
     "rx": r"\bpli\b|production linked incentive|semiconductor|electronics manufactur",
     "ind": r"electronic|semiconductor|telecom equip|consumer durable|pharma|auto",
     "note": "Incentives help named sectors; check which companies were approved."},
    {"key": "rates", "label": "RBI / interest rates",
     "rx": r"repo rate|monetary policy|\bcrr\b|rate (cut|hike)|policy rate",
     "ind": r"bank|finance|nbfc|housing finance|realty|real estate|automobile|2/3 wheel",
     "note": "Rate cuts help lenders, housing and autos; hikes do the opposite."},
    {"key": "infra", "label": "Infrastructure / railways / capex",
     "rx": r"railway|vande bharat|metro rail|highway|infrastructure|capex|national infrastructure",
     "ind": r"railway|construction|civil|cement|capital goods|heavy electrical|industrial machinery|engineering",
     "note": "Government capex and orders help builders and equipment makers."},
    {"key": "power", "label": "Power / renewables",
     "rx": r"solar|renewable|green hydrogen|transmission|power (sector|demand|generation)|battery storage|electricity",
     "ind": r"power|electric|cable|solar|renewable|heavy electrical|transformer",
     "note": "Grid and renewable spending helps power equipment, cables and transformers."},
    {"key": "oil", "label": "Fuel / oil & gas",
     "rx": r"crude|petrol|diesel|windfall|natural gas|\blpg\b|\bapm\b|oil marketing",
     "ind": r"oil|gas|refiner|petroleum|paints|lubricant",
     "note": "Fuel price moves change refiners', OMCs' and paint makers' costs."},
    {"key": "pharma", "label": "Pharma regulation",
     "rx": r"usfda|\bnppa\b|drug pric|pharmaceutical|medical device",
     "ind": r"pharma|drug|healthcare|medical",
     "note": "Plant inspections and price controls hit or help specific companies."},
    {"key": "agri", "label": "Agri / commodities policy",
     "rx": r"\bmsp\b|sugar|ethanol|fertili[sz]er|monsoon|export ban|rice export|wheat|edible oil",
     "ind": r"sugar|fertili[sz]er|agro|agri|edible oil|alcohol|distiller|rice",
     "note": "Export rules, ethanol prices and subsidies move these quickly."},
    {"key": "ev", "label": "EV / auto policy",
     "rx": r"electric vehicle|\bev\b|pm e-drive|fame|vehicle scrappage|emission norm",
     "ind": r"automobile|2/3 wheel|auto comp|battery|electric",
     "note": "Subsidies and norms shift demand between makers."},
    {"key": "it", "label": "IT / visa / telecom",
     "rx": r"h-1b|visa|outsourcing|spectrum|telecom tariff|data centre|data center",
     "ind": r"software|it enabled|computers|telecom|data",
     "note": "US visa and outsourcing rules matter for IT services."},
]
# Known market events (checked on 10 Dec 2026). "confirmed": False = expected, date not yet announced.
POLICY_EVENTS = [
    {"date": "2026-12-16", "label": "India-EU free trade agreement signing (Brussels)", "themes": ["trade"], "confirmed": True},
    {"date": "2027-01-15", "label": "Q3 FY27 results season starts (about mid-January)", "themes": [], "confirmed": False},
    {"date": "2027-01-27", "end": "2027-01-27", "label": "US Fed decision (FOMC 26-27 Jan)", "themes": ["rates"], "confirmed": True},
    {"date": "2027-02-01", "label": "Union Budget 2027-28 (usually 1 Feb; not yet announced)", "themes": ["infra", "pli", "defence", "agri"], "confirmed": False},
    {"date": "2027-02-05", "label": "RBI policy decision (MPC 3-5 Feb)", "themes": ["rates"], "confirmed": True},
    {"date": "2027-03-17", "label": "US Fed decision (FOMC 16-17 Mar)", "themes": ["rates"], "confirmed": True},
]


def policy_parse_rss(text: str, source: str) -> list[dict[str, Any]]:
    """Title, link and date of each RSS <item> or Atom <entry>. Government feeds are often not valid XML (a stray '&',
    a BOM, HTML around the feed), so a tolerant regex reader takes over when the XML parser fails or finds nothing."""
    import html as _html
    from email.utils import parsedate_to_datetime
    def _date(raw: str) -> str | None:
        raw = (raw or "").strip()
        if not raw:
            return None
        try:
            return parsedate_to_datetime(raw).date().isoformat()
        except Exception:
            m = _re.match(r"(\d{4}-\d{2}-\d{2})", raw)
            return m.group(1) if m else None
    def _clean(x: str) -> str:
        x = _re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", x or "", flags=_re.S)
        x = _re.sub(r"<[^>]+>", " ", x)
        return _re.sub(r"\s+", " ", _html.unescape(x)).strip()
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    text = (text or "").lstrip("\ufeff \r\n\t")
    out: list[dict[str, Any]] = []
    for block in _re.findall(r"<(?:\w+:)?(?:item|entry)\b[^>]*>(.*?)</(?:\w+:)?(?:item|entry)>", text, flags=_re.S | _re.I):
        tm = _re.search(r"<(?:\w+:)?title\b[^>]*>(.*?)</(?:\w+:)?title>", block, flags=_re.S | _re.I)
        title = _clean(tm.group(1)) if tm else ""
        if not title:
            continue
        lm = _re.search(r"<(?:\w+:)?link\b[^>]*>(.*?)</(?:\w+:)?link>", block, flags=_re.S | _re.I)
        link = _clean(lm.group(1)) if lm else ""
        if not link:
            lh = _re.search(r"<(?:\w+:)?link\b[^>]*href=[\"']([^\"']+)", block, flags=_re.I)
            link = _html.unescape(lh.group(1)) if lh else ""
        dm = _re.search(r"<(?:\w+:)?(?:pubDate|published|updated|date)\b[^>]*>(.*?)</", block, flags=_re.S | _re.I)
        out.append({"title": title[:300], "link": link[:500], "date": _date(_clean(dm.group(1))) if dm else None, "source": source})
    return out


# 2.9.138: sports "trade deal" headlines (IPL player trades) are not policy news
POLICY_SPORTS = r"\b(ipl|cricket|captaincy|captain|wicket|franchise|squad|odi|t20|fifa|football)\b"


def policy_match(title: str) -> list[str]:
    t = title.lower()
    if _re.search(POLICY_SPORTS, t):
        return []
    return [th["key"] for th in POLICY_THEMES if _re.search(th["rx"], t)]


def policy_merge(rows: list[dict[str, Any]], new: list[dict[str, Any]], today: str) -> list[dict[str, Any]]:
    """Keep matched headlines of the last POLICY_KEEP_DAYS days, one per title, newest first."""
    from datetime import date as _d, timedelta as _td
    cut = (_d.fromisoformat(today) - _td(days=POLICY_KEEP_DAYS)).isoformat()
    seen, out = set(), []
    for r in list(new) + list(rows):
        th = r.get("themes") or policy_match(r.get("title") or "")
        if not th or _re.search(POLICY_SPORTS, (r.get("title") or "").lower()):
            continue
        k = _re.sub(r"[^a-z0-9]", "", (r.get("title") or "").lower())[:120]
        d = r.get("date") or today
        if k in seen or d < cut or d > today:
            continue
        seen.add(k)
        out.append({**r, "date": d, "themes": th})
    out.sort(key=lambda r: r["date"], reverse=True)
    n: dict[str, int] = {}
    kept = []                                   # 2.9.182: one busy theme (185 of 200 were trade deals) pushed every other out
    for r in out:
        k = r["themes"][0]
        n[k] = n.get(k, 0) + 1
        if n[k] <= POLICY_THEME_KEEP:
            kept.append(r)
    return kept[:400]


def policy_page_rows(rows: list[dict[str, Any]], per: int = 5) -> list[dict[str, Any]]:
    """The newest headlines of every theme for the page, newest first."""
    n: dict[str, int] = {}
    out = []
    for r in rows:
        k = (r.get("themes") or [""])[0]
        n[k] = n.get(k, 0) + 1
        if k and n[k] <= per:
            out.append(r)
    return out


def policy_counts(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """How many headlines each theme holds and since when; capped = older ones were dropped."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        k = (r.get("themes") or [""])[0]
        if k:
            x = out.setdefault(k, {"n": 0, "from": r["date"]})
            x["n"] += 1
            x["from"] = min(x["from"], r["date"])
    for x in out.values():
        x["capped"] = x["n"] >= POLICY_THEME_KEEP
    return out


def events_view(today: str, horizon_days: int = 75) -> list[dict[str, Any]]:
    from datetime import date as _d, timedelta as _td
    end = (_d.fromisoformat(today) + _td(days=horizon_days)).isoformat()
    return [e for e in POLICY_EVENTS if today <= (e.get("end") or e["date"]) <= end]


def policy_log_merge(log: list[dict[str, Any]], rows: list[dict[str, Any]], stocks: dict[str, list[dict[str, Any]]]) -> tuple[bool, list[dict[str, Any]]]:
    """Append each matched headline once with the RS 90+ stocks of its themes' industries (for the February check)."""
    seen = {(x.get("date"), x.get("title")) for x in log}
    changed = False
    for r in rows:
        if (r["date"], r["title"]) in seen:
            continue
        seen.add((r["date"], r["title"]))
        changed = True
        log.append({"date": r["date"], "title": r["title"], "source": r.get("source"), "themes": r["themes"],
                    "stocks": [s for k in r["themes"] for s in stocks.get(k, [])][:40]})
    return changed, log[-1500:]


def policy_theme_stocks(items: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """For each theme: liquid stocks in its industries with RS 90+ (symbol, industry, RS, close)."""
    out: dict[str, list[dict[str, Any]]] = {}
    for th in POLICY_THEMES:
        rx = _re.compile(th["ind"], _re.I)
        rows = []
        for it in items:
            p = it.get("plus") or {}
            rs = p.get("rsRating")
            if not it.get("industry") or not rx.search(str(it["industry"])) or rs is None or rs < 90:
                continue
            if not (p.get("liquidity") or {}).get("pass"):
                continue
            rows.append({"symbol": it.get("symbol"), "industry": it.get("industry"), "rs": rs,
                         "close": (p.get("price") or {}).get("last") or (p.get("price") or {}).get("close")})
        rows.sort(key=lambda r: -(r["rs"] or 0))
        out[th["key"]] = rows[:30]
    return out


# ---------------------------------------------------------------------------
# 2.9.143 February review trackers (owner, 13 Dec 2026: "Do all four"). Tracking and
# display only: nothing here changes a signal, a stop, a size or an alert. The rules
# stay frozen until the end-of-February review.
#   1 review_scorecard: live R a trade for each setup next to its 8-year backtest.
#   2 slippage: your fill against the price the rule saw (logged once a trade).
#   3 near misses: stocks that failed exactly one buy rule by a small margin, at the close.
#   4 follow-up: 5 / 10 / 20-session returns of logged names against NIFTY 500.
# ---------------------------------------------------------------------------
REVIEW_KINDS = {"PEAD": "PEAD waiting entry", "PEAD_D2": "PEAD day 2", "PEG": "Power earnings gap",
                "DARVAS_PB": "Darvas pullback", "DARVAS_4": "Darvas 4% day", "NEWLIST": "New-listing box breakout",
                "OFF_RULE": "Off-rule trades"}
# Mean R a trade after a 0.6% round-trip cost, lab data 2019 - 2 Dec 2026 (AGENTS.md, "9 Dec 2026 - every tested
# setup on one basis"). Off-rule trades have no backtest.
REVIEW_BACKTEST = {"PEAD": {"r1923": 1.07, "r2426": 0.07, "pf2426": 1.12},
                   "PEAD_D2": {"r1923": 1.06, "r2426": 0.21, "pf2426": 1.32},
                   "PEG": {"r1923": 1.11, "r2426": 0.52, "pf2426": 2.00},
                   "DARVAS_PB": {"r1923": 0.17, "r2426": 0.06, "pf2426": 1.11},
                   "DARVAS_4": {"r1923": 0.33, "r2426": 0.03, "pf2426": 1.05},
                   "NEWLIST": {"r1923": 1.04, "r2426": 0.21, "pf2426": 1.27}}      # 2.9.178: ipo_box2.py, box <= 15%, 5% stop, PEAD exit
REVIEW_MIN_TRADES = 20          # under this many closed trades a live average says little
FOLLOWUP_SESSIONS = (5, 10, 20)


def review_kind(pos: dict[str, Any]) -> str:
    """Which setup a trade in positions.json was: an explicit offRule flag or a setup text that says off-rule wins,
    then the buy board's entryKind (PEG / D2 / DV4), then strategy DARVAS (= the pullback), else a PEAD waiting entry."""
    if pos.get("offRule") is True or _re.search(r"\boff[- ]rule\b", str(pos.get("setup") or ""), _re.I):
        return "OFF_RULE"
    kind = str(pos.get("entryKind") or "").upper()
    if kind == "PEG":
        return "PEG"
    if kind == "DV4":
        return "DARVAS_4"
    if kind == "D2":
        return "PEAD_D2"
    if kind == "NEWLIST":                                                   # 2.9.178 new-listing box breakout
        return "NEWLIST"
    if str(pos.get("strategy") or "").upper() == "DARVAS":
        return "DARVAS_PB"
    return "PEAD"


def review_scorecard(raw: list[dict[str, Any]], open_views: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Live closed-trade R for each setup against its backtest. Open trades are counted apart (marked at the last
    price, never mixed into the closed average)."""
    views = {str(v.get("symbol") or "").upper(): v for v in (open_views or [])}
    acc: dict[str, dict[str, Any]] = {k: {"closed": [], "open": []} for k in REVIEW_KINDS}
    for pos in raw or []:
        if not isinstance(pos, dict) or not pos.get("symbol"):
            continue
        k = review_kind(pos)
        if str(pos.get("status") or "OPEN").upper() == "CLOSED":
            v = closed_trade_view(pos)
            if v and _num(v.get("r")) is not None:
                acc[k]["closed"].append({"symbol": v["symbol"], "entryDate": v["entryDate"], "exitDate": v["exitDate"], "r": v["r"]})
        else:
            vw = views.get(str(pos["symbol"]).upper()) or {}
            e_, s_ = _num(pos.get("entryPrice")), _num(pos.get("stop"))   # 2.9.151: R already banked by part sells
            bk = [(_num(x.get("fraction")), _num(x.get("price"))) for x in pos.get("partialExits") or [] if isinstance(x, dict)]
            booked = sum(f * (px - e_) / (e_ - s_) for f, px in bk if f and px) if bk and e_ and s_ and e_ > s_ else None
            acc[k]["open"].append({"symbol": pos["symbol"], "entryDate": pos.get("entryDate"), "rNow": _r2(vw.get("rNow")),
                                   "bookedR": _r2(booked)})
    rows = []
    for k, a in acc.items():
        rs = [c["r"] for c in a["closed"]]
        wins = [r for r in rs if r > 0]
        losses = [r for r in rs if r < 0]
        avg = sum(rs) / len(rs) if rs else None
        bt = REVIEW_BACKTEST.get(k)
        opr = [o["rNow"] for o in a["open"] if o["rNow"] is not None]
        rows.append({"kind": k, "label": REVIEW_KINDS[k], "closed": len(rs), "wins": len(wins), "losses": len(losses),
                     "winRate": _r2(len(wins) / len(rs) * 100) if rs else None, "avgR": _r2(avg), "totalR": _r2(sum(rs)) if rs else None,
                     "bestR": _r2(max(rs)) if rs else None, "worstR": _r2(min(rs)) if rs else None,
                     "profitFactor": _r2(sum(wins) / abs(sum(losses))) if wins and losses else None,
                     "open": len(a["open"]), "openR": _r2(sum(opr)) if opr else None,
                     "openBookedR": _r2(sum(o["bookedR"] for o in a["open"] if o.get("bookedR") is not None))
                                    if any(o.get("bookedR") is not None for o in a["open"]) else None,
                     "backtest": bt, "vsBacktestR": _r2(avg - bt["r2426"]) if bt and avg is not None else None,
                     "enough": len(rs) >= REVIEW_MIN_TRADES,
                     "trades": sorted(a["closed"], key=lambda c: str(c.get("exitDate") or ""), reverse=True),
                     "openTrades": a["open"]})
    allr = [c["r"] for a in acc.values() for c in a["closed"]]
    return {"rows": rows, "minTrades": REVIEW_MIN_TRADES, "closed": len(allr), "avgR": _r2(sum(allr) / len(allr)) if allr else None,
            "totalR": _r2(sum(allr)) if allr else None,
            "note": "Live R uses your fills, so slippage is in it; brokerage and taxes are not. Backtest R is after a 0.6% "
                    "round-trip cost (about 0.1R on a 6% stop). 2024-26 is the comparison that matters."}


# ---------------------------------------------------------------------------
# 2.9.166 (owner, 22 Dec 2026: "All five", from a reading list: Psychology of Money, Thinking Fast and Slow, Thinking
# in Bets, Market Wizards). Display only: nothing here changes a buy, exit or size rule.
# Decision journal: each closed trade gets a decision grade from the recorded process (setup on the rules, bought at
# 3:15-3:25, exit by the rule), kept apart from its result. The owner's own grade (positions.json decisionGrade /
# decisionNote) replaces it. Discipline: R split by rule vs off-rule and by bought-before-3:15 vs the rest. Skill or
# luck: the average R with a 90% range, and plainly "too few to judge" under REVIEW_MIN_TRADES closed trades.
# ---------------------------------------------------------------------------
TIMING_LABELS = {"EARLY": "Before 3:15", "ON_TIME": "3:15-3:25 pm", "LATE": "Next session", "UNKNOWN": "Not recorded"}
# two-sided 90% t critical values by degrees of freedom (1-30); above 30 the normal 1.645
_T90 = [6.314, 2.920, 2.353, 2.132, 2.015, 1.943, 1.895, 1.860, 1.833, 1.812, 1.796, 1.782, 1.771, 1.761, 1.753,
        1.746, 1.740, 1.734, 1.729, 1.725, 1.721, 1.717, 1.714, 1.711, 1.708, 1.706, 1.703, 1.701, 1.699, 1.697]


def entry_timing(pos: dict[str, Any]) -> str:
    """positions.json entryTiming -> EARLY (bought before the close confirmed it, i.e. before 3:15 pm),
    ON_TIME (3:15-3:25 pm), LATE (the next session, e.g. a buy at the next open), else UNKNOWN (not recorded)."""
    t = str(pos.get("entryTiming") or "").strip().lower()
    return {"before-confirmation": "EARLY", "on-time": "ON_TIME", "next-open": "LATE", "next-session": "LATE"}.get(t, "UNKNOWN")


def _group(rs: list[float]) -> dict[str, Any]:
    wins = [r for r in rs if r > 0]
    return {"n": len(rs), "avgR": _r2(sum(rs) / len(rs)) if rs else None, "totalR": _r2(sum(rs)) if rs else None,
            "wins": len(wins), "winRate": _r2(len(wins) / len(rs) * 100) if rs else None}


def skill_or_luck(rs: list[float], min_trades: int = REVIEW_MIN_TRADES) -> dict[str, Any]:
    """Average R with a 90% range (t interval). Says plainly when the trades are too few to judge."""
    n = len(rs)
    out: dict[str, Any] = {"n": n, "minTrades": min_trades, "avgR": None, "low": None, "high": None, "sd": None,
                           "enough": n >= min_trades, "tradesNeeded": None}
    if not n:
        out.update(verdict="NONE", text="No closed trades yet.")
        return out
    mean = sum(rs) / n
    out["avgR"] = _r2(mean)
    if n < 2:
        out.update(verdict="TOO_FEW", text=f"1 closed trade: far too few to judge. Under {min_trades} trades the average is mostly luck.")
        return out
    sd = (sum((r - mean) ** 2 for r in rs) / (n - 1)) ** 0.5
    t = _T90[n - 2] if n - 1 <= len(_T90) else 1.645
    half = t * sd / n ** 0.5
    out.update(sd=_r2(sd), low=_r2(mean - half), high=_r2(mean + half))
    if mean > 0 and sd > 0:
        out["tradesNeeded"] = int(-(-(1.645 * sd / mean) ** 2 // 1))
    if n < min_trades:
        out.update(verdict="TOO_FEW", text=f"Too few to judge: {n} closed trades. Under {min_trades} the average mostly reflects luck.")
    elif mean - half > 0:
        out.update(verdict="SKILL", text="Positive, and the whole range stays above zero: more likely an edge than luck.")
    elif mean + half < 0:
        out.update(verdict="NEGATIVE", text="Negative, and the whole range stays below zero: the trades as taken are losing.")
    else:
        out.update(verdict="UNCLEAR", text="The range includes zero: skill and luck can't be told apart yet.")
    return out


def discipline_view(raw: list[dict[str, Any]], journal: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Decision journal, discipline split and skill-or-luck over the closed trades in positions.json.
    journal = trade_journal() output: its exit habits (sold early, exit below the stop, held after a signal)
    count as process slips. Never reads quantities (public repo)."""
    slips_of: dict[tuple[str, str], list[str]] = {}
    for m in (journal or {}).get("mistakes") or []:
        if m.get("open") or m.get("code") == "BOUGHT_EARLY":
            continue
        slips_of.setdefault((str(m.get("symbol") or "").upper(), str(m.get("entryDate") or "")), []).append(
            str(m.get("label") or MISTAKES.get(str(m.get("code")), m.get("code"))))
    rows = []
    for pos in raw or []:
        if not isinstance(pos, dict) or str(pos.get("status") or "").upper() != "CLOSED":
            continue
        v = closed_trade_view(pos)
        if not v or _num(v.get("r")) is None:
            continue
        sym, kind, timing = str(pos.get("symbol") or "").upper(), review_kind(pos), entry_timing(pos)
        checks = [{"check": "Setup on your rules", "ok": kind != "OFF_RULE"},
                  {"check": "Bought at 3:15-3:25 pm", "ok": None if timing == "UNKNOWN" else timing == "ON_TIME"}]
        slips = [c["check"] for c in checks if c["ok"] is False]
        exit_slips = slips_of.get((sym, str(pos.get("entryDate") or "")), [])
        checks.append({"check": "Exit by the rule", "ok": not exit_slips, "note": "; ".join(exit_slips) or None})
        n_slips = len(slips) + len(exit_slips)
        auto = "ABCD"[min(n_slips, 3)]
        own = str(pos.get("decisionGrade") or "").strip().upper()[:1]
        own = own if own in "ABCD" and own else None
        rows.append({"symbol": sym, "entryDate": v["entryDate"], "exitDate": v["exitDate"], "r": v["r"], "kind": kind,
                     "rule": kind != "OFF_RULE", "timing": timing, "timingLabel": TIMING_LABELS[timing],
                     "checks": checks, "slips": n_slips, "autoGrade": auto, "grade": own or auto,
                     "gradeBy": "owner" if own else "record", "gradeNote": pos.get("decisionNote") or None,
                     "timingKnown": timing != "UNKNOWN"})
    if not rows:
        return None
    rows.sort(key=lambda r: str(r.get("exitDate") or ""), reverse=True)
    R = lambda pred: [r["r"] for r in rows if pred(r)]
    good = lambda r: r["grade"] in ("A", "B")
    matrix = {"goodWin": sum(1 for r in rows if good(r) and r["r"] > 0), "goodLoss": sum(1 for r in rows if good(r) and r["r"] <= 0),
              "poorWin": sum(1 for r in rows if not good(r) and r["r"] > 0), "poorLoss": sum(1 for r in rows if not good(r) and r["r"] <= 0)}
    allr = R(lambda r: True)
    return {"rows": rows, "trades": len(rows),
            "followedAll": sum(1 for r in rows if r["slips"] == 0 and r["timingKnown"]),
            "timingUnknown": sum(1 for r in rows if not r["timingKnown"]),
            "ownerGraded": sum(1 for r in rows if r["gradeBy"] == "owner"),
            "split": {"rule": _group(R(lambda r: r["rule"])), "offRule": _group(R(lambda r: not r["rule"])),
                      "early": _group(R(lambda r: r["timing"] == "EARLY")), "notEarly": _group(R(lambda r: r["timing"] != "EARLY")),
                      "onTime": _group(R(lambda r: r["timing"] == "ON_TIME")), "late": _group(R(lambda r: r["timing"] == "LATE")),
                      "unknown": _group(R(lambda r: r["timing"] == "UNKNOWN")),
                      "gradeAB": _group(R(good)), "gradeCD": _group(R(lambda r: not good(r)))},
            "matrix": matrix,
            "luck": {"all": skill_or_luck(allr), "rule": skill_or_luck(R(lambda r: r["rule"]))},
            "note": "Grade = how the decision was made (setup on your rules, bought at 3:15-3:25 pm, exit by the rule), "
                    "never the result. A from the record means no slip found; your own grade replaces it."}


def signal_of(pos: dict[str, Any], board_rows: list[dict[str, Any]] | None, items_by_symbol: dict[str, dict[str, Any]] | None) -> tuple[float, str] | None:
    """The price the rule saw for this buy (same order as the page's 2.9.125 line): positions.json signalPrice
    (the Telegram tap), the buy board's logged price that day, or the PEAD trigger when the plan triggered that day."""
    s0 = _num(pos.get("signalPrice"))
    if s0:
        return s0, "signal"
    sym, day = str(pos.get("symbol") or "").upper(), str(pos.get("entryDate") or "")[:10]
    for r in board_rows or []:
        if str(r.get("symbol") or "").upper() == sym and str(r.get("date") or "")[:10] == day and _num(r.get("entry")):
            return _num(r.get("entry")), "board " + str(r.get("at") or "").strip()
    it = (items_by_symbol or {}).get(sym) or {}
    pl = (it.get("plus") or {}).get("plan") or {}
    if str(pl.get("triggeredOn") or "")[:10] == day and day and _num(pl.get("entry")):
        return _num(pl.get("entry")), "trigger"
    return None


def slippage_log_merge(log: dict[str, Any], raw: list[dict[str, Any]], board_rows: list[dict[str, Any]] | None,
                       items_by_symbol: dict[str, dict[str, Any]] | None, today: str) -> bool:
    """Store each trade's signal price once (SYMBOL|entryDate), so it survives the buy-board log and the live quarter
    rolling over. A signalPrice typed into positions.json later replaces a logged board / trigger price."""
    rows = log.setdefault("rows", {})
    changed = False
    for pos in raw or []:
        if not isinstance(pos, dict) or not pos.get("symbol") or not pos.get("entryDate"):
            continue
        key = f"{str(pos['symbol']).upper()}|{str(pos['entryDate'])[:10]}"
        cur = rows.get(key)
        if cur and (cur.get("source") == "signal" or not _num(pos.get("signalPrice"))):
            continue
        sg = signal_of(pos, board_rows, items_by_symbol)
        if not sg or (cur and cur.get("signal") == _r2(sg[0]) and cur.get("source") == sg[1]):
            continue
        rows[key] = {"signal": _r2(sg[0]), "source": sg[1], "loggedOn": today}
        changed = True
    if changed:
        log["since"] = log.get("since") or today
    return changed


def slippage_view(log: dict[str, Any], raw: list[dict[str, Any]]) -> dict[str, Any]:
    """Fill vs signal for every trade, open and closed. Positive = paid more than the signal. In R it is
    (fill - signal) / (fill - stop): the share of the planned risk given away at the entry."""
    rows, missing = [], []
    logged = (log or {}).get("rows") or {}
    for pos in raw or []:
        if not isinstance(pos, dict) or not pos.get("symbol"):
            continue
        sym, day = str(pos["symbol"]).upper(), str(pos.get("entryDate") or "")[:10]
        fill, stop = _num(pos.get("entryPrice")), _num(pos.get("stop"))
        lg = logged.get(f"{sym}|{day}") or {}
        sig = _num(pos.get("signalPrice")) or _num(lg.get("signal"))
        src = "signal" if _num(pos.get("signalPrice")) else lg.get("source")
        if not fill or not sig:
            missing.append({"symbol": sym, "entryDate": day, "kind": review_kind(pos), "status": str(pos.get("status") or "OPEN").upper()})
            continue
        rows.append({"symbol": sym, "entryDate": day, "kind": review_kind(pos), "status": str(pos.get("status") or "OPEN").upper(),
                     "fill": _r2(fill), "signal": _r2(sig), "source": src, "pct": _r2((fill / sig - 1) * 100),
                     "r": _r2((fill - sig) / (fill - stop)) if stop is not None and fill > stop else None,
                     "timing": pos.get("entryTiming")})
    rows.sort(key=lambda r: r["entryDate"], reverse=True)
    ps = [r["pct"] for r in rows]
    rr = [r["r"] for r in rows if r["r"] is not None]
    return {"rows": rows, "missing": missing, "trades": len(rows), "avgPct": _r2(sum(ps) / len(ps)) if ps else None,
            "avgR": _r2(sum(rr) / len(rr)) if rr else None, "worstPct": _r2(max(ps)) if ps else None,
            "assumedPct": 0.3,
            "note": "The backtest assumes about 0.3% a side (0.6% a round trip with charges)."}


# --- near misses -------------------------------------------------------------
# A near miss = the stock passed every buy rule of a setup at the close except ONE, and missed that one by a small
# margin (the "near" band below). Logged once per stock, setup and session. The market filter is never counted as
# the miss (it blocks every stock at once); the market state is recorded instead.
NEAR_DV_PB = {"risk": 6.5, "dist": 4.0, "high": 20.0, "half": 0.35, "touch": 4.0, "below10": 1.0, "below20": 1.0}
NEAR_DV4 = {"up": 3.0, "vol": 0.85, "top": 0.6, "hi20": 1.0, "risk": 7.5}
NEAR_PEG = {"gap": 3.5, "rvol": 2.0, "half": 0.4, "risk": 15.0, "evidence": -1}
NEAR_PEAD = {"evidence": 1, "past": 5.0, "risk": 12.5}


def _miss(rule: str, value: Any, limit: Any, near: bool, text: str) -> dict[str, Any]:
    return {"rule": rule, "value": _r2(value) if isinstance(value, (int, float)) else value, "limit": limit, "near": bool(near), "text": text}


def darvas_pb_misses(row: dict[str, Any], hi250: float | None = None) -> list[dict[str, Any]] | None:
    """The Darvas pullback rules this radar row failed at the close (from row['v2'], the live rule's own verdict),
    each with how far it missed. None when a structural rule failed (no 4% day in the window, not Stage 2)."""
    v2 = row.get("v2") or {}
    why = [w for w in v2.get("why") or [] if "NIFTY 500" not in w and "market state" not in w]
    if not why or any(w.startswith("no 4% screen") or w == "not Stage 2" for w in why):
        return None
    c, h, lo = _num(row.get("close")), _num(row.get("high")), _num(row.get("low"))
    e10, e20 = _num(row.get("ema10")), _num(row.get("ema20"))
    if None in (c, h, lo, e10, e20) or not e10 or not e20:
        return None
    hi = max(x for x in (hi250 if hi250 is not None else _num((row.get("live") or {}).get("hi250")), h) if x is not None)
    out = []
    for w in why:
        if w.startswith("risk") or w == "stop above the price":
            r = _num(v2.get("riskPct"))
            out.append(_miss("risk", r, DARVAS_MAX_RISK_PCT, r is not None and r <= NEAR_DV_PB["risk"], f"risk {r}% to the stop (max {DARVAS_MAX_RISK_PCT:g}%)"))
        elif "above the 10 EMA" in w:
            d = (c / e10 - 1) * 100
            out.append(_miss("dist10", d, DARVAS_ZONE_PCT, d <= NEAR_DV_PB["dist"], f"{d:.1f}% above the 10 EMA (max {DARVAS_ZONE_PCT:g}%)"))
        elif "52-week high" in w:
            b = (1 - c / hi) * 100
            out.append(_miss("high", b, DARVAS_NEAR_HIGH_PCT, b <= NEAR_DV_PB["high"], f"{b:.1f}% below the 52-week high (max {DARVAS_NEAR_HIGH_PCT:g}%)"))
        elif "lower half" in w:
            p = (c - lo) / (h - lo) if h > lo else 0.0
            out.append(_miss("half", p * 100, 50, p >= NEAR_DV_PB["half"], f"closed at {p * 100:.0f}% of the day's range (needs the upper half)"))
        elif "did not touch" in w:
            t = (lo / e10 - 1) * 100
            out.append(_miss("touch", t, DARVAS_ZONE_PCT, t <= NEAR_DV_PB["touch"], f"low {t:.1f}% above the 10 EMA (touch = within {DARVAS_ZONE_PCT:g}%)"))
        elif "below the 10 EMA" in w:
            d = (1 - c / e10) * 100
            out.append(_miss("below10", d, 0, d <= NEAR_DV_PB["below10"], f"closed {d:.1f}% below the 10 EMA"))
        elif "below the 20 EMA" in w:
            d = (1 - c / e20) * 100
            out.append(_miss("below20", d, 0, d <= NEAR_DV_PB["below20"], f"closed {d:.1f}% below the 20 EMA"))
        else:
            out.append(_miss("other", None, None, False, w))
    return out


def dv4_misses(st: dict[str, Any], bar: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Today's full candle against the Darvas 4% day (dv4_live's rules: 4% screen 1-7 + Stage 2 + ATR stop),
    with the yesterday state from dv4_state. Hard rules (volume under 1 lakh, Stage 2, range under 1%) return None.
    An empty list means it passed: dv4_live would have bought it (tested)."""
    price, hi, lo, vol = (_num(bar.get(k)) for k in ("price", "high", "low", "volume"))
    if None in (price, hi, lo, vol) or not st or hi <= lo:
        return None
    s50, s150, s200 = (st["sum49"] + price) / 50, (st["sum149"] + price) / 150, (st["sum199"] + price) / 200
    if vol <= 100000 or not (price > s50 > s150 > s200 and s200 > st["s200prev"]) or hi - lo < 0.01 * price:
        return None
    out = []
    up = (price / st["prevClose"] - 1) * 100
    if up < 4:
        out.append(_miss("up", up, 4, up >= NEAR_DV4["up"], f"up {up:.1f}% (needs 4%)"))
    if not vol > st["prevVolume"]:
        x = vol / st["prevVolume"] if st["prevVolume"] else 0
        out.append(_miss("vol", x, 1, x >= NEAR_DV4["vol"], f"volume {x:.2f}x yesterday's (needs more)"))
    pos = (price - lo) / (hi - lo)
    if price < hi - (hi - lo) * 0.25:
        out.append(_miss("top", pos * 100, 75, pos >= NEAR_DV4["top"], f"closed at {pos * 100:.0f}% of the range (needs the top quarter)"))
    if price < st["hi20"]:
        b = (1 - price / st["hi20"]) * 100
        out.append(_miss("hi20", b, 0, b <= NEAR_DV4["hi20"], f"{b:.1f}% under the 20-day high"))
    tr = max(hi - lo, abs(hi - st["prevClose"]), abs(lo - st["prevClose"]))
    atr = (st["tr13"] + tr) / (st["trN"] + 1) if st.get("trN") else st["atr"]
    stop = min(lo * 0.995, price - atr)
    risk = (price - stop) / price * 100
    if not 0 < risk <= EARLY_DV_MAX_RISK_PCT:
        out.append(_miss("risk", risk, EARLY_DV_MAX_RISK_PCT, 0 < risk <= NEAR_DV4["risk"], f"risk {risk:.1f}% (max {EARLY_DV_MAX_RISK_PCT:g}%)"))
    for m in out:
        m["stop"] = _r2(stop)
    return out


def peg_misses(bar: dict[str, Any], prev_close: float | None, avg_volume: float | None, evidence: Any = None) -> list[dict[str, Any]] | None:
    """The result-reaction day's full candle against the power earnings gap (peg_live's rules, at the close).
    Evidence counts as a rule when known (the board needs 0 or better)."""
    o, price, hi, lo, vol = (_num(bar.get(k)) for k in ("open", "price", "high", "low", "volume"))
    if None in (o, price, hi, lo, vol, prev_close, avg_volume) or prev_close <= 0 or avg_volume <= 0 or hi <= lo or hi - lo < 0.01 * price:
        return None
    out = []
    gap = (o / prev_close - 1) * 100
    if gap < PEG_GAP_PCT:
        out.append(_miss("gap", gap, PEG_GAP_PCT, gap >= NEAR_PEG["gap"], f"opened {gap:.1f}% up (needs {PEG_GAP_PCT:g}%)"))
    rv = vol / avg_volume
    if rv < PEG_RVOL:
        out.append(_miss("rvol", rv, PEG_RVOL, rv >= NEAR_PEG["rvol"], f"volume {rv:.1f}x the 50-day (needs {PEG_RVOL:g}x)"))
    pos = (price - lo) / (hi - lo)
    if pos < 0.5:
        out.append(_miss("half", pos * 100, 50, pos >= NEAR_PEG["half"], f"closed at {pos * 100:.0f}% of the range (needs the upper half)"))
    stop = lo * 0.99
    risk = (price - stop) / price * 100
    if not 0 < risk <= PEG_MAX_RISK_PCT:
        out.append(_miss("risk", risk, PEG_MAX_RISK_PCT, 0 < risk <= NEAR_PEG["risk"], f"risk {risk:.1f}% (max {PEG_MAX_RISK_PCT:g}%)"))
    ev = _num(evidence)
    if ev is not None and ev < EVIDENCE_BOARD_MIN:
        out.append(_miss("evidence", ev, EVIDENCE_BOARD_MIN, ev >= NEAR_PEG["evidence"], f"evidence {ev:+g} (needs {EVIDENCE_BOARD_MIN:+g})"))
    for m in out:
        m["stop"] = _r2(stop)
    return out


PEAD_BUY_SIGNALS = {"ENTRY_EARLY", "ENTRY_PULLBACK", "ENTRY_BREAKOUT", "NEAR_ENTRY", "PULLBACK_ZONE"}


def pead_misses(it: dict[str, Any]) -> list[dict[str, Any]] | None:
    """A PEAD waiting entry at the close against the page's Buy verdict (intelligence.js verdict(), 2.9.114). Only
    the counted rules can be a miss: evidence +2, grade A (or B in Stage 2), 0-3% past the trigger, risk <= 10%.
    Every hard block (bear market, broken base, illiquid, surveillance, evidence under 0, weak hands, grade D,
    missed entry, no live signal, price under the trigger) returns None."""
    p = it.get("plus") or {}
    pl = p.get("plan") or {}
    sig = pl.get("signal") or it.get("entrySignal")
    if pl.get("regimeBlock") or (p.get("price") or {}).get("base_broken") or (p.get("liquidity") or {}).get("pass") is not True:
        return None
    if sig not in PEAD_BUY_SIGNALS or (p.get("surveillance") or {}).get("level") == "BLOCK":
        return None
    ev = _num((p.get("evidence") or {}).get("score"))
    g = p.get("grade") or {}
    tier = g.get("tier")
    e, sl = _num(pl.get("entry")), _num(pl.get("sl"))
    price = _num((it.get("priceContext") or {}).get("lastClose"))
    if (ev is not None and ev < 0) or pl.get("handsBlock") or tier in (None, "D") or None in (e, sl, price) or price < e:
        return None
    out = []
    if pl.get("evidenceBlock") or (ev is not None and ev < 2):
        out.append(_miss("evidence", ev, 2, ev is not None and ev >= NEAR_PEAD["evidence"], f"evidence {ev:+g} (a buy needs +2)" if ev is not None else "evidence blocked"))
    stage2 = ((p.get("price") or {}).get("stage") or {}).get("stage") == 2
    if not (tier == "A" or (tier == "B" and stage2)):
        out.append(_miss("grade", tier, "A / B+Stage 2", tier == "B", "grade B without a Stage 2 trend" if tier == "B" else f"grade {tier}"))
    above = (price / e - 1) * 100
    if above > 3:
        out.append(_miss("past", above, 3, above <= NEAR_PEAD["past"], f"{above:.1f}% past the trigger (max 3%)"))
    risk = (price - sl) / price * 100 if price > sl else None
    if risk is None or risk > 10:
        out.append(_miss("risk", risk, 10, risk is not None and risk <= NEAR_PEAD["risk"], f"risk {risk:.1f}% (max 10%)" if risk is not None else "price under the stop"))
    for m in out:
        m["stop"] = _r2(sl)
    return out


def near_miss_row(date_: str, symbol: str, setup: str, misses: list[dict[str, Any]] | None, close: Any,
                  stop: Any = None, **extra: Any) -> dict[str, Any] | None:
    """A log row when exactly one rule failed and it failed by a near margin."""
    if not misses or len(misses) != 1 or not misses[0]["near"]:
        return None
    m = misses[0]
    return {"date": date_, "symbol": symbol, "setup": setup, "rule": m["rule"], "missed": m["text"], "value": m["value"],
            "limit": m["limit"], "close": _r2(close), "stop": _r2(m.get("stop") if m.get("stop") is not None else stop),
            **{k: v for k, v in extra.items() if v is not None}}


def near_miss_merge(log: dict[str, Any], rows: list[dict[str, Any]]) -> int:
    """Append new rows (one per date, symbol and setup); never rewrites a logged row."""
    have = {(r.get("date"), r.get("symbol"), r.get("setup")) for r in log.get("rows") or []}
    added = 0
    for r in rows:
        k = (r.get("date"), r.get("symbol"), r.get("setup"))
        if r and k not in have:
            log.setdefault("rows", []).append(r)
            have.add(k)
            added += 1
    if added:
        log["since"] = log.get("since") or min(r["date"] for r in log["rows"])
    return added


# --- follow-up of logged names -------------------------------------------------
def followup_candidates(policy_log: list[dict[str, Any]], heat_log: list[dict[str, Any]],
                        near_log: dict[str, Any] | None, min_rs: int = 90) -> list[dict[str, Any]]:
    """Names to follow: RS 90+ stocks of the policy log (one per date and stock) and of the heating-industry peers,
    and every near miss (with its stop, so the follow-up can say whether the stop was hit)."""
    out, seen = [], set()
    for r in policy_log or []:
        for s in r.get("stocks") or []:
            k = ("policy", str(r.get("date"))[:10], s.get("symbol"))
            if (_num(s.get("rs")) or 0) >= min_rs and s.get("symbol") and k not in seen:
                seen.add(k)
                out.append({"src": "policy", "date": k[1], "symbol": k[2], "rs": s.get("rs"), "base": _num(s.get("close"))})
    for r in heat_log or []:
        for s in r.get("peers") or []:
            k = ("heat", str(r.get("date"))[:10], s.get("symbol"))
            if (_num(s.get("rs")) or 0) >= min_rs and s.get("symbol") and k not in seen:
                seen.add(k)
                out.append({"src": "heat", "date": k[1], "symbol": k[2], "rs": s.get("rs"), "base": _num(s.get("close"))})
    for r in (near_log or {}).get("rows") or []:
        out.append({"src": "near", "date": str(r.get("date"))[:10], "symbol": r.get("symbol"), "setup": r.get("setup"),
                    "base": _num(r.get("close")), "stop": _num(r.get("stop"))})
    return out


def followup_update(store: dict[str, Any], cands: list[dict[str, Any]], sessions: list[str],
                    bars: dict[str, dict[str, list]], index_close: dict[str, float]) -> int:
    """Fill 5 / 10 / 20-session returns from the stored end-of-day files. Base = the close of the session on (or the
    last one before) the logged date; a near miss is measured from its logged close. Each horizon is written once,
    when that session is in the window; a finished entry is never touched again. bars = {symbol: {"c": [...],
    "l": [...]}} aligned with sessions (None = no trade). store["cal"] keeps every session seen, so an entry whose
    base session has left the 31-session window still counts its horizons right."""
    cal = sorted(set(store.get("cal") or []) | set(sessions))
    store["cal"] = cal[-120:]
    pos = {d: i for i, d in enumerate(store["cal"])}
    at = {d: i for i, d in enumerate(sessions)}
    rows = store.setdefault("rows", {})
    filled = 0
    for c in cands:
        sym = c.get("symbol")
        key = "|".join(str(x) for x in (c["src"], c["date"], sym, c.get("setup") or ""))
        cur = rows.get(key)
        if cur and all(str(n) in (cur.get("n") or {}) for n in FOLLOWUP_SESSIONS):
            continue
        b = bars.get(sym)
        if b is None:
            continue
        if cur is None:
            k0 = max((i for i, d in enumerate(sessions) if d <= c["date"]), default=None)
            if k0 is None or (c["src"] == "near" and sessions[k0] != c["date"]):
                continue                     # before the window; a near miss counts from its own session only
            base = c["base"] if c["src"] == "near" and c.get("base") else b["c"][k0]
            if not base:
                continue
            cur = {"src": c["src"], "date": c["date"], "symbol": sym, "base": _r2(base), "session": sessions[k0],
                   "idx0": _r2(index_close.get(sessions[k0])), "n": {}}
            for f in ("setup", "rs", "stop"):
                if c.get(f) is not None:
                    cur[f] = c[f]
            rows[key] = cur
        p0 = pos.get(cur["session"])
        if p0 is None:
            continue
        for n in FOLLOWUP_SESSIONS:
            if str(n) in cur["n"] or p0 + n >= len(store["cal"]):
                continue
            dn = store["cal"][p0 + n]
            kn = at.get(dn)
            cn = b["c"][kn] if kn is not None else None
            if cn is None:
                continue
            ent = {"ret": _r2((cn / cur["base"] - 1) * 100)}
            i0, i_n = _num(cur.get("idx0")), index_close.get(dn)
            if i0 and i_n:
                ent["mkt"] = _r2((i_n / i0 - 1) * 100)
            st = _num(cur.get("stop"))
            if st is not None and cur["base"] > st:
                lows = [b["l"][at[d]] for d in store["cal"][p0 + 1:p0 + n + 1] if d in at and b["l"][at[d]] is not None]
                ent["stopHit"] = bool(lows and min(lows) <= st)
                ent["r"] = -1.0 if ent["stopHit"] else _r2((cn - cur["base"]) / (cur["base"] - st))
            cur["n"][str(n)] = ent
            filled += 1
    return filled


def followup_view(store: dict[str, Any]) -> dict[str, Any]:
    """Averages for each logged group and horizon: the stock's return, NIFTY 500's over the same sessions, the
    difference, and how many beat the market. Near misses also by setup, with R at the stop where it was hit."""
    rows = list(((store or {}).get("rows") or {}).values())
    groups = {"policy": "Policy news, RS 90+ stocks", "heat": "Heating industries, RS 90+ peers", "near": "Near misses (all setups)"}
    for k in REVIEW_KINDS:
        groups["near:" + k] = "Near misses: " + REVIEW_KINDS[k]

    def stats(rs, n):
        xs = [r["n"][str(n)] for r in rs if str(n) in (r.get("n") or {})]
        if not xs:
            return {"n": 0}
        ret = [x["ret"] for x in xs]
        ex = [x["ret"] - x["mkt"] for x in xs if x.get("mkt") is not None]
        rr = [x["r"] for x in xs if x.get("r") is not None]
        return {"n": len(xs), "avgPct": _r2(sum(ret) / len(ret)), "medianPct": _r2(sorted(ret)[len(ret) // 2]),
                "vsMarketPct": _r2(sum(ex) / len(ex)) if ex else None,
                "beatPct": _r2(sum(1 for e in ex if e > 0) / len(ex) * 100) if ex else None,
                "upPct": _r2(sum(1 for r in ret if r > 0) / len(ret) * 100),
                "avgR": _r2(sum(rr) / len(rr)) if rr else None,
                "stopHitPct": _r2(sum(1 for x in xs if x.get("stopHit")) / len(xs) * 100) if any("stopHit" in x for x in xs) else None}
    out = []
    for g, label in groups.items():
        src, _, kind = g.partition(":")
        rs = [r for r in rows if r.get("src") == src and (not kind or r.get("setup") == kind)]
        if not rs and kind:
            continue
        out.append({"group": g, "label": label, "logged": len(rs), "since": min((r["date"] for r in rs), default=None),
                    **{f"d{n}": stats(rs, n) for n in FOLLOWUP_SESSIONS}})
    return {"groups": out, "sessions": list(FOLLOWUP_SESSIONS),
            "note": "Return from the close on the day the stock was logged; NIFTY 500 over the same sessions. "
                    "Near misses also show R: the stop counts as hit if any low touched it."}


def near_miss_view(log: dict[str, Any], store: dict[str, Any] | None = None, recent: int = 40) -> dict[str, Any]:
    """Counts by setup and by the rule that was missed, and the latest rows with their follow-up so far."""
    rows = list((log or {}).get("rows") or [])
    fu = ((store or {}).get("rows") or {})
    by_setup: dict[str, int] = {}
    by_rule: dict[str, int] = {}
    for r in rows:
        by_setup[r["setup"]] = by_setup.get(r["setup"], 0) + 1
        k = f"{r['setup']}:{r['rule']}"
        by_rule[k] = by_rule.get(k, 0) + 1
    rec = []
    for r in sorted(rows, key=lambda r: (r["date"], r["symbol"]), reverse=True)[:recent]:
        f = fu.get("|".join(("near", r["date"], r["symbol"], r["setup"]))) or {}
        rec.append({**r, "label": REVIEW_KINDS.get(r["setup"], r["setup"]), "after": f.get("n") or {}})
    return {"since": (log or {}).get("since"), "logged": len(rows), "bySetup": by_setup, "byRule": by_rule, "recent": rec,
            "bands": {"DARVAS_PB": NEAR_DV_PB, "DARVAS_4": NEAR_DV4, "PEG": NEAR_PEG, "PEAD": NEAR_PEAD}}


# ---------------------------------------------------------------------------
# 2.9.168 Setup 2 (owner, 25 Dec 2026: "can't we add things what we need in our webpage?"): the trend leaders list from
# the 25 Dec backtest, for information only. No PEAD / Darvas signal, buy list, alert, position count or size reads it.
# Same definitions as that backtest: price > 10 > 20 > 50 > 200 EMA; RS leader (rank over 80 now and 5 sessions ago, and
# higher 5 than 15 sessions ago; rank of the 3 / 20 EMA gap of stock / NIFTY 500 among all scanned stocks); Stage 2 at 7 of
# 7; bought on the first day all three hold. "RS" here is short-term momentum, not the page's RS rating.
# ---------------------------------------------------------------------------
SETUP2 = {"minBars": 252, "rs": 80.0, "stage": 7, "indPct": 60.0, "liqCr": 5.0, "minPrice": 20.0, "minRisk": 3.0, "maxRisk": 10.0,
          "gap": 10, "lowDays": 5, "atrN": 14, "atrX": 3.0, "capPct": 18.0, "resultDays": 5, "keep": 90, "since": "2026-12-01"}


def _s2_shift(x: list[Any], k: int, i: int) -> Any:
    return x[i - k] if i - k >= 0 else None


def setup2_series(dates: list[str], o: list[Any], h: list[Any], l: list[Any], c: list[Any], v: list[Any],
                  index: dict[str, float]) -> dict[str, Any] | None:
    """One stock's Setup 2 columns for its last SETUP2["keep"] sessions, each value using only data up to that close.
    None when a price is missing or the history is under 50 sessions."""
    n = len(c)
    if n < 50 or any(x is None or not x > 0 for col in (h, l, c) for x in col):
        return None
    e10, e20, e50, e200 = (_ema_series(c, k) for k in (10, 20, 50, 200))
    cs = [0.0]
    for x in c:
        cs.append(cs[-1] + x)
    s150 = [None if i < 149 else (cs[i + 1] - cs[i - 149]) / 150 for i in range(n)]
    ratio, last = [], None                                # stock / NIFTY 500; a session the index lacks carries the last value
    for d, x in zip(dates, c):
        ix = index.get(d)
        last = x / ix if ix else last
        ratio.append(last)
    first = next((x for x in ratio if x is not None), None)
    if first is None:
        return None
    ratio = [first if x is None else x for x in ratio]
    r3, r20 = _ema_series(ratio, 3), _ema_series(ratio, 20)
    rsm = [(a / b - 1) * 100 for a, b in zip(r3, r20)]
    tr = [h[0] - l[0]] + [max(h[i], c[i - 1]) - min(l[i], c[i - 1]) for i in range(1, n)]
    atr = _ema_series(tr, SETUP2["atrN"])
    to = [x * (y or 0) for x, y in zip(c, v)]
    start = max(0, n - SETUP2["keep"])
    aligned, stage, parts, wk_state = [], [], [], None
    done, cnt, ph, pl, wh, wl, wk = None, 0, None, None, None, None, None   # weekly bars built day by day
    a = 2 / 51
    for i in range(n):
        w = date.fromisoformat(dates[i]).isocalendar()[:2]
        if w != wk:
            if i:
                done = c[i - 1] if done is None else a * c[i - 1] + (1 - a) * done
                cnt, ph, pl = cnt + 1, wh, wl
            wk, wh, wl = w, h[i], l[i]
        else:
            wh, wl = max(wh, h[i]), min(wl, l[i])
        if i < start:
            continue
        old = i >= 200
        w50 = a * c[i] + (1 - a) * done if done is not None and cnt >= 30 else None
        s10, e2 = _s2_shift(s150, 10, i), _s2_shift(e200, 10, i)
        p = [s150[i] is not None and c[i] > s150[i], s10 is not None and s150[i] > s10, e50[i] > e200[i],
             e2 is not None and e200[i] > e2, rsm[i] > 0, w50 is not None and c[i] > w50,
             ph is not None and wh > ph and wl > pl]
        parts.append(p if old else [False] * 7)
        stage.append(sum(p) if old else 0)
        aligned.append(old and c[i] > e10[i] > e20[i] > e50[i] > e200[i])
    k = slice(start, n)
    to20 = [None if i < 19 else sum(to[i - 19:i + 1]) / 20 / 1e7 for i in range(start, n)]
    return {"start": start, "n": n, "dates": dates[k], "o": o[k], "h": h[k], "l": l[k], "c": c[k], "aligned": aligned, "stage": stage,
            "parts": parts, "rsm": rsm[k], "to20": to20, "atr": atr[k],
            "live": {"e": [e10[-1], e20[-1], e50[-1], e200[-1]], "e200b": e200[-10] if n >= 10 else None,
                     "sum149": cs[n] - cs[n - 149] if n >= 149 else None, "s150b": s150[-10] if n >= 10 else None,
                     "r": [r3[-1], r20[-1]], "wDone": done, "wN": cnt, "wk": list(wk), "w": [wh, wl], "wPrev": [ph, pl]}}


def setup2_circuit(c: float, h: float, prev: float | None) -> bool:
    """Closed at an upper circuit: the close is the high, on a gain that is a 5 / 10 / 20% band."""
    if not prev or c < h * 0.9995:
        return False
    g = c / prev - 1
    return 0.0485 <= g <= 0.0502 or 0.0975 <= g <= 0.1002 or g >= 0.1945


def setup2_stop(price: float, lows: list[float]) -> dict[str, Any] | None:
    """Stop = the lowest low of the last 5 sessions, moved to 3% under the price when closer. {stop, low5, riskPct, r}."""
    if not price or not lows:
        return None
    lo = min(lows)
    st = min(lo, price * (1 - SETUP2["minRisk"] / 100))
    return {"stop": _r2(st), "low5": _r2(lo), "riskPct": _r2((price - st) / price * 100), "r": _r2(price - st), "under": price <= lo}


def setup2_ranks(series: dict[str, dict[str, Any]]) -> None:
    """Adds "rk" (RS rank 0-100 a session, over every stock with that session) to each stock's series."""
    by: dict[str, list[tuple[float, str]]] = {}
    for s, x in series.items():
        for d, m in zip(x["dates"], x["rsm"]):
            by.setdefault(d, []).append((m, s))
    rk: dict[str, dict[str, float]] = {}
    for d, lst in by.items():
        if len(lst) > 100:
            lst.sort()
            rk[d] = {s: 100.0 * i / (len(lst) - 1) for i, (_, s) in enumerate(lst)}
    for s, x in series.items():
        x["rk"] = [(rk.get(d) or {}).get(s) for d in x["dates"]]


def setup2_leader(now: Any, b5: Any, b15: Any) -> bool:
    return None not in (now, b5, b15) and now > SETUP2["rs"] and b5 > SETUP2["rs"] and b5 > b15


def setup2_on(x: dict[str, Any], i: int) -> bool:
    """All three filters hold at local session i (252+ sessions of history)."""
    return bool(x["start"] + i >= SETUP2["minBars"] and x["aligned"][i] and x["stage"][i] >= SETUP2["stage"]
                and setup2_leader(x["rk"][i], _s2_shift(x["rk"], 5, i), _s2_shift(x["rk"], 15, i)))


def setup2_signal_ok(x: dict[str, Any], i: int) -> bool:
    """The backtest's own buy conditions at session i other than the industry rank: turnover and price the session before,
    no upper circuit, stop within 10%."""
    if i < 1 or i + 1 < SETUP2["lowDays"]:
        return False
    st = setup2_stop(x["c"][i], x["l"][i - SETUP2["lowDays"] + 1:i + 1])
    return bool((x["to20"][i - 1] or 0) >= SETUP2["liqCr"] and x["c"][i - 1] >= SETUP2["minPrice"]
                and not setup2_circuit(x["c"][i], x["h"][i], x["c"][i - 1]) and st and not st["under"] and st["riskPct"] <= SETUP2["maxRisk"])


def setup2_history(x: dict[str, Any], upto: int | None = None) -> dict[str, Any]:
    """On the list at the last session? joined = first session of the current run, days = sessions on it (1 = new), and
    lastBuy = sessions since the stock's last signal the backtest would have bought before this run (None = none in 30).
    The industry rank on past days is not stored, so lastBuy can name a signal whose industry was weak."""
    m = len(x["c"]) if upto is None else upto
    on = [setup2_on(x, i) for i in range(m)]
    if not on or not on[-1]:
        return {"on": False}
    j = m - 1
    while j > 0 and on[j - 1]:
        j -= 1
    last = None
    for i in range(1, m):
        if on[i] and not on[i - 1] and (last is None or i - last >= SETUP2["gap"]) and setup2_signal_ok(x, i) and i < j:
            last = i
    return {"on": True, "joined": x["dates"][j], "days": m - j, "atLeast": j <= 15 or x["start"] + j <= SETUP2["minBars"], "lastBuy": None if last is None or j - last > 30 else j - last}


def setup2_extremes(dates: list[str], c: list[float], since: str) -> dict[str, list[Any]]:
    """For the exit line on the page: closes that no later close beat (hi) or undercut (lo), oldest first, from the date
    given. The highest close since a buy is then the first hi point on or after that date."""
    out: dict[str, list[Any]] = {"hi": [], "lo": []}
    top = bot = None
    for d, x in zip(reversed(dates), reversed(c)):
        if d < since:
            break
        if top is None or x > top:
            top = x
            out["hi"].append([d, _r2(x)])
        if bot is None or x < bot:
            bot = x
            out["lo"].append([d, _r2(x)])
    return {"hi": out["hi"][::-1], "lo": out["lo"][::-1]}


def _g7(x: Any) -> float | None:
    return None if x is None else float(f"{x:.7g}")


def setup2_info(sym: str, info: dict[str, Any], ind_pct: dict[str, float]) -> dict[str, Any]:
    ind = str(info.get("industry") or "")
    pc, n = ind_pct.get(ind), len(ind_pct)
    return {"symbol": sym, "name": info.get("name"), "sector": info.get("sector"), "industry": ind or None,
            "indRank": None if pc is None else n - round(pc * (n - 1) / 100), "indOk": pc is not None and pc >= SETUP2["indPct"]}


def setup2_view(series: dict[str, dict[str, Any]], info: dict[str, dict[str, Any]], ind_pct: dict[str, float],
                as_of: str, provisional: bool) -> dict[str, Any]:
    """The published block. rows = every stock on the list at the last close with the value behind each check; exit = the
    ATR and the closes the exit line needs, for liquid stocks; live = what setup2_live needs to redo the list from
    today's prices: rs {symbol: the two EMAs of its ratio} and cand = stocks whose RS history already allows it."""
    setup2_ranks(series)
    rows, cand, rs, ext = [], [], {}, {}
    for s, x in series.items():
        if x["dates"][-1] != as_of or s not in info:
            continue
        i = len(x["c"]) - 1
        lv = x["live"]
        rs[s] = [_g7(v) for v in lv["r"]]
        base = setup2_info(s, info[s], ind_pct)
        hs = setup2_history(x)
        rk = [None if v is None else round(v) for v in (_s2_shift(x["rk"], 15, i), _s2_shift(x["rk"], 5, i), x["rk"][i])]
        if (x["to20"][i] or 0) >= 1 and x.get("ext"):
            ext[s] = {"a": _r2(x["atr"][i]), **x["ext"]}
        if hs["on"]:
            st = setup2_stop(x["c"][i], x["l"][-SETUP2["lowDays"]:]) or {}
            rows.append({**base, "close": _r2(x["c"][i]), "joined": hs["joined"], "days": hs["days"], "atLeast": hs["atLeast"],
                         "lastBuy": hs["lastBuy"], "rk": rk, "to20": _r2(x["to20"][i - 1]), "prevClose": _r2(x["c"][i - 1]),
                         "circuit": setup2_circuit(x["c"][i], x["h"][i], x["c"][i - 1]), "lows": [_r2(v) for v in x["l"][-SETUP2["lowDays"]:]],
                         "atr": _r2(x["atr"][i]), **st})
        b5, b15 = _s2_shift(x["rk"], 4, i), _s2_shift(x["rk"], 14, i)
        if x["n"] >= SETUP2["minBars"] and b5 is not None and b15 is not None and b5 > SETUP2["rs"] and b5 > b15:
            last = None                                    # sessions from the last buyable signal to the last close
            for k in range(1, i + 1):
                if setup2_on(x, k) and not setup2_on(x, k - 1) and (last is None or k - last >= SETUP2["gap"]) and setup2_signal_ok(x, k):
                    last = k
            cand.append({**base, "b": [round(b15, 2), round(b5, 2)], "e": [_g7(v) for v in lv["e"]], "e200b": _g7(lv["e200b"]),
                         "s": _g7(lv["sum149"]), "s150b": _g7(lv["s150b"]), "wDone": _g7(lv["wDone"]), "wN": lv["wN"], "wk": lv["wk"],
                         "w": lv["w"], "wPrev": lv["wPrev"], "c": x["c"][i], "lows": [_r2(v) for v in x["l"][-SETUP2["lowDays"] + 1:]],
                         "to20": _r2(x["to20"][i]), "atr": _r2(x["atr"][i]), "ago": None if last is None else i - last,
                         "joined": hs.get("joined"), "days": hs.get("days") or 0, "lastBuy": hs.get("lastBuy")})
    rows.sort(key=lambda r: (r["days"], r.get("riskPct") or 99, r["symbol"]))
    return {"asOf": as_of, "provisional": provisional, "n": len(rs), "nInd": len(ind_pct),
            "indMax": sum(1 for v in ind_pct.values() if v >= SETUP2["indPct"]), "rules": dict(SETUP2), "rows": rows, "exit": ext,
            "live": {"rs": rs, "cand": cand}}


def setup2_live(block: dict[str, Any], prices: dict[str, Any], ohlc: dict[str, dict[str, Any]], index_price: float | None,
                today: str) -> dict[str, Any] | None:
    """The Setup 2 list if the market closed at today's prices: {rows, ranked, checked}. prices = {symbol: last price} for
    the RS ranks, ohlc = {symbol: {price, high, low, prevClose}} for the candidates. Same rules as setup2_series, one
    session further. None without an index level or with under 500 ranked stocks."""
    lv = (block or {}).get("live") or {}
    if not index_price or not lv.get("rs") or today <= str(block.get("asOf") or ""):
        return None
    ms = []
    for s, (r3, r20) in lv["rs"].items():
        q = _num(prices.get(s))
        if q:
            r = q / index_price
            ms.append((((r3 + 0.5 * (r - r3)) / (r20 + 2 / 21 * (r - r20)) - 1) * 100, s))
    if len(ms) < 500:
        return None
    ms.sort()
    rank = {s: (100.0 * i / (len(ms) - 1), m) for i, (m, s) in enumerate(ms)}
    wk, a, rows, checked = list(date.fromisoformat(today).isocalendar()[:2]), 2 / 51, [], 0
    for x in lv.get("cand") or []:
        s = x["symbol"]
        q = ohlc.get(s) or {}
        p_, h, l = _num(q.get("price")), _num(q.get("high")), _num(q.get("low"))
        if not (p_ and h and l) or s not in rank or x["s"] is None or x["s150b"] is None or x["e200b"] is None:
            continue
        prev = _num(q.get("prevClose"))
        if prev and abs(prev / x["c"] - 1) > 0.02:          # a split or bonus today: the stored levels are on the old price
            continue
        checked += 1
        h, l = max(h, p_), min(l, p_)
        e10, e20, e50, e200 = (e + 2 / (n + 1) * (p_ - e) for e, n in zip(x["e"], (10, 20, 50, 200)))
        s150 = (x["s"] + p_) / 150
        if x["wk"] == wk:
            done, cnt, (ph, pl), wh, wl = x["wDone"], x["wN"], x["wPrev"], max(x["w"][0], h), min(x["w"][1], l)
        else:
            done, cnt, (ph, pl), wh, wl = x["c"] if x["wDone"] is None else a * x["c"] + (1 - a) * x["wDone"], x["wN"] + 1, x["w"], h, l
        rk, rsm = rank[s]
        stage = [p_ > s150, s150 > x["s150b"], e50 > e200, e200 > x["e200b"], rsm > 0,
                 done is not None and cnt >= 30 and p_ > a * p_ + (1 - a) * done, ph is not None and wh > ph and wl > pl]
        if not (p_ > e10 > e20 > e50 > e200 and all(stage) and setup2_leader(rk, x["b"][1], x["b"][0])):
            continue
        rows.append({**{k: x.get(k) for k in ("symbol", "name", "sector", "industry", "indRank", "indOk", "to20", "atr", "surveillance",
                                              "nextResult", "band")},
                     "close": _r2(p_), "joined": x["joined"] or today, "days": x["days"] + 1,
                     "lastBuy": x.get("lastBuy") if x["days"] else None if x["ago"] is None or x["ago"] >= 30 else x["ago"] + 1, "rk": [round(x["b"][0]), round(x["b"][1]), round(rk)],
                     "prevClose": _r2(x["c"]), "circuit": setup2_circuit(p_, h, x["c"]), "lows": x["lows"] + [_r2(l)],
                     **(setup2_stop(p_, x["lows"] + [l]) or {})})
    rows.sort(key=lambda r: (r["days"], r.get("riskPct") or 99, r["symbol"]))
    return {"rows": rows, "ranked": len(ms), "checked": checked}


# ---------------------------------------------------------------------------
# 2.9.169 New-listing box breakouts (owner-approved 25 Dec 2026: "Go for it").
# Backtest research/lab/s8/ipo_box2.py on every NSE mainboard listing 2018-26: a box of 3-20 sessions whose range is
# at most 15% and whose high is within 5% of the high since listing; buy when the price crosses the box high (buy-stop,
# fill = the higher of the open and the box high; no buy if it opens 3%+ above); stop 5% under the buy; PEAD exit;
# market filter (NIFTY 500 above its 50 EMA); Rs 5 Cr a day. Every box in the first 120 sessions.
# 1,260 trades, +0.55R; added to the live set 33.1% a year / 21% worst fall / 29.9% in 2024-26 (vs 28.2 / 21 / 26.4).
# The "listing-day high after absorption" entry (ipo_half.py) is the same buy when the box high is the listing-day high.
# ---------------------------------------------------------------------------
NEWLIST = {"maxAge": 120, "boxMin": 3, "boxMax": 20, "widthPct": 15.0, "nearHigh": 0.95, "gapPct": 3.0, "stopPct": 5.0,
           "liqCr": 5.0, "keep": 130, "test": {"trades": 1260, "r": 0.55, "cagr": 33.1, "dd": 21, "rec": 29.9,
                                                "base": {"cagr": 28.2, "dd": 21, "rec": 26.4}}}


def newlist_box(h: list[float], l: list[float], n: int | None = None) -> dict[str, Any] | None:
    """The box a buy-stop sits on for session n (0 = listing day): the longest run of 3-20 sessions ending at n-1 whose
    high-low range is at most 15% and whose high is within 5% of the high since listing. Same as the backtest."""
    n = len(h) if n is None else n
    if n < NEWLIST["boxMin"] or n > len(h):
        return None
    top = max(h[:n])
    for k in range(min(NEWLIST["boxMax"], n), NEWLIST["boxMin"] - 1, -1):
        bh, bl = max(h[n - k:n]), min(l[n - k:n])
        if bl <= 0 or (bh / bl - 1) * 100 > NEWLIST["widthPct"] or bh < top * NEWLIST["nearHigh"]:
            continue
        return {"high": _r2(bh), "low": _r2(bl), "days": k, "widthPct": round((bh / bl - 1) * 100, 1)}
    return None


def newlist_cross(o: float, h: float, box: dict[str, Any] | None) -> dict[str, Any] | None:
    """A session that crossed the box high: the buy price (the higher of the open and the box high) and whether the
    rule takes it (no buy when the open is 3%+ above the box high)."""
    if not box or h is None or h <= box["high"]:
        return None
    bh = box["high"]
    gap = o is not None and o > bh * (1 + NEWLIST["gapPct"] / 100)
    buy = max(o or bh, bh)
    return {"buy": _r2(buy), "stop": _r2(buy * (1 - NEWLIST["stopPct"] / 100)), "gap": bool(gap), "openPct": round((o / bh - 1) * 100, 1) if o else None}


def newlist_row(sym: str, dates: list[str], o: list[float], h: list[float], l: list[float], c: list[float], v: list[float],
                market_ok: bool | None, issue: float | None = None) -> dict[str, Any] | None:
    """One listing after the latest close: its box and tomorrow's buy-stop, or today's crossing."""
    n = len(c)
    if n < 1 or not all(x is not None and x > 0 for x in (h[0], l[0], c[-1])):
        return None
    k = min(20, n)
    to = sum((c[i] or 0) * (v[i] or 0) for i in range(n - k, n)) / k / 1e7
    hi = max(h)
    row = {"symbol": sym, "listed": dates[0], "age": n, "asOf": dates[-1], "close": _r2(c[-1]), "prevClose": _r2(c[-2]) if n > 1 else None,
           "listHigh": _r2(h[0]), "listLow": _r2(l[0]), "listClose": _r2(c[0]), "issue": _r2(issue) if issue else None,
           "high": _r2(hi), "offHighPct": round((c[-1] / hi - 1) * 100, 1), "to20": round(to, 1), "liquid": to >= NEWLIST["liqCr"],
           "marketOk": market_ok, "absorbed": n >= 3 and max(c[1:]) <= h[0]}
    today = newlist_cross(o[-1], h[-1], newlist_box(h, l, n - 1)) if n - 1 <= NEWLIST["maxAge"] else None
    if today:
        row["today"] = {**today, "box": newlist_box(h, l, n - 1)}
    box = newlist_box(h, l, n) if n <= NEWLIST["maxAge"] else None
    if box:
        row["box"] = box
        row["buy"] = box["high"]
        row["stop"] = _r2(box["high"] * (1 - NEWLIST["stopPct"] / 100))
        row["toBuyPct"] = round((box["high"] / c[-1] - 1) * 100, 1)
        row["kind"] = "listing-high" if abs(box["high"] - h[0]) < 1e-6 and row["absorbed"] else "box"
    was = newlist_was(dates, o, h, l, c)
    if was:
        row["was"] = was                                             # 2.9.176 last session's watch: crossed or not
    row["status"] = ("old" if n > NEWLIST["maxAge"] else "today" if today and not today["gap"] else "waiting" if box else "nobox")
    return row


def newlist_fell(row: dict[str, Any]) -> dict[str, Any] | None:
    """2.9.176 display only: the last session went above the box high and closed back at or under it -> the level to
    watch for ONE session (that day's high). Same test as on the page; not a buy rule, no alert reads it."""
    t, ch = row.get("today") or {}, row.get("chart") or {}
    bx, hs = t.get("box") or {}, ch.get("h") or []
    if not (row.get("liquid") and bx.get("high") and hs and row.get("close") is not None) or row.get("status") not in ("today", "nobox"):
        return None
    return {"high": hs[-1], "boxHigh": bx["high"]} if row["close"] <= bx["high"] else None


def newlist_was(dates: list[str], o: list[float], h: list[float], l: list[float], c: list[float]) -> dict[str, Any] | None:
    """2.9.176 display only: a listing that was on that watch for the latest session, and what the session did with it."""
    n = len(c)
    if n < 2 or n - 2 > NEWLIST["maxAge"]:
        return None
    x, box = newlist_cross(o[-2], h[-2], newlist_box(h, l, n - 2)), newlist_box(h, l, n - 2)
    if not x or c[-2] > box["high"] or (x["gap"] and newlist_box(h, l, n - 1)):    # a gap open with a next box had its own buy order
        return None
    y = newlist_cross(o[-1], h[-1], {"high": _r2(h[-2])})
    return {"date": dates[-2], "level": _r2(h[-2]), "crossed": bool(y), "gap": bool(y and y["gap"]), "buy": y["buy"] if y else None,
            "close": _r2(c[-1])}


def newlist_watch_live(rows: list[dict[str, Any]], ohlc: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """2.9.176 display only: price now for each watched listing, and its buy price once today's high crossed the level."""
    out = {}
    for r in rows or []:
        f, q = newlist_fell(r), ohlc.get(r["symbol"]) or {}
        if f and q.get("price") is not None:
            x = newlist_cross(q.get("open"), q.get("high"), f)
            out[r["symbol"]] = {"level": f["high"], "price": _r2(q["price"]), **({"buy": x["buy"], "stop": x["stop"], "gap": x["gap"], "openPct": x["openPct"]} if x else {})}
    return out


def newlist_view(rows: list[dict[str, Any]], as_of: str | None, market: dict[str, Any] | None, note: str | None = None) -> dict[str, Any]:
    """The page block: buys crossed at today's close first, then the waiting buy-stops (nearest first), then the rest."""
    order = {"today": 0, "waiting": 1, "nobox": 2, "old": 3}
    rows = sorted([r for r in rows if r], key=lambda r: (order.get(r["status"], 9), r.get("toBuyPct") if r.get("toBuyPct") is not None else 99, r["symbol"]))
    return {"asOf": as_of, "rows": rows, "market": market, "note": note,
            "rules": {k: NEWLIST[k] for k in ("maxAge", "boxMin", "boxMax", "widthPct", "nearHigh", "gapPct", "stopPct", "liqCr")},
            "test": NEWLIST["test"]}


# 2.9.180 (owner, 30 Dec 2026: "Yes" to lock-in expiry dates on New listings). Display only: no rule, rank, alert or size
# reads any of it. Anchor investors' shares are locked for 30 days (half) and 90 days (the rest) from the allotment date
# (SEBI, issues from 1 Apr 2022). The allotment date comes from the company's basis-of-allotment notice on NSE's archive;
# the two dates are counted from it, not printed in the notice. No notice read = no date.
_NL_MON = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_NL_DATE = r"((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}(?:st|nd|rd|th)?\s*,?\s*20\d\d|\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s*,?\s*20\d\d)"


def _nl_date(text: str) -> date | None:
    m = re.search(r"([A-Za-z]{3})[A-Za-z]*", re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text, flags=re.I))
    nums = re.findall(r"\d+", text)
    try:
        return date(int(nums[-1]), _NL_MON[m.group(1).lower()], int(nums[0])) if m and len(nums) >= 2 else None
    except (KeyError, ValueError):
        return None


def newlist_allotment(text: str | None, listed: date) -> dict[str, Any] | None:
    """Allotment date and anchor investors from the text of a basis-of-allotment notice. None when the date is not
    stated plainly or does not fit the listing (1 to 10 days before it)."""
    t = re.sub(r"\s+", " ", text or "")
    if "allotment" not in t.lower():
        return None
    found = {_nl_date(m) for m in re.findall(r"\bon\s+(?:\w+day,?\s+)?" + _NL_DATE + r",?\s*(?:has|have|had)?\s*(?:taken|took) on record", t, re.I)}
    found = {d for d in found if d and 1 <= (listed - d).days <= 10}
    if len(found) != 1:
        return None
    num = r"\[?([\d,]{5,})\]?\s+(?:Equity\s+)?Shares\s+"
    a = re.search(r"(?:allocated|allotted)\s+" + num + r"to\s+\[?(\d+)\]?\s+Anchor\s+Investors?", t, re.I)
    b = re.search(num + r"(?:were\s+(?:allocated|allotted)\s+|[^.]{0,60}?per\s+Equity\s+Share\s+)under\s+the\s+Anchor\s+Investor", t, re.I)
    if not a and not b and re.search(r"\d[\d,]{5,}\]?\s+(?:Equity\s+)?Shares.{0,60}Anchor\s+Investor", t, re.I):
        return None                                                   # anchor shares are there but the count is not plain
    return {"allot": found.pop().isoformat(), "anchor": int(a.group(2)) if a else None, "anchorShares": int((a or b).group(1).replace(",", "")) if a or b else None}


def newlist_lockin(reg: dict[str, Any], trading_day=None) -> dict[str, Any] | None:
    """{allot, d30, d90}: first sessions on which anchor shares can be sold. None without a known allotment date or without
    anchor investors in the notice. trading_day(d) moves a holiday or weekend to the next session."""
    a = reg.get("allot")
    if not a or not reg.get("anchorShares"):
        return None
    d0 = date.fromisoformat(a)
    step = trading_day or (lambda d: d)
    return {"allot": a, "d30": step(d0 + timedelta(days=30)).isoformat(), "d90": step(d0 + timedelta(days=90)).isoformat()}


def newlist_live(rows: list[dict[str, Any]], ohlc: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """During the session: waiting buy-stops whose box high the live high has crossed (rule-taken or a 3%+ gap)."""
    out = []
    for r in rows or []:
        if r.get("status") != "waiting" or not r.get("box"):
            continue
        q = ohlc.get(r["symbol"]) or {}
        x = newlist_cross(q.get("open"), q.get("high"), r["box"])
        if x:
            out.append({**r, "cross": {**x, "price": _r2(q.get("price"))}})
    return out


# 2.9.171 (owner-approved 25 Dec 2026: "Go for it"): new-listing buys also need NIFTY IPO above its 50-day EMA.
# research/lab/s8/ipo_index_filter.py (Mar 2025 - Dec 2026; Upstox has the index from Dec 2024): buys with NIFTY IPO under its
# 50-day EMA -0.50R a trade (87), above +0.59R (335); account 34.6% / 19% / 32.1% vs 33.1% / 21% / 29.9%.
NEWLIST_IPO_EMA = 50


def newlist_ipo_state(dates: list[str], closes: list[float], as_of: str) -> dict[str, Any] | None:
    """NIFTY IPO at the last close on or before as_of: close, 50-day EMA, ok (close above it). None without 50 closes."""
    pairs = [(d, c) for d, c in zip(dates, closes) if d <= as_of and c]
    if len(pairs) < NEWLIST_IPO_EMA:
        return None
    e = _ema_series([c for _, c in pairs], NEWLIST_IPO_EMA)[-1]
    d, c = pairs[-1]
    return {"asOf": d, "close": _r2(c), "ema50": _r2(e), "ok": c > e}


def newlist_market_ok(nifty500_ok: bool | None, ipo: dict[str, Any] | None) -> bool | None:
    """Both filters: False when either is off; True when NIFTY 500 is on and NIFTY IPO is on (or unknown); else None."""
    if nifty500_ok is False or (ipo and ipo.get("ok") is False):
        return False
    return True if nifty500_ok else None
