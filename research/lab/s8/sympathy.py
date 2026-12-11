"""Owner, 9 Dec (Shashank Dogra: 'when the sector leader is locked in UC, the other two get attention'):
after a stock in an industry jumps 10%+ on 3x volume, do its industry peers beat the market over the next days?
Peer bought at the same day's close (3:15-3:25), returns vs the median liquid stock, 0.6% round-trip cost on trades."""
import json, numpy as np, lab8
from collections import defaultdict
L = lab8.build(); F = L['F']; CAL = L['CAL']
items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'/home/claude/pead-scanner/{fn}')).get('items') or []: items.setdefault(it['symbol'], it)
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
syms = [s for s in F if s in IND]
idx = {s: {d: i for i, d in enumerate(F[s]['d'])} for s in syms}
day_ret = defaultdict(dict)
for s in syms:
    f = F[s]
    for i in range(1, len(f['c'])):
        if f['to20'][i] >= 5: day_ret[f['d'][i]][s] = f['c'][i] / f['c'][i - 1] - 1
byind = defaultdict(list)
for s in syms: byind[IND[s]].append(s)
def fwd(s, d, n):
    i = idx[s].get(d); f = F[s]
    return None if i is None or i + n >= len(f['c']) else f['c'][i + n] / f['c'][i] - 1
mkt_fwd_cache = {}
def mkt_fwd(d, n):
    k = (d, n)
    if k not in mkt_fwd_cache:
        v = [fwd(s, d, n) for s in day_ret[d]]; v = [x for x in v if x is not None]
        mkt_fwd_cache[k] = np.median(v) if v else None
    return mkt_fwd_cache[k]
ev = []
for d in sorted(day_ret):
    if d < '2019-01-01': continue
    jumps = [s for s, r in day_ret[d].items() if r >= 0.10]
    seen = set()
    for s in jumps:
        f = F[s]; i = idx[s][d]
        if f['v'][i] < 3 * np.mean(f['v'][max(0, i - 20):i]): continue
        ind = IND[s]
        if (d, ind) in seen: continue
        seen.add((d, ind))
        for p in byind[ind]:
            if p == s or p not in day_ret[d]: continue
            r0 = day_ret[d][p]
            if r0 >= 0.10: continue
            fp = F[p]; j = idx[p][d]; v = fp['rsp'][j]
            row = dict(d=d, p=p, r0=r0 * 100, rs=float(v) if v == v else 0)
            for n in (1, 3, 5, 10):
                a, m = fwd(p, d, n), mkt_fwd(d, n)
                row[f'x{n}'] = None if a is None or m is None else (a - m) * 100
                row[f'a{n}'] = None if a is None else a * 100
            ev.append(row)
print(f"events: {len(set((x['d']) for x in ev))} days, peer observations {len(ev)}")
def line_old(g, n):
    x = [r[f'x{n}'] for r in g if r[f'x{n}'] is not None]; a = [r[f'a{n}'] for r in g if r[f'a{n}'] is not None]
    return f"{np.mean(x):+5.2f}% vs mkt (raw {np.mean(a):+5.2f}%, up {100 * np.mean(np.array(a) > 0.6):3.0f}%)" if len(x) > 30 else '-'
G = [('all peers', lambda r: True), ('peers also up 2-10% that day', lambda r: 2 <= r['r0'] < 10),
     ('peers flat or down that day', lambda r: r['r0'] < 0.5), ('peers RS 85+', lambda r: r['rs'] >= 85),
     ('peers RS 85+ and up 2-10% that day', lambda r: r['rs'] >= 85 and 2 <= r['r0'] < 10)]
for per, lo, hi in (('2019-23', '2019', '2024'), ('2024-26', '2024', '2099')):
    print(f"\n== {per}")
    for lab, f_ in G:
        g = [r for r in ev if lo <= r['d'] < hi and f_(r)]
        print(f"  {lab:36s} n={len(g):6d} | 1 day {line_old(g, 1)} | 5 days {line_old(g, 5)} | 10 days {line_old(g, 10)}")
print("\n--- clipped at +/-30% per stock (removes bad-data outliers); after 0.6% cost; median in brackets")
def line(g, n):
    x = np.clip([r[f'x{n}'] for r in g if r[f'x{n}'] is not None], -30, 30); a = np.clip([r[f'a{n}'] for r in g if r[f'a{n}'] is not None], -30, 30) - 0.6
    return f"vs mkt {np.mean(x):+5.2f}% (med {np.median(x):+5.2f}) | your gain {np.mean(a):+5.2f}%, profitable {100 * np.mean(a > 0):3.0f}%" if len(x) > 30 else '-'
for per, lo, hi in (('2019-23', '2019', '2024'), ('2024-26', '2024', '2099')):
    print(f"\n== {per}")
    for lab, f_ in G:
        g = [r for r in ev if lo <= r['d'] < hi and f_(r)]
        print(f"  {lab:36s} n={len(g):6d} | 5 days {line(g, 5)} | 10 days {line(g, 10)}")
