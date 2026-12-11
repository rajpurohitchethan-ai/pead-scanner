import pickle, random, numpy as np
import lab8
L = lab8.build()
rows = pickle.load(open('pead8_rows.pkl', 'rb'))
near = lambda r: r['nearhi'] >= -0.10
sets = (('PEAD now (current entries, no filter)', 'CUR', lambda r: True),
        ('current entries, within 10% of 52w high', 'CUR', near),
        ('day-2 close, near high, reaction 2%+', 'DAY1', lambda r: near(r) and r['react'] >= 2),
        ('reaction-day close, near high, reaction 2%+', 'DAY0', lambda r: near(r) and r['react'] >= 2))
res = {}
for lab, kind, fn in sets:
    sg = [dict(sym=r['sym'], t=r['t'], date=L['F'][r['sym']]['d'][r['t']], e=r['e'], s=r['s']) for r in rows if r['kind'] == kind and fn(r)]
    for rule in ('owner', 'owner_run3R', 'owner_slow'):
        cs, ds, rec = [], [], []
        for seed in range(8):
            rnd = random.Random(seed)
            P = lab8.portfolio(L, [dict(x, prio=rnd.random()) for x in sg], rule, K=5, cap_frac=0.25, start='2019-01-01')
            cs.append(P['cagr']); ds.append(P['dd'])
            rec.append((np.prod([1 + P['yr'].get(y, 0) for y in ('2024', '2025', '2026')]) ** (1 / 2.95) - 1) * 100)
        res[(lab, rule)] = (cs, ds, rec)
        print(f"  {lab:46s} {rule:12s} signals {len(sg):5d} CAGR {np.mean(cs):+5.1f}% [{min(cs):+5.1f}..{max(cs):+5.1f}]  dip {np.mean(ds):3.0f}% [{max(ds):3.0f}]  2024-26 {np.mean(rec):+5.1f}%/yr", flush=True)
pickle.dump(res, open('pead_port.pkl', 'wb'))
