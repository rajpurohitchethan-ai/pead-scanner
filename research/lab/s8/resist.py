"""Owner, 10 Dec (Darvas Box Trader: 'smallcap at resistance, most breakouts won't follow through till it crosses the
previous high'). Broad small/mid index proxy = equal-weight daily median return of liquid stocks; state on the signal
day: new 1-year high (or within 0.5%), just under it (0.5-4% below = 'at resistance'), 4-10% below, 10%+ below.
Darvas pullback + 4% day signals, R after 0.6% cost."""
import pickle, numpy as np, lab8
from collections import defaultdict
L = lab8.build(); F = L['F']
rets = defaultdict(list)
for s, f in F.items():
    c = f['c']
    for i in range(1, len(c)):
        if f['to20'][i] >= 5 and c[i - 1]: rets[f['d'][i]].append(c[i] / c[i - 1] - 1)
D = sorted(d for d in rets if len(rets[d]) >= 100); lvl = {}; x = 100.0
for d in D: x *= 1 + float(np.mean(np.clip(rets[d], -0.2, 0.2))); lvl[d] = x
st = {}
for i, d in enumerate(D):
    if i < 250: continue
    hi = max(lvl[D[k]] for k in range(i - 250, i)); g = (lvl[d] / hi - 1) * 100
    st[d] = 'new high' if g >= -0.5 else 'just under the old high (0.5-4%)' if g >= -4 else '4-10% below' if g >= -10 else '10%+ below'
W = pickle.load(open('darvas_winners.pkl', 'rb'))
def line(g):
    if len(g) < 15: return f"n={len(g)}"
    R = np.array([x['R'] for x in g]); return f"n={len(g):4d} {R.mean():+.2f}R win {100 * (R > 0).mean():3.0f}% +5% in 3 days {100 * np.mean([x['up3'] >= 5 for x in g]):3.0f}%"
for per, lo, hi in (('2019-23', '2019', '2024'), ('2024-26', '2024', '2099')):
    print(f"\n== {per}")
    for k in ('new high', 'just under the old high (0.5-4%)', '4-10% below', '10%+ below'):
        g = [x for x in W if lo <= x['date'] < hi and st.get(x['date']) == k]
        g9 = [x for x in g if (x['rsp'] or 0) >= 90]
        print(f"  market {k:34s} all {line(g)} | RS 90+ {line(g9)}")
last = D[-1]; hi = max(lvl[D[k]] for k in range(len(D) - 251, len(D) - 1))
print('\nproxy now', last, f"{(lvl[last] / hi - 1) * 100:+.1f}% vs its 1-year high")
