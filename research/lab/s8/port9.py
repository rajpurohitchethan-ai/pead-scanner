import pickle, random, numpy as np
import lab8
L = lab8.build(); F = L['F']
REG = pickle.load(open('regime.pkl', 'rb'))
P8 = pickle.load(open('pead8_rows.pkl', 'rb'))
H = pickle.load(open(lab8.SD + '/s8/hitday_rows.pkl', 'rb'))
A = pickle.load(open(lab8.SD + '/s8/darvas_rows_A.pkl', 'rb'))
N9 = pickle.load(open('setups9_rows.pkl', 'rb'))
near2 = lambda r: r['nearhi'] >= -0.10 and r['react'] >= 2
def pead(kind, fn, rule): return [dict(sym=r['sym'], t=r['t'], date=F[r['sym']]['d'][r['t']], e=r['e'], s=r['s'], rule=rule) for r in P8 if r['kind'] == kind and fn(r)]
def darA(rule):
    out = []
    for r in A:
        f = F[r['sym']]; t = f['d'].index(r['date']); e = f['c'][t]
        out.append(dict(sym=r['sym'], t=t, date=r['date'], e=e, s=e * (1 - r['risk'] / 100), rule=rule))
    return out
def hit(rule): return [dict(sym=r['sym'], t=r['t'], date=r['date'], e=r['e'], s=r['s'], rule=rule) for r in H if r['st2'] and r['risk'] <= 6]
def n9(kind, rule, fn=lambda r: True): return [dict(sym=r['sym'], t=r['t'], date=r['date'], e=r['e'], s=r['s'], rule=rule) for r in N9 if r['kind'] == kind and fn(r)]
NOW = pead('CUR', lambda r: True, 'owner') + darA('darvas')
NEW = pead('DAY1', near2, 'owner_run3R') + hit('darvas') + darA('darvas')
PEG = n9('PEG', 'owner_run3R')
QBO = n9('QBO', 'ema50')
def size(table):
    return lambda d: table.get((REG.get(d) or {}).get('reg'), 1.0)
combos = (
 ('1 NOW: PEAD current + Darvas pullback', NOW, 1.0),
 ('2 NEW set (PEAD day-2 near high, Darvas 4% day + pullback)', NEW, 1.0),
 ('3 NEW + power earnings gap', NEW + PEG, 1.0),
 ('4 NEW + gap + Qullamaggie breakout', NEW + PEG + QBO, 1.0),
 ('5 = 4, risk 1.5% bull / 1% mixed / 0.5% bear', NEW + PEG + QBO, size({'BULL': 1.5, 'MIXED': 1.0, 'BEAR': 0.5})),
 ('6 = 4, risk 1.5% bull / 0.75% mixed / no new trades in bear', NEW + PEG + QBO, size({'BULL': 1.5, 'MIXED': 0.75, 'BEAR': 0})),
 ('7 NOW with regime sizing 1.5 / 0.75 / 0', NOW, size({'BULL': 1.5, 'MIXED': 0.75, 'BEAR': 0})),
)
print("== one account, max 8 open, Jan 2019 - Dec 2026, 0.25% costs; 8 random orders")
for lab, sg, risk in combos:
    cs, ds, rec, tk, b = [], [], [], [], []
    for seed in range(8):
        rnd = random.Random(seed)
        P = lab8.portfolio(L, [dict(x, prio=rnd.random()) for x in sg], 'owner', K=8, cap_frac=0.18, start='2019-01-01', risk_pct=risk)
        cs.append(P['cagr']); ds.append(P['dd']); tk.append(P['taken'])
        rec.append((np.prod([1 + P['yr'].get(y, 0) for y in ('2024', '2025', '2026')]) ** (1 / 2.95) - 1) * 100)
        b.append(P['yr'])
    yrs = sorted(b[0])
    yl = ' '.join(f"{y[2:]}:{np.mean([x.get(y, 0) for x in b]) * 100:+.0f}%" for y in yrs)
    print(f"  {lab:62s} CAGR {np.mean(cs):+5.1f}% [{min(cs):+5.1f}..{max(cs):+5.1f}] dip {np.mean(ds):3.0f}% [{max(ds):3.0f}] 2024-26 {np.mean(rec):+5.1f}%/yr trades {np.mean(tk):.0f} | {yl}", flush=True)
