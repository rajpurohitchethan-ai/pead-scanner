"""Owner, 26 Dec (Quick Heal tweet): "the faster the momentum, the tighter the exit" - once a trade is stretched far
above its 10 EMA, exit on a break of the previous day's low instead of waiting for the 10 / 20 EMA close.
Variants on top of each trade's own exit (PEAD exit for PEAD/PEG, Darvas exit for Darvas):
  stretch X  = the previous close was X% or more above its 10 EMA (X = 10 / 15 / 20 / 25)
  intraday   = sell when today's low breaks the previous day's low (fill = min(open, previous low))
  close      = sell when today's close is under the previous day's low
  all / half = sell the whole position, or half (the rest keeps the normal exit)
Per trade R and the 10-seed account, 0.6% cost."""
import numpy as np
import lab8
from gemini_tests2 import *

_orig = lab8.exit_path

def pdl_path(f, t, e, stop, base_rule, X, mode, part, max_hold=250):
    p, flag = _orig(f, t, e, stop, base_rule, max_hold)
    if not p: return p, flag
    o, h, l, c, e10 = f['o'], f['h'], f['l'], f['c'], f['e10']
    end = p[-1][0]
    left = 1.0; out = []
    for (i, fr, px) in p:
        pass
    j = None
    for i in range(t + 2, end + 1):
        if c[i - 1] >= e10[i - 1] * (1 + X / 100) and c[i - 1] > e:          # stretched and in profit
            hit = (l[i] < l[i - 1]) if mode == 'intraday' else (c[i] < l[i - 1])
            if hit: j = i; break
    if j is None: return p, flag
    px = min(o[j], l[j - 1]) if mode == 'intraday' else c[j]
    fills = [x for x in p if x[0] < j]
    left = 1.0 - sum(x[1] for x in fills)
    if left <= 1e-9: return p, flag
    if part == 'all':
        fills.append((j, left, px)); return fills, False
    # half: sell half of what is left now, the rest follows the normal path after j
    sell = left / 2
    fills.append((j, sell, px))
    rest = [x for x in p if x[0] >= j]
    k = left - sell
    tot = sum(x[1] for x in rest)
    fills += [(i, fr * k / tot, q) for (i, fr, q) in rest]
    return fills, flag

def exit_path(f, t, e, stop, rule, max_hold=250):
    if isinstance(rule, str) and rule.startswith('PDL|'):
        _, base, X, mode, part = rule.split('|')
        return pdl_path(f, t, e, stop, base, float(X), mode, part, max_hold)
    return _orig(f, t, e, stop, rule, max_hold)
lab8.exit_path = exit_path

def r_of(sg, rule):
    f = F[sg['sym']]; p, _ = lab8.exit_path(f, sg['t'], sg['e'], sg['s'], rule)
    if not p: return None
    R = sg['e'] - sg['s']
    return sum(fr * (px - sg['e']) for _, fr, px in p) / R - COST / 100 * sg['e'] / R

COST = 0.6
def stat(rows, ruleof):
    r = np.array([x for x in (r_of(s, ruleof(s)) for s in rows) if x is not None])
    new = np.array([x for s in rows if s['date'] >= '2024-01-01' for x in [r_of(s, ruleof(s))] if x is not None])
    return f"n={len(r)} won {100*np.mean(r>0):3.0f}% avg {r.mean():+.2f}R (2024-26 {new.mean():+.2f}R) best {r.max():+.1f}R"

def acct(lab, sg):
    R = [pf3(sg, 0.6, seed=x) for x in range(10)]
    print(f"  {lab:46s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)

if __name__ == '__main__':
    kinds = sorted({x['kind'] for x in LIVE})
    print("== Per trade, by setup (own exit vs previous-day-low exit when stretched)")
    for k in kinds:
        rows = [x for x in LIVE if x['kind'] == k]
        print(f"  {k}: own exit {stat(rows, lambda s: s['rule'])}")
        for X in (15, 20):
            for mode in ('intraday', 'close'):
                for part in ('all', 'half'):
                    print(f"     stretch {X}% {mode:8s} {part:4s}: {stat(rows, lambda s, X=X, m=mode, pt=part: f'PDL|{s['rule']}|{X}|{m}|{pt}')}")
    print("\n== Accounts (all setups switched together)")
    acct('now (own exits)', LIVE)
    for X in (10, 15, 20, 25):
        for mode in ('intraday', 'close'):
            for part in ('all', 'half'):
                acct(f'PDL exit, stretch {X}%, {mode}, sell {part}', [dict(s, rule=f"PDL|{s['rule']}|{X}|{mode}|{part}") for s in LIVE])
