from ipo_box import *
import ipo_box
def boxes2(W, stopk, maxrisk, N=120, mkt=True):
    rows = []
    for s in IPOS:
        f = F[s]; o, h, l, c = f['o'], f['h'], f['l'], f['c']; last = -99
        for t in range(3, min(N, len(c) - 1)):
            for k in range(min(20, t), 2, -1):
                bh = h[t-k:t].max(); bl = l[t-k:t].min()
                if (bh/bl - 1)*100 > W or bh < h[:t].max()*0.95: continue
                if h[t] > bh and c[t-1] <= bh and t - last >= 3 and liquid(f, t) and mk(f, t, mkt) and o[t] <= bh*1.03:
                    e = max(o[t], bh); st = bl if stopk == 'box' else e*(1-stopk/100); risk = (e/st-1)*100
                    if 0.5 < risk <= maxrisk: rows.append(dict(sym=s, t=t, date=f['d'][t], e=e, s=st, risk=risk, age=t, k=k)); last = t
                break
    return rows
V = {}
for W in (15, 25, 30):
    for stopk, mr in (('box', 30), (5, 99), (8, 99)):
        V[(W, stopk)] = boxes2(W, stopk, mr)
for (W, st), rows in V.items():
    ir = [f"day {x['age']} buy {x['e']:.1f} stop {x['s']:.1f}" for x in rows if x['sym'] == 'IREDA']
    print(f"box <={W}% stop {st}: n={len(rows)}  IREDA: {ir}")
    for rule in ('owner_run3R', 'darvas', 'half10', 'T8'):
        print(f"     {rule:11s} {stats(with_r(rows, rule))}  avg {pct(rows, rule):+5.1f}% a trade")
acct('now (live set)', LIVE)
for (W, st), rows in V.items():
    acct(f'+ box <={W}%, stop {st}, PEAD exit', LIVE + Ssig(rows, 'owner_run3R', 'IPO'))
from ipo_lab import LH
lha = [x for x in LH('f5') if 25 <= x['age'] <= 120]
b5 = V[(15, 5)]; seen = {(x['sym'], x['t']) for x in b5}
acct('+ box <=15% 5% stop + listing-high age 25-120', LIVE + Ssig(b5, 'owner_run3R', 'IPO') + Ssig([x for x in lha if (x['sym'], x['t']) not in seen], 'owner_run3R', 'IPO'))
for (W, st) in ((15, 5), (25, 5)):
    acct(f'only box <={W}%, 5% stop, PEAD exit', Ssig(V[(W, st)], 'owner_run3R', 'IPO'))
