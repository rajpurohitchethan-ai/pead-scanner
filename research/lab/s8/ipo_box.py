"""Owner, 25 Dec (charts IREDA / copper / Encube): the recording's real method = a tight box after listing (or after
the first run), then buy when the price crosses the box high (alert on the high, intraday fill), stop under the box.
Every box in the first N sessions, not just the first one. Full NSE mainboard data, 0.6% cost.
Box: k sessions (3..maxk) whose high-low range is <= W%, the box high within 5% of the high since listing (the stock is
at its highs, not falling), the day before the breakout still inside the box. Entry fill = max(open, box high) on the
first day whose high crosses the box high ('trigger'), or that day's close ('close'). Stop = box low (skip > 12%) or 5%."""
import numpy as np, collections
import lab8
from ipo_lab import F, IPOS, LIVE, pf3k, Ssig, stats, custom_exit, liquid, mk
from small_gain import tpath
COST = 0.6

def boxes(N=120, maxk=20, W=15, stopk='box', entry='trigger', mkt=True, mink=3, first_only=False, volx=0):
    rows = []
    for s in IPOS:
        f = F[s]; o, h, l, c, v = f['o'], f['h'], f['l'], f['c'], f['v']
        t = mink; last = -99
        while t < min(N, len(c) - 1):
            done = False
            for k in range(min(maxk, t), mink - 1, -1):          # longest qualifying box ending at t-1
                bh = h[t - k:t].max(); bl = l[t - k:t].min()
                if (bh / bl - 1) * 100 > W: continue
                if bh < h[:t].max() * 0.95: continue               # box at the highs since listing
                if h[t] > bh and c[t - 1] <= bh:
                    if t - last < 3: break
                    if not liquid(f, t) or not mk(f, t, mkt): break
                    if volx and v[t] < volx * np.mean(v[t - k:t]): break
                    e = max(o[t], bh) if entry == 'trigger' else c[t]
                    if entry == 'trigger' and o[t] > bh * 1.03: break  # gapped far above: skip, no chase
                    st = bl if stopk == 'box' else e * 0.95
                    risk = (e / st - 1) * 100
                    if 0.5 < risk <= 12:
                        rows.append(dict(sym=s, t=t, date=f['d'][t], e=e, s=st, risk=risk, age=t, k=k)); last = t; done = True
                break
            if done and first_only: break
            t += 1
    return rows

def with_r(rows, rule):
    out = []
    for x in rows:
        f = F[x['sym']]
        if rule in ('quick', 'half10'): r = custom_exit(f, x['t'], x['e'], x['s'], rule)
        elif rule.startswith('T'):
            T = float(rule[1:]); p = tpath(f, x['t'], x['e'], x['s'], T, 10); r = (p[0][2] - x['e']) / (x['e'] - x['s']) - COST / 100 * x['e'] / (x['e'] - x['s'])
        else:
            res = lab8.exit_sim(f, x['t'], x['e'], x['s'], rule)
            if res is None: continue
            r = res[0]
        out.append(dict(x, r=r))
    return out

def pct(rows, rule):
    rr = with_r(rows, rule); return np.mean([x['r'] * x['risk'] for x in rr]) if rr else float('nan')

def acct(lab, sg):
    R = [pf3k(sg, 0.6, seed=x) for x in range(10)]
    print(f"  {lab:56s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)

if __name__ == '__main__':
    base = boxes()
    print("Check the owner's examples (box breakouts found):")
    for s in ('IREDA', 'WAAREEENER', 'KAYNES', 'HAPPSTMNDS', 'EMCURE', 'ATHERENERG'):
        print(f"   {s}: " + ', '.join(f"day {x['age']} ({x['date']}) box {x['k']}d buy {x['e']:.1f} stop {x['s']:.1f}" for x in base if x['sym'] == s))
    V = {'box <=15%, 3-20 days, box stop, trigger entry (base)': base,
         'same, entry at the close instead': boxes(entry='close'),
         'same, 5% stop': boxes(stopk='f5'),
         'box <=10%': boxes(W=10), 'box <=25%': boxes(W=25),
         'first 30 sessions only': boxes(N=30), 'first 250 sessions': boxes(N=250),
         'first box only (per stock)': boxes(first_only=True),
         'volume 1.5x the box average': boxes(volx=1.5),
         'NO market filter': boxes(mkt=False)}
    for lab, rows in V.items():
        print(f"\n== {lab}")
        for rule in ('T6', 'T8', 'quick', 'half10', 'darvas', 'ema20', 'owner_run3R'):
            nm = {'T6': '+6% target', 'T8': '+8% target', 'quick': '+10% target', 'half10': 'half at +10%, rest 10 EMA'}.get(rule, rule)
            print(f"   exit {nm:26s} {stats(with_r(rows, rule))}  avg {pct(rows, rule):+5.1f}% a trade")
    print("\n== By age at breakout (base set, PEAD exit / half at +10%)")
    for a, b in ((3, 10), (11, 25), (26, 60), (61, 120)):
        g = [x for x in base if a <= x['age'] <= b]
        print(f"   age {a:3d}-{b:3d}  PEAD {stats(with_r(g, 'owner_run3R'))}")
        print(f"   {'':12s} half10 {stats(with_r(g, 'half10'))}")
    print("\n== Accounts (10 seeds)")
    acct('now (live set)', LIVE)
    for lab in ('box <=15%, 3-20 days, box stop, trigger entry (base)', 'same, 5% stop', 'first box only (per stock)', 'NO market filter', 'volume 1.5x the box average'):
        for rule in ('owner_run3R', 'darvas'):
            acct(f"+ {lab[:40]} / {rule}", LIVE + Ssig(V[lab], rule, 'IPO'))
    acct('only base boxes, PEAD exit', Ssig(base, 'owner_run3R', 'IPO'))
    acct('only base boxes, darvas exit', Ssig(base, 'darvas', 'IPO'))
