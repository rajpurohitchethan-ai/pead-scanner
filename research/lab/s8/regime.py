"""Market regime per session, 2018-2026: NIFTY 500 trend + breadth of our 1,402-stock universe.
breadth: Stockbee-style 4% movers (up 4%+ on more volume than yesterday vs down 4%+), 10-day ratio; % of liquid stocks
above their 50-day average; 52-week highs minus lows."""
import pickle, numpy as np
import lab8
L = lab8.build(); F, CAL = L['F'], L['CAL']
T = len(CAL)
up4, dn4, n_liq, above50, above200, hi, lo = (np.zeros(T) for _ in range(7))
for sym, f in F.items():
    c, v, cal = f['c'], f['v'], f['cal']
    for i in range(1, len(c)):
        t = cal[i]
        if t < 0 or f['to20'][i - 1] < 5 or c[i - 1] < 20: continue
        n_liq[t] += 1
        r = c[i] / c[i - 1] - 1
        if r >= 0.04 and v[i] > v[i - 1]: up4[t] += 1
        if r <= -0.04 and v[i] > v[i - 1]: dn4[t] += 1
        if f['s50'][i] == f['s50'][i] and c[i] > f['s50'][i]: above50[t] += 1
        if f['s200'][i] == f['s200'][i] and c[i] > f['s200'][i]: above200[t] += 1
        if i >= 250:
            if c[i] >= f['hh'][i - 1]: hi[t] += 1
            if c[i] <= f['ll'][i - 1]: lo[t] += 1
def roll(x, n): return np.array([x[max(0, i - n + 1):i + 1].sum() for i in range(T)])
u10, d10 = roll(up4, 10), roll(dn4, 10)
ratio10 = u10 / np.maximum(d10, 1)
p50 = above50 / np.maximum(n_liq, 1) * 100
p200 = above200 / np.maximum(n_liq, 1) * 100
nhnl = roll(hi - lo, 10)
ix = None
import daily8
S, _ = daily8.load()
d_ix, a_ix = S['NIFTY500']; ixc = a_ix[:, 3]
assert list(d_ix) == CAL
e50 = lab8.ema(ixc, 50); s200 = lab8.sma(ixc, 200)
R = {}
for t, d in enumerate(CAL):
    if t < 210: continue
    above_e50, above_200 = ixc[t] > e50[t], ixc[t] > s200[t]
    if above_200 and above_e50 and p50[t] >= 55:
        reg = 'BULL'
    elif not above_200 and not above_e50:
        reg = 'BEAR'
    else:
        reg = 'MIXED'
    R[d] = dict(reg=reg, ratio10=ratio10[t], p50=p50[t], p200=p200[t], nhnl=nhnl[t], up4=up4[t], dn4=dn4[t],
                ix_e50=bool(above_e50), ix_200=bool(above_200))
pickle.dump(R, open('regime.pkl', 'wb'))
from collections import Counter, defaultdict
by = defaultdict(Counter)
for d, x in R.items(): by[d[:4]][x['reg']] += 1
print('sessions per regime by year:')
for y in sorted(by): print(' ', y, dict(by[y]))
# regime spells
prev, start = None, None
spells = []
for d in sorted(R):
    if R[d]['reg'] != prev:
        if prev: spells.append((start, last, prev))
        prev, start = R[d]['reg'], d
    last = d
spells.append((start, last, prev))
long_ = [s for s in spells if (np.datetime64(s[1]) - np.datetime64(s[0])).astype(int) >= 45]
print('regime spells of 45+ days:'); [print('  ', s) for s in long_]
print('recent 2026:', [(d, R[d]['reg'], round(R[d]['p50']), round(R[d]['ratio10'], 2)) for d in sorted(R) if d >= '2026-06-01'][::15])
