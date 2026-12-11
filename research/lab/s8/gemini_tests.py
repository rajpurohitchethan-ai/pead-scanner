"""Owner, 9 Dec: Gemini's review. (1) costs 0.25% -> 0.6% / 1.0% round trip, (2) a portfolio heat cap on open risk,
(3) the swap rule's evicted trades vs their replacements. Live rule set, one account, 10 seeds."""
import random, numpy as np
from collections import defaultdict
import port10f as PF, lab8
from port10f import *
curr = {(r['sym'], r['t']): r['r'] for r in P8 if r['kind'] == 'CUR'}
pos = lambda xs: [x for x in xs if x['kind'] not in ('CUR', 'D2', 'D0', 'PEG') or x['score'] >= 0]
W = [dict(x, score=-9) for x in CUR if x['score'] >= 2 and hands(x['sym'], curr[(x['sym'], x['t'])], x['t'])[0] != 'WEAK']
LIVE = pos(D2 + PEG + DV4 + DVP) + W
def pf3(signals, cost, heat=None, swap=(10, 0.5), seed=0, log=None):
    rnd = random.Random(seed); by = defaultdict(list)
    for sg in signals: by[sg['date']].append(dict(sg, prio=rnd.random()))
    cash = 1.0; op = {}; curve = []
    for d in CAL:
        if d < '2019-01-01': continue
        for sym in list(op):
            p = op[sym]
            while p['fills'] and p['fills'][0][0] == d:
                _, fr, px = p['fills'].pop(0); sh = p['sh0'] * fr; cash += sh * px * (1 - cost / 200); p['sh'] -= sh
            if not p['fills'] or p['sh'] <= 1e-12: del op[sym]
        val = cash
        for sym, p in op.items():
            i = p['idx'].get(d); px = F[sym]['c'][i] if i is not None else p['last']; p['last'] = px; val += p['sh'] * px
            if i is not None: p['held'] = i - p['t0']; p['best'] = max(p['best'], px)
        r_ = reg(d); rnow = lambda p: (p['last'] - p['e']) / (p['e'] - p['s'])
        stop_now = lambda p: p['e'] if p['best'] >= p['e'] + (p['e'] - p['s']) else p['s']      # cost after +1R
        for sg in sorted(by.get(d, []), key=lambda x: (-x['score'], -x['prio'])):
            if sg['sym'] in op: continue
            rp = (CURF if sg['kind'] == 'CUR' else REGF).get(r_, 1.0)
            if not rp: continue
            K = 8 if r_ == 'BULL' else 5
            if heat:
                cap = heat.get(r_, 99)
                open_risk = sum(max(0, p['last'] - stop_now(p)) * p['sh'] for p in op.values()) / val * 100
                if open_risk + rp > cap: continue
            if len(op) >= K:
                c = [(rnow(p), s_) for s_, p in op.items() if p['held'] >= swap[0] and rnow(p) < swap[1]]
                if not c: continue
                _, o = min(c); p = op.pop(o); cash += p['sh'] * p['last'] * (1 - cost / 200)
                if log is not None: log.append(dict(sym=o, t=p['idx'].get(d), e=p['e'], s=p['s'], fills=p['allf'], out=p['last'], new=sg))
            path, _ = lab8.exit_path(F[sg['sym']], sg['t'], sg['e'], sg['s'], sg['rule'])
            if not path: continue
            f = F[sg['sym']]; sh = min(val * rp / 100 / (sg['e'] - sg['s']), val * 0.18 / sg['e'])
            cst = sh * sg['e'] * (1 + cost / 200)
            if cst > cash: sh = cash / (sg['e'] * (1 + cost / 200)); cst = cash
            if sh <= 0: continue
            cash -= cst
            fl = [(f['d'][i], fr, px) for i, fr, px in path]
            op[sg['sym']] = dict(sh0=sh, sh=sh, e=sg['e'], s=sg['s'], last=sg['e'], best=sg['e'], t0=sg['t'], held=0, fills=list(fl), allf=fl,
                                 idx={x: j for j, x in enumerate(f['d'][sg['t']:sg['t'] + 260], sg['t'])})
        curve.append((d, cash + sum(p['sh'] * p['last'] for p in op.values())))
    v = np.array([x[1] for x in curve]); yrs = len(v) / 248; byy = {}
    for d, x in curve: byy.setdefault(d[:4], [x, x])[1] = x
    yr = {y: b / a - 1 for y, (a, b) in byy.items()}
    rec = (np.prod([1 + yr.get(y, 0) for y in ('2024', '2025', '2026')]) ** (1 / 2.95) - 1) * 100
    return dict(cagr=(v[-1] ** (1 / yrs) - 1) * 100, dd=(1 - v / np.maximum.accumulate(v)).max() * 100, rec=rec)
def run3(lab, **kw):
    R = [pf3(LIVE, seed=s, **kw) for s in range(10)]
    print(f"  {lab:48s} CAGR {np.mean([r['cagr'] for r in R]):+5.1f}% [{min(r['cagr'] for r in R):+5.1f}..{max(r['cagr'] for r in R):+5.1f}]  worst fall {np.mean([r['dd'] for r in R]):3.0f}% [{max(r['dd'] for r in R):3.0f}]  2024-26 {np.mean([r['rec'] for r in R]):+5.1f}%/yr", flush=True)
print("== 1. costs (round trip: brokerage, STT, stamp, slippage)")
for c in (0.25, 0.6, 1.0): run3(f"cost {c}% a round trip", cost=c)
print("== 2. portfolio heat cap (open risk to today's stop, % of the account)")
run3("no cap (now), cost 0.6%", cost=0.6)
run3("cap 6% Bull / 4% Mixed, cost 0.6%", cost=0.6, heat={'BULL': 6, 'MIXED': 4, 'BEAR': 4})
run3("cap 7.5% Bull / 4% Mixed, cost 0.6%", cost=0.6, heat={'BULL': 7.5, 'MIXED': 4, 'BEAR': 4})
print("== 3. the swap rule: evicted trades vs the trades that replaced them (cost 0.6%)")
log = []; pf3(LIVE, cost=0.6, seed=0, log=log)
def after(sym, t, k, e, s):
    f = F[sym]
    if t is None or t + k >= len(f['c']): return None
    return (f['c'][t + k] - f['c'][t]) / (e - s)
ev20 = [after(x['sym'], x['t'], 20, x['e'], x['s']) for x in log]; ev40 = [after(x['sym'], x['t'], 40, x['e'], x['s']) for x in log]
rk = lambda a: np.array([z for z in a if z is not None])
rep = []
for x in log:
    sg = x['new']; p, _ = lab8.exit_path(F[sg['sym']], sg['t'], sg['e'], sg['s'], sg['rule'])
    if p: rep.append(sum(fr * (px - sg['e']) / (sg['e'] - sg['s']) for _, fr, px in p))
a20, a40, rr = rk(ev20), rk(ev40), np.array(rep)
print(f"  swaps: {len(log)}")
print(f"  evicted trade, had it been held from the swap day: +20 sessions {a20.mean():+.2f}R (above +2R: {100 * (a20 >= 2).mean():.0f}%), +40 sessions {a40.mean():+.2f}R (above +2R: {100 * (a40 >= 2).mean():.0f}%)")
print(f"  the replacement trade, full result with its exit rule: {rr.mean():+.2f}R (won {100 * (rr > 0).mean():.0f}%)")
