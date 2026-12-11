import pickle, random, numpy as np
import lab8
L = lab8.build(); F = L['F']
rows = pickle.load(open(lab8.SD + '/s8/hitday_rows.pkl', 'rb'))
A = pickle.load(open(lab8.SD + '/s8/darvas_rows_A.pkl', 'rb'))
def dv(rs):
    out = []
    for r in rs:
        f = F[r['sym']]; t = f['d'].index(r['date']); e = f['c'][t]
        out.append(dict(sym=r['sym'], t=t, date=r['date'], e=e, s=e * (1 - r['risk'] / 100)))
    return out
H = [dict(sym=r['sym'], t=r['t'], date=r['date'], e=r['e'], s=r['s']) for r in rows if r['st2'] and r['risk'] <= 6]
HG = [dict(sym=r['sym'], t=r['t'], date=r['date'], e=r['e'], s=r['s']) for r in rows if r['st2'] and r['risk'] <= 6 and r['gap'] >= 0.01]
for lab, sg in (('4% day + 10 EMA pullback (both)', H + dv(A)), ('4% day, opening gap 1%+', HG)):
    for K in (5, 8):
        for rule in ('darvas', 'owner_run3R', 'owner_slow'):
            cs, ds, rec = [], [], []
            for seed in range(8):
                rnd = random.Random(seed)
                P = lab8.portfolio(L, [dict(x, prio=rnd.random()) for x in sg], rule, K=K, cap_frac=0.25 if K == 5 else 0.18)
                cs.append(P['cagr']); ds.append(P['dd'])
                rec.append((np.prod([1 + P['yr'].get(y, 0) for y in ('2024', '2025', '2026')]) ** (1 / 2.95) - 1) * 100)
            print(f"  {lab:32s} max {K} {rule:12s} CAGR {np.mean(cs):+5.1f}% [{min(cs):+5.1f}..{max(cs):+5.1f}]  dip {np.mean(ds):3.0f}% [{max(ds):3.0f}]  2024-26 {np.mean(rec):+5.1f}%/yr")
