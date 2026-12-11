"""Owner, 7 Dec (Minervini posts): 'when breakouts are working ... good; when positions get stopped ... cash; never get
bold when running cold'. Test a 'setups working' meter built only from our own signals: on each day, of the signals
entered 5-25 sessions ago, the share still above their entry (and never closed under the stop)."""
import pickle, math, numpy as np
from collections import defaultdict
exec(open('port10e.py').read().split("if __name__ == '__main__':")[0])
pos = lambda xs, m=0: [x for x in xs if x['kind'] not in ('CUR', 'D2', 'D0', 'PEG') or x['score'] >= m]
curr = {(r['sym'], r['t']): r['r'] for r in P8 if r['kind'] == 'CUR'}
C2 = [dict(x, score=-9, hands=hands(x['sym'], curr[(x['sym'], x['t'])], x['t'])[0]) for x in CUR if x['score'] >= 2]
LIVE = pos(D2 + PEG + DV4 + DVP) + [x for x in C2 if x['hands'] != 'WEAK']
CI = {d: i for i, d in enumerate(CAL)}
# outcome R of every signal with its own exit rule
for sg in LIVE:
    z = lab8.exit_sim(F[sg['sym']], sg['t'], sg['e'], sg['s'], sg['rule']); sg['R'] = z[0] if z else None
LIVE = [x for x in LIVE if x['R'] is not None and x['date'] in CI]
by_day = defaultdict(list)
for sg in LIVE: by_day[CI[sg['date']]].append(sg)
def working(i, lo=5, hi=25):
    """share of signals entered lo..hi sessions before day i that are above entry at day i-1 and never closed under the stop"""
    n = up = 0
    for j in range(max(0, i - hi), i - lo + 1):
        for sg in by_day.get(j, []):
            f = F[sg['sym']]; d = CAL[i - 1]
            k = f['d'].index(d) if d in f['d'][sg['t']:sg['t'] + 40] else None
            if k is None: continue
            cl = f['c'][sg['t']:k + 1]
            n += 1; up += (cl.min() >= sg['s']) and (f['c'][k] > sg['e'])
    return (up / n, n) if n >= 8 else (None, n)
W = {}
for i in range(30, len(CAL)):
    if CAL[i] >= '2019-03-01': W[CAL[i]] = working(i)
for sg in LIVE: sg['work'] = W.get(sg['date'], (None, 0))[0]
pickle.dump({d: w for d, w in W.items()}, open('working.pkl', 'wb'))
def yr(x): return int(x['date'][:4])
def line(lab, g):
    if not g: return f"{lab:30s} n=0"
    v = np.array([x['R'] for x in g]); by = defaultdict(list)
    for x in g: by[yr(x)].append(x['R'])
    return f"{lab:30s} n={len(v):5d} avg {v.mean():+.2f}R won {100*(v>0).mean():3.0f}% | " + ' '.join(f"{y%100}:{np.mean(by[y]):+.2f}" for y in sorted(by))
g = [x for x in LIVE if x['work'] is not None]
print(f"signals with a meter reading: {len(g)} of {len(LIVE)}")
for per, cond in (('ALL', lambda x: True), ('2019-23', lambda x: yr(x) <= 2023), ('2024-26', lambda x: yr(x) >= 2024)):
    print(f"== {per}")
    for lab, a, b in (('cold: under 35% working', 0, .35), ('35-50%', .35, .5), ('50-65%', .5, .65), ('hot: 65%+', .65, 1.01)):
        print(line(lab, [x for x in g if cond(x) and a <= x['work'] < b]))
# by regime too: does it add to the gauge?
REGL = lambda x: (REG.get(x['date']) or {}).get('reg')
print("== inside the market gauge (all years)")
for rg in ('BULL', 'MIXED'):
    for lab, a, b in (('cold <35%', 0, .35), ('35-65%', .35, .65), ('hot 65%+', .65, 1.01)):
        print(line(f"{rg} {lab}", [x for x in g if REGL(x) == rg and a <= x['work'] < b]))
