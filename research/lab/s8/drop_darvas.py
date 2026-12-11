"""Gemini, 9 Dec: drop the Darvas setups? Full one-account sim, live rules, 10 seeds, at 0.6% and 0.9% cost."""
import numpy as np
from gemini_tests2 import *   # LIVE, pf3, reg, D2, PEG, DV4, DVP, W, pos
def isdv(x): return x['kind'] in ('DV4', 'DVP')
VAR = {
 'now (PEAD + PEG + both Darvas)': LIVE,
 'drop Darvas 4% day': [x for x in LIVE if x['kind'] != 'DV4'],
 'drop Darvas pullback': [x for x in LIVE if x['kind'] != 'DVP'],
 'drop both Darvas (PEAD + PEG only)': [x for x in LIVE if not isdv(x)],
 'Darvas only in a Bull market': [x for x in LIVE if not isdv(x) or reg(x['date']) == 'BULL'],
}
for cost in (0.6, 0.9):
    print(f"== cost {cost}% round trip", flush=True)
    for k, sigs in VAR.items():
        R = [pf3(sigs, cost, seed=s) for s in range(10)]
        print(f"  {k:38s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}% (max {max(r['dd'] for r in R):3.0f}%)  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)
