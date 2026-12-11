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

def portfolio(signals, K=8, cap_frac=0.18, start='2019-01-01', swap=None, prio='rand', seed=0, cold=None):
    rnd = random.Random(seed)
    by_date = defaultdict(list)
    for sg in signals: by_date[sg['date']].append(dict(sg, prio=rnd.random()))
    cash = 1.0; open_ = {}; curve = []; taken = swaps = 0; peak = 1.0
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
        peak = max(peak, val); cold_f = 1.0
        if cold and val < peak * (1 - cold[0]): cold_f = cold[1]
        key = (lambda x: (-x['score'], -x['prio'])) if prio == 'score' else (lambda x: -x['prio'])
        for sg in sorted(by_date.get(d, []), key=key):
            if sg['sym'] in open_: continue
            r_ = reg(d)
            rp = (CURF if sg['kind'] == 'CUR' else REGF).get(r_, 1.0) * cold_f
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

import daily8
S_, _ = daily8.load(); IX_ = S_['NIFTY500']; IXC = dict(zip(list(IX_[0]), IX_[1][:, 3]))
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

if __name__ == '__main__':
    NOCUR = D2 + PEG + DV4 + DVP
    pos = lambda xs, m=0: [x for x in xs if x['kind'] not in ('CUR', 'D2', 'D0', 'PEG') or x['score'] >= m]
    curr = {(r['sym'], r['t']): r['r'] for r in P8 if r['kind'] == 'CUR'}
    C2 = [dict(x, score=-9, hands=hands(x['sym'], curr[(x['sym'], x['t'])], x['t'])[0]) for x in CUR if x['score'] >= 2]
    LIVE = pos(NOCUR) + [x for x in C2 if x['hands'] != 'WEAK']
    kw = dict(K='reg', prio='score', swap=(10, 0.5), seeds=10)
    run('Live rules now', LIVE, **kw)
    for dd, f in ((0.05, 0.5), (0.08, 0.5), (0.10, 0.5), (0.12, 0.5), (0.08, 0.75), (0.15, 0.5)):
        run(f'+ half size while {dd*100:.0f}%+ below the account high' if f == 0.5 else f'+ x{f} while {dd*100:.0f}%+ below the high', LIVE, cold=(dd, f), **kw)
