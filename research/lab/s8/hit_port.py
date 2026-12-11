import pickle, numpy as np
import lab8
L = lab8.build(); F = L['F']
rows = pickle.load(open(lab8.SD + '/s8/hitday_rows.pkl', 'rb'))
def sigs(rs): return [dict(sym=r['sym'], t=r['t'], date=r['date'], e=r['e'], s=r['s'], prio=(r['rsp'] if r['rsp'] == r['rsp'] else 0)) for r in rs]
A = pickle.load(open(lab8.SD + '/s8/darvas_rows_A.pkl', 'rb'))
sA = []
for r in A:
    f = F[r['sym']]; t = f['d'].index(r['date']); e = f['c'][t]
    sA.append(dict(sym=r['sym'], t=t, date=r['date'], e=e, s=e * (1 - r['risk'] / 100), prio=r['rsp'] if r['rsp'] == r['rsp'] and r['rsp'] is not None else 0))
st2 = sigs([r for r in rows if r['st2']]); st2r6 = sigs([r for r in rows if r['st2'] and r['risk'] <= 6])
for K, cap in ((5, 0.25), (10, 0.15)):
    print(f"\n== max {K} open, 1% risk per trade, Jul 2018 - Dec 2026, 0.25% costs")
    for lab, sg in (('Darvas now (10 EMA pullback)', sA), ('buy the 4% day close, Stage 2', st2), ('4% day, Stage 2, risk <= 6%', st2r6)):
        for rule in ('darvas', 'owner', 'owner_run3R', 'owner_slow', 'ema50'):
            print(lab8.pline(f'{lab} | exit {rule}', lab8.portfolio(L, sg, rule, K=K, cap_frac=cap), width=58))
