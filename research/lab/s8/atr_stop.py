"""Owner, 10 Dec (ChatGPT review): ATR-based stop for the Darvas pullback. Same entry rule (engine darvas_v2_setup,
zone 2.5%), only the stop / risk cap changes. Exits = Darvas v2 (half +2R, rest 10 EMA after +0.5R), 0.6% cost.
One trade per stock at a time (next signal only after the exit)."""
import sys, pickle, numpy as np
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp, lab8
lab8.COST = 0.6
L = lab8.build(); F = L['F']; MK = L['MK']
pp.DARVAS_MAX_RISK_PCT = 1000          # entry checks only; stop and cap chosen below
def base(c, l, e20, a): return min(l * 0.998, e20 * 0.99)
V = {
 'now: low/20 EMA, cap 5%':      (base, 5),
 'low/20 EMA, cap 7%':           (base, 7),
 'low/20 EMA, cap 10%':          (base, 10),
 'ATR x1.0, cap 10%':            (lambda c, l, e20, a: c - 1.0 * a, 10),
 'ATR x1.5, cap 10%':            (lambda c, l, e20, a: c - 1.5 * a, 10),
 'ATR x2.0, cap 10%':            (lambda c, l, e20, a: c - 2.0 * a, 10),
 'ATR x2.5, cap 10%':            (lambda c, l, e20, a: c - 2.5 * a, 10),
 'wider of now / 1.5 ATR, cap 10%':  (lambda c, l, e20, a: min(base(c, l, e20, a), c - 1.5 * a), 10),
 'tighter of now / 1.5 ATR, cap 5%': (lambda c, l, e20, a: max(base(c, l, e20, a), c - 1.5 * a), 5),
 'now, but under 1 ATR -> 1 ATR, cap 5%': (lambda c, l, e20, a: min(base(c, l, e20, a), c - 1.0 * a), 5),
}
SIG = {k: [] for k in V}
for sym, f in F.items():
    if max(f['to20']) < 5: continue
    d = f['d']; n = len(d)
    if n < 260: continue
    o, h, l, c, v = (list(map(float, f[k])) for k in 'ohlcv')
    e10, e20, atr = f['e10'], f['e20'], f['atr']
    hits = [pp.darvas_hit(o, h, l, c, v, i) for i in range(n)]
    cs = np.cumsum(np.insert(np.array(c), 0, 0))
    ok = np.zeros(n, bool)
    for i in range(250, n - 1):
        if d[i] < '2019-01-01' or d[i] not in MK: continue
        if f['to20'][i] < 5 or c[i] < 20: continue
        if not any(hits[max(21, i - pp.DARVAS_KEEP_SESSIONS + 1):i + 1]): continue
        s50 = (cs[i + 1] - cs[i - 49]) / 50; s200 = (cs[i + 1] - cs[i - 199]) / 200
        s = pp.darvas_v2_setup(e10[i], e20[i], s50, s200, max(h[i - 249:i]), o[i], h[i], l[i], c[i], True, MK.get(d[i]))
        ok[i] = s['ok']
    idx = np.where(ok)[0]
    for k, (fn, cap) in V.items():
        free = 0
        for i in idx:
            if i < free: continue
            e = c[i]; st = fn(e, l[i], e20[i], atr[i]); risk = (e - st) / e * 100
            if not (0.3 < risk <= cap): continue
            x = lab8.exit_sim(f, i, e, st, 'darvas')
            if not x: continue
            free = i + x[1] + 1
            SIG[k].append(dict(sym=sym, t=int(i), date=d[i], e=e, s=st, risk=risk, R=x[0], atrp=atr[i] / e * 100,
                               rsp=float(f['rsp'][i]) if f['rsp'][i] == f['rsp'][i] else 0.0, held=x[1]))
pickle.dump(SIG, open('atr_stop.pkl', 'wb'))
def st(g):
    if len(g) < 15: return f"n={len(g)}".ljust(36)
    R = np.array([x['R'] for x in g]); pf = R[R > 0].sum() / -R[R < 0].sum()
    return f"n={len(R):4d} {R.mean():+.2f}R win {100*(R>0).mean():3.0f}% PF {pf:.2f} risk {np.mean([x['risk'] for x in g]):.1f}%".ljust(52)
for k, g in SIG.items():
    a = [x for x in g if x['date'] < '2024']; b = [x for x in g if x['date'] >= '2024']
    b9 = [x for x in b if x['rsp'] >= 90]
    print(f"{k:40s} 19-23 {st(a)}| 24-26 {st(b)}| 24-26 RS90 {st(b9)}")
