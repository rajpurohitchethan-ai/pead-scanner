"""Darvas v2 on 8 years: exits that let winners run, and entry filters (RS, industry, market, volume, risk, 52w high)."""
import json, pickle, sys
from collections import defaultdict
import numpy as np
import lab8
L = lab8.build(); F = L['F']
SD = lab8.SD; R = '/home/claude/pead-scanner'
items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'{R}/{fn}')).get('items') or []:
        items.setdefault(it['symbol'], it)
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
IR = lab8.industry_rs(L, IND)
D = pickle.load(open(SD + '/darvas8y.pkl', 'rb'))
for lab, trades in D.items():
    rows = []
    for tr in trades:
        f = F.get(tr['sym']);
        if f is None: continue
        try: t = f['d'].index(tr['entryDate'])
        except ValueError: continue
        e, s = tr['entry'], tr['stop']
        row = dict(sym=tr['sym'], date=tr['entryDate'], r=tr['r'], risk=(e - s) / e * 100)
        for rule in lab8.RULES:
            x = lab8.exit_sim(f, t, e, s, rule)
            row[rule] = x[0] if x else None
            if rule == 'darvas': row['held'] = x[1] if x else None
        c, v = f['c'], f['v']
        row['rsp'] = f['rsp'][t]; row['ind'] = IR.get((IND.get(tr['sym']), int(f['cal'][t])))
        row['mkd'] = L['MKD'].get(tr['entryDate'])
        row['nearhi'] = c[t] / f['hh'][t] - 1
        hit = max((j for j in range(max(21, t - 8), t + 1) if c[j] >= c[j - 1] * 1.04 and v[j] > v[j - 1]), default=None)
        row['hitvol'] = v[hit] / f['v50'][hit - 1] if hit else None
        row['ext50'] = c[t] / f['s50'][t] - 1
        row['ret20'] = c[t] / c[t - 20] - 1
        row['price'] = c[t]
        rows.append(row)
    pickle.dump(rows, open(SD + f"/s8/darvas_rows_{lab[0]}.pkl", 'wb'))
    print(f"\n=== Darvas {lab}: {len(rows)} trades")
    print(" EXITS (same entries):")
    names = dict(darvas='CURRENT: half at +2R, 10 EMA trail after +0.5R', darvas_nohalf='no half sale, 10 EMA trail after +0.5R',
                 darvas_ema20='half at +2R, 20 EMA trail after +1R', half3R_ema20='half at +3R, 20 EMA trail after +1R',
                 owner='your PEAD exit (cost at +1R, half <10 EMA, rest <20 EMA)', owner_slow='slow: half <20 EMA, rest <50 EMA after +1R',
                 owner_run3R='PEAD exit, switches to 20/50 EMA after +3R', ema20='all out <20 EMA after +1R', ema50='all out <50 EMA after +1R',
                 chand3='3x ATR trail after +1R', stop_only_60='stop only, out after 60 sessions', owner_noBE='PEAD exit without cost stop',
                 half2R_ema20='half +2R, rest 20 EMA after +1R')
    for rule in lab8.RULES:
        print(lab8.line(names.get(rule, rule), rows, key=rule))
    print(" FILTERS (current Darvas exit):")
    def b(lab_, cond): print(lab8.line(lab_, [r for r in rows if cond(r)], key='darvas'))
    b('all', lambda r: True)
    for lo, hi in ((0, 50), (50, 70), (70, 85), (85, 95), (95, 101)):
        b(f'RS percentile {lo}-{hi}', lambda r, lo=lo, hi=hi: r['rsp'] is not None and lo <= r['rsp'] < hi)
    for lo, hi in ((0, 33), (33, 67), (67, 101)):
        b(f'industry RS {lo}-{hi}', lambda r, lo=lo, hi=hi: r['ind'] is not None and lo <= r['ind'] < hi)
    b('industry RS unknown', lambda r: r['ind'] is None)
    for lo, hi in ((0, 0.02), (0.02, 0.05), (0.05, 1)):
        b(f'NIFTY 500 over its 50 EMA by {lo*100:.0f}-{hi*100:.0f}%', lambda r, lo=lo, hi=hi: r['mkd'] is not None and lo <= r['mkd'] < hi)
    for lo, hi in ((0, 3), (3, 5), (5, 99)):
        b(f'risk {lo}-{hi}%', lambda r, lo=lo, hi=hi: lo <= r['risk'] < hi)
    for lo, hi in ((0, 2), (2, 4), (4, 999)):
        b(f'4% day volume {lo}-{hi}x the 50-day', lambda r, lo=lo, hi=hi: r['hitvol'] is not None and lo <= r['hitvol'] < hi)
    for lo, hi in ((-1, -0.10), (-0.10, -0.03), (-0.03, 1)):
        b(f'from 52w high {lo*100:.0f} to {hi*100:.0f}%', lambda r, lo=lo, hi=hi: lo <= r['nearhi'] < hi)
    for lo, hi in ((-1, 0.05), (0.05, 0.15), (0.15, 9)):
        b(f'over 50-day avg {lo*100:.0f} to {hi*100:.0f}%', lambda r, lo=lo, hi=hi: lo <= r['ext50'] < hi)
    for lo, hi in ((0, 100), (100, 500), (500, 1e9)):
        b(f'price {lo}-{hi:.0f}', lambda r, lo=lo, hi=hi: lo <= r['price'] < hi)
