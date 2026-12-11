"""Owner, 9 Dec: "not all stocks come and touch the 10 EMA; can a reversal above it count?"
After a Darvas 4% day (Stage 2), the first reversal day 2-10 sessions later: close above the previous day's high, close in
the upper half, after a red day. Split by how close the day's low came to the 10 EMA. Entry at the close, stop 1% under
the day's low (risk <= 5%), exit = your Darvas exit; 0.6% cost."""
import pickle, numpy as np, lab8
L = lab8.build(); F = L['F']
H = pickle.load(open('hitday_rows.pkl', 'rb'))
rows = []
for x in H:
    if not x['st2']: continue
    f = F[x['sym']]; t0 = x['t']; c, h, l, o, e10, e20 = f['c'], f['h'], f['l'], f['o'], f['e10'], f['e20']
    for t in range(t0 + 2, min(t0 + 11, len(c) - 2)):
        if c[t] < e20[t]: break                                   # pullback too deep: setup over
        if not (c[t] > h[t - 1] and c[t] >= l[t] + (h[t] - l[t]) / 2 and c[t - 1] < o[t - 1]): continue
        gap = (l[t] / e10[t] - 1) * 100                           # how far the day's low stayed above the 10 EMA
        s = l[t] * 0.99; e = c[t]; risk = (e - s) / e * 100
        if risk > 5 or risk <= 0: break
        p, _ = lab8.exit_path(f, t, e, s, 'darvas')
        if not p: break
        R = sum(fr * (px - e) for _, fr, px in p) / (e - s) - 0.6 / 100 * e / (e - s)
        rows.append(dict(date=f['d'][t], gap=gap, R=R, rsp=float(f['rsp'][t]) if f['rsp'][t] == f['rsp'][t] else 0, ext=(c[t] / e10[t] - 1) * 100))
        break
def line(g):
    if len(g) < 15: return f"n={len(g):4d}      -"
    R = np.array([x['R'] for x in g]); return f"n={len(g):4d} {R.mean():+.2f}R win {100 * (R > 0).mean():3.0f}% PF {R[R > 0].sum() / -R[R < 0].sum():.2f}"
B = [('touched the 10 EMA (low within 2%) - your rule', -99, 2), ('stayed 2-4% above the 10 EMA', 2, 4), ('stayed 4-7% above the 10 EMA', 4, 7), ('stayed 7%+ above', 7, 99)]
for rsl, rf in (('all Stage 2', lambda x: True), ('RS 85+', lambda x: x['rsp'] >= 85)):
    print(f"\n== {rsl}")
    for lab, lo, hi in B:
        g = [x for x in rows if lo <= x['gap'] < hi and rf(x)]
        print(f"  {lab:46s} 2019-23 {line([x for x in g if x['date'] < '2024'])} | 2024-26 {line([x for x in g if x['date'] >= '2024'])}")
