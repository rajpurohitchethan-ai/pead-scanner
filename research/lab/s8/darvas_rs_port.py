"""Darvas RS 90+ in the full account: filter vs priority. 10 seeds, 0.6% cost."""
import pickle, numpy as np
from gemini_tests2 import LIVE, pf3
W = pickle.load(open('darvas_winners.pkl', 'rb'))
rs = {(x['sym'], x['date']): (x['rsp'] or 0) for x in W}
def isdv(x): return x['kind'] in ('DV4', 'DVP')
def rsof(x): return rs.get((x['sym'], x['date']))
VAR = {
 'now': LIVE,
 'Darvas only when RS 90+': [x for x in LIVE if not isdv(x) or (rsof(x) or 0) >= 90],
 'Darvas RS 90+ first (priority, nothing dropped)': [dict(x, score=x['score'] + ((rsof(x) or 0) >= 90) * 0.5) if isdv(x) else x for x in LIVE],
}
if __name__ == '__main__': print('Darvas signals matched to RS:', sum(1 for x in LIVE if isdv(x) and rsof(x) is not None))
for cost in ((0.6, 0.9) if __name__ == "__main__" else ()):
    for k, s in VAR.items():
        R = [pf3(s, cost, seed=i) for i in range(10)]
        print(f"cost {cost}  {k:48s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)
