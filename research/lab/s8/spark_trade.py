"""Owner, 9 Dec: how to buy in a 'heating industry' (a stock up 10%+ on 3x volume = spark)?
(1) leader next-morning open, stop under the spark day's low, Darvas exit; (2) peers' Darvas 4% day within 10 sessions
after a spark vs no spark; (3) peers' Darvas pullback within 10 sessions after a spark vs no spark. 0.6% cost."""
import json, pickle, numpy as np, lab8
from collections import defaultdict
L = lab8.build(); F = L['F']
CAL = sorted({d for f in F.values() for d in f['d']}); CI = {d: i for i, d in enumerate(CAL)}
items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'/home/claude/pead-scanner/{fn}')).get('items') or []: items.setdefault(it['symbol'], it)
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
spark = defaultdict(list); leaders = []
for s, f in F.items():
    if s not in IND: continue
    c, v = f['c'], f['v']
    for i in range(21, len(c) - 1):
        if f['d'][i] < '2019-01-01' or f['to20'][i] < 5: continue
        if c[i] / c[i - 1] - 1 >= 0.10 and v[i] >= 3 * np.mean(v[i - 20:i]):
            spark[IND[s]].append((CI[f['d'][i]], s)); leaders.append((s, i))
def R_of(f, t, e, s):
    p, _ = lab8.exit_path(f, t, e, s, 'darvas')
    return None if not p or e <= s else sum(fr * (px - e) for _, fr, px in p) / (e - s) - 0.006 * e / (e - s)
def line(g):
    g = [x for x in g if x is not None]
    if len(g) < 15: return f"n={len(g)} (few)"
    R = np.array(g); return f"n={len(g):4d} {R.mean():+.2f}R win {100 * (R > 0).mean():3.0f}% PF {R[R > 0].sum() / -R[R < 0].sum():.2f}"
# (1) leader, next morning open
L1 = defaultdict(list)
for s, i in leaders:
    f = F[s]; e = f['o'][i + 1]; st = f['l'][i] * 0.99
    if e <= st or (e - st) / e > 0.15: continue
    r = R_of(f, i + 1, e, st); v = f['rsp'][i]; rs = float(v) if v == v else 0
    per = '2019-23' if f['d'][i] < '2024' else '2024-26'
    L1[(per, 'all')].append(r); L1[(per, 'RS 85+')].append(r) if rs >= 85 else None
print("(1) Buy the leader (the 10%+ stock) at the next morning's open, stop under the spark day's low")
for per in ('2019-23', '2024-26'):
    print(f"  {per}: all {line(L1[(per, 'all')])} | RS 85+ {line(L1[(per, 'RS 85+')])}")
# (2)/(3) peers' Darvas setups after a spark
W = pickle.load(open('darvas_winners.pkl', 'rb'))
def after_spark(x, n=10):
    ind = IND.get(x['sym']); ci = CI.get(x['date'])
    if ind is None or ci is None: return None
    return any(0 <= ci - c <= n and ls != x['sym'] for c, ls in spark[ind])
for kind, lab in (('DV4', '(2) Peer makes its own Darvas 4% day'), ('DVP', '(3) Peer gives a Darvas pullback (10 EMA reversal)')):
    print(f"\n{lab} within 10 sessions after a spark in its industry, vs no spark")
    for per, lo, hi in (('2019-23', '2019', '2024'), ('2024-26', '2024', '2099')):
        g = [x for x in W if x['kind'] == kind and lo <= x['date'] < hi]
        for rl, r0 in (('all', 0), ('RS 85+', 85), ('RS 90+', 90)):
            a = [x['R'] for x in g if after_spark(x) and (x['rsp'] or 0) >= r0]; b = [x['R'] for x in g if after_spark(x) is False and (x['rsp'] or 0) >= r0]
            print(f"  {per} {rl:7s} after a spark {line(a)} | no spark {line(b)}")
