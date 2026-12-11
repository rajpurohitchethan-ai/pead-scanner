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

rows = []
for sym, (sec, dates, o, h, l, c, v) in series.items():
    it = items.get(sym)
    if not it:
        continue
    isin = str(it.get('eventId') or '').split('|')[0]
    try:
        ev = json.load(open(f'{R}/events/{isin}_2026-09-30.json'))
    except Exception:
        continue
    lrows = (ev.get('nseResultListing') or {}).get('rows') or []
    fl = ev.get('fields') or {}
    fv = lambda k: (fl.get(k) or {}).get('value') if isinstance(fl.get(k), dict) else None
    e10, e21 = pp._ema_series(c, 10), pp._ema_series(c, 21)
    for pe, label in SEASONS.items():
        fts = [x.get('filedAt') for x in lrows if x.get('periodEnd') == pe and x.get('filedAt') and not x.get('cumulative')]
        if not fts:
            continue
        ft = min(datetime.fromisoformat(x) for x in fts)
        day = ft.date().isoformat()
        r = next((k for k, d in enumerate(dates) if d > day or (d == day and (ft.hour, ft.minute) < (15, 30))), None)
        if r is None or r < 64 or r + 3 >= len(c):
            continue
        react = (c[r] / c[r - 1] - 1) * 100
        gap = (o[r] / c[r - 1] - 1) * 100
        v50 = sum(v[r - 50:r]) / 50 or 1
        rvol = v[r] / v50
        base = dict(sym=sym, sec=sec, season=label, react=react, gap=gap, rvol=rvol,
                    prior1m=(c[r - 1] / c[r - 22] - 1) * 100, prior3m=(c[r - 1] / c[r - 64] - 1) * 100,
                    upper=c[r] >= l[r] + (h[r] - l[r]) / 2, rdate=dates[r],
                    strength=it.get('plus', {}).get('strength') if pe == '2026-09-30' else None,
                    revYoY=fv('revenue_yoy_pct') if pe == '2026-09-30' else None, patYoY=fv('pat_yoy_pct') if pe == '2026-09-30' else None,
                    revQoQ=fv('revenue_qoq_pct') if pe == '2026-09-30' else None, patQoQ=fv('pat_qoq_pct') if pe == '2026-09-30' else None)
        # Episodic Pivot entry (Qullamaggie / Stockbee): gap-up result day on big volume, buy the close if it held
        # the upper half of its range, stop under the result-day low
        if gap >= 5 and rvol >= 3 and c[r] > o[r] * 0.99 and base['upper']:
            est = l[r] * 0.99
            if (c[r] - est) / c[r] * 100 <= 12:
                ex = exits(dates, o, h, l, c, r, c[r], est)
                rows.append(dict(base, kind='EP', t=r, entry=c[r], stop=est, risk=(c[r] - est) / c[r] * 100, edate=dates[r], ex=ex,
                                 style='EP'))
        # our PEAD entries (same as seasons.py)
        if react <= 0:
            continue
        rlow, rhigh = l[r], h[r]; stop = rlow * 0.99; entry = None
        for t in range(r, min(len(c), r + 26)):
            if t > r and c[t] < rlow:
                break
            box = max(h[r:min(t, r + 6)]) if t > r else None
            trig = style = None
            if t - r <= 2 and react >= 4 and rvol >= 2 and c[t] >= c[r] * 0.99 and c[t] > rhigh:
                trig, style = rhigh, 'early'
            elif box is not None and c[t] > box:
                trig, style = box, 'breakout'
            elif t > r and c[t] > h[t - 1] and ((e21[t] * 0.995 <= c[t] <= e21[t] * 1.03) or (e10[t] * 0.995 <= c[t] <= e10[t] * 1.03 and t - r >= 3)
                                                or (e21[t-1] * 0.995 <= c[t-1] <= e21[t-1] * 1.03) or (e10[t-1] * 0.995 <= c[t-1] <= e10[t-1] * 1.03 and t - 1 - r >= 3)):
                trig, style = h[t - 1], 'pullback'
            if trig is None or c[t] > trig * 1.03:
                continue
            risk = (c[t] - stop) / c[t] * 100
            if 0 < risk <= 10:
                entry = (t, c[t], style, risk); break
        if not entry:
            continue
        t, e, style, risk = entry
        hi250 = max(h[max(0, t - 249):t + 1]); lo250 = min(l[max(0, t - 249):t + 1])
        s50, s150, s200, s200p = sma(c, t, 50), sma(c, t, 150), sma(c, t, 200), sma(c, t - 20, 200)
        tt = bool(s50 and s150 and s200 and s200p and c[t] > s50 > s150 > s200 and s200 > s200p and c[t] >= 1.3 * lo250 and c[t] >= 0.75 * hi250)
        rows.append(dict(base, kind='PEAD', t=t, entry=e, stop=stop, risk=risk, style=style, edate=dates[t],
                         nearHi=(c[t] / hi250 - 1) * 100, trend=tt if s200 else None, rs=RSP.get(dates[t], {}).get(sym),
                         market=MK.get(dates[t]), ex=exits(dates, o, h, l, c, t, e, stop)))
pickle.dump(rows, open(SD + '/famous_rows.pkl', 'wb'))
print(f"{sum(1 for r in rows if r['kind'] == 'PEAD')} PEAD entries, {sum(1 for r in rows if r['kind'] == 'EP')} EP entries")
