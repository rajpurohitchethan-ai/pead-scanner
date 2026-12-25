"""Owner, 25 Dec: 'back test everything' from the five recordings. Daily data only, 0.6% round-trip cost.
1. IPO / new listing: buy the first close above the listing-day high (or above the high since listing) within the
   first N sessions; stop = low since listing, or a fixed 5% stop (his 4-5%).
2. Weekly box breakout near the high: weekly close above a 4-12 week box (range <= 15%), box high within 10% of
   the 52-week high, Stage 2; stop = box low (risk <= 10%).
3. Pyramiding: add a second unit on the live set once a trade closes at +1R on a new closing high; stop for the
   add = first entry.
Per-trade R (exit_sim) plus the 10-seed account (pf3) with the live set."""
import sys, pickle, collections, inspect, numpy as np
from gemini_tests2 import *
import lab8
lab8.COST = 0.6
MKd = L['MK'] if 'L' in dir() else lab8.build()['MK']

def stats(rows, key='r'):
    r = np.array([x[key] for x in rows])
    if not len(r): return 'n=0'
    old = np.array([x[key] for x in rows if x['date'] < '2024-01-01']); new = np.array([x[key] for x in rows if x['date'] >= '2024-01-01'])
    top = np.sort(r)[:-max(1, len(r) // 100)]
    return (f"n={len(r):4d} won {100*np.mean(r>0):3.0f}% avg {r.mean():+.2f}R w/o top1% {top.mean():+.2f}R | "
            f"2018-23 {old.mean() if len(old) else float('nan'):+.2f}R (n={len(old)})  2024-26 {new.mean() if len(new) else float('nan'):+.2f}R (n={len(new)})")

def add_r(rows, rule):
    out = []
    for x in rows:
        r, held, op = lab8.exit_sim(F[x['sym']], x['t'], x['e'], x['s'], rule)
        out.append(dict(x, r=r))
    return out

# ---------- 1. IPO ----------
cl = collections.Counter(f['d'][0] for f in F.values())
def ipo_list():
    out = []
    for s, f in F.items():
        d0 = f['d'][0]
        if d0 < '2018-03-01' or cl[d0] >= 5: continue
        v = f['v']
        if len(v) < 40 or v[0] < 3 * np.median(v[1:21]): continue       # a real listing day trades far above normal
        out.append(s)
    return out
IPOS = ipo_list()

def ipo_sig(level='listhigh', N=60, stop='baselow', mkt=True, maxrisk=12, minwait=3):
    rows = []
    for s in IPOS:
        f = F[s]; h, l, c = f['h'], f['l'], f['c']
        for t in range(minwait, min(N, len(c) - 1)):
            ref = h[0] if level == 'listhigh' else h[:t].max()
            if level == 'listhigh' and h[1:t].max() > h[0] and c[1:t].max() > h[0]: break   # already broke out earlier
            if c[t] > ref and c[t - 1] <= ref:
                if f['to20'][t] != f['to20'][t] or f['to20'][t] < 5: break
                if mkt and not MKd.get(f['d'][t], False): break
                e = c[t]; st = l[:t + 1].min() if stop == 'baselow' else e * 0.95
                if stop == 'max5base': st = max(l[:t + 1].min(), e * 0.95)
                risk = (e / st - 1) * 100
                if risk <= 0.5 or risk > maxrisk: break
                rows.append(dict(sym=s, t=t, date=f['d'][t], e=e, s=st, risk=risk))
                break
    return rows

def hammer_sig(N=60, mkt=True):
    """Hammer (lower wick >= 2x body, close in the top third) holding above the listing-day low within N sessions;
    buy the first close above the hammer high within 3 sessions; stop hammer low."""
    rows = []
    for s in IPOS:
        f = F[s]; o, h, l, c = f['o'], f['h'], f['l'], f['c']
        for t in range(2, min(N, len(c) - 4)):
            body = abs(c[t] - o[t]); rng = h[t] - l[t]
            if rng <= 0 or (min(o[t], c[t]) - l[t]) < 2 * max(body, 1e-9) or (c[t] - l[t]) < 0.66 * rng or l[t] < l[0]: continue
            if l[t] > l[:t].min() * 1.03: continue          # hammer at the low of the range so far
            for u in range(t + 1, t + 4):
                if c[u] > h[t]:
                    if f['to20'][u] != f['to20'][u] or f['to20'][u] < 5: break
                    if mkt and not MKd.get(f['d'][u], False): break
                    risk = (c[u] / l[t] - 1) * 100
                    if 0.5 < risk <= 12: rows.append(dict(sym=s, t=u, date=f['d'][u], e=c[u], s=l[t], risk=risk))
                    break
            if rows and rows[-1]['sym'] == s: break
    return rows

# ---------- 2. weekly box ----------
def weekly_box(minw=4, maxw=12, width=15, near=10, maxrisk=10):
    rows = []
    for s, f in F.items():
        d = f['d']; h, l, c = f['h'], f['l'], f['c']
        wk = [i for i in range(1, len(d)) if np.datetime64(d[i], 'W') != np.datetime64(d[i - 1], 'W')]   # first day of each week
        ends = [i - 1 for i in wk] + [len(d) - 1]
        starts = [0] + wk
        if len(ends) < 60: continue
        WH = np.array([h[a:b + 1].max() for a, b in zip(starts, ends)]); WL = np.array([l[a:b + 1].min() for a, b in zip(starts, ends)])
        WC = np.array([c[b] for b in ends])
        last = -99
        for k in range(55, len(ends) - 1):
            t = ends[k]
            if k - last < 8: continue
            for w in range(maxw, minw - 1, -1):
                bh = WH[k - w:k].max(); bl = WL[k - w:k].min()
                if (bh / bl - 1) * 100 > width: continue
                if WC[k] > bh and WC[k - 1] <= bh:
                    hi52 = WH[max(0, k - 52):k].max()
                    if bh < hi52 * (1 - near / 100): break
                    if not (c[t] > f['s50'][t] > f['s150'][t] > f['s200'][t]): break
                    if f['to20'][t] != f['to20'][t] or f['to20'][t] < 5 or not MKd.get(d[t], False): break
                    risk = (c[t] / bl - 1) * 100
                    if risk > maxrisk: break
                    rows.append(dict(sym=s, t=t, date=d[t], e=c[t], s=bl, risk=risk, rsp=f['rsp'][t])); last = k
                break
    return rows

# ---------- account helpers ----------
src = inspect.getsource(pf3).replace("if sg['sym'] in op: continue", "key = sg.get('key', sg['sym'])\n            if key in op: continue") \
    .replace("op[sg['sym']] = dict(", "op[key] = dict(").replace("def pf3(", "def pf3k(") \
    .replace("i = p['idx'].get(d); px = F[sym]['c'][i]", "i = p['idx'].get(d); px = F[sym.split('#')[0]]['c'][i]") \
    .replace("e10 = F[s_]['e10'][i]", "e10 = F[s_.split('#')[0]]['e10'][i]")
exec(src)
def acct(lab, sg, f=pf3k):
    R = [f(sg, 0.6, seed=x) for x in range(10)]
    print(f"  {lab:50s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)
def S(rows, rule, kind, score=0):
    return [dict(sym=x['sym'], date=x['date'], t=x['t'], e=x['e'], s=x['s'], kind=kind, score=score, rule=rule) for x in rows]

def pyramid(sigs):
    out = []
    for sg in sigs:
        f = F[sg['sym']]; c = f['c']; e, s0, t0 = sg['e'], sg['s'], sg['t']; R = e - s0
        path, _ = lab8.exit_path(f, t0, e, s0, sg['rule'])
        if not path: continue
        end = path[-1][0]
        for t in range(t0 + 2, min(end, len(c) - 1)):
            if c[t] >= e + R and c[t] >= c[t0:t].max() and c[t] / c[t - 1] - 1 >= 0.01:
                if c[t] - e <= 0: break
                out.append(dict(sg, key=sg['sym'] + '#2', t=t, date=f['d'][t], e=c[t], s=e, kind=sg['kind'] + '+')); break
    return out

if __name__ == '__main__':
    print(f"IPOs / new listings found: {len(IPOS)} (2018-26, listing-day volume 3x+ the next 20 days)")
    print("\n== 1. IPO listing breakouts, per trade (0.6% cost)")
    V = {}
    for lev in ('listhigh', 'basehigh'):
        for N in (60, 120):
            for st in ('baselow', 'fixed5', 'max5base'):
                V[(lev, N, st)] = ipo_sig(lev, N, st)
    for (lev, N, st), rows in V.items():
        for rule in ('darvas', 'ema20', 'owner_run3R'):
            print(f"  {lev:8s} first {N:3d} sessions stop {st:8s} exit {rule:11s} {stats(add_r(rows, rule))}")
    H_ = hammer_sig()
    for rule in ('darvas', 'ema20', 'owner_run3R'):
        print(f"  hammer then close above its high, exit {rule:11s} {stats(add_r(H_, rule))}")
    nomk = ipo_sig('listhigh', 60, 'baselow', mkt=False)
    print(f"  listhigh 60 baselow, NO market filter, darvas exit  {stats(add_r(nomk, 'darvas'))}")

    print("\n== 2. Weekly box breakouts near the 52-week high, per trade")
    WB = weekly_box()
    pickle.dump(WB, open('weekly_box.pkl', 'wb'))
    for rule in ('darvas', 'ema20', 'ema50', 'owner_run3R'):
        print(f"  all           exit {rule:11s} {stats(add_r(WB, rule))}")
    W80 = [x for x in WB if x['rsp'] == x['rsp'] and x['rsp'] >= 80]
    for rule in ('ema50', 'owner_run3R'):
        print(f"  RS 80+        exit {rule:11s} {stats(add_r(W80, rule))}")

    print("\n== Accounts (10 seeds, 0.6% cost, regime sizing, live rules)")
    acct('now (live set)', LIVE)
    best_ipo = V[('listhigh', 60, 'baselow')]
    acct('+ IPO listing-high breakout, darvas exit', LIVE + S(best_ipo, 'darvas', 'IPO'))
    acct('+ IPO listing-high breakout, PEAD exit', LIVE + S(best_ipo, 'owner_run3R', 'IPO'))
    acct('+ IPO base-high breakout 120d, PEAD exit', LIVE + S(V[('basehigh', 120, 'baselow')], 'owner_run3R', 'IPO'))
    acct('+ weekly box, 50 EMA exit', LIVE + S(WB, 'ema50', 'WB'))
    acct('+ weekly box, PEAD exit', LIVE + S(WB, 'owner_run3R', 'WB'))
    acct('+ weekly box RS 80+, PEAD exit', LIVE + S(W80, 'owner_run3R', 'WB'))
    PY = pyramid(LIVE)
    print(f"  (pyramid adds found: {len(PY)})")
    acct('+ pyramiding (add at +1R new closing high)', LIVE + PY)
    acct('+ pyramiding, PEAD/PEG trades only', LIVE + [x for x in PY if x['kind'] in ('CUR+', 'D2+', 'PEG+')])

    print("\n== Each setup alone in its own account (same sizing)")
    for k in ('CUR', 'D2', 'PEG', 'DV4', 'DVP'):
        acct(f'only {k}', [x for x in LIVE if x['kind'] == k])
    acct('only PEAD (CUR + D2) + PEG', [x for x in LIVE if x['kind'] in ('CUR', 'D2', 'PEG')])
    acct('only Darvas (DV4 + DVP)', [x for x in LIVE if x['kind'] in ('DV4', 'DVP')])
    acct('only IPO breakouts', S(best_ipo, 'darvas', 'IPO'))
    acct('only weekly box', S(WB, 'ema50', 'WB'))
