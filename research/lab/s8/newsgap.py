"""Owner, 8 Dec: catch the news / guidance / order moves (eMudhra, Parag Milk, Ratnaveer) by their price footprint on
ANY day that is not a result day: a liquid stock gaps up 4%+ or closes 5%+ up on 3x its 50-day volume, closing in the
top half of the day. Entry at that day's close (the 3:15 rule) or the next day's close if it holds; stop = the day's
low (risk <= 12%). Exits: the live PEAD rule (owner_run3R) and the Darvas rule. 2019-23 to choose, 2024-26 to check."""
import pickle, numpy as np
import lab8
L = lab8.build(); F, CAL, MK = L['F'], L['CAL'], L['MK']
rows = pickle.load(open('pead8_rows.pkl', 'rb'))
res = {}
for x in rows:
    res.setdefault(x['sym'], set()).update(range(x['r'] - 3, x['r'] + 4))   # result day +-3 sessions excluded
def path_R(f, t, e, s, rule):
    p, _ = lab8.exit_path(f, t, e, s, rule)
    if not p: return None
    R = e - s
    return sum(fr * (px - e) / R for _, fr, px in p) - lab8.COST / 100 * e / R
out = []
for sym, f in F.items():
    o, h, l, c, v, v50, d = f['o'], f['h'], f['l'], f['c'], f['v'], f['v50'], f['d']
    rs = res.get(sym, set())
    for i in range(260, len(c) - 2):
        if d[i] < '2019-01-01' or f['to20'][i - 1] < 5 or c[i] < 20 or not v50[i - 1] > 0: continue
        gap, chg = o[i] / c[i - 1] - 1, c[i] / c[i - 1] - 1
        if not ((gap >= 0.04 or chg >= 0.05) and chg > 0 and v[i] >= 3 * v50[i - 1]): continue
        if h[i] <= l[i] or (c[i] - l[i]) / (h[i] - l[i]) < 0.5: continue
        if i in rs: continue
        st2 = bool(c[i] > f['s150'][i] > f['s200'][i] and f['s50'][i] > f['s150'][i])
        nearhi = c[i] / f['hh'][i - 1] - 1
        base = dict(sym=sym, date=d[i], st2=st2, nearhi=nearhi, mk=MK.get(d[i]), rsp=f['rsp'][i], vx=v[i] / v50[i - 1], chg=chg, gap=gap)
        # A: buy the day's close, stop the day's low
        e, s = c[i], l[i]
        if e > s and (e - s) / e <= 0.12:
            for rule in ('owner_run3R', 'darvas'):
                r = path_R(f, i, e, s, rule)
                if r is not None: out.append(dict(base, ent='day 1 close', rule=rule, R=r, risk=(e - s) / e))
        # B: buy the next close if it holds above the gap day's close
        j = i + 1
        if c[j] >= c[i] * 0.99 and l[j] > l[i]:
            e, s = c[j], l[i]
            if e > s and (e - s) / e <= 0.12:
                for rule in ('owner_run3R', 'darvas'):
                    r = path_R(f, j, e, s, rule)
                    if r is not None: out.append(dict(base, ent='day 2 close', rule=rule, R=r, risk=(e - s) / e))
pickle.dump(out, open('newsgap_rows.pkl', 'wb'))
def st(g):
    if not g: return 'n=0'
    a = np.array([x['R'] for x in g]); w, lo = a[a > 0].sum(), -a[a < 0].sum()
    return f"n={len(a):5d} {a.mean():+.2f}R won {100 * (a > 0).mean():3.0f}% PF {w / lo if lo else 0:.2f}"
per = lambda g, a, b: [x for x in g if a <= x['date'][:4] <= b]
print("non-result big up days on 3x volume, liquid (20-day turnover >= Rs 5 Cr)")
for ent in ('day 1 close', 'day 2 close'):
    for rule in ('owner_run3R', 'darvas'):
        g = [x for x in out if x['ent'] == ent and x['rule'] == rule]
        print(f"\n== {ent}, exit {rule}: 2019-23 {st(per(g, '2019', '2023'))} | 2024-26 {st(per(g, '2024', '2026'))}")
        for lab, cond in (('Stage 2', lambda x: x['st2']), ('not Stage 2', lambda x: not x['st2']),
                          ('within 10% of 52w high', lambda x: x['nearhi'] >= -0.10), ('25%+ below 52w high', lambda x: x['nearhi'] < -0.25),
                          ('market above 50 EMA', lambda x: x['mk']), ('market below', lambda x: x['mk'] is False),
                          ('RS 80+', lambda x: x['rsp'] == x['rsp'] and x['rsp'] >= 80), ('volume 5x+', lambda x: x['vx'] >= 5),
                          ('Stage 2 + market up + RS 80+', lambda x: x['st2'] and x['mk'] and x['rsp'] == x['rsp'] and x['rsp'] >= 80)):
            gg = [x for x in g if cond(x)]
            print(f"   {lab:30s} 2019-23 {st(per(gg, '2019', '2023'))} | 2024-26 {st(per(gg, '2024', '2026'))}")
