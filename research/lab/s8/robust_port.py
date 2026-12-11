"""How much of the portfolio result is luck in which signals got taken: random priority, 8 seeds."""
import pickle, random, numpy as np
import lab8
L = lab8.build(); F = L['F']
rows = pickle.load(open(lab8.SD + '/s8/hitday_rows.pkl', 'rb'))
A = pickle.load(open(lab8.SD + '/s8/darvas_rows_A.pkl', 'rb'))
B = pickle.load(open(lab8.SD + '/s8/darvas_rows_B.pkl', 'rb'))
def dv(rs):
    out = []
    for r in rs:
        f = F[r['sym']]; t = f['d'].index(r['date']); e = f['c'][t]
        out.append(dict(sym=r['sym'], t=t, date=r['date'], e=e, s=e * (1 - r['risk'] / 100), rsp=r['rsp']))
    return out
H = [dict(sym=r['sym'], t=r['t'], date=r['date'], e=r['e'], s=r['s'], rsp=r['rsp']) for r in rows if r['st2'] and r['risk'] <= 6]
H2 = [dict(sym=r['sym'], t=r['t'], date=r['date'], e=r['e'], s=r['s'], rsp=r['rsp']) for r in rows if r['st2']]
sets = (('Darvas now (A)', dv(A)), ('Darvas without red-day rule (B)', dv(B)), ('4% day close, Stage 2', H2), ('4% day close, Stage 2, risk<=6%', H))
for K, cap in ((5, 0.25),):
    print(f"== max {K} open, random order among same-day signals, 8 runs: CAGR mean [min..max], worst dip mean [max], 2024-26 mean")
    for lab, sg in sets:
        for rule in ('darvas', 'owner', 'owner_run3R', 'owner_slow', 'ema50'):
            cs, ds, rec = [], [], []
            for seed in range(8):
                rnd = random.Random(seed)
                s2 = [dict(x, prio=rnd.random()) for x in sg]
                P = lab8.portfolio(L, s2, rule, K=K, cap_frac=cap)
                cs.append(P['cagr']); ds.append(P['dd'])
                rec.append((np.prod([1 + P['yr'].get(y, 0) for y in ('2024', '2025', '2026')]) ** (1 / 2.95) - 1) * 100)
            print(f"  {lab:34s} {rule:12s} CAGR {np.mean(cs):+5.1f}% [{min(cs):+5.1f}..{max(cs):+5.1f}]  dip {np.mean(ds):3.0f}% [{max(ds):3.0f}]  2024-26 {np.mean(rec):+5.1f}%/yr")
