import pickle, numpy as np
from all_setups import adj, score
def st(rows, f, rule):
    out = []
    for per, lo, hi in (('19-23','2019','2024'), ('24-26','2024','2099')):
        r = np.array([adj(x[rule], x['risk']) for x in rows if lo <= x['date'] < hi and f(x) and adj(x[rule], x['risk']) is not None])
        pf = r[r>0].sum()/-r[r<0].sum() if (r<0).any() else float('nan')
        out.append(f"{per}: {r.mean() if len(r) else float('nan'):+.2f}R n={len(r):4d} PF {pf:.2f}")
    return '   '.join(out)
def ok(v): return v is not None and v == v
P = pickle.load(open('pead8_rows.pkl','rb')); Q = pickle.load(open('setups9_rows.pkl','rb'))
H = pickle.load(open('hitday_rows.pkl','rb')); D = pickle.load(open('darvas_rows_A.pkl','rb'))
D2 = [x for x in P if x['kind']=='DAY1' and score(x)>=0]; CUR=[x for x in P if x['kind']=='CUR' and score(x)>=2]
PEG=[x for x in Q if x['kind']=='PEG']; DV4=[x for x in H if x['st2']]
print("== Claim: skip stocks that ran 30-40% into results (run60 = 60-day gain before results) ==")
for nm, rows in (('PEAD day 2', D2), ('PEAD waiting +2', CUR)):
    print(nm)
    print('  all          ', st(rows, lambda x: True, 'owner_run3R'))
    print('  run60 <30%   ', st(rows, lambda x: ok(x['run60']) and x['run60'] < .30, 'owner_run3R'))
    print('  run60 >=30%  ', st(rows, lambda x: ok(x['run60']) and x['run60'] >= .30, 'owner_run3R'))
print("== Claim: breakout volume >= 2x 20-day average ==")
for nm, rows, rule in (('PEAD day 2', D2,'owner_run3R'), ('Earnings gap PEG', PEG,'owner_run3R'), ('Darvas 4% day', DV4,'darvas'), ('Classic Darvas box', [x for x in Q if x['kind']=='DBOX'],'darvas')):
    print(nm)
    print('  volume <2x   ', st(rows, lambda x: ok(x['volx']) and x['volx'] < 2, rule))
    print('  volume >=2x  ', st(rows, lambda x: ok(x['volx']) and x['volx'] >= 2, rule))
print('Darvas pullback (hit-day volume)')
print('  <2x          ', st(D, lambda x: ok(x['hitvol']) and x['hitvol'] < 2, 'darvas'))
print('  >=2x         ', st(D, lambda x: ok(x['hitvol']) and x['hitvol'] >= 2, 'darvas'))
print("== Claim: within 10-15% of 52-week high ==")
for nm, rows, rule in (('PEAD day 2', D2,'owner_run3R'), ('Darvas 4% day', DV4,'darvas')):
    print(nm)
    print('  within 15%   ', st(rows, lambda x: ok(x['nearhi']) and x['nearhi'] >= -.15, rule))
    print('  further      ', st(rows, lambda x: ok(x['nearhi']) and x['nearhi'] < -.15, rule))
