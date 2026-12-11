"""(ALIGN) driver bars dated in (Indian t-1, Indian t]: a Yahoo daily bar dated d covers the Indian session d.
Owner, 8 Dec: which NSE stocks move with which global driver, and is it tradeable?
Driver moves are 'overnight' for India: the latest driver session(s) between Indian close t-1 and Indian close t.
Links chosen on 2019-2023 (stable sign in both halves), checked on 2024-2026."""
import json, sys, numpy as np
from collections import defaultdict
import lab8, daily8
DRV = json.load(open(sys.argv[1]))
L = lab8.build(); F, CAL = L['F'], L['CAL']
S, _ = daily8.load(); IX = S['NIFTY500']; ixc = dict(zip(list(IX[0]), IX[1][:, 3]))
names = DRV['names']
ci = {d: i for i, d in enumerate(CAL)}
# overnight driver return for each Indian date t: product of driver daily returns for driver dates in [CAL[t-1], CAL[t])
DR = {}
for tk, rows in DRV['hist'].items():
    rows = [(d, c) for d, c in rows if c and c > 0]
    if len(rows) < 500: continue
    dd = [d for d, _ in rows]; cc = np.array([c for _, c in rows])
    rr = {dd[i]: cc[i] / cc[i - 1] - 1 for i in range(1, len(dd))}
    out = np.full(len(CAL), np.nan); j = 0; ds = sorted(rr)
    for t in range(1, len(CAL)):
        a, b = CAL[t - 1], CAL[t]
        tot, k = 1.0, 0
        while j < len(ds) and ds[j] <= a: j += 1
        jj = j
        while jj < len(ds) and ds[jj] <= b: tot *= 1 + rr[ds[jj]]; k += 1; jj += 1
        if k: out[t] = tot - 1
    DR[tk] = out
mret = np.full(len(CAL), np.nan)
for t in range(1, len(CAL)):
    a, b = ixc.get(CAL[t - 1]), ixc.get(CAL[t])
    if a and b: mret[t] = b / a - 1
def stock_ret(f):
    r = np.full(len(CAL), np.nan); o_r = np.full(len(CAL), np.nan)
    c, o, cal = f['c'], f['o'], f['cal']
    for i in range(1, len(c)):
        t = cal[i]
        if t > 0 and cal[i - 1] == t - 1:
            r[t] = c[i] / c[i - 1] - 1; o_r[t] = o[i] / c[i - 1] - 1
    return r, o_r
def corr_beta(x, y, m):
    ok = ~np.isnan(x) & ~np.isnan(y) & ~np.isnan(m)
    if ok.sum() < 150: return None
    x, y, m = x[ok], y[ok], m[ok]
    bm = np.cov(y, m)[0, 1] / m.var(); res = y - bm * m          # remove the market move
    c = np.corrcoef(x, res)[0, 1]; b = np.cov(res, x)[0, 1] / x.var()
    return c, b, int(ok.sum())
idx = lambda a, b: np.array([a <= d < b for d in CAL])
P1, P2, TEST = idx('2019-01-01', '2021-07-01'), idx('2021-07-01', '2024-01-01'), idx('2024-01-01', '2027-01-01')
links = defaultdict(list); RET = {}
for sym, f in F.items():
    if np.nanmedian(f['to20'][-250:]) < 5: continue
    r, o_r = stock_ret(f); RET[sym] = (r, o_r)
    for tk, x in DR.items():
        a = corr_beta(np.where(P1, x, np.nan), r, mret); b = corr_beta(np.where(P2, x, np.nan), r, mret)
        te = corr_beta(np.where(TEST, x, np.nan), r, mret)
        if a and b and np.sign(a[0]) == np.sign(b[0]) and min(abs(a[0]), abs(b[0])) >= 0.12:
            links[tk].append(dict(sym=sym, c_train=round((a[0] + b[0]) / 2, 3), beta=round((a[1] + b[1]) / 2, 3),
                                  c_test=round(te[0], 3) if te else None, n=a[2] + b[2]))
        elif te and abs(te[0]) >= 0.2 and te[2] >= 250 and not (a and b):      # newer stocks: only recent data
            links[tk].append(dict(sym=sym, c_train=None, beta=round(te[1], 3), c_test=round(te[0], 3), n=te[2], newer=True))
print("=== links: stock (after removing the market move) vs the overnight driver move")
for tk in DR:
    L_ = sorted(links[tk], key=lambda z: -abs(z['c_train'] if z['c_train'] is not None else z['c_test']))[:12]
    print(f"\n{names.get(tk, tk)} ({tk}): {len(links[tk])} linked")
    for z in L_:
        print(f"   {z['sym']:12s} corr 2019-23 {z['c_train'] if z['c_train'] is not None else '  new'} | 2024-26 {z['c_test']}  beta {z['beta']:+.2f}{'  (new listing)' if z.get('newer') else ''}")
print("\n=== is it tradeable? big overnight driver moves (top 10% by size on 2019-23), linked stocks chosen on 2019-23, 2024-26 only")
print("    'day' = previous close -> that day's close; 'gap' = previous close -> open; 'after' = that day's close -> 5 days later (your 3:15 entry)")
for tk, x in DR.items():
    tr = [z for z in links[tk] if z['c_train'] is not None and abs(z['c_train']) >= 0.15]
    if not tr: continue
    thr = np.nanquantile(np.abs(np.where(P1 | P2, x, np.nan)), 0.9)
    days = [t for t in range(len(CAL)) if TEST[t] and not np.isnan(x[t]) and abs(x[t]) >= thr]
    hit = []; day = []; gap = []; after = []
    for z in tr:
        r, o_r = RET[z['sym']]; f = F[z['sym']]; pos = {int(t): i for i, t in enumerate(f['cal']) if t >= 0}
        for t in days:
            if np.isnan(r[t]) or t not in pos: continue
            sgn = np.sign(x[t]) * np.sign(z['c_train'])
            res = r[t] - mret[t] if not np.isnan(mret[t]) else r[t]
            hit.append(sgn * res > 0); day.append(sgn * res * 100); gap.append(sgn * o_r[t] * 100)
            i = pos[t]
            if i + 5 < len(f['c']):
                m5 = (ixc.get(CAL[min(t + 5, len(CAL) - 1)], np.nan) / ixc.get(CAL[t], np.nan) - 1) if ixc.get(CAL[t]) else 0
                after.append(sgn * ((f['c'][i + 5] / f['c'][i] - 1) - m5) * 100)
    if hit:
        print(f"  {names.get(tk, tk):14s} {len(days):3d} big days x {len(tr):2d} stocks: moved the expected way {100 * np.mean(hit):3.0f}% | "
              f"day {np.mean(day):+.2f}% (gap {np.nanmean(gap):+.2f}%) | after the 3:15 entry, 5 days {np.mean(after):+.2f}% vs market")
json.dump({"asOf": CAL[-1], "links": {tk: sorted(links[tk], key=lambda z: -abs(z['c_train'] if z['c_train'] is not None else z['c_test']))[:20] for tk in DR}},
          open('driver_links_out.json', 'w'))
