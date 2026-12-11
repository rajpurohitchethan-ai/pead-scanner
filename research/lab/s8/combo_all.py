import pickle, random, numpy as np
import lab8
L = lab8.build(); F = L['F']
P8 = pickle.load(open('pead8_rows.pkl', 'rb'))
H = pickle.load(open(lab8.SD + '/s8/hitday_rows.pkl', 'rb'))
A = pickle.load(open(lab8.SD + '/s8/darvas_rows_A.pkl', 'rb'))
def pead(kind, fn, rule): return [dict(sym=r['sym'], t=r['t'], date=F[r['sym']]['d'][r['t']], e=r['e'], s=r['s'], rule=rule) for r in P8 if r['kind'] == kind and fn(r)]
def darA(rule):
    out = []
    for r in A:
        f = F[r['sym']]; t = f['d'].index(r['date']); e = f['c'][t]
        out.append(dict(sym=r['sym'], t=t, date=r['date'], e=e, s=e * (1 - r['risk'] / 100), rule=rule))
    return out
def hit(rule): return [dict(sym=r['sym'], t=r['t'], date=r['date'], e=r['e'], s=r['s'], rule=rule) for r in H if r['st2'] and r['risk'] <= 6]
near2 = lambda r: r['nearhi'] >= -0.10 and r['react'] >= 2
combos = (
 ('NOW: PEAD current + Darvas pullback, current exits', pead('CUR', lambda r: True, 'owner') + darA('darvas')),
 ('PEAD near-high filter + Darvas pullback, current exits', pead('CUR', lambda r: r['nearhi'] >= -0.10, 'owner') + darA('darvas')),
 ('NEW: PEAD result-day close (near high, +2%) + Darvas 4% day + pullback; exits run3R', pead('DAY0', near2, 'owner_run3R') + hit('owner_run3R') + darA('owner_run3R')),
 ('NEW, Darvas keeps its own exit', pead('DAY0', near2, 'owner_run3R') + hit('darvas') + darA('darvas')),
 ('NEW with PEAD day-2 close instead', pead('DAY1', near2, 'owner_run3R') + hit('darvas') + darA('darvas')),
)
for K, cap in ((8, 0.18),):
    print(f"== one account, max {K} open, 1% risk per trade, Jan 2019 - Dec 2026, 0.25% costs; 8 random orders")
    for lab, sg in combos:
        cs, ds, rec, tk = [], [], [], []
        for seed in range(8):
            rnd = random.Random(seed)
            P = lab8.portfolio(L, [dict(x, prio=rnd.random()) for x in sg], 'owner', K=K, cap_frac=cap, start='2019-01-01')
            cs.append(P['cagr']); ds.append(P['dd']); tk.append(P['taken'])
            rec.append((np.prod([1 + P['yr'].get(y, 0) for y in ('2024', '2025', '2026')]) ** (1 / 2.95) - 1) * 100)
        print(f"  {lab:80s} CAGR {np.mean(cs):+5.1f}% [{min(cs):+5.1f}..{max(cs):+5.1f}]  dip {np.mean(ds):3.0f}% [{max(ds):3.0f}]  2024-26 {np.mean(rec):+5.1f}%/yr  trades {np.mean(tk):.0f}", flush=True)
