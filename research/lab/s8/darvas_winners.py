"""Owner, 9 Dec: Darvas watch names - Zentec, GE Shipping, Eternal popped 5-10% in a day; ICICI Bank, UDS sat still.
What separates them, and does booking +5/+7/+10% beat the current exit? Darvas pullback (DVP) and 4% day (DV4), 0.6% cost."""
import json, pickle, numpy as np
import lab8
L = lab8.build(); F = L['F']
R_ = '/home/claude/pead-scanner'; items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'{R_}/{fn}')).get('items') or []: items.setdefault(it['symbol'], it)
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
IR = lab8.industry_rs(L, IND)
A = pickle.load(open('darvas_rows_A.pkl', 'rb')); H = pickle.load(open('hitday_rows.pkl', 'rb'))
rows = []
def feats(sym, t, e, s, R, kind, rsp, nearhi):
    f = F[sym]; c, h, l = f['c'], f['h'], f['l']
    if t + 11 >= len(c) or t < 60: return None
    atr = np.mean([(h[k] - l[k]) / c[k - 1] for k in range(t - 13, t + 1)]) * 100
    fwd = lambda n: (max(h[t + 1:t + 1 + n]) / e - 1) * 100
    return dict(kind=kind, sym=sym, date=f['d'][t], R=R - 0.35 / ((e - s) / e * 100), e=e, s=s, t=t, atr=atr, to20=f['to20'][t],
                rsp=rsp, nearhi=nearhi, ind=IR.get((IND.get(sym), int(f['cal'][t]))), up1=fwd(1), up3=fwd(3), up5=fwd(5),
                ret20=(c[t] / c[t - 20] - 1) * 100, ret60=(c[t] / c[t - 60] - 1) * 100)
for x in A:
    f = F.get(x['sym'])
    if not f or x['darvas'] is None: continue
    try: t = list(f['d']).index(x['date'])
    except ValueError: continue
    e = x['price']; s = e * (1 - x['risk'] / 100)
    r = feats(x['sym'], t, e, s, x['darvas'], 'DVP', x['rsp'], x['nearhi'])
    if r: rows.append(r)
for x in H:
    if not x['st2'] or x['risk'] > 6: continue
    r = feats(x['sym'], x['t'], x['e'], x['s'], x['darvas'], 'DV4', x['rsp'], x['nearhi'])
    if r: rows.append(r)
pickle.dump(rows, open('darvas_winners.pkl', 'wb'))
def line(g):
    if len(g) < 15: return f"n={len(g):4d}      -"
    R = np.array([x['R'] for x in g])
    return f"n={len(g):4d} {R.mean():+.2f}R  +5% in 3 days {100*np.mean([x['up3'] >= 5 for x in g]):3.0f}%"
def split(name, key, cuts, labels):
    print(f"\n-- {name}")
    for lab, lo, hi in zip(labels, cuts[:-1], cuts[1:]):
        g = [x for x in rows if x[key] is not None and x[key] == x[key] and lo <= x[key] < hi]
        a = [x for x in g if x['date'] < '2024']; b = [x for x in g if x['date'] >= '2024']
        print(f"  {lab:28s} 2019-23 {line(a)}   |  2024-26 {line(b)}")
print("All Darvas signals (pullback + 4% day), current exit")
a = [x for x in rows if x['date'] < '2024']; b = [x for x in rows if x['date'] >= '2024']
print(f"  {'all':28s} 2019-23 {line(a)}   |  2024-26 {line(b)}")
inf = 9e9
split('Daily volatility (avg range, 14 days)', 'atr', [0, 2.5, 3.5, 4.5, inf], ['calm (<2.5%/day)', '2.5-3.5%', '3.5-4.5%', 'lively (4.5%+)'])
split('Trending sector (industry RS percentile)', 'ind', [0, 33, 67, 85, 101], ['weak third', 'middle third', 'top third', 'top 15%'])
split('Stock RS rating', 'rsp', [0, 80, 90, 95, 101], ['under 80', '80-90', '90-95', '95+'])
split('Distance from 52-week high', 'nearhi', [-9, -0.15, -0.05, 9], ['15%+ below', '5-15% below', 'within 5% / new high'])
split('Turnover (Rs Cr/day)', 'to20', [0, 20, 100, 500, inf], ['5-20 Cr (small)', '20-100 Cr', '100-500 Cr', '500 Cr+ (ICICI-type)'])
split('Run in last 60 days', 'ret60', [-99, 10, 30, 60, 9999], ['under 10%', '10-30%', '30-60%', '60%+'])
# booking a quick target vs the current exit
def target(x, pct, days=10):
    f = F[x['sym']]; e, s, t = x['e'], x['s'], x['t']; R = e - s
    for k in range(t + 1, min(t + 1 + days, len(f['c']))):
        if f['l'][k] <= s: return -1 - 0.6 / 100 * e / R
        if f['h'][k] >= e * (1 + pct / 100): return pct / 100 * e / R - 0.6 / 100 * e / R
    k = min(t + days, len(f['c']) - 1); return (f['c'][k] - e) / R - 0.6 / 100 * e / R
print("\n-- Exit: book a fixed target (else stop, else sell after 10 sessions) vs current exit")
for per, g in (('2019-23', a), ('2024-26', b)):
    out = [f"current {np.mean([x['R'] for x in g]):+.2f}R"]
    for pct in (5, 7, 10):
        out.append(f"+{pct}%: {np.mean([target(x, pct) for x in g]):+.2f}R")
    print(f"  {per}: " + '   '.join(out))
lv = [x for x in rows if x['atr'] >= 3.5]
print("  lively stocks only (3.5%+ daily range):")
for per in ('2019-23', '2024-26'):
    g = [x for x in lv if (x['date'] < '2024') == (per == '2019-23')]
    out = [f"current {np.mean([x['R'] for x in g]):+.2f}R"] + [f"+{p}%: {np.mean([target(x, p) for x in g]):+.2f}R" for p in (5, 7, 10)]
    print(f"    {per}: " + '   '.join(out))
