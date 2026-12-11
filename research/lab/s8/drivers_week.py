"""Weekly (every 5th Indian session) stock moves, market move removed, vs the driver's move over the same calendar
span (driver close on or before each Indian date). Chosen on 2019-23 (sign stable in 2019-21 and 2021-23), checked 2024-26."""
import json, sys, bisect, numpy as np
from collections import defaultdict
import lab8, daily8
DRV = json.load(open(sys.argv[1])); names = DRV['names']
L = lab8.build(); F, CAL = L['F'], L['CAL']
S, _ = daily8.load(); IX = S['NIFTY500']; ixc = dict(zip(list(IX[0]), IX[1][:, 3]))
W = list(range(0, len(CAL), 5)); WD = [CAL[i] for i in W]
def drv_week(rows):
    ds = [d for d, c in rows]; cs = [c for d, c in rows]
    lv = []
    for d in WD:
        k = bisect.bisect_right(ds, d) - 1
        lv.append(cs[k] if k >= 0 else np.nan)
    lv = np.array(lv, float); r = np.full(len(WD), np.nan); r[1:] = lv[1:] / lv[:-1] - 1; return r
DR = {t: drv_week([(d, c) for d, c in rows if c and c > 0]) for t, rows in DRV['hist'].items()}
m = np.array([ixc.get(d, np.nan) for d in WD], float); mret = np.full(len(WD), np.nan); mret[1:] = m[1:] / m[:-1] - 1
def sret(f):
    pos = {d: i for i, d in enumerate(f['d'])}; lv = np.array([f['c'][pos[d]] if d in pos else np.nan for d in WD], float)
    r = np.full(len(WD), np.nan); r[1:] = lv[1:] / lv[:-1] - 1; return r
def cb(x, y, mk):
    ok = ~np.isnan(x) & ~np.isnan(y) & ~np.isnan(mret) & mk
    if ok.sum() < 40: return None
    xx, yy, mm = x[ok], y[ok], mret[ok]
    bm = np.cov(yy, mm)[0, 1] / mm.var(); res = yy - bm * mm
    return np.corrcoef(xx, res)[0, 1], np.cov(res, xx)[0, 1] / xx.var(), int(ok.sum())
P1 = np.array(['2019-01-01' <= d < '2021-07-01' for d in WD]); P2 = np.array(['2021-07-01' <= d < '2024-01-01' for d in WD])
TE = np.array([d >= '2024-01-01' for d in WD])
links = defaultdict(list)
for sym, f in F.items():
    if np.nanmedian(f['to20'][-250:]) < 5: continue
    y = sret(f)
    for t, x in DR.items():
        a, b, te = cb(x, y, P1), cb(x, y, P2), cb(x, y, TE)
        if a and b and np.sign(a[0]) == np.sign(b[0]) and min(abs(a[0]), abs(b[0])) >= 0.2:
            links[t].append(dict(sym=sym, c_train=round((a[0] + b[0]) / 2, 3), beta=round((a[1] + b[1]) / 2, 3), c_test=round(te[0], 3) if te else None))
        elif not (a and b) and te and te[2] >= 50 and abs(te[0]) >= 0.3:
            links[t].append(dict(sym=sym, c_train=None, beta=round(te[1], 3), c_test=round(te[0], 3), newer=True))
key = lambda z: -abs(z['c_train'] if z['c_train'] is not None else z['c_test'])
held = 0; tot = 0
for t in DR:
    lst = sorted(links[t], key=key)
    ok = [z for z in lst if z['c_train'] is not None and z['c_test'] is not None]
    agree = sum(np.sign(z['c_test']) == np.sign(z['c_train']) and abs(z['c_test']) >= 0.1 for z in ok)
    held += agree; tot += len(ok)
    print(f"\n{names.get(t, t)}: {len(lst)} linked; {agree} of {len(ok)} still linked the same way in 2024-26")
    for z in lst[:14]:
        print(f"   {z['sym']:12s} 2019-23 {z['c_train'] if z['c_train'] is not None else '  new'} | 2024-26 {z['c_test']}  move {z['beta']:+.2f}% per 1%{'  (newer listing, 2024-26 only)' if z.get('newer') else ''}")
print(f"\nAll drivers: {held} of {tot} links chosen on 2019-23 held in 2024-26 (same sign, corr 0.1+)")
keep = {t: [z for z in sorted(links[t], key=key) if (z['c_train'] is None) or (z['c_test'] is not None and np.sign(z['c_test']) == np.sign(z['c_train']) and abs(z['c_test']) >= 0.1)][:15] for t in DR}
json.dump({"asOf": CAL[-1], "method": "weekly moves, market removed; chosen 2019-23, kept if still linked 2024-26", "links": keep}, open('driver_links_week.json', 'w'))
