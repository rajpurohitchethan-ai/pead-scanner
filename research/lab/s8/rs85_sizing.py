"""Owner, 9 Dec 4 pm: 10 EMA reversal at RS 85+: (1) when to buy, (2) 30% of capital a stock for short swings."""
import pickle, numpy as np, lab8
from darvas_rs_port import LIVE, isdv, rsof
from swing_only import pf
F = lab8.build()['F']; COST = 0.6
# (1) entry timing on the Darvas pullback (10 EMA reversal) signals, RS 85+
A = pickle.load(open('darvas_rows_A.pkl', 'rb'))
def R_of(f, t, e, s):
    p, _ = lab8.exit_path(f, t, e, s, 'darvas')
    return None if not p else sum(fr * (px - e) for _, fr, px in p) / (e - s) - COST / 100 * e / (e - s)
res = {k: {'a': [], 'b': []} for k in ('close (3:15-3:25)', 'next morning open', 'next day above the reversal high')}
for x in A:
    if (x['rsp'] or 0) < 85: continue
    f = F.get(x['sym'])
    if not f: continue
    try: t = list(f['d']).index(x['date'])
    except ValueError: continue
    if t + 2 >= len(f['c']): continue
    e0 = x['price']; s = e0 * (1 - x['risk'] / 100); per = 'a' if x['date'] < '2024' else 'b'
    r = R_of(f, t, e0, s)
    if r is not None: res['close (3:15-3:25)'][per].append(r)
    o1 = f['o'][t + 1]
    if o1 > s: r = R_of(f, t + 1, o1, s); res['next morning open'][per].append(r) if r is not None else None
    hi = f['h'][t]
    if f['h'][t + 1] > hi:
        e2 = max(o1, hi * 1.001)
        if e2 > s: r = R_of(f, t + 1, e2, s); res['next day above the reversal high'][per].append(r) if r is not None else None
print("(1) 10 EMA reversal (Darvas pullback), RS 85+: R per trade after 0.6% cost")
for k, v in res.items():
    f_ = lambda l: f"n={len(l):3d} {np.mean(l):+.2f}R win {100 * np.mean(np.array(l) > 0):3.0f}%" if l else '-'
    print(f"  {k:34s} 2019-23 {f_(v['a'])} | 2024-26 {f_(v['b'])}")
# (2) sizing in one account
DV85 = [x for x in LIVE if isdv(x) and (rsof(x) or 0) >= 85]
SYS85 = [x for x in LIVE if not isdv(x) or (rsof(x) or 0) >= 85]
V = [('Darvas RS 85+ only, normal size (1.5% risk, max 18%/stock)', DV85, {}),
     ('Darvas RS 85+ only, 30% a stock (max 3)', DV85, dict(K_bull=3, K_other=3, mult=20, cap=0.30)),
     ('Darvas RS 85+ only, 20% a stock (max 5)', DV85, dict(K_bull=5, K_other=4, mult=20, cap=0.20)),
     ('Whole system (Darvas RS 85+), normal size', SYS85, {}),
     ('Whole system (Darvas RS 85+), 30% a stock (max 3)', SYS85, dict(K_bull=3, K_other=3, mult=20, cap=0.30))]
print("\n(2) one account, 2019-26, 0.6% cost, 10 runs")
for lab, sg, kw in V:
    R = [pf(sg, seed=i, **kw) for i in range(10)]
    print(f"  {lab:58s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}% (max {max(r['dd'] for r in R):3.0f})  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr  worst year {min(min(r['yr'].values()) for r in R) * 100:+4.0f}%", flush=True)
