"""Loader for the failed-breakout study: every NSE mainboard listing since Mar 2018 (research-daily, -daily2, -daily3 candles).
Same back-adjustment, listing test and exit code as the approved new-listing backtest (research/lab/daily8.py, s8/lab8.py, s8/ipo_lab.py),
but listings of 25+ sessions are kept (the old loader needed 150) so 2026 listings count."""
import sys, os, glob, gzip, csv, pickle, collections
import numpy as np
LAB = os.environ.get('LAB', '/home/user/lab'); REPO = os.environ.get('REPO', '/home/claude/pead-scanner')
sys.path[:0] = [REPO]
CACHE = LAB + '/fl.pkl'
CA = (1/2, 1/3, 2/3, 1/4, 1/5, 1/10, 1/2.5, 3/4, 1/1.5, 1/6, 1/8, 4/5)
def ema(x, n):
    a = 2/(n+1); out = np.empty(len(x)); m = x[0]
    for i, v in enumerate(x):
        m = v if i == 0 else a*v + (1-a)*m
        out[i] = m
    return out
def rd(f):
    rows = [(f"{r[0][:4]}-{r[0][4:6]}-{r[0][6:8]}", *map(float, r[1:6])) for r in csv.reader(gzip.open(f, 'rt'))]
    rows.sort(); return [r[0] for r in rows], np.array([r[1:] for r in rows], float)
def adj(d, a):
    keep = np.ones(len(a), bool)
    for i in range(1, len(a)-1):
        p, x, n = a[i-1, 3], a[i, 3], a[i+1, 3]
        if p > 0 and n > 0 and (x/p < .5 or x/p > 2) and .7 < n/p < 1.4: keep[i] = False
    a = a[keep]; d = [x for x, k in zip(d, keep) if k]
    for i in range(len(a)-1, 0, -1):
        pc = a[i-1, 3]
        if pc <= 0: continue
        r = a[i, 0]/pc; stays = np.median(a[i:i+5, 3])/pc < .8
        if r < .75 and (any(abs(r/x-1) < .06 for x in CA) or r < .6) and a[i, 3]/pc < .8 and stays:
            a[:i, :4] *= r; a[:i, 4] /= r
    return d, a
def load():
    if os.path.exists(CACHE): return pickle.load(open(CACHE, 'rb'))
    fs = {}
    for sub in ('candles3', 'candles', 'candles2'):
        for f in glob.glob(f'{LAB}/{sub}/*.csv.gz'): fs[os.path.basename(f)[:-7]] = f
    idx = {k: rd(f'{LAB}/idx/{k}.csv.gz') for k in ('NIFTY_500', 'NIFTY_IPO')}
    raw = {}
    for s, f in fs.items():
        if s.startswith('NIFTY'): continue
        d, a = rd(f)
        if len(d) >= 25: raw[s] = (d, a)
    ld = {s: x[0][-1] for s, x in raw.items()}
    print(len(raw), 'series; last dates', collections.Counter(ld.values()).most_common(4))
    first = collections.Counter(x[0][0] for x in raw.values())
    F = {}
    for s, (d, a) in raw.items():
        if d[0] < '2018-03-01' or first[d[0]] >= 10: continue
        if a[0, 4] < 3*np.median(a[1:21, 4]): continue
        if a[0, 3]*a[0, 4]/1e7 < 5: continue                       # live register rule: Rs 5 Cr+ on day one
        d, a = adj(d, a); o, h, l, c, v = a.T
        n = len(c); cs = np.cumsum(c*v)/1e7
        to = np.array([(cs[i]-(cs[i-20] if i >= 20 else 0))/min(20, i+1) for i in range(n)])
        F[s] = dict(d=d, o=o, h=h, l=l, c=c, v=v, to=to, e10=ema(c, 10), e20=ema(c, 20), e50=ema(c, 50))
    d5, a5 = idx['NIFTY_500']; e = ema(a5[:, 3], 50); MK = {x: bool(a5[i, 3] > e[i]) for i, x in enumerate(d5) if i >= 49}
    di, ai = idx['NIFTY_IPO']; e = ema(ai[:, 3], 50); IP = {x: bool(ai[i, 3] > e[i]) for i, x in enumerate(di) if i >= 49}
    pickle.dump((F, MK, IP), open(CACHE, 'wb')); return F, MK, IP
if __name__ == '__main__':
    F, MK, IP = load(); print(len(F), 'listings', min(f['d'][0] for f in F.values()), max(f['d'][0] for f in F.values()))
    print(collections.Counter(f['d'][0][:4] for f in F.values())); print(min(MK), max(MK), min(IP), max(IP))
    for s in ('IREDA', 'ENCUBE', 'ARMEE', 'INTEGRIS', 'GUJVICTORY', 'WAAREEENER', 'JYOTICNC'): print(s, s in F, F[s]['d'][0] if s in F else '', F[s]['d'][-1] if s in F else '')
