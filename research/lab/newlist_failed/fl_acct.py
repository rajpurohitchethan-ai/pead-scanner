"""Account check (10 seeds, 0.6% cost, market sizing) for the failed-breakout study: live set + the approved new-listing rule, then variants."""
import sys, multiprocessing as mp, numpy as np
from rec_ideas import *
sys.path.insert(0, '/home/user/lab/s'); import study as ST
FL = {k: f for k, f in ST.F.items()}
for s, f in FL.items(): F['NL_'+s] = dict(f, atr=f['c'])          # atr is not used by the PEAD exit
ev = ST.events(); base = [x for x in ev if x['liq'] and x['mk']]
ok = lambda x: x['ip'] is not False
def sg(x, t, e): return dict(sym='NL_'+x['sym'], date=FL[x['sym']]['d'][t], t=t, e=e, s=e*.95, kind='IPO', score=0, rule='owner_run3R')
FA = [x for x in base if x['box'] == 'FAIL' and x['first']]; HE = [x for x in base if x['box'] == 'HELD' and x['first']]
def nxt(x):
    f = FL[x['sym']]; u = x['t']+1
    return sg(x, u, max(f['o'][u], x['hi'])) if f['h'][u] > x['hi'] and f['o'][u] <= x['hi']*1.03 and u+1 < len(f['c']) else None
def sets(g):
    fa = [x for x in FA if g(x)]; he = [x for x in HE if g(x)]
    rule = [sg(x, x['t'], x['buyx']) for x in fa+he]; sec = [z for z in map(nxt, fa) if z]
    near = [z for z in map(nxt, [x for x in fa if x['c'] >= x['bh']*.98]) if z]
    return {'live set': [], '+ rule (buy at the cross)': rule, "+ rule, and failed day's high again": rule+[dict(z, key=z['sym']+'#2') for z in sec],
            '+ only the failed-high buys': sec, '+ only failed-high, closed within 2% of the box': near,
            '+ buy at the close, only if still over the box': [sg(x, x['t'], x['c']) for x in he],
            '+ that, and the failed-high buys': [sg(x, x['t'], x['c']) for x in he]+sec}
def run(a):
    k, sig, s = a; r = pf3k(LIVE+sig, .6, seed=s); return k, r['cagr'], r['dd'], r['rec']
if __name__ == '__main__':
    jobs = [((n, k), sig, s) for n, g in (('NIFTY 500 filter only', lambda x: True), ('both filters (live)', ok)) for k, sig in sets(g).items() for s in range(10)]
    N = {j[0]: len(j[1]) for j in jobs}
    with mp.Pool(4) as p: R = p.map(run, jobs, chunksize=2)
    for k in N:
        q = np.array([r[1:] for r in R if r[0] == k]); print(f"  {k[0]:22s} {k[1]:50s} n={N[k]:4d}  {q[:,0].mean():5.1f}% a year [{q[:,0].min():.1f}..{q[:,0].max():.1f}]  worst fall {q[:,1].mean():3.0f}%  2024-26 {q[:,2].mean():5.1f}%", flush=True)
