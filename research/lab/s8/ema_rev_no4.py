"""Owner, 10 Dec: strong (RS 90+) Stage 2 stocks at a 10 EMA reversal WITHOUT a Darvas 4% day - why only 'watch'?
Same reversal rule as the Darvas pullback (low within 2% of the 10 EMA, close in the upper half and at most 2% above it,
stop = lower of the day's low and 1% under the 20 EMA, risk <= 5%, within 15% of the 52-week high), split by whether a
4% volume day came in the 10 sessions before, and whether the industry had a spark. Exit = Darvas exit; 0.6% cost."""
import json, numpy as np, lab8
from collections import defaultdict
L = lab8.build(); F = L['F']
CAL = sorted({d for f in F.values() for d in f['d']}); CI = {d: i for i, d in enumerate(CAL)}
items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'/home/claude/pead-scanner/{fn}')).get('items') or []: items.setdefault(it['symbol'], it)
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
spark = defaultdict(set)
for s, f in F.items():
    if s not in IND: continue
    c, v = f['c'], f['v']
    for i in range(21, len(c)):
        if f['to20'][i] >= 5 and c[i] / c[i - 1] - 1 >= 0.10 and v[i] >= 3 * np.mean(v[i - 20:i]): spark[IND[s]].add(CI[f['d'][i]])
rows = []
for s, f in F.items():
    c, h, l, o, v, e10, e20 = f['c'], f['h'], f['l'], f['o'], f['v'], f['e10'], f['e20']
    s50, s200, rsp, to = f['s50'], f['s200'], f['rsp'], f['to20']
    n = len(c); last = -99
    for i in range(252, n - 2):
        if f['d'][i] < '2019-01-01' or i - last < 10 or to[i] < 5: continue
        r_ = rsp[i]
        if not (r_ == r_ and r_ >= 85): continue
        if not (c[i] > s50[i] > s200[i]): continue
        if c[i] < max(h[i - 251:i + 1]) * 0.85: continue
        if not (l[i] <= e10[i] * 1.02 and e10[i] <= c[i] <= e10[i] * 1.02 and c[i] >= l[i] + (h[i] - l[i]) / 2): continue
        st = min(l[i], e20[i] * 0.99); e = c[i]; risk = (e - st) / e * 100
        if not 0 < risk <= 5: continue
        had4 = any(c[k] / c[k - 1] - 1 >= 0.04 and v[k] > v[k - 1] for k in range(i - 10, i))
        p, _ = lab8.exit_path(f, i, e, st, 'darvas')
        if not p: continue
        R = sum(fr * (px - e) for _, fr, px in p) / (e - st) - 0.006 * e / (e - st)
        ci = CI[f['d'][i]]; ind = IND.get(s)
        sp = bool(ind) and any(0 < ci - x <= 10 for x in spark[ind])
        rows.append(dict(date=f['d'][i], R=R, rs=r_, had4=had4, spark=sp)); last = i
def line(g):
    if len(g) < 15: return f"n={len(g)} (few)"
    R = np.array([x['R'] for x in g]); return f"n={len(g):5d} {R.mean():+.2f}R win {100 * (R > 0).mean():3.0f}% PF {R[R > 0].sum() / -R[R < 0].sum():.2f}"
for rl, r0 in (('RS 85+', 85), ('RS 90+', 90)):
    print(f"\n== 10 EMA reversal, Stage 2, {rl}")
    for lab, f_ in (('WITH a 4% day before (= your Darvas pullback)', lambda x: x['had4']), ('NO 4% day before', lambda x: not x['had4']),
                    ('NO 4% day, heating industry', lambda x: not x['had4'] and x['spark']), ('NO 4% day, no spark', lambda x: not x['had4'] and not x['spark'])):
        g = [x for x in rows if x['rs'] >= r0 and f_(x)]
        yrs = ' '.join(f"{y[2:]}:{np.mean([x['R'] for x in g if x['date'][:4] == y]):+.2f}" for y in map(str, range(2019, 2027)) if sum(1 for x in g if x['date'][:4] == y) >= 10)
        print(f"  {lab:46s} 2019-23 {line([x for x in g if x['date'] < '2024'])} | 2024-26 {line([x for x in g if x['date'] >= '2024'])} | {yrs}")
