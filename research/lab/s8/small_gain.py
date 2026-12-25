"""Owner, 25 Dec: 'small gains, leave R, 5-8 percent in newly listed IPO'. Fixed targets on new-listing entries.
Exit: sell all when the day's high reaches +T% (limit order, filled at the target, or at the open if it gaps above);
stop -S% as an intraday stop-loss order (filled at the stop, or at the open if it gaps below; if the target and the
stop are both inside the same day, assume the stop came first); otherwise sell at the close after D sessions.
Full NSE mainboard data, 0.6% round-trip cost."""
import numpy as np, collections
import lab8
from ipo_lab import F, LH, LM, LK, PB, IPOS, LIVE, pf3k, Ssig
COST = 0.6
_orig = lab8.exit_path

def tpath(f, t, e, stop, T, D):
    o, h, l, c = f['o'], f['h'], f['l'], f['c']; tgt = e * (1 + T / 100)
    for i in range(t + 1, min(len(c), t + D + 1)):
        if o[i] <= stop: return [(i, 1.0, o[i])]
        if l[i] <= stop: return [(i, 1.0, stop)]
        if o[i] >= tgt: return [(i, 1.0, o[i])]
        if h[i] >= tgt: return [(i, 1.0, tgt)]
        if i - t >= D: return [(i, 1.0, c[i])]
    i = min(len(c) - 1, t + D); return [(i, 1.0, c[i])]

def exit_path(f, t, e, stop, rule, max_hold=250):
    if isinstance(rule, str) and rule.startswith('T'):
        T, D = rule[1:].split('_'); p = tpath(f, t, e, stop, float(T), int(D))
        return (p, False) if p and p[0][0] > t else (None, None)
    return _orig(f, t, e, stop, rule, max_hold)
lab8.exit_path = exit_path

def restop(rows, S):
    return [dict(x, s=x['e'] * (1 - S / 100)) for x in rows]

def per_trade(rows, T, S, D):
    out = []
    for x in rows:
        f = F[x['sym']]; p = tpath(f, x['t'], x['e'], x['e'] * (1 - S / 100), T, D)
        i, _, px = p[0]; out.append(((px / x['e'] - 1) * 100 - COST, i - x['t'], x['date']))
    if not out: return 'n=0'
    r = np.array([a for a, _, _ in out]); d = np.mean([b for _, b, _ in out])
    new = np.array([a for a, _, dt in out if dt >= '2024-01-01']); old = np.array([a for a, _, dt in out if dt < '2024-01-01'])
    return (f"n={len(r):4d} won {100*np.mean(r>0):3.0f}%  avg {r.mean():+5.2f}% a trade  held {d:4.1f} days | "
            f"2018-23 {old.mean():+5.2f}%  2024-26 {new.mean():+5.2f}% ({len(new)} trades)")

def acct(lab, sg):
    R = [pf3k(sg, 0.6, seed=x) for x in range(10)]
    print(f"  {lab:54s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)

if __name__ == '__main__':
    lh = LH('f5'); age = [x for x in lh if 25 <= x['age'] <= 120]
    E = {'listing-high breakout, age 25-120': age, 'listing-high breakout, any age': lh,
         'strong listing day (buy listing close)': LM('f5'), 'new high after 90-day lock-in': LK('f5'),
         'first pullback to 10 EMA': PB('f5')}
    for k, rows in E.items():
        print(f"\n== {k}")
        for T in (5, 6, 7, 8):
            for S in (3, 4, 5):
                print(f"   target +{T}% stop -{S}% max 10 days: {per_trade(rows, T, S, 10)}")
        print(f"   target +6% stop -4% max 20 days: {per_trade(rows, 6, 4, 20)}")
        print(f"   compare: 5% stop + PEAD exit (let it run): see ipo_lab3 / AGENTS")
    print("\n== Accounts (10 seeds, 0.6% cost, same regime sizing; position capped at 18% of capital)")
    acct('now (live set)', LIVE)
    acct('+ age 25-120, 5% stop, PEAD exit (let it run)', LIVE + Ssig(age, 'owner_run3R', 'IPO'))
    for T, S in ((5, 3), (6, 4), (8, 4), (8, 5)):
        acct(f'+ age 25-120, target {T}% / stop {S}%, 10 days', LIVE + Ssig(restop(age, S), f'T{T}_10', 'IPO'))
        acct(f'+ any age, target {T}% / stop {S}%, 10 days', LIVE + Ssig(restop(lh, S), f'T{T}_10', 'IPO'))
    print("  -- IPO trades alone")
    acct('only age 25-120, PEAD exit', Ssig(age, 'owner_run3R', 'IPO'))
    for T, S in ((5, 3), (6, 4), (8, 4)):
        acct(f'only age 25-120, target {T}% / stop {S}%', Ssig(restop(age, S), f'T{T}_10', 'IPO'))
        acct(f'only any age, target {T}% / stop {S}%', Ssig(restop(lh, S), f'T{T}_10', 'IPO'))
