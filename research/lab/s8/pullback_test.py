"""Owner, 8 Dec (Centum +13% on a JV): is buying the PULLBACK after a big non-result jump worth it?
Jump day i: close +10%+ on 5x+ 50-day volume, closes in the top third, not a result day (+-3), liquid (Rs 5 Cr+/day).
Pullback buy: within the next 3-15 sessions, the first close that is 3-8% below the jump-day close but still 3%+ above
the pre-jump close (holding most of the news). Stop: a close below the pre-jump close (risk cap 12%).
Exits: Darvas rule (half at +2R, trail 10 EMA) and the PEAD rule. Compared with buying the jump-day close."""
import pickle, numpy as np
import lab8
L = lab8.build(); F, MK = L['F'], L['MK']
rows = pickle.load(open('pead8_rows.pkl', 'rb')); res = {}
for x in rows: res.setdefault(x['sym'], set()).update(range(x['r'] - 3, x['r'] + 4))
def R_(f, t, e, s, rule):
    p, _ = lab8.exit_path(f, t, e, s, rule)
    if not p: return None
    R = e - s
    return sum(fr * (px - e) / R for _, fr, px in p) - lab8.COST / 100 * e / R
out = []
for sym, f in F.items():
    o, h, l, c, v, v50, d = f['o'], f['h'], f['l'], f['c'], f['v'], f['v50'], f['d']
    rs = res.get(sym, set()); last = -99
    for i in range(260, len(c) - 20):
        if d[i] < '2019-01-01' or i in rs or i - last < 20 or f['to20'][i - 1] < 5 or not v50[i - 1] > 0: continue
        chg = c[i] / c[i - 1] - 1
        if chg < 0.10 or v[i] < 5 * v50[i - 1] or h[i] <= l[i] or (c[i] - l[i]) / (h[i] - l[i]) < 0.67: continue
        last = i; pre = c[i - 1]
        st2 = bool(c[i] > f['s150'][i] > f['s200'][i] and f['s50'][i] > f['s150'][i])
        base = dict(sym=sym, date=d[i], st2=st2, mk=MK.get(d[i]), rsp=f['rsp'][i])
        # A: buy the jump-day close, stop = a close below the pre-jump close
        if (c[i] - pre) / c[i] <= 0.12:
            for rule in ('darvas', 'owner_run3R'):
                r = R_(f, i, c[i], pre, rule)
                if r is not None: out.append(dict(base, ent='jump-day close', rule=rule, R=r))
        # B: the pullback
        for j in range(i + 3, min(i + 16, len(c) - 2)):
            if c[j] < pre * 1.03: break                      # gave the news back: no trade
            if c[i] * 0.92 <= c[j] <= c[i] * 0.97:
                if (c[j] - pre) / c[j] <= 0.12:
                    for rule in ('darvas', 'owner_run3R'):
                        r = R_(f, j, c[j], pre, rule)
                        if r is not None: out.append(dict(base, ent='pullback', rule=rule, R=r, wait=j - i))
                break
def st(g):
    if not g: return '   n=0'
    a = np.array([x['R'] for x in g]); w, lo = a[a > 0].sum(), -a[a < 0].sum()
    return f"n={len(a):4d} {a.mean():+.2f}R won {100 * (a > 0).mean():3.0f}% PF {w / lo if lo else 0:.2f}"
per = lambda g, a, b: [x for x in g if a <= x['date'][:4] <= b]
jumps = len({(x['sym'], x['date']) for x in out})
print(f"non-result jumps of 10%+ on 5x volume, 2019-2026: {jumps}")
for ent in ('jump-day close', 'pullback'):
    for rule in ('darvas', 'owner_run3R'):
        g = [x for x in out if x['ent'] == ent and x['rule'] == rule]
        print(f"\n{ent:15s} exit {rule:11s} 2019-23 {st(per(g, '2019', '2023'))} | 2024-26 {st(per(g, '2024', '2026'))}")
        for lab, cond in (('Stage 2', lambda x: x['st2']), ('Stage 2 + RS 80+ + market up', lambda x: x['st2'] and x['mk'] and x['rsp'] == x['rsp'] and x['rsp'] >= 80)):
            gg = [x for x in g if cond(x)]
            print(f"   {lab:30s} 2019-23 {st(per(gg, '2019', '2023'))} | 2024-26 {st(per(gg, '2024', '2026'))}")
pb = [x for x in out if x['ent'] == 'pullback' and x['rule'] == 'darvas']
print(f"\njumps that gave a pullback entry (3-8% off the high, still 3%+ above the old price): {len(pb)} of {jumps}")
