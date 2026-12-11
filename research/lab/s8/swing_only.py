"""Owner, 9 Dec: swing-trade only Darvas-style setups (Humble / Ziddi in a trending sector, Darvas 4% day, pullback),
normal vs concentrated bets. One account, 0.6% cost, market gauge sizing as live, 10 seeds."""
import random, pickle, numpy as np
from collections import defaultdict
from gemini_tests2 import LIVE, F, CAL, reg, REGF, CURF, DV4, DVP
import lab8
def pf(signals, cost=0.6, K_bull=8, K_other=5, mult=1.0, cap=0.18, seed=0):
    rnd = random.Random(seed); by = defaultdict(list)
    for sg in signals: by[sg['date']].append(dict(sg, prio=rnd.random()))
    cash = 1.0; op = {}; curve = []; n = 0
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
            if i is not None: p['held'] = i - p['t0']
        r_ = reg(d); rnow = lambda p: (p['last'] - p['e']) / (p['e'] - p['s'])
        for sg in sorted(by.get(d, []), key=lambda x: (-x['score'], -x['prio'])):
            if sg['sym'] in op: continue
            rp = (CURF if sg['kind'] == 'CUR' else REGF).get(r_, 1.0) * mult
            if not rp: continue
            K = K_bull if r_ == 'BULL' else K_other
            if len(op) >= K:
                c = [(rnow(p), s_) for s_, p in op.items() if p['held'] >= 10 and rnow(p) < 0.5]
                if not c: continue
                _, o = min(c); p = op.pop(o); cash += p['sh'] * p['last'] * (1 - cost / 200)
            path, _ = lab8.exit_path(F[sg['sym']], sg['t'], sg['e'], sg['s'], sg['rule'])
            if not path: continue
            f = F[sg['sym']]; sh = min(val * rp / 100 / (sg['e'] - sg['s']), val * cap / sg['e'])
            cst = sh * sg['e'] * (1 + cost / 200)
            if cst > cash: sh = cash / (sg['e'] * (1 + cost / 200)); cst = cash
            if sh <= 0: continue
            cash -= cst; n += 1
            op[sg['sym']] = dict(sh0=sh, sh=sh, e=sg['e'], s=sg['s'], last=sg['e'], t0=sg['t'], held=0,
                                 fills=[(f['d'][i], fr, px) for i, fr, px in path], idx={x: j for j, x in enumerate(f['d'][sg['t']:sg['t'] + 260], sg['t'])})
        curve.append((d, cash + sum(p['sh'] * p['last'] for p in op.values())))
    v = np.array([x[1] for x in curve]); byy = {}
    for d, x in curve: byy.setdefault(d[:4], [x, x])[1] = x
    yr = {y: b / a - 1 for y, (a, b) in byy.items()}
    rec = (np.prod([1 + yr.get(y, 0) for y in ('2024', '2025', '2026')]) ** (1 / 2.95) - 1) * 100
    return dict(cagr=(v[-1] ** (1 / (len(v) / 248)) - 1) * 100, dd=(1 - v / np.maximum.accumulate(v)).max() * 100, rec=rec, yr=yr, n=n / (len(v) / 248))
U = pickle.load(open('sumit_sig.pkl', 'rb'))
def sumit(setups, rule, trend=True):
    return [dict(sym=x['sym'], t=x['t'], date=x['date'], e=x['e'], s=x['s'], rule=rule, kind=x['setup'], score=(x['ind'] or 0) / 100)
            for x in U if x['setup'] in setups and x['rule'] == 'darvas' and (not trend or (x['ind'] is not None and x['ind'] >= 67))]
DVt = [x for x in DV4 + DVP]
HZ10 = sumit(('HUMBLE', 'ZIDDI'), 'darvas'); HZ20 = sumit(('HUMBLE', 'ZIDDI'), 'darvas_ema20')
Z20 = sumit(('ZIDDI',), 'darvas_ema20'); H20 = sumit(('HUMBLE',), 'darvas_ema20')
NORMAL = dict(); CONC = dict(K_bull=4, K_other=3, mult=2.0, cap=0.30)
VAR = [
 ('Your full system now (reference)', LIVE, NORMAL),
 ('Darvas 4% day + pullback only', DVt, NORMAL),
 ('  same, concentrated (4 stocks, 2x risk)', DVt, CONC),
 ('Humble + Ziddi, trending sector, 10 EMA trail', HZ10, NORMAL),
 ('Humble + Ziddi, trending sector, 20 EMA trail', HZ20, NORMAL),
 ('  same, concentrated (4 stocks, 2x risk)', HZ20, CONC),
 ('Ziddi only, trending sector, 20 EMA', Z20, NORMAL),
 ('Humble only, trending sector, 20 EMA', H20, NORMAL),
 ('All Darvas-style together', DVt + HZ20, NORMAL),
 ('  same, concentrated (4 stocks, 2x risk)', DVt + HZ20, CONC),
]
for lab, sigs, kw in (VAR if __name__ == "__main__" else []):
    R = [pf(sigs, seed=s, **kw) for s in range(10)]
    yrs = ' '.join(f"{y[2:]}:{np.mean([r['yr'].get(y, 0) for r in R]) * 100:+4.0f}" for y in [str(y) for y in range(2019, 2027)])
    print(f"{lab:46s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  fall {np.mean([r['dd'] for r in R]):3.0f}% (max {max(r['dd'] for r in R):3.0f})  24-26 {np.mean([r['rec'] for r in R]):5.1f}%  buys/yr {np.mean([r['n'] for r in R]):4.0f} | {yrs}", flush=True)
