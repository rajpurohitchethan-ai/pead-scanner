import numpy as np, pickle
from gemini_tests2 import *
SIG = pickle.load(open('atr_stop.pkl', 'rb'))
base = [x for x in LIVE if x['kind'] != 'DVP']
print('DVP in live set', sum(x['kind'] == 'DVP' for x in LIVE))
# volatility classes on the current stop
g = SIG['now: low/20 EMA, cap 5%']
q = np.quantile([x['atrp'] for x in g if x['date'] < '2024'], (1/3, 2/3))
for lo, hi, nm in ((0, q[0], 'calm'), (q[0], q[1], 'middle'), (q[1], 99, 'volatile')):
    for per, f_ in (('19-23', lambda x: x['date'] < '2024'), ('24-26', lambda x: x['date'] >= '2024')):
        R = [x['R'] for x in g if lo <= x['atrp'] < hi and f_(x)]
        print(f"  ATR% {nm:8s} [{lo:.1f}-{hi:.1f}] {per} n={len(R)} {np.mean(R):+.2f}R")
for k, sg in SIG.items():
    S = [dict(sym=x['sym'], t=x['t'], date=x['date'], e=x['e'], s=x['s'], rule='darvas', kind='DVP', score=0, rf=1.0) for x in sg]
    R = [pf3(base + S, 0.6, seed=s) for s in range(10)]
    print(f"  {k:40s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)
