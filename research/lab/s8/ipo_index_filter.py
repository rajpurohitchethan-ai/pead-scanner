"""Owner, 25 Dec (recording 5): "he looks at the parent index, like NIFTY IPO". Test a NIFTY IPO index filter on the
approved new-listing box breakout (box <= 15%, 5% stop, PEAD exit), against the current NIFTY 500 > 50 EMA filter.
Index history: research-index branch (Upstox daily, fetched 25 Dec). Full-market data, 0.6% cost, 10-seed account."""
import sys, gzip, csv, glob, os, numpy as np
from ipo_box2 import boxes2
from ipo_box import with_r, pct
from ipo_lab import LIVE, pf3k, Ssig, stats, F

def load_index(path):
    d, c = [], []
    for r in sorted(csv.reader(gzip.open(path, 'rt'))):
        d.append(f"{r[0][:4]}-{r[0][4:6]}-{r[0][6:8]}"); c.append(float(r[4]))
    return d, np.array(c)

def ema(x, n):
    out = np.empty_like(x); a = 2 / (n + 1); out[0] = x[0]
    for i in range(1, len(x)): out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out

def acct(lab, sg):
    R = [pf3k(sg, 0.6, seed=x) for x in range(10)]
    print(f"  {lab:58s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)

if __name__ == '__main__':
    path = sys.argv[1]
    d, c = load_index(path)
    print(f"NIFTY IPO: {d[0]} -> {d[-1]}, {len(d)} sessions, last {c[-1]:.0f}")
    e10, e20, e50 = ema(c, 10), ema(c, 20), ema(c, 50)
    st = {}
    for i, dt in enumerate(d):
        st[dt] = dict(a20=c[i] > e20[i], a50=c[i] > e50[i], up=e10[i] > e20[i], tr=c[i] > e20[i] > e50[i],
                      drop=bool(i >= 1 and min(c[max(1, i - 2):i + 1] / c[max(0, i - 3):i] - 1) <= -0.025))
    base = boxes2(15, 5, 99, mkt=True)            # current rule (NIFTY 500 > 50 EMA)
    nomk = boxes2(15, 5, 99, mkt=False)           # no market filter at all
    def f(rows, key, want=True): return [x for x in rows if x['date'] in st and st[x['date']][key] == want]
    V = {'current: NIFTY 500 > 50 EMA': base,
         'NIFTY 500 filter + IPO index > 20 EMA': f(base, 'a20'),
         'NIFTY 500 filter + IPO index > 50 EMA': f(base, 'a50'),
         'NIFTY 500 filter + IPO 10 EMA > 20 EMA': f(base, 'up'),
         'NIFTY 500 filter + IPO close > 20 > 50 EMA': f(base, 'tr'),
         'NIFTY 500 filter + no IPO-index 2.5% drop in 3 days': f(base, 'drop', False),
         'IPO index > 20 EMA only (no NIFTY 500 filter)': f(nomk, 'a20'),
         'IPO index > 50 EMA only': f(nomk, 'a50'),
         'IPO 10 EMA > 20 EMA only': f(nomk, 'up'),
         'no market filter at all': nomk}
    print("\n== Per trade (PEAD exit)")
    for k, rows in V.items():
        print(f"  {k:52s} {stats(with_r(rows, 'owner_run3R'))}  avg {pct(rows, 'owner_run3R'):+5.1f}% a trade")
    print("\n== Trades the IPO filter would SKIP (inside the current rule)")
    for key, lab in (('a20', 'IPO index under its 20 EMA'), ('a50', 'IPO index under its 50 EMA')):
        print(f"  {lab:52s} {stats(with_r(f(base, key, False), 'owner_run3R'))}")
    print("\n== Accounts")
    acct('now (live set, no new listings)', LIVE)
    for k, rows in V.items():
        acct(f'+ {k}', LIVE + Ssig(rows, 'owner_run3R', 'IPO'))
