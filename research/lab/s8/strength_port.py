import numpy as np
from gemini_tests2 import *
import pickle
rows = pickle.load(open('strength_rows.pkl', 'rb'))
print('DVP sample', {k: DVP[0][k] for k in ('kind', 'score', 'rule')}, 'n', len(DVP))
def sig(r):
    f = F[r['sym']]; t = f['d'].index(r['date']); e = f['c'][t]
    return dict(sym=r['sym'], date=r['date'], t=t, e=e, s=e * (1 - r['risk'] / 100), kind='TB', score=DVP[0]['score'], rule='owner_run3R')
ok = lambda r, rs=90: r['rsp'] == r['rsp'] and r['rsp'] >= rs and r['ind'] is not None and r['ind'] >= 67 and r['mk']
TB = [sig(r) for r in rows if r['setup'] == 'A8' and ok(r)]
TB12 = [sig(r) for r in rows if r['setup'] == 'A12' and ok(r)]
TBB = [sig(r) for r in rows if r['setup'] == 'B8' and ok(r)]
VAR = {'now': LIVE, '+ tight 52wk breakout (A8, RS90, sector, mkt)': LIVE + TB,
       '+ same, 12% base': LIVE + TB12, '+ breakout-pause (B8, RS90, sector, mkt)': LIVE + TBB}
for k, s in VAR.items():
    R = [pf3(s, 0.6, seed=x) for x in range(10)]
    print(f"  {k:46s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)
