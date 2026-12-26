"""New listings that crossed the box high (or the previous day's high) intraday and closed back below it: what happened next.
Definitions fixed before any result. Event day t = session 3..119 since listing, Rs 5 Cr a day, box = pead_plus.newlist_box (the live rule).
 FAIL  high > box high, close <= box high, open not 3%+ above it.   HELD same but close > box high.
 WAIT  a box, high did not reach it.   (first crossing: no crossing of a box in the 3 sessions before, as in the approved backtest)
PDH version (no box crossing that day): high > yesterday's high, close <= it (FAIL) / close > it (HELD) / not crossed (NONE).
Trades: cost 0.6% round trip, 5% stop judged on the close and PEAD exit (= the approved backtest), also a stop order that works intraday."""
import sys, collections, numpy as np
from base import load
import pead_plus as pp
F, MK, IP = load(); COST = 0.6; rng = np.random.default_rng(1)

def events():
    ev = []
    for s, f in F.items():
        o, h, l, c, to, d = f['o'], f['h'], f['l'], f['c'], f['to'], f['d']; last = -99
        H, Lw = list(h), list(l)
        for t in range(3, min(120, len(c)-1)):
            box = pp.newlist_box(H[max(0, 0):t], Lw[:t], t)
            pdh = 'FAIL' if h[t] > h[t-1] and c[t] <= h[t-1] else 'HELD' if c[t] > h[t-1] else 'NONE'
            k = None
            if box:
                bh = max(h[t-box['days']:t])
                if h[t] > bh: k = 'GAP' if o[t] > bh*1.03 else 'FAIL' if c[t] <= bh else 'HELD'
                else: k = 'WAIT'
            e = dict(sym=s, t=t, d=d[t], box=k, bh=bh if box else None, bl=min(l[t-box['days']:t]) if box else None, pdh=pdh, ph=h[t-1], hi=h[t], lo=l[t], c=c[t], o=o[t],
                     liq=to[t] >= 5, mk=MK.get(d[t], False), ip=IP.get(d[t]), first=t-last >= 3, off=c[t]/h[:t+1].max()-1, last=t-last, buyx=max(o[t], bh) if box else None)
            if k in ('FAIL', 'HELD', 'GAP'): last = t if e['first'] else last
            ev.append(e)
    return ev

def pead(f, i0, e, st, intraday=False, entry_i=None):
    """PEAD exit (lab8 owner_run3R). First checked session = i0. Returns (pct after cost, R, sessions)."""
    c, l, o, e10, e20, e50 = f['c'], f['l'], f['o'], f['e10'], f['e20'], f['e50']; R = e-st; got = 0.; left = 1.; one = False; best = e; n = len(c)
    i = i0
    for i in range(i0, min(n, i0+250)):
        x = c[i]; best = max(best, x)
        if intraday and l[i] <= (st if not one else e) :
            px = min(o[i], st if not one else e) if i > (entry_i if entry_i is not None else -1) else st
            got += left*(px-e); left = 0; break
        if not one:
            if x < st: got += left*(x-e); left = 0; break
            if x >= e+R: one = True
            continue
        slow = best >= e+3*R; fa, re_ = (e20[i], e50[i]) if slow else (e10[i], e20[i])
        if x < e or x < re_: got += left*(x-e); left = 0; break
        if left == 1. and x < fa: got += .5*(x-e); left = .5
    if left: got += left*(c[i]-e)
    p = got/e*100-COST
    return p, p/(R/e*100), i-i0+1

def trade(x, how, stop=5., intraday=False, wait=1):
    """how: box / high = buy-stop next session at the box high / the failed day's high; close = buy that day's close;
    conf = next session's close if above the box high; confh = ... above the failed day's high."""
    f = F[x['sym']]; t = x['t']; o, h, c = f['o'], f['h'], f['c']; n = len(c)
    if how == 'close':
        if t+1 >= n: return None
        e = c[t]; i0 = t+1
    else:
        lv = {'box': x['bh'], 'conf': x['bh'], 'high': x['hi'], 'confh': x['hi'], 'pdh': x['ph']}[how]; u = None
        for j in range(t+1, min(n, t+1+wait)):
            if how.startswith('conf'):
                if c[j] > lv: u = j; break
            elif h[j] > lv:
                u = j; break
        if u is None or u+1 >= n: return None
        if o[u] > lv*1.03 and not how.startswith('conf'): return None
        e = c[u] if how.startswith('conf') else max(o[u], lv); i0 = u+1
        if intraday and not how.startswith('conf'):          # worst case on the entry day: low under the stop counts as stopped
            i0 = u
            p = pead(f, i0, e, e*(1-stop/100), True, entry_i=u)
            return p
    return pead(f, i0, e, e*(1-stop/100), intraday)

def cse(v, syms):
    """standard error clustered by stock"""
    v = np.array(v); m = v.mean(); g = collections.defaultdict(float)
    for x, s in zip(v, syms): g[s] += x-m
    return (sum(q*q for q in g.values()))**.5/len(v)
def L(lab, rows, w=54):
    rows = [r for r in rows if r[1] is not None]
    if not rows: print(f'  {lab:{w}s} n=0'); return
    def st(rs):
        if not rs: return 'n=   0'
        v = np.array([r[1][1] for r in rs]); return f"n={len(v):4d} won {100*np.mean(v>0):3.0f}% {v.mean():+.2f}R"
    v = np.array([r[1][1] for r in rows]); p = np.array([r[1][0] for r in rows]); k = max(1, len(v)//100)
    old = [r for r in rows if r[0]['d'] < '2024']; new = [r for r in rows if r[0]['d'] >= '2024']
    print(f"  {lab:{w}s} {st(rows)} (se {cse(v,[r[0]['sym'] for r in rows]):.2f}) avg {p.mean():+5.1f}% med {np.median(p):+5.1f}% w/o top1% {np.sort(v)[:-k].mean():+.2f}R | 18-23 {st(old)} | 24-26 {st(new)}")

def fwd(lab, rows):
    def one(rs):
        out = []
        for n in (1, 3, 5, 10, 20):
            v = [(F[x['sym']]['c'][x['t']+n]/x['c']-1)*100 for x in rs if x['t']+n < len(F[x['sym']]['c'])]
            out.append(f"{n}d {np.mean(v):+5.2f}%/{np.median(v):+5.2f}% up {100*np.mean(np.array(v)>0):2.0f}%" if v else f'{n}d -')
        return '  '.join(out)
    print(f"  {lab:40s} n={len(rows):5d} stocks {len({x['sym'] for x in rows}):3d}  mean/median  {one(rows)}")
    for a, b, nm in (('0', '2024', '18-23'), ('2024', '9', '24-26')):
        rs = [x for x in rows if a <= x['d'] < b]
        print(f"  {'   '+nm:40s} n={len(rs):5d}                           {one(rs)}")

if __name__ == '__main__':
    ev = events(); print(len(ev), 'listing-days', len(F), 'listings', ev[0]['d'])
    base = [x for x in ev if x['liq'] and x['mk']]
    B = {k: [x for x in base if x['box'] == k and (x['first'] or k == 'WAIT')] for k in ('FAIL', 'HELD', 'WAIT')}
    B['WAIT'] = [x for x in B['WAIT'] if x['last'] > 3]
    print('\n== 1. After the close (market filter on, liquid). Return from that close')
    fwd('all liquid listing-days', base); fwd('BOX FAIL', B['FAIL']); fwd('BOX HELD', B['HELD']); fwd('BOX WAIT', B['WAIT'])
    print('\n== 2. What the next session did')
    for k in ('FAIL', 'HELD', 'WAIT'):
        r = [(x, F[x['sym']], x['t']+1) for x in B[k]]
        for a, b, nm in (('0', '9', 'all'), ('0', '2024', '18-23'), ('2024', '9', '24-26')):
            q = [z for z in r if a <= z[0]['d'] < b]; m = lambda fn: 100*np.mean([fn(*z) for z in q])
            print(f"  {k} {nm:6s} n={len(q):4d} high over the box {m(lambda x,f,i: f['h'][i] > x['bh']):3.0f}%  closes over the box {m(lambda x,f,i: f['c'][i] > x['bh']):3.0f}%  high over that day's high {m(lambda x,f,i: f['h'][i] > x['hi']):3.0f}%  closes over it {m(lambda x,f,i: f['c'][i] > x['hi']):3.0f}%  closes 5%+ up {m(lambda x,f,i: f['c'][i] >= x['c']*1.05):3.0f}%  closes 5%+ down {m(lambda x,f,i: f['c'][i] <= x['c']*.95):3.0f}%")
    print('\n== 3. The approved rule split by how the crossing day closed (buy-stop at the box high that day)')
    T = lambda rows, fn: [(x, fn(x)) for x in rows]
    def rule(x, intr=False):
        f = F[x['sym']]; e = x['buyx']; return pead(f, x['t'] if intr else x['t']+1, e, e*.95, intr, entry_i=x['t'])
    for lab, rows in (('all crossings', B['FAIL']+B['HELD']), ('closed above the box', B['HELD']), ('closed back below (failed)', B['FAIL'])): L(lab, T(rows, rule))
    print('\n== 4. Trades after a FAILED box crossing')
    for intr in (False, True):
        print('  -- 5% stop order working intraday (entry day counted worst case)' if intr else '  -- 5% stop on the close, PEAD exit (as the approved test)')
        L('buy that close', T(B['FAIL'], lambda x: trade(x, 'close', intraday=intr)))
        L('next session: buy-stop at the box high', T(B['FAIL'], lambda x: trade(x, 'box', intraday=intr)))
        L("next session: buy-stop at the failed day's high", T(B['FAIL'], lambda x: trade(x, 'high', intraday=intr)))
        L('within 3 sessions: buy-stop at the box high', T(B['FAIL'], lambda x: trade(x, 'box', wait=3, intraday=intr)))
        L("within 3 sessions: buy-stop at the failed day's high", T(B['FAIL'], lambda x: trade(x, 'high', wait=3, intraday=intr)))
        L('next session close above the box high', T(B['FAIL'], lambda x: trade(x, 'conf', intraday=intr)))
        L("next session close above the failed day's high", T(B['FAIL'], lambda x: trade(x, 'confh', intraday=intr)))
        L('compare HELD: buy that close', T(B['HELD'], lambda x: trade(x, 'close', intraday=intr)))
        L("compare HELD: next session over that day's high", T(B['HELD'], lambda x: trade(x, 'high', intraday=intr)))
        L('compare WAIT: next session buy-stop at the box high', T(B['WAIT'], lambda x: trade(x, 'box', intraday=intr)))
    print('\n== 5. Market filter off (all dates)')
    allf = [x for x in ev if x['liq'] and x['box'] == 'FAIL' and x['first']]
    for w in ('close', 'box', 'high'): L(w, T(allf, lambda x: trade(x, w)))
    ipo = [x for x in B['FAIL'] if x['ip'] is not None]
    for v in (True, False):
        for w in ('close', 'box', 'high'): L(f"NIFTY IPO over its 50 EMA = {v}: {w}", T([x for x in ipo if x['ip'] == v], lambda x: trade(x, w)))
    print('\n== 6. Previous-day-high version (no box crossing that day)')
    P = {k: [x for x in base if x['pdh'] == k and x['box'] not in ('FAIL', 'HELD', 'GAP')] for k in ('FAIL', 'HELD', 'NONE')}
    for k in P: fwd('PDH ' + k, P[k])
    for nm, g in (('within 10% of its high', lambda x: x['off'] > -.10), ('10%+ below its high', lambda x: x['off'] <= -.10)):
        for k in ('FAIL', 'HELD', 'NONE'): fwd(f'PDH {k} {nm}', [x for x in P[k] if g(x)])
    for w in ('close', 'high'):
        L(f'PDH FAIL: {w}', T(P['FAIL'], lambda x: trade(x, w))); L(f'  within 10% of the high: {w}', T([x for x in P['FAIL'] if x['off'] > -.10], lambda x: trade(x, w)))
        L(f'PDH HELD: {w}', T(P['HELD'], lambda x: trade(x, w))); L(f'PDH NONE: {w}', T(P['NONE'], lambda x: trade(x, w)))
