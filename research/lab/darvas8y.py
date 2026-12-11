"""Darvas v2 (pead_plus.darvas_backtest_v2: 4% screen hit within 8 sessions, Stage 2, close >= 20 EMA, within 15% of the
52-week high, NIFTY 500 above its 50 EMA; buy candle at the 10 EMA; half at +2R; 10 EMA trail after +0.5R; 0.25% costs)
on 8 years of daily data. Variant B: the screen without rule 5 ("the day before must be red")."""
import sys
from collections import defaultdict
import numpy as np
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp
import daily8

S, _ = daily8.load()
IX = S.pop('NIFTY500'); S.pop('NIFTY50', None)
MK = pp.market_ok_by_date(IX[0], list(IX[1][:, 3]))
orig = pp.darvas_hit
def no_red(o, h, l, c, v, i):
    if i < 20 or None in (o[i], h[i], l[i], c[i], v[i], c[i - 1], o[i - 1], v[i - 1]):
        return False
    hi20 = max(h[i - 20:i]); sma50 = sum(c[i - 49:i + 1]) / 50 if i >= 49 else None
    return (c[i] >= c[i - 1] * 1.04 and v[i] > v[i - 1] and v[i] > 100000 and c[i] >= h[i] - (h[i] - l[i]) * 0.25
            and c[i] >= hi20 and sma50 is not None and c[i] > sma50)
res = {}
for lab, hit in (('A current rules', orig), ('B without "red day before"', no_red)):
    pp.darvas_hit = hit
    tr = []
    for sym, (d, a) in S.items():
        o, h, l, c, v = (list(a[:, j]) for j in range(5))
        tr += [dict(t, sym=sym) for t in pp.darvas_backtest_v2(sym, d, o, h, l, c, v, MK)]
    res[lab] = tr
pp.darvas_hit = orig
import pickle; pickle.dump(res, open('darvas8y.pkl', 'wb'))
for lab, tr in res.items():
    cl = [t for t in tr if not t.get('open')]
    x = np.array([t['r'] for t in cl]); w, lo = x[x > 0], x[x <= 0]
    eq = np.cumsum([t['r'] for t in sorted(cl, key=lambda t: t['exitDate'])]); dd = (np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]).max()
    print(f"\n== Darvas v2, {lab}: {len(x)} closed trades 2019-2026, won {np.mean(x > 0)*100:.0f}%, avg {x.mean():+.2f}R, total {x.sum():+.0f}R, "
          f"profit factor {w.sum()/-lo.sum():.2f}, worst dip {dd:.0f}R, avg hold {np.mean([t['sessions'] for t in cl]):.0f} sessions")
    by = defaultdict(list)
    for t in cl: by[t['entryDate'][:4]].append(t['r'])
    for y, v in sorted(by.items()):
        v = np.array(v); print(f"   {y}: {len(v):4d} trades  won {np.mean(v > 0)*100:3.0f}%  avg {v.mean():+.2f}R  total {v.sum():+6.1f}R")
