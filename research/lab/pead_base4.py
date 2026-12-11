"""Famous traders' earnings-strategy ideas tested on our PEAD entries (4 result seasons, Rs 1,000 Cr+, daily bars).
Entries = seasons.py (mirror of pead_plus.trade_plan price rules); exit = the owner's rule; costs 0.25%.
For every entry: the features those traders use (gap, volume, neglect, near-high, Minervini trend template, RS rank,
market direction; earnings growth / acceleration for Q2 FY27), plus their exits and the Episodic Pivot entry."""
import json, glob, pickle, sys
from collections import Counter, defaultdict
from datetime import datetime
import numpy as np
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp

SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'; R = '/home/claude/pead-scanner'
COST = 0.25
frames = pickle.load(open(SD + '/dv_frames.pkl', 'rb'))
eod = {}
for f in sorted(glob.glob(R + '/master/eod/*.json')):
    d = json.load(open(f)); eod[d['date']] = d.get('nse') or {}
items = {}
for fn in ('page.json', 'page-more.json'):
    for i in json.load(open(f'{R}/{fn}')).get('items') or []:
        items.setdefault(i['symbol'], i)
SEASONS = {'2025-09-30': 'Q2 FY26', '2025-12-31': 'Q3 FY26', '2026-03-31': 'Q4 FY26', '2026-06-30': 'Q1 FY27', '2026-09-30': 'Q2 FY27'}
ix = json.load(open(R + '/master/index_nifty500.json')); ix2 = json.load(open(SD + '/nifty500.json'))
MK = {**pp.market_ok_by_date(ix2['dates'], ix2['closes']), **pp.market_ok_by_date(ix['dates'], ix['closes'])}

series = {}
for sym, sec, dates, o, h, l, c, v in frames:
    dates, o, h, l, c, v = list(dates), list(o), list(h), list(l), list(c), list(v)
    for d in sorted(eod):
        if d > dates[-1] and sym in eod[d] and None not in eod[d][sym][:4]:
            r_ = eod[d][sym]; dates.append(d); o.append(r_[0]); h.append(r_[1]); l.append(r_[2]); c.append(r_[3]); v.append(r_[5] or 0)
    if any(x is None for x in c + h + l + o):
        continue
    series[sym] = (sec, dates, o, h, l, c, v)
# RS: 3-month (63 sessions) return percentile across all stocks, per date
ret63 = defaultdict(dict)
for sym, (sec, dates, o, h, l, c, v) in series.items():
    for i in range(63, len(c)):
        ret63[dates[i]][sym] = c[i] / c[i - 63] - 1
RSP = {}
for d, m in ret63.items():
    xs = sorted(m.values()); n = len(xs)
    RSP[d] = {s: np.searchsorted(xs, x) / max(1, n - 1) * 100 for s, x in m.items()}

def sma(a, i, n):
    return sum(a[i - n + 1:i + 1]) / n if i >= n - 1 else None

def exits(dates, o, h, l, c, t, e, stop):
    """Alternative exits for one entry (close-based stops like the owner's rule). Returns {name: (pct, R, open)}."""
    risk = e - stop
    out = {}
    sim = pp.simulate_exit_rule(dates, c, dates[t], e, stop)
    if sim:
        out['owner'] = ((sim['r'] * risk / e * 100) - COST, sim['r'] - COST / 100 * e / risk, sim['open'])
    # O'Neil: cut at 8% below the buy (or our stop if closer), sell everything at +20% (intraday high)
    st = max(stop, e * 0.92); res = None
    for j in range(t + 1, len(c)):
        if h[j] >= e * 1.20:
            res = (20.0, j); break
        if c[j] < st:
            res = ((c[j] / e - 1) * 100, j); break
    if res is None:
        res = ((c[-1] / e - 1) * 100, None)
    out['oneil_8_20'] = (res[0] - COST, (res[0] / 100 * e) / risk - COST / 100 * e / risk, res[1] is None)
    # Qullamaggie: our stop; half sold at the 3rd close after entry; then stop to cost; rest trails the 10 / 20-day SMA
    for n_ma in (10, 20):
        half, j, done = None, t + 1, None
        while j < len(c):
            if half is None and c[j] < stop:
                done = ((c[j] / e - 1) * 100, j); break
            if half is None and j == t + 3:
                half = (c[j] / e - 1) * 100
            elif half is not None:
                m = sma(c, j, n_ma)
                if c[j] < max(e, m or 0):                       # after the half: stop at cost, trail the SMA
                    done = (0.5 * half + 0.5 * (c[j] / e - 1) * 100, j); break
            j += 1
        if done is None:
            last = (c[-1] / e - 1) * 100
            done = ((0.5 * half + 0.5 * last) if half is not None else last, None)
        out[f'qulla_{n_ma}'] = (done[0] - COST, (done[0] / 100 * e) / risk - COST / 100 * e / risk, done[1] is None)
    return out


def owner(dates, c, t, e, stop):
    sim = pp.simulate_exit_rule(dates, c, dates[t], e, stop)
    return None if not sim else (sim['r'] - COST / 100 * e / (e - stop), sim['open'])

VARIANTS = {
    'close5_8_c5_vol2': (5, 0.08, 'closevol', 1.05),
    'close5_8_c7_vol2': (5, 0.08, 'closevol', 1.07),
    'close5_8_c10_vol2': (5, 0.08, 'closevol', 1.10),
    'close5_8_c7_any':  (5, 0.08, 'close', 1.07),
}
def base_entry(dates, o, h, l, c, v, r, rlow, L, depth, mode, chase):
    """First tight base after the result: L sessions, range <= depth, never under the result-day low.
    close: buy the close above the base high (at most `chase` above it). stop: buy-stop order at the base high,
    filled at the higher of the open and the trigger. Stop 1% under the base low, risk <= 10%."""
    for t in range(r + L + 1, min(len(c), r + 41)):
        if min(c[r + 1:t]) < rlow: return None      # loose: a close under the result-day low kills it, an intraday dip does not
        bh, bl = max(h[t - L:t]), min(l[t - L:t])
        if (bh - bl) / bh > depth: continue
        if mode in ('close', 'closevol'):
            if not (bh < c[t] <= bh * chase): continue
            if mode == 'closevol' and v[t] < 2 * (sum(v[t - 20:t]) / 20): continue     # volume known at the close: no look-ahead
            e = c[t]
        else:
            if h[t] <= bh: continue
            e = max(o[t], bh * 1.001)
            if e > bh * 1.05: continue          # gapped too far over the trigger
        bstop = bl * 0.99; risk = (e - bstop) / e * 100
        if 0 < risk <= 10:
            return (t, e, bstop, risk, v[t] / (sum(v[t - 20:t]) / 20 or 1))
        return None
    return None
rows = []
for sym, (sec, dates, o, h, l, c, v) in series.items():
    it = items.get(sym)
    if not it: continue
    isin = str(it.get('eventId') or '').split('|')[0]
    try: ev = json.load(open(f'{R}/events/{isin}_2026-09-30.json'))
    except Exception: continue
    lrows = (ev.get('nseResultListing') or {}).get('rows') or []
    e10, e21 = pp._ema_series(c, 10), pp._ema_series(c, 21)
    for pe, label in SEASONS.items():
        fts = [x.get('filedAt') for x in lrows if x.get('periodEnd') == pe and x.get('filedAt') and not x.get('cumulative')]
        if not fts: continue
        ft = min(datetime.fromisoformat(x) for x in fts); day = ft.date().isoformat()
        r = next((k for k, d in enumerate(dates) if d > day or (d == day and (ft.hour, ft.minute) < (15, 30))), None)
        if r is None or r < 64 or r + 3 >= len(c): continue
        react = (c[r] / c[r - 1] - 1) * 100
        if react <= 0: continue
        v50 = sum(v[r - 50:r]) / 50 or 1; rvol = v[r] / v50
        rlow, rhigh = l[r], h[r]; stop = rlow * 0.99
        cur, why = None, Counter()
        for t in range(r, min(len(c), r + 26)):
            if t > r and c[t] < rlow: break
            box = max(h[r:min(t, r + 6)]) if t > r else None
            trig = style = None
            if t - r <= 2 and react >= 4 and rvol >= 2 and c[t] >= c[r] * 0.99 and c[t] > rhigh: trig, style = rhigh, 'early'
            elif box is not None and c[t] > box: trig, style = box, 'breakout'
            elif t > r and c[t] > h[t - 1] and ((e21[t] * 0.995 <= c[t] <= e21[t] * 1.03) or (e10[t] * 0.995 <= c[t] <= e10[t] * 1.03 and t - r >= 3)
                                                or (e21[t-1] * 0.995 <= c[t-1] <= e21[t-1] * 1.03) or (e10[t-1] * 0.995 <= c[t-1] <= e10[t-1] * 1.03 and t - 1 - r >= 3)):
                trig, style = h[t - 1], 'pullback'
            if trig is None: continue
            if c[t] > trig * 1.03: why['chase'] += 1; continue
            risk = (c[t] - stop) / c[t] * 100
            if risk > 10: why['risk'] += 1; continue
            if risk <= 0: continue
            cur = (t, c[t], stop, style); break
        bases = {}
        for vk, (L, depth, mode, chase) in VARIANTS.items():
            b = base_entry(dates, o, h, l, c, v, r, rlow, L, depth, mode, chase)
            if b: bases[vk] = b
        base = None
        if False:
            # the fix: a tight base after the result (10 sessions, at most 12% deep, above the result-day low),
            # buy the close that breaks its high (not more than 3% above), stop 1% under the base low, risk <= 10%
            for t in range(r + 6, min(len(c), r + 41)):
                if min(l[r + 1:t]) < rlow: break
                bh, bl = max(h[t - 10:t]), min(l[t - 10:t])
                if (bh - bl) / bh > 0.12: continue
                if not (bh < c[t] <= bh * 1.03): continue
                bstop = bl * 0.99; risk = (c[t] - bstop) / c[t] * 100
                if 0 < risk <= 10:
                    base = (t, c[t], bstop, risk, v[t] / (sum(v[t - 20:t]) / 20 or 1)); break
        rec = dict(sym=sym, season=label, react=react, strength=it.get('plus', {}).get('strength') if pe == '2026-09-30' else None,
                   why=('risk' if why['risk'] else 'chase' if why['chase'] else 'none') if cur is None else None)
        if cur:
            t, e, s_, style = cur; x = owner(dates, c, t, e, s_)
            if x: rows.append(dict(rec, kind='current', style=style, r=x[0], open=x[1], edate=dates[t]))
        for vk, (t, e, s_, risk, vx) in bases.items():
            x = owner(dates, c, t, e, s_)
            if x: rows.append(dict(rec, kind=vk, r=x[0], open=x[1], edate=dates[t], risk=risk, volx=vx,
                                   after=(cur is not None and t > cur[0]), had=cur is not None))

import numpy as np
pickle.dump(rows, open(SD + '/pead_base4_rows.pkl', 'wb'))
def st(g, lab):
    if not g: print(f"  {lab:60s} n=0"); return
    x = np.array([r['r'] for r in g]); w, lo = x[x > 0], x[x <= 0]
    by = {s: np.mean([r['r'] for r in g if r['season'] == s]) for s in sorted({r['season'] for r in g})}
    print(f"  {lab:60s} n={len(x):4d} won {np.mean(x > 0)*100:3.0f}% avg {x.mean():+.2f}R total {x.sum():+6.1f}R PF {w.sum()/-lo.sum() if lo.sum() < 0 else float('nan'):.2f} | "
          + ' '.join(f"{k[:2]}{k[3:]} {v:+.2f}" for k, v in by.items()))
cur = [r for r in rows if r['kind'] == 'current']
print("PEAD replay, 4 seasons, your exit rule, 0.25% costs")
st(cur, 'CURRENT rules (stop under the result-day low)')
for vk in VARIANTS:
    g = [r for r in rows if r['kind'] == vk]
    print(f" {vk}")
    st([r for r in g if not r['had'] and r['why'] == 'risk'], '   results blocked by "risk too wide" (the RATNAVEER case)')
    st([r for r in g if not r['had']], '   every result we never entered')
    st([r for r in g if r['had'] and r['after']], '   second entry after our first trade (re-entry / add)')
    st([r for r in g if not r['had'] and r['react'] >= 4], '   never entered, reaction day +4% or more')
    st([r for r in g if not r['had'] and r['strength'] in ('STRONG', 'AVERAGE+')], '   never entered, Q2 FY27 STRONG / AVERAGE+')
    st([r for r in g if not r['had'] and MK.get(r['edate'])], '   never entered, market filter on at entry')
    st([r for r in g if not r['had'] and r['volx'] >= 2], '   never entered, breakout volume 2x+')
x = [r for r in rows if r['sym'] == 'RATNAVEER']; print('RATNAVEER:', [(r['kind'], r['season'], r['edate'], round(r['r'], 2), r['open']) for r in x])
