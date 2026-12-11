"""Sumit Gupta setups + his EMA alignment (10 > 20 > 30 > 50 > 100 > 200 EMA) entry filter + his RSI exits:
 cool-off: RSI(14) was 80+ in the last 5 sessions and closes back under its 9-day average -> sell the rest;
 negative divergence: a new 20-day closing high with RSI 5+ points below its high of the prior 20 sessions -> sell the rest.
Base exit: stop (close under it), half at +2R, rest trails the 20 EMA after +1R. Cost 0.6% a round trip."""
import pickle, numpy as np
import lab8
exec(open('sumit_lab.py').read().split("out = []")[0])
def ema(x, n):
    a = 2 / (n + 1); o = np.empty(len(x)); o[0] = x[0]
    for i in range(1, len(x)): o[i] = a * x[i] + (1 - a) * o[i - 1]
    return o
def sim(f, t, e, s, rsi, rsig, cool, div, maxh=250):
    c, e20 = f['c'], f['e20']; R = e - s; left = 1.0; got = 0.0; best = e; armed = False; n = len(c)
    for i in range(t + 1, min(n, t + maxh)):
        x = c[i]; best = max(best, x)
        if x < s and not armed: return got + left * (x - e) / R
        if x >= e + R: armed = True
        if left == 1.0 and x >= e + 2 * R: got += 0.5 * (x - e) / R; left = 0.5
        out = armed and x < e20[i]
        if cool and armed and rsi[max(0, i - 5):i + 1].max() >= 80 and rsi[i] < rsig[i] and rsi[i - 1] >= rsig[i - 1]: out = True
        if div and armed and x >= c[i - 20:i].max() and rsi[i] <= rsi[i - 20:i].max() - 5: out = True
        if armed and x < e: out = True
        if out: return got + left * (x - e) / R
    i = min(n - 1, t + maxh - 1); return got + left * (c[i] - e) / R
out = []
for sym, f in F.items():
    o, h, l, c, e10 = f['o'], f['h'], f['l'], f['c'], f['e10']; n = len(c)
    if n < 300: continue
    rsi = rsi14(c); rsig = np.convolve(rsi, np.ones(9) / 9, mode='full')[:n]
    E = {k: ema(c, k) for k in (10, 20, 30, 50, 100, 200)}
    aligned = (E[10] > E[20]) & (E[20] > E[30]) & (E[30] > E[50]) & (E[50] > E[100]) & (E[100] > E[200])
    st2 = (c > f['s150']) & (f['s150'] > f['s200']) & (f['s50'] > f['s150'])
    count = 0; i = 210; top = bot = None
    def add(setup, j, e, s, b):
        if not (0 < (e - s) / e <= 0.10): return
        cost = 0.6 / 100 * e / (e - s)
        for ex, cool, div in (('base', 0, 0), ('cool', 1, 0), ('div', 0, 1), ('both', 1, 1)):
            out.append(dict(sym=sym, setup=setup, date=f['d'][j], al=bool(aligned[j]), ex=ex, R=sim(f, j, e, s, rsi, rsig, cool, div) - cost))
    while i < n - 25:
        if c[i] < f['s50'][i]: count = 0; top = bot = None
        if top is None:
            if h[i] >= h[i - 1] and all(h[i + k] < h[i] for k in (1, 2, 3)): top, ti, bot = h[i], i, None
            i += 1; continue
        if bot is None:
            if all(l[i + k] >= l[i] for k in (1, 2, 3)) and i > ti: bot = min(l[ti:i + 1])
            if h[i] > top: top = None; continue
            i += 1; continue
        if c[i] > top:
            count += 1; b = i
            if count >= 2 and f['to20'][b] >= 5 and st2[b] and rsi[b] >= 60 and f['d'][b] >= '2019-01-01':
                for j in range(b + 3, min(b + 21, n - 2)):
                    if c[j] < f['s50'][j]: break
                    if l[j] <= e10[j] * 1.01 and c[j] >= e10[j] * 0.99 and c[j] > h[j - 1]:
                        add('HUMBLE', j, c[j], min(l[b:j + 1]) * 0.99, b); break
                for j in range(b + 6, min(b + 31, n - 2)):
                    hi, lo = h[j - 5:j].max(), l[j - 5:j].min()
                    if hi / lo - 1 <= 0.06 and abs(e10[j - 1] / lo - 1) <= 0.02 and c[j] > hi:
                        add('ZIDDI', j, c[j], lo * 0.99, b); break
            top = bot = None; i += 1; continue
        if l[i] < bot: top = bot = None
        i += 1
def st(g):
    if not g: return '   n=0'
    a = np.array([x['R'] for x in g]); w, lo = a[a > 0].sum(), -a[a < 0].sum()
    return f"n={len(a):4d} {a.mean():+.2f}R won {100 * (a > 0).mean():3.0f}% PF {w / lo if lo else 0:.2f}"
per = lambda g, a, b: [x for x in g if a <= x['date'][:4] <= b]
EXN = dict(base='half +2R, 20 EMA trail', cool='+ RSI cool-off sell', div='+ negative divergence sell', both='+ both RSI sells')
for setup in ('HUMBLE', 'ZIDDI'):
    for al in (False, True):
        print(f"\n{setup}{' + all EMAs aligned (10>20>30>50>100>200)' if al else ''}")
        for ex in ('base', 'cool', 'div', 'both'):
            g = [x for x in out if x['setup'] == setup and x['ex'] == ex and (x['al'] or not al)]
            print(f"   {EXN[ex]:28s} 2019-23 {st(per(g, '2019', '2023'))} | 2024-26 {st(per(g, '2024', '2026'))}")
