"""Owner, 8 Dec. Test 5: PEAD stop-to-cost (and trail start) at +1R vs +1.25R vs +1.5R vs +1R only from session 4.
Test 6: what to do with open trades when the market gauge drops (Bull->Mixed, Mixed->Bear), separately.
One account, live rules (port10f LIVE set as in vcp_port: day 2, gap, Darvas 4%, Darvas pullback, waiting PEAD at
evidence +2 and not weak hands), 10 seeds; trade-level profit factor over the same signals."""
import random, numpy as np
from collections import defaultdict
import port10f as PF
from port10f import *
import lab8
curr = {(r['sym'], r['t']): r['r'] for r in P8 if r['kind'] == 'CUR'}
pos = lambda xs: [x for x in xs if x['kind'] not in ('CUR', 'D2', 'D0', 'PEG') or x['score'] >= 0]
W = [dict(x, score=-9) for x in CUR if x['score'] >= 2 and hands(x['sym'], curr[(x['sym'], x['t'])], x['t'])[0] != 'WEAK']
LIVE = pos(D2 + PEG + DV4 + DVP) + W
VAR = {'owner_run3R': (1.0, 0), 'k125': (1.25, 0), 'k150': (1.5, 0), 'k100d3': (1.0, 3)}
def path2(f, t, e, stop, rule, max_hold=250):
    if rule not in VAR: return lab8.exit_path(f, t, e, stop, rule, max_hold)
    k, dmin = VAR[rule]
    c, e10, e20, e50 = f['c'], f['e10'], f['e20'], f['e50']
    R = e - stop; n = len(c); end = min(n - 1, t + max_hold)
    if R <= 0 or end <= t: return None, None
    fills, left, armed, best = [], 1.0, False, e
    for i in range(t + 1, end + 1):
        x = c[i]; best = max(best, x)
        if not armed:
            if x < stop: fills.append((i, 1.0, x)); return fills, False
            if x >= e + k * R and i - t >= dmin: armed = True
            continue
        slow = best >= e + 3 * R
        fast, rest = (e20[i], e50[i]) if slow else (e10[i], e20[i])
        if x < e or x < rest: fills.append((i, left, x)); return fills, False
        if left == 1.0 and x < fast: fills.append((i, 0.5, x)); left = 0.5
    fills.append((end, left, c[end])); return fills, True
PF.exit_path = path2
def trade_R(sg, rule):
    f = F[sg['sym']]; p, _ = path2(f, sg['t'], sg['e'], sg['s'], rule)
    if not p: return None
    R = sg['e'] - sg['s']
    return sum(fr * (px - sg['e']) / R for _, fr, px in p) - lab8.COST / 100 * sg['e'] / R, p
def tstats(rs):
    a = np.array(rs); w, l = a[a > 0].sum(), -a[a < 0].sum()
    return f"n={len(a)} {a.mean():+.2f}R won {100 * (a > 0).mean():.0f}% PF {w / l if l else 0:.2f}"
print("==== Test 5: PEAD trades (day 2, gap, waiting entries in the live set); trade level, then one account")
pead = [x for x in LIVE if x['rule'] == 'owner_run3R']
for rule, lab in (('owner_run3R', 'stop to cost at +1R (now)'), ('k125', 'at +1.25R'), ('k150', 'at +1.5R'), ('k100d3', 'at +1R, only from session 4')):
    out = {}
    for per, cond in (('2019-23', lambda d: d < '2024'), ('2024-26', lambda d: d >= '2024')):
        out[per] = tstats([r[0] for r in (trade_R(x, rule) for x in pead if cond(x['date'])) if r])
    print(f"  {lab:32s} 2019-23 {out['2019-23']} | 2024-26 {out['2024-26']}")
# +1R breakeven exits that later reached +2R / +3R (now-rule)
be = later2 = later3 = 0
for x in pead:
    r = trade_R(x, 'owner_run3R')
    if not r: continue
    R_, p = r; f = F[x['sym']]; e, R = x['e'], x['e'] - x['s']
    reached = f['c'][x['t'] + 1:p[-1][0] + 1].max() >= e + R if p[-1][0] > x['t'] else False
    if reached and R_ <= 0.1:
        be += 1; j = p[-1][0]; fut = f['c'][j + 1:j + 61]
        later2 += bool(len(fut) and fut.max() >= e + 2 * R); later3 += bool(len(fut) and fut.max() >= e + 3 * R)
print(f"  Reached +1R then went out at about cost: {be} of {len(pead)} PEAD trades; within 60 sessions after, {later2} ({100 * later2 / max(be, 1):.0f}%) closed above +2R and {later3} ({100 * later3 / max(be, 1):.0f}%) above +3R")
kw = dict(K='reg', prio='score', swap=(10, 0.5), seeds=10)
for rule, lab in (('owner_run3R', 'stop to cost at +1R (now)'), ('k125', 'at +1.25R'), ('k150', 'at +1.5R'), ('k100d3', 'at +1R, only from session 4')):
    run('account: ' + lab, [dict(x, rule=rule) if x['rule'] == 'owner_run3R' else x for x in LIVE], **kw)

print("\n==== Test 6: market gauge drops while trades are open (sell at that day's close)")
def portfolio2(signals, down, K='reg', cap_frac=0.18, start='2019-01-01', swap=(10, 0.5), seed=0, **_):
    rnd = random.Random(seed); by_date = defaultdict(list)
    for sg in signals: by_date[sg['date']].append(dict(sg, prio=rnd.random()))
    cash = 1.0; open_ = {}; curve = []; taken = forced = events = 0; prev = None
    for d in CAL:
        if d < start: continue
        for sym in list(open_):
            p = open_[sym]
            while p['fills'] and p['fills'][0][0] == d:
                _, frac, px = p['fills'].pop(0); sh = p['sh0'] * frac; cash += sh * px * (1 - COST / 200); p['sh'] -= sh
            if not p['fills'] or p['sh'] <= 1e-12: del open_[sym]
        val = cash
        for sym, p in open_.items():
            i = p['idx'].get(d); px = F[sym]['c'][i] if i is not None else p['last']; p['last'] = px; val += p['sh'] * px
            if i is not None: p['held'] = i - p['t0']
        r_ = reg(d)
        rnow = lambda p: (p['last'] - p['e']) / (p['e'] - p['s'])
        tr = 'BM' if (prev == 'BULL' and r_ == 'MIXED') else 'MB' if (prev in ('BULL', 'MIXED') and r_ == 'BEAR') else None
        act = down.get(tr) if tr else None
        if act and open_:
            events += 1
            if act == 'limit':   out = [s for s, _ in sorted(open_.items(), key=lambda kv: rnow(kv[1]))][:max(0, len(open_) - 5)]
            elif act == 'cut05': out = [s for s, p in open_.items() if rnow(p) < 0.5]
            elif act == 'cut0':  out = [s for s, p in open_.items() if rnow(p) < 0]
            elif act == 'all':   out = list(open_)
            else: out = []
            for s in out:
                p = open_.pop(s); cash += p['sh'] * p['last'] * (1 - COST / 200); forced += 1
        if r_: prev = r_
        for sg in sorted(by_date.get(d, []), key=lambda x: (-x['score'], -x['prio'])):
            if sg['sym'] in open_: continue
            rp = (CURF if sg['kind'] == 'CUR' else REGF).get(r_, 1.0)
            if not rp: continue
            Kd = 8 if r_ == 'BULL' else 5
            if len(open_) >= Kd:
                cands = [(rnow(p), s_) for s_, p in open_.items() if p['held'] >= swap[0] and rnow(p) < swap[1]]
                if not cands: continue
                _, o = min(cands); p = open_.pop(o); cash += p['sh'] * p['last'] * (1 - COST / 200)
            path, _ = path2(F[sg['sym']], sg['t'], sg['e'], sg['s'], sg['rule'])
            if not path: continue
            f = F[sg['sym']]; sh = min(val * rp / 100 / (sg['e'] - sg['s']), val * cap_frac / sg['e'])
            cost = sh * sg['e'] * (1 + COST / 200)
            if cost > cash: sh = cash / (sg['e'] * (1 + COST / 200)); cost = cash
            if sh <= 0: continue
            cash -= cost; taken += 1
            open_[sg['sym']] = dict(sh0=sh, sh=sh, e=sg['e'], s=sg['s'], last=sg['e'], t0=sg['t'], held=0, fills=[(f['d'][i], fr, px) for i, fr, px in path],
                                    idx={x: j for j, x in enumerate(f['d'][sg['t']:sg['t'] + 260], sg['t'])})
        curve.append((d, cash + sum(p['sh'] * p['last'] for p in open_.values())))
    v = np.array([x[1] for x in curve]); yrs = len(v) / 248; byy = {}
    for d, x in curve: byy.setdefault(d[:4], [x, x])[1] = x
    yr = {y: b / a - 1 for y, (a, b) in byy.items()}
    rec = (np.prod([1 + yr.get(y, 0) for y in ('2024', '2025', '2026')]) ** (1 / 2.95) - 1) * 100
    return dict(cagr=(v[-1] ** (1 / yrs) - 1) * 100, dd=(1 - v / np.maximum.accumulate(v)).max() * 100, rec=rec, forced=forced, events=events, yr=yr)
def run6(lab, down):
    R = [portfolio2(LIVE, down, seed=s) for s in range(10)]
    yl = ' '.join(f"{y[2:]}:{np.mean([r['yr'].get(y, 0) for r in R]) * 100:+.0f}%" for y in sorted(R[0]['yr']))
    print(f"  {lab:52s} CAGR {np.mean([r['cagr'] for r in R]):+5.1f}% [{min(r['cagr'] for r in R):+5.1f}..{max(r['cagr'] for r in R):+5.1f}] worst fall {np.mean([r['dd'] for r in R]):3.0f}% [{max(r['dd'] for r in R):3.0f}] 2024-26 {np.mean([r['rec'] for r in R]):+5.1f}%/yr sold {np.mean([r['forced'] for r in R]):.0f} on {np.mean([r['events'] for r in R]):.0f} drops | {yl}", flush=True)
ch = [(d, (REG.get(d) or {}).get('reg')) for d in CAL if d >= '2019-01-01']
bm = sum(1 for (a, x), (b, y) in zip(ch, ch[1:]) if x == 'BULL' and y == 'MIXED'); mb = sum(1 for (a, x), (b, y) in zip(ch, ch[1:]) if x in ('BULL', 'MIXED') and y == 'BEAR')
print(f"  gauge drops 2019-2026: Bull->Mixed {bm}, to Bear {mb}")
run6('do nothing (now)', {})
run6('Bull->Mixed: sell weakest down to 5', {'BM': 'limit'})
run6('Bull->Mixed: sell trades under +0.5R', {'BM': 'cut05'})
run6('to Bear: sell trades under +0.5R', {'MB': 'cut05'})
run6('to Bear: sell trades in loss', {'MB': 'cut0'})
run6('to Bear: sell everything', {'MB': 'all'})
run6('both: sell trades under +0.5R', {'BM': 'cut05', 'MB': 'cut05'})
