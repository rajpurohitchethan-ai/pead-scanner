"""Owner, 11 Dec (BananaPatterns ad, Divi's): breakout from a long sideways base. 0.6% cost, entry at the breakout close.
Base = the 200 sessions before the breakout; depth (high/low) <= D%; base high set >= 60 sessions before; first close above it.
Stock above its 50 and 200-day averages, liquid (20-day turnover >= 5 Cr). Stop 8% under the entry (O'Neil style).
Exits: ema20 (20 EMA trail after +1R), pead (live PEAD exit), darvas (half +2R, 10 EMA trail)."""
import sys, pickle, numpy as np
S8 = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad/s8'
sys.path.insert(0, S8)
import os; os.chdir(S8)
import lab8
lab8.COST = 0.6
L = lab8.build(); F = L['F']; MK = L['MK']
EX = {'ema20': 'ema20', 'pead': 'owner_run3R', 'darvas': 'darvas'}
rows = []
for sym, f in F.items():
    h, l, c, v = f['h'], f['l'], f['c'], f['v']; n = len(c)
    if n < 320: continue
    last = -999
    for t in range(260, n - 1):
        if f['d'][t] < '2019-01-01' or t - last < 60: continue
        if not (f['to20'][t] >= 5 and c[t] >= 20 and c[t] > f['s50'][t] and c[t] > f['s200'][t]): continue
        w = slice(t - 200, t); bh = h[w].max()
        if not (c[t] > bh and c[t - 1] <= bh): continue
        bl = l[w].min(); depth = (bh / bl - 1) * 100
        if depth > 40: continue
        age = t - (t - 200 + int(np.argmax(h[w])))
        if age < 60: continue
        last = t; e = c[t]; st = e * 0.92
        r = dict(sym=sym, date=f['d'][t], t=t, e=e, s=st, depth=depth, age=age, vol=v[t] / f['v50'][t] if f['v50'][t] else np.nan,
                 rsp=f['rsp'][t], mk=MK.get(f['d'][t]))
        for k, rule in EX.items():
            x = lab8.exit_sim(f, t, e, st, rule); r[k] = x[0] if x else None; r[k + '_held'] = x[1] if x else None
        # plain % move 35 sessions later (seven weeks), for the ad's claim
        r['ret35'] = (c[min(t + 35, n - 1)] / e - 1) * 100
        rows.append(r)
pickle.dump(rows, open('/home/claude/lab_tests/long_base.pkl', 'wb'))
print(len(rows), 'breakouts')
def st(g, k):
    v = np.array([x[k] for x in g if x[k] is not None])
    if len(v) < 15: return f"n={len(v)}".ljust(30)
    return f"n={len(v):4d} {v.mean():+.2f}R win {100*(v>0).mean():3.0f}%".ljust(30)
P = (('19-23', lambda x: x['date'] < '2024'), ('24-26', lambda x: x['date'] >= '2024'))
FL = [('all', lambda x: True), ('depth <= 25%', lambda x: x['depth'] <= 25), ('volume 1.5x+', lambda x: x['vol'] >= 1.5),
      ('RS 80+', lambda x: x['rsp'] == x['rsp'] and x['rsp'] >= 80), ('market up', lambda x: x['mk']),
      ('vol 1.5x + RS 80 + mkt', lambda x: x['vol'] >= 1.5 and x['rsp'] == x['rsp'] and x['rsp'] >= 80 and x['mk'])]
for ex in EX:
    print('exit', ex)
    for nm, fn in FL:
        g = [x for x in rows if fn(x)]
        print(f"   {nm:26s}" + ' | '.join(f"{p} {st([x for x in g if pf(x)], ex)}" for p, pf in P))
for p, pf in P:
    v = np.array([x['ret35'] for x in rows if pf(x)])
    print(p, f"7 weeks later: median {np.median(v):+.1f}%  share up 35%+: {100*(v>=35).mean():.1f}%  share down: {100*(v<0).mean():.0f}%")
