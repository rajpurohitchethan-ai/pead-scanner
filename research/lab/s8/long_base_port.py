import sys, os, pickle, numpy as np
S8 = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad/s8'
sys.path.insert(0, S8); os.chdir(S8)
from gemini_tests2 import *
rows = pickle.load(open('/home/claude/lab_tests/long_base.pkl', 'rb'))
sc = DVP[0]['score'] if DVP else 0
def S(g, rule): return [dict(sym=x['sym'], date=x['date'], t=x['t'], e=x['e'], s=x['s'], kind='LB', score=sc, rule=rule) for x in g]
rs80 = [x for x in rows if x['rsp'] == x['rsp'] and x['rsp'] >= 80]
V = {'now': LIVE, '+ long base, all, 20 EMA exit': LIVE + S(rows, 'ema20'), '+ long base, all, PEAD exit': LIVE + S(rows, 'owner_run3R'),
     '+ long base, RS 80+, 20 EMA exit': LIVE + S(rs80, 'ema20'), '+ long base, RS 80+, PEAD exit': LIVE + S(rs80, 'owner_run3R')}
for k, sg in V.items():
    R = [pf3(sg, 0.6, seed=x) for x in range(10)]
    print(f"  {k:36s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)
