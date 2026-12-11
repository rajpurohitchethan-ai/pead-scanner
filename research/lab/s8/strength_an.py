import pickle, numpy as np
rows = pickle.load(open('strength_rows.pkl', 'rb'))
print('with industry RS:', sum(r['ind'] is not None for r in rows), 'of', len(rows))
def st(g, k):
    v = np.array([r[k] for r in g if r[k] is not None])
    if len(v) < 15: return f"n={len(v):4d}      ".ljust(26)
    return f"n={len(v):4d} {v.mean():+.2f}R w{100*(v>0).mean():3.0f}%".ljust(26)
P = (('19-23', lambda r: r['date'] < '2024'), ('24-26', lambda r: r['date'] >= '2024'))
F = [('all', lambda r: True),
     ('market up', lambda r: r['mk']),
     ('RS 80+', lambda r: r['rsp'] == r['rsp'] and r['rsp'] >= 80),
     ('RS 90+', lambda r: r['rsp'] == r['rsp'] and r['rsp'] >= 90),
     ('strong sector (ind RS 67+)', lambda r: r['ind'] is not None and r['ind'] >= 67),
     ('RS 90+ & strong sector', lambda r: r['rsp'] == r['rsp'] and r['rsp'] >= 90 and r['ind'] is not None and r['ind'] >= 67),
     ('RS 90+ & sector & mkt up', lambda r: r['rsp'] == r['rsp'] and r['rsp'] >= 90 and r['ind'] is not None and r['ind'] >= 67 and r['mk']),
     ('RS 90+ & vol 1.5x+', lambda r: r['rsp'] == r['rsp'] and r['rsp'] >= 90 and r['vol'] >= 1.5)]
for s in ('A8', 'A12', 'B8', 'B12'):
    print(f"\n=== {s}")
    for ex in ('darvas', 'pead', 'ema20'):
        print(f"  exit {ex}")
        for nm, fn in F:
            g = [r for r in rows if r['setup'] == s and fn(r)]
            print(f"    {nm:28s} " + ' | '.join(f"{p} {st([r for r in g if pf(r)], ex)}" for p, pf in P))
# yearly for best-looking
print()
for s in ('A8', 'B8'):
    g = [r for r in rows if r['setup'] == s and r['rsp'] == r['rsp'] and r['rsp'] >= 90]
    by = {}
    for r in g:
        if r['darvas'] is not None: by.setdefault(r['date'][:4], []).append(r['darvas'])
    print(s, 'RS90 darvas by year', ' '.join(f"{y}:{np.mean(v):+.2f}({len(v)})" for y, v in sorted(by.items())))
