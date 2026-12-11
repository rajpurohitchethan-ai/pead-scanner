import pickle, numpy as np, math
from collections import defaultdict
rows = pickle.load(open('pead8_rows.pkl', 'rb'))
K = 'owner_run3R'
def yr(r): return int(str(r['date'])[:4])
def ok(x): return x is not None and not (isinstance(x, float) and math.isnan(x))
def score(r):
    s = 0
    s += r['nearhi'] >= -0.10
    s -= r['nearhi'] < -0.25
    s += bool(r['st2'])
    if ok(r['rsp']): s += r['rsp'] >= 80; s -= r['rsp'] < 50
    s -= r['run60'] < 0
    if ok(r['ind']): s -= r['ind'] < 33
    return int(s)
def line(lab, g):
    v = np.array([r[K] for r in g]) if g else np.array([0.0])
    by = defaultdict(list)
    for r in g: by[yr(r)].append(r[K])
    ys = ' '.join(f"{y % 100}:{np.mean(by[y]):+.2f}" for y in sorted(by) if y >= 2019)
    return f"{lab:14s} n={len(g):5d} avg {v.mean():+.2f}R won {100*(v>0).mean():3.0f}% med {np.median(v):+.2f} | {ys}"
for kind in ('CUR', 'DAY1', 'DAY0'):
    g = [r for r in rows if r['kind'] == kind and r.get(K) is not None and yr(r) >= 2019]
    print(f"\n#### {kind}")
    for s in sorted({score(r) for r in g}):
        print(line(f"score {s:+d}", [r for r in g if score(r) == s]))
    for lab, cond in (('score >= 2', lambda r: score(r) >= 2), ('score 0..1', lambda r: 0 <= score(r) <= 1), ('score < 0', lambda r: score(r) < 0)):
        tr = [r for r in g if cond(r) and yr(r) <= 2023]; te = [r for r in g if cond(r) and yr(r) >= 2024]
        print(line(lab + ' train', tr)); print(line(lab + ' TEST', te))
