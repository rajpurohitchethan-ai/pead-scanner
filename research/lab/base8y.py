"""RATNAVEER question on 8 years of daily data (2018-2026), as an out-of-sample check of the 4-season result.
No result dates exist that far back, so a 'news day' stands in for the result day: close +4% or more on 2x+ the 50-day
volume (results days are the commonest such days). Liquid only (20-day turnover >= Rs 5 Cr, price >= 20).
One event per stock per 60 sessions.
  NOW   : buy that day's close, stop 1% under that day's low, only when the risk is <= 10% (our early entry)
  BASE  : events where that risk was > 10% (blocked, the RATNAVEER case): first tight base in the next 40 sessions,
          never closing under the news-day low; buy-stop at the base high (fill at max(open, trigger), not more than 5%
          over it), stop 1% under the base low, risk <= 10%. Also the close-confirmed version (close over the base high,
          at most 7% over it).
Exit: the owner's rule (pead_plus.simulate_exit_rule) on a window of 60 sessions before to 160 after the entry,
open trades marked at the window end. Costs 0.25% of the entry, in R."""
import sys
from collections import defaultdict
import numpy as np
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp
import daily8

COST = 0.25
S, _ = daily8.load()
IX = S.pop('NIFTY500'); S.pop('NIFTY50', None)
MK = pp.market_ok_by_date(IX[0], list(IX[1][:, 3]))


def exit_r(d, c, t, e, stop):
    a, b = max(0, t - 60), min(len(c), t + 161)
    sim = pp.simulate_exit_rule(list(d[a:b]), list(c[a:b]), d[t], e, stop)
    return None if not sim else sim['r'] - COST / 100 * e / (e - stop)


def base(d, o, h, l, c, v, r, L, depth, mode):
    rlow = l[r]
    for t in range(r + L + 1, min(len(c), r + 41)):
        if c[r + 1:t].min() < rlow:
            return None
        bh, bl = h[t - L:t].max(), l[t - L:t].min()
        if (bh - bl) / bh > depth:
            continue
        if mode == 'stop':
            if h[t] <= bh:
                continue
            e = max(o[t], bh * 1.001)
            if e > bh * 1.05:
                return None
        else:
            if not (bh < c[t] <= bh * 1.07):
                continue
            e = c[t]
        stop = bl * 0.99
        risk = (e - stop) / e * 100
        return (t, e, stop) if 0 < risk <= 10 else None
    return None


rows = []
for sym, (dl, a) in S.items():
    d = np.array(dl); o, h, l, c, v = (a[:, j] for j in range(5))
    last = -999
    for r in range(60, len(c) - 5):
        if r - last < 60 or c[r - 1] <= 0 or c[r] < 20:
            continue
        if c[r] / c[r - 1] < 1.04 or v[r] < 2 * v[r - 50:r].mean():
            continue
        if (c[r - 19:r + 1] * v[r - 19:r + 1]).mean() / 1e7 < 5:
            continue
        last = r
        yr, mk = dl[r][:4], MK.get(dl[r], False)
        stop = l[r] * 0.99; risk = (c[r] - stop) / c[r] * 100
        if 0 < risk <= 10:
            x = exit_r(dl, c, r, c[r], stop)
            if x is not None:
                rows.append(dict(kind='NOW', yr=yr, mk=mk, r=x, sym=sym))
        elif risk > 10:
            rows.append(dict(kind='BLOCKED', yr=yr, mk=mk, r=None, sym=sym))
            for lab, L, dep, mode in (('BASE stop 5d/8%', 5, 0.08, 'stop'), ('BASE stop 10d/12%', 10, 0.12, 'stop'),
                                      ('BASE close 5d/8%', 5, 0.08, 'close'), ('BASE close 10d/12%', 10, 0.12, 'close')):
                b = base(d, o, h, l, c, v, r, L, dep, mode)
                if b:
                    x = exit_r(dl, c, b[0], b[1], b[2])
                    if x is not None:
                        rows.append(dict(kind=lab, yr=dl[b[0]][:4], mk=MK.get(dl[b[0]], False), r=x, sym=sym))


def st(g, lab):
    if not g:
        print(f"  {lab:44s} n=0"); return
    x = np.array([q['r'] for q in g]); w, lo = x[x > 0], x[x <= 0]
    by = defaultdict(list)
    for q in g:
        by[q['yr']].append(q['r'])
    pf = w.sum() / -lo.sum() if lo.sum() < 0 else float('nan')
    print(f"  {lab:44s} n={len(x):5d} won {np.mean(x > 0) * 100:3.0f}% avg {x.mean():+.2f}R PF {pf:.2f} | "
          + ' '.join(f"{y[2:]}:{np.mean(z):+.2f}" for y, z in sorted(by.items())))


print(f"news days (+4% on 2x volume): NOW-entries {sum(q['kind'] == 'NOW' for q in rows)}, "
      f"blocked (risk > 10%) {sum(q['kind'] == 'BLOCKED' for q in rows)}")
for k in ('NOW', 'BASE stop 5d/8%', 'BASE stop 10d/12%', 'BASE close 5d/8%', 'BASE close 10d/12%'):
    g = [q for q in rows if q['kind'] == k]
    st(g, k)
    st([q for q in g if q['mk']], k + ' + market filter')
import pickle; pickle.dump(rows, open(daily8.SD + '/base8y_rows.pkl', 'wb'))
