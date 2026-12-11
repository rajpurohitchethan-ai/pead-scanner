"""Owner, 5 Dec: 'go for whichever you want, but should help'. One account, 2019-2026, 0.25% costs, regime sizing.
Tests: evidence score as a filter / priority, the result-day close entry, a swap rule at the trade limit."""
import pickle, random, math, sys, time
import numpy as np
from collections import defaultdict
import lab8
from lab8 import exit_path, COST
L = lab8.build(); F, CAL = L['F'], L['CAL']
REG = pickle.load(open('regime.pkl', 'rb'))
P8 = pickle.load(open('pead8_rows.pkl', 'rb'))
H = pickle.load(open('hitday_rows.pkl', 'rb'))
A = pickle.load(open('darvas_rows_A.pkl', 'rb'))
N9 = pickle.load(open('setups9_rows.pkl', 'rb'))
def ok(x): return x is not None and not (isinstance(x, float) and math.isnan(x))
def score(r):
    s = 0
    if ok(r.get('nearhi')): s += r['nearhi'] >= -0.10; s -= r['nearhi'] < -0.25
    if r.get('st2') is not None: s += bool(r['st2'])
    if ok(r.get('rsp')): s += r['rsp'] >= 80; s -= r['rsp'] < 50
    if ok(r.get('run60')): s -= r['run60'] < 0
    if ok(r.get('ind')): s -= r['ind'] < 33
    return int(s)
def peg_feats(r):
    f = F[r['sym']]; t = r['t']; c = f['c']
    st2 = bool(c[t] > f['s50'][t] > f['s150'][t] > f['s200'][t] and f['s200'][t] > f['s200'][t - 20])
    return dict(r, st2=st2, run60=c[t - 1] / c[t - 61] - 1)
near2 = lambda r: r['nearhi'] >= -0.10 and r['react'] >= 2
def sig(r, rule, kind, rf=1.0):
    return dict(sym=r['sym'], t=r['t'], date=F[r['sym']]['d'][r['t']], e=r['e'], s=r['s'], rule=rule, kind=kind, score=score(r), rf=rf)
CUR = [sig(r, 'owner_run3R', 'CUR') for r in P8 if r['kind'] == 'CUR']
D2 = [sig(r, 'owner_run3R', 'D2') for r in P8 if r['kind'] == 'DAY1' and near2(r)]
D0 = [sig(r, 'owner_run3R', 'D0') for r in P8 if r['kind'] == 'DAY0' and near2(r)]
PEG = [sig(peg_feats(r), 'owner_run3R', 'PEG') for r in N9 if r['kind'] == 'PEG']
DV4 = [dict(sym=r['sym'], t=r['t'], date=r['date'], e=r['e'], s=r['s'], rule='darvas', kind='DV4', score=0, rf=1.0) for r in H if r['st2'] and r['risk'] <= 6]
DVP = []
for r in A:
    f = F[r['sym']]; t = f['d'].index(r['date']); e = f['c'][t]
    DVP.append(dict(sym=r['sym'], t=t, date=r['date'], e=e, s=e * (1 - r['risk'] / 100), rule='darvas', kind='DVP', score=0, rf=1.0))
REGF = {'BULL': 1.5, 'MIXED': 0.75, 'BEAR': 0.0}
CURF = {'BULL': 1.5, 'MIXED': 0.5, 'BEAR': 0.0}            # live: waiting PEAD entries half size in a mixed market
def reg(d): return (REG.get(d) or {}).get('reg')

def portfolio(signals, K=8, cap_frac=0.18, start='2019-01-01', swap=None, prio='rand', seed=0):
    rnd = random.Random(seed)
    by_date = defaultdict(list)
    for sg in signals: by_date[sg['date']].append(dict(sg, prio=rnd.random()))
    cash = 1.0; open_ = {}; curve = []; taken = swaps = 0
    for d in CAL:
        if d < start: continue
        for sym in list(open_):
            p = open_[sym]
            while p['fills'] and p['fills'][0][0] == d:
                _, frac, px = p['fills'].pop(0); sh = p['sh0'] * frac
                cash += sh * px * (1 - COST / 200); p['sh'] -= sh
            if not p['fills'] or p['sh'] <= 1e-12: del open_[sym]
        val = cash
        for sym, p in open_.items():
            i = p['idx'].get(d); px = F[sym]['c'][i] if i is not None else p['last']
            p['last'] = px; val += p['sh'] * px
            if i is not None: p['held'] = i - p['t0']
        key = (lambda x: (-x['score'], -x['prio'])) if prio == 'score' else (lambda x: -x['prio'])
        for sg in sorted(by_date.get(d, []), key=key):
            if sg['sym'] in open_: continue
            r_ = reg(d)
            rp = (CURF if sg['kind'] == 'CUR' else REGF).get(r_, 1.0)
            if not rp: continue
            Kd = (8 if r_ == 'BULL' else 5) if K == 'reg' else K
            if len(open_) >= Kd:
                if not swap: continue
                n_min, r_max = swap
                cands = [(((p['last'] - p['e']) / (p['e'] - p['s'])), s_) for s_, p in open_.items()
                         if p['held'] >= n_min and (p['last'] - p['e']) / (p['e'] - p['s']) < r_max]
                if not cands: continue
                _, out = min(cands)
                p = open_.pop(out); cash += p['sh'] * p['last'] * (1 - COST / 200); swaps += 1
            path, _ = exit_path(F[sg['sym']], sg['t'], sg['e'], sg['s'], sg['rule'])
            if not path: continue
            f = F[sg['sym']]
            sh = min(val * rp / 100 / (sg['e'] - sg['s']), val * cap_frac / sg['e'])
            cost = sh * sg['e'] * (1 + COST / 200)
            if cost > cash: sh = cash / (sg['e'] * (1 + COST / 200)); cost = cash
            if sh <= 0: continue
            cash -= cost; taken += 1
            open_[sg['sym']] = dict(sh0=sh, sh=sh, e=sg['e'], s=sg['s'], last=sg['e'], t0=sg['t'], held=0,
                                    fills=[(f['d'][i], fr, px) for i, fr, px in path],
                                    idx={x: j for j, x in enumerate(f['d'][sg['t']:sg['t'] + 260], sg['t'])})
        curve.append((d, cash + sum(p['sh'] * p['last'] for p in open_.values())))
    v = np.array([x[1] for x in curve]); yrs = len(v) / 248
    byy = {}
    for d, x in curve: byy.setdefault(d[:4], [x, x])[1] = x
    yr = {y: b / a - 1 for y, (a, b) in byy.items()}
    rec = (np.prod([1 + yr.get(y, 0) for y in ('2024', '2025', '2026')]) ** (1 / 2.95) - 1) * 100
    return dict(cagr=(v[-1] ** (1 / yrs) - 1) * 100, dd=(1 - v / np.maximum.accumulate(v)).max() * 100, rec=rec, taken=taken, swaps=swaps, yr=yr)

def run(lab, sigs, seeds=6, **kw):
    t0 = time.time(); R = [portfolio(sigs, seed=s, **kw) for s in range(seeds)]
    yl = ' '.join(f"{y[2:]}:{np.mean([r['yr'].get(y, 0) for r in R]) * 100:+.0f}%" for y in sorted(R[0]['yr']))
    print(f"  {lab:58s} CAGR {np.mean([r['cagr'] for r in R]):+5.1f}% [{min(r['cagr'] for r in R):+5.1f}..{max(r['cagr'] for r in R):+5.1f}] "
          f"dip {np.mean([r['dd'] for r in R]):3.0f}% [{max(r['dd'] for r in R):3.0f}] 2024-26 {np.mean([r['rec'] for r in R]):+5.1f}%/yr "
          f"trades {np.mean([r['taken'] for r in R]):.0f} swaps {np.mean([r['swaps'] for r in R]):.0f} | {yl}  ({time.time()-t0:.0f}s)", flush=True)

if __name__ == '__main__':
    NOCUR = D2 + PEG + DV4 + DVP
    pos = lambda xs, m=0: [x for x in xs if x['kind'] not in ('CUR', 'D2', 'D0', 'PEG') or x['score'] >= m]
    H = pos(NOCUR); H1 = H + [x for x in CUR if x['score'] >= 2]
    print('== robustness of the swap rule (H = day 2 / gap / Darvas, PEAD-type score >= 0, best first; 8 bull / 5 else)')
    run('H   no swap', H, K='reg', prio='score', seeds=8)
    for sw in ((5, 0.5), (8, 0.5), (10, 0.5), (12, 0.5), (15, 0.5), (10, 0.3), (10, 0.7), (10, 1.0), (10, 0.0)):
        run(f'H + swap {sw[0]}+ sessions, under {sw[1]:+.1f}R', H, K='reg', prio='score', swap=sw, seeds=8)
    run('H1 (+ waiting PEAD score >= 2) + swap 10 / 0.5', H1, K='reg', prio='score', swap=(10, 0.5), seeds=8)
    run('A-like random order + swap 10 / 0.5 (no score)', NOCUR, K='reg', swap=(10, 0.5), seeds=8)
    print('-- halves (start 2023-01-01 = last 4 years only)')
    run('H   no swap, from 2023', H, K='reg', prio='score', seeds=8, start='2023-01-01')
    run('H + swap 10 / 0.5, from 2023', H, K='reg', prio='score', swap=(10, 0.5), seeds=8, start='2023-01-01')
    run('A live set now, from 2023', D2 + PEG + DV4 + DVP + CUR, K='reg', seeds=8, start='2023-01-01')
