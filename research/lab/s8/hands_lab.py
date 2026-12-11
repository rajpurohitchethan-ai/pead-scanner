"""Owner, 5 Dec: 'Strong hands and smart money: check it properly, useful or not?'
Strong hands = the page's 7-check list after the result (2.9.45), rebuilt on daily bars with data up to the entry day
only. Tested on the waiting PEAD entries (CUR) of 2019-2026 (true result days), R of the PEAD exit rule."""
import pickle, numpy as np, math
from collections import defaultdict
import lab8, daily8
L = lab8.build(); F, CAL = L['F'], L['CAL']
S, _ = daily8.load(); IX = S['NIFTY500']; IXC = dict(zip(list(IX[0]), IX[1][:, 3]))
rows = pickle.load(open('pead8_rows.pkl', 'rb'))
K = 'owner_run3R'
def ema(x, n):
    a = 2 / (n + 1); out = np.empty(len(x)); out[0] = x[0]
    for i in range(1, len(x)): out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out
E21 = {}
def hands(sym, r, t):
    f = F[sym]; o, h, l, c, v, d = f['o'], f['h'], f['l'], f['c'], f['v'], f['d']
    if sym not in E21: E21[sym] = ema(c, 21)
    e21 = E21[sym]
    n_after = t - r
    if n_after < 3: return None, {}
    pre, rc, last = c[r - 1], c[r], c[t]
    ck = {}
    gain = rc - pre
    if gain > 0: ck['held'] = (c[r + 1:t + 1].min() - pre) / gain >= 0.5
    ch = np.diff(c[r:t + 1]); vv = v[r + 1:t + 1]
    ups, dns = vv[ch > 0], vv[ch < 0]
    if len(ups) and len(dns) and dns.mean() > 0: ck['volume'] = ups.mean() / dns.mean() > 1
    elif len(ups) and not len(dns): ck['volume'] = True
    ck['ema'] = int((c[r + 1:t + 1] < e21[r + 1:t + 1]).sum()) == 0
    ck['nearHigh'] = last / c[r:t + 1].max() - 1 >= -0.05
    a, b = max(r + 1, t - 9), t + 1
    rng = h[a:b] - l[a:b]; ok = rng > 0
    if ok.sum() >= 3: ck['closes'] = (((c[a:b] - l[a:b]) / np.where(ok, rng, 1))[ok] >= 0.5).mean() >= 0.6
    if n_after >= 10: ck['higherLows'] = l[t - 4:t + 1].min() > l[t - 9:t - 4].min()
    i0, i1 = IXC.get(d[r]), IXC.get(d[t])
    if i0 and i1: ck['rs'] = (last / rc - 1) - (i1 / i0 - 1) > 0
    known = len(ck); passed = sum(ck.values())
    lab = None if known < 4 else 'STRONG' if passed / known >= 0.8 else 'MIXED' if passed / known >= 0.5 else 'WEAK'
    return lab, ck
def yr(x): return int(str(x['date'])[:4])
def line(lab, g):
    if not g: return f"{lab:34s} n=0"
    v = np.array([x[K] for x in g]); by = defaultdict(list)
    for x in g: by[yr(x)].append(x[K])
    return (f"{lab:34s} n={len(v):5d} avg {v.mean():+.2f}R won {100*(v>0).mean():3.0f}% | "
            + ' '.join(f"{y%100}:{np.mean(by[y]):+.2f}" for y in sorted(by) if y >= 2019))
cur = [x for x in rows if x['kind'] == 'CUR' and x.get(K) is not None and yr(x) >= 2019]
for x in cur:
    x['hands'], x['hck'] = hands(x['sym'], x['r'], x['t'])
print(f"Waiting PEAD entries 2019-2026: {len(cur)}; with a hands label: {sum(1 for x in cur if x['hands'])}")
for per, cond in (('ALL YEARS', lambda x: True), ('2019-2023', lambda x: yr(x) <= 2023), ('2024-2026', lambda x: yr(x) >= 2024)):
    g = [x for x in cur if cond(x)]
    print(f"\n== {per}")
    for lab in ('STRONG', 'MIXED', 'WEAK', None):
        print(line(f"hands {lab}", [x for x in g if x['hands'] == lab]))
print("\n== each check on its own (all years; with / without)")
for k in ('held', 'volume', 'ema', 'nearHigh', 'closes', 'higherLows', 'rs'):
    a = [x for x in cur if k in x['hck'] and bool(x['hck'][k])]; b = [x for x in cur if k in x['hck'] and not bool(x['hck'][k])]
    ta = [x for x in a if yr(x) >= 2024]; tb = [x for x in b if yr(x) >= 2024]
    m = lambda g: np.mean([x[K] for x in g]) if g else float('nan')
    print(f"{k:11s} pass n={len(a):5d} {m(a):+.2f}R | fail n={len(b):5d} {m(b):+.2f}R || 2024-26 pass {m(ta):+.2f} fail {m(tb):+.2f}")
print("\n== strong hands on top of evidence +2 (the new rule)")
import importlib.util
def score(x):
    s = 0
    s += x['nearhi'] >= -0.10; s -= x['nearhi'] < -0.25; s += bool(x['st2'])
    if x['rsp'] == x['rsp']: s += x['rsp'] >= 80; s -= x['rsp'] < 50
    s -= x['run60'] < 0
    if x['ind'] == x['ind'] and x['ind'] is not None: s -= x['ind'] < 33
    return s
e2 = [x for x in cur if score(x) >= 2]
for per, cond in (('all', lambda x: True), ('2024-26', lambda x: yr(x) >= 2024)):
    for lab in ('STRONG', 'MIXED', 'WEAK'):
        print(line(f"evidence +2, hands {lab} ({per})", [x for x in e2 if x['hands'] == lab and cond(x)]))

print("\n== every true result (up 2%+ on the day), hands read 5 and 10 sessions after it; next 20 / 40 sessions vs NIFTY 500")
E = pickle.load(open('events_true.pkl', 'rb'))
for k_ in (5, 10):
    res = defaultdict(lambda: defaultdict(list))
    for (sym, pe), r in E.items():
        f = F.get(sym)
        if f is None or r < 60 or r + k_ + 40 >= len(f['c']) or not (f['to20'][r - 1] >= 5 and f['c'][r - 1] >= 20): continue
        if f['c'][r] / f['c'][r - 1] - 1 < 0.02: continue
        t = r + k_; lab, _ = hands(sym, r, t)
        if lab is None: continue
        d = f['d']
        for hz in (20, 40):
            i0, i1 = IXC.get(d[t]), IXC.get(d[t + hz])
            if not (i0 and i1): continue
            ex = (f['c'][t + hz] / f['c'][t] - 1) - (i1 / i0 - 1)
            res[hz][(lab, 'test' if int(d[t][:4]) >= 2024 else 'train')].append(ex * 100)
    for hz in (20, 40):
        print(f"  read at +{k_} sessions, next {hz} sessions (stock minus NIFTY 500, average %):")
        for per in ('train', 'test'):
            print("    " + per + ": " + "  ".join(f"{lab} {np.mean(res[hz][(lab, per)]):+.2f}% (n={len(res[hz][(lab, per)])})" for lab in ('STRONG', 'MIXED', 'WEAK')))

