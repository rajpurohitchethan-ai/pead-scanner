"""Owner, 25 Dec: 'go through newly listed IPO trading styles, try other strategies'. Daily data, 0.6% cost.
Entries (all within the stock's first year, liquid, market filter unless noted):
  LH   listing-day high breakout: first close above the listing-day high (the recording / 'first candle' style)
  LM   listing-day momentum: buy the listing close when it closes in the top quarter of its range, above its open
  IB   IPO base (O'Neil / Webster): base starts in the first 25 sessions, lasts 5-30 sessions, depth <= 35%, holds the
       listing-day low; buy the first close above the base high on volume 1.4x+ the base average
  PB   first pullback: after a new high since listing, the low touches the 10 EMA (within 2.5%), close in the upper half
       of the day and above the 20 EMA (our Darvas v2 zone, applied to young stocks)
  LK   after the 90-day anchor lock-in (session 60+): first close above the high since listing
Stops: 5% / 8% fixed, or the setup's own low (base low, pullback day low), skipped if risk > 12%.
Exits: 'quick' (sell all at +10% on the day's high, stop, or day 15), 'half10' (half at +10%, rest 10 EMA),
       darvas, ema20, PEAD exit (owner_run3R).
Usage: python3 ipo_lab.py            (current Rs 1,000 Cr+ universe)
       FULL=1 python3 ipo_lab.py     (with every NSE mainboard stock, survivor-bias check)"""
import os, sys, collections, numpy as np
import lab8
lab8.COST = 0.6
from rec_ideas import F, MKd, LIVE, pf3k, S as Ssig, stats
COST = 0.6

cl = collections.Counter(f['d'][0] for f in F.values())
IPOS = [s for s, f in F.items() if f['d'][0] >= '2018-03-01' and cl[f['d'][0]] < 5 and len(f['v']) >= 40
        and f['v'][0] >= 3 * np.median(f['v'][1:21])]

def liquid(f, t, need=5):
    x = f['to20'][t]
    if x != x:                                  # under 20 sessions old: average what exists
        x = float(np.mean(f['c'][:t + 1] * f['v'][:t + 1])) / 1e7
    return x >= need

def mk(f, t, on):
    return (not on) or MKd.get(f['d'][t], False)

def stop_of(kind, e, own):
    if kind == 'f5': return e * 0.95
    if kind == 'f8': return e * 0.92
    return own

def emit(rows, s, f, t, own, stopk, maxrisk=12):
    e = f['c'][t]; st = stop_of(stopk, e, own)
    risk = (e / st - 1) * 100
    if 0.5 < risk <= maxrisk:
        rows.append(dict(sym=s, t=t, date=f['d'][t], e=e, s=st, risk=risk, age=t)); return True
    return False

def LH(stopk='f5', N=250, mkt=True):
    rows = []
    for s in IPOS:
        f = F[s]; h, l, c = f['h'], f['l'], f['c']
        for t in range(1, min(N, len(c) - 1)):
            if c[t] > h[0]:
                if liquid(f, t) and mk(f, t, mkt): emit(rows, s, f, t, l[:t + 1].min(), stopk)
                break
    return rows

def LM(stopk='own', mkt=True):
    rows = []
    for s in IPOS:
        f = F[s]; o, h, l, c = f['o'], f['h'], f['l'], f['c']
        if h[0] > l[0] and c[0] > o[0] and (c[0] - l[0]) >= 0.75 * (h[0] - l[0]) and liquid(f, 0) and mk(f, 0, mkt):
            emit(rows, s, f, 0, l[0], stopk, maxrisk=15)
    return rows

def IB(stopk='own', mkt=True, volx=1.4):
    rows = []
    for s in IPOS:
        f = F[s]; h, l, c, v = f['h'], f['l'], f['c'], f['v']
        done = False
        for b0 in range(0, 25):                         # base starts at the high of session b0
            if done: break
            top = h[:b0 + 1].max()
            if h[b0] < top: continue
            for t in range(b0 + 5, min(b0 + 31, len(c) - 1)):
                base_l = l[b0 + 1:t].min() if t > b0 + 1 else l[b0]
                if h[b0 + 1:t].max() > top: break        # made a new high inside: not a base
                if (1 - base_l / top) > 0.35 or base_l < l[0] * 0.97: break
                if c[t] > top:
                    if v[t] >= volx * np.mean(v[b0 + 1:t]) and liquid(f, t) and mk(f, t, mkt):
                        emit(rows, s, f, t, base_l, stopk)
                    done = True; break
    return rows

def PB(stopk='own', N=250, mkt=True):
    rows = []
    for s in IPOS:
        f = F[s]; o, h, l, c, e10, e20 = f['o'], f['h'], f['l'], f['c'], f['e10'], f['e20']
        last = -99
        for t in range(10, min(N, len(c) - 1)):
            if t - last < 15: continue
            hi = h[:t].max()
            if h[max(0, t - 10):t].max() < hi: continue  # a new high since listing within the last 10 sessions
            if not (l[t] <= e10[t] * 1.025 and c[t] > e20[t] and h[t] > l[t] and (c[t] - l[t]) >= 0.5 * (h[t] - l[t])
                    and c[t] <= e10[t] * 1.025 + (hi - e10[t]) and c[t] < hi): continue
            if liquid(f, t) and mk(f, t, mkt):
                own = min(l[t], e20[t] * 0.99)
                if emit(rows, s, f, t, own, stopk, maxrisk=8): last = t
    return rows

def LK(stopk='f5', mkt=True):
    rows = []
    for s in IPOS:
        f = F[s]; h, l, c = f['h'], f['l'], f['c']
        for t in range(60, min(250, len(c) - 1)):
            if c[t] > h[:t].max():
                if liquid(f, t) and mk(f, t, mkt): emit(rows, s, f, t, l[t - 20:t].min(), stopk)
                break
    return rows

def custom_exit(f, t, e, s, rule):
    """'quick': all out at +10% (day's high), close below stop, or after 15 sessions.
    'half10': half at +10% (day's high), rest on a close below the 10 EMA once +0.5R, else the stop."""
    c, h, e10 = f['c'], f['h'], f['e10']; R = e - s; got = 0.0; left = 1.0; best = e
    for i in range(t + 1, min(len(c), t + 250)):
        best = max(best, c[i])
        if rule == 'quick':
            if h[i] >= e * 1.10: return (e * 0.10) / R - COST / 100 * e / R
            if c[i] < s or i - t >= 15: return (c[i] - e) / R - COST / 100 * e / R
        else:
            if left == 1.0 and h[i] >= e * 1.10: got += 0.5 * (e * 0.10) / R; left = 0.5
            line = max(s, e10[i]) if best >= e + 0.5 * R else s
            if c[i] < line: return got + left * (c[i] - e) / R - COST / 100 * e / R
    i = min(len(c) - 1, t + 249)
    return got + left * (c[i] - e) / R - COST / 100 * e / R

def with_r(rows, rule):
    out = []
    for x in rows:
        f = F[x['sym']]
        if rule in ('quick', 'half10'): r = custom_exit(f, x['t'], x['e'], x['s'], rule)
        else:
            res = lab8.exit_sim(f, x['t'], x['e'], x['s'], rule)
            if res is None: continue
            r = res[0]
        out.append(dict(x, r=r))
    return out

def acct(lab, sg):
    R = [pf3k(sg, 0.6, seed=x) for x in range(10)]
    print(f"  {lab:52s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)
    return R

EXITS = ('quick', 'half10', 'darvas', 'ema20', 'owner_run3R')
if __name__ == '__main__':
    print(f"New listings in the data: {len(IPOS)}  (universe: {'ALL NSE mainboard' if os.getenv('FULL') else 'Rs 1,000 Cr+ today'})")
    SETS = {
        'LH listing-day high, 5% stop': LH('f5'), 'LH listing-day high, 8% stop': LH('f8'),
        'LH listing-day high, 5% stop, first 60 sessions': LH('f5', N=60),
        'LH listing-day high, 5% stop, NO market filter': LH('f5', mkt=False),
        'LM strong listing day, stop listing low': LM('own'), 'LM strong listing day, 5% stop': LM('f5'),
        'IB IPO base, stop base low': IB('own'), 'IB IPO base, 5% stop': IB('f5'), 'IB IPO base, no volume rule, 5% stop': IB('f5', volx=0),
        'PB first pullback to 10 EMA, stop day low / 20 EMA': PB('own'),
        'LK after 90-day lock-in, new high, 5% stop': LK('f5'), 'LK after lock-in, stop 20-day low': LK('own'),
    }
    for k, rows in SETS.items():
        print(f"\n== {k}")
        for rule in EXITS:
            print(f"   exit {rule:11s} {stats(with_r(rows, rule))}")
    # lock-in drift: average return of new listings around the 30-day and 90-day anchor unlocks (sessions from listing)
    print("\n== Average move of new listings by age (all listings, no entry rule), median of each stock's return")
    for a, b, lab in ((1, 15, 'sessions 1-15'), (15, 25, '15-25 (30-day anchor unlock ~ session 17-22)'), (25, 55, '25-55'),
                      (55, 70, '55-70 (90-day unlock ~ session 60-63)'), (70, 120, '70-120'), (120, 250, '120-250')):
        rr = [F[s]['c'][b] / F[s]['c'][a] - 1 for s in IPOS if len(F[s]['c']) > b]
        print(f"   {lab:46s} median {100*np.median(rr):+5.1f}%  mean {100*np.mean(rr):+5.1f}%  up {100*np.mean(np.array(rr)>0):3.0f}%  n={len(rr)}")
    print("\n== Accounts (10 seeds): live set + one IPO entry")
    acct('now (live set)', LIVE)
    best = {}
    for k in SETS:
        for rule in ('owner_run3R', 'darvas'):
            best[(k, rule)] = SETS[k]
    for (k, rule), rows in best.items():
        if len(rows) < 25: continue
        acct(f"+ {k[:38]} / {rule}", LIVE + Ssig(rows, rule, 'IPO'))
