"""Owner, 10 Dec: 'Trade Strength, Not Weakness' deck. Two setups, 2019-2026, entry at the signal close, 0.6% cost.
A  tight base near the 52-week high, buy the breakout (Parag, RVNL, Glenmark, GMDC):
   base = last B sessions, range <= T%, base high within 5% of the prior 52-week high; first close above both.
B  new 52-week high, then a tight pause, buy the pause breakout (GRSE, NALCO, Hindustan Copper):
   new 52-week high 5-25 sessions ago, last 7 sessions range <= T%, closes within 8% of that high; first close above the pause high.
Stop = base / pause low (skip if risk > 10%). Stage 2, liquid (20-day turnover >= 5 Cr). One signal per stock per 20 sessions.
Exits: darvas (half +2R, rest 10 EMA after +0.5R), pead (live PEAD exit), ema20 (20 EMA after +1R)."""
import pickle, numpy as np
from collections import defaultdict
import lab8
lab8.COST = 0.6
L = lab8.build(); F = L['F']; MK = L['MK']; CAL = L['CAL']
IR = pickle.load(open('ir.pkl', 'rb'))
import json
items = {}
for fn in ('page.json', 'page-more.json'):
    try:
        for it in json.load(open(f'/home/claude/pead-scanner/{fn}')).get('items') or []: items.setdefault(it['symbol'], it)
    except Exception: pass
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
EX = {'darvas': 'darvas', 'pead': 'owner_run3R', 'ema20': 'ema20'}
rows = []
for sym, f in F.items():
    o, h, l, c, v = f['o'], f['h'], f['l'], f['c'], f['v']; n = len(c)
    if n < 300: continue
    st2 = (c > f['s50']) & (f['s50'] > f['s150']) & (f['s150'] > f['s200'])
    last = {'A8': -99, 'A12': -99, 'B8': -99, 'B12': -99}
    newhi = np.zeros(n, bool)
    for j in range(251, n): newhi[j] = h[j] > f['hh'][j - 1]
    for t in range(262, n - 1):
        if not (st2[t] and f['to20'][t] >= 5 and c[t] >= 20): continue
        d = f['d'][t]
        if d < '2019-01-01': continue
        cands = []
        # A: base of 10 sessions before t, prior 52-week high from before the base
        H52 = f['hh'][t - 11]; bh, bl = h[t - 10:t].max(), l[t - 10:t].min(); rng = (bh / bl - 1) * 100
        lvl = max(bh, H52)
        if bh >= 0.95 * H52 and c[t] > lvl and c[t - 1] <= lvl:
            for T in (8, 12):
                if rng <= T: cands.append((f'A{T}', bl))
        # B: new 52-week high 5-25 sessions ago, 7-session tight pause, break of the pause high
        js = np.where(newhi[t - 25:t - 4])[0]
        if len(js):
            hi = h[t - 25:t].max(); ph, pl = h[t - 7:t].max(), l[t - 7:t].min(); prng = (ph / pl - 1) * 100
            if c[t - 7:t].min() >= 0.92 * hi and c[t] > ph and c[t - 1] <= ph:
                for T in (8, 12):
                    if prng <= T: cands.append((f'B{T}', pl))
        for k, stop in cands:
            if t - last[k] < 20: continue
            e = c[t]; risk = (e - stop) / e * 100
            if not (0.5 < risk <= 10): continue
            last[k] = t
            r = dict(sym=sym, date=d, setup=k, risk=risk, rsp=f['rsp'][t], mk=MK.get(d), vol=v[t] / f['v50'][t] if f['v50'][t] else np.nan,
                     ind=IR.get((IND.get(sym), int(f['cal'][t]))))
            for nm, rule in EX.items():
                x = lab8.exit_sim(f, t, e, stop, rule); r[nm] = x[0] if x else None
            rows.append(r)
pickle.dump(rows, open('strength_rows.pkl', 'wb'))
print(len(rows), 'signals')
