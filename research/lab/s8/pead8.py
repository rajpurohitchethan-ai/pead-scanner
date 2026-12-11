"""PEAD on 8 years: entries (current rules, earlier entries), filters and exits, from true reaction sessions.
events: {(sym, periodEnd): local index of the reaction session}."""
import json, pickle, sys
from collections import defaultdict
import numpy as np
import lab8

L = lab8.build(); F = L['F']; MK = L['MK']; MKD = L['MKD']
R_ = '/home/claude/pead-scanner'
items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'{R_}/{fn}')).get('items') or []:
        items.setdefault(it['symbol'], it)
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
EXITS = ('owner', 'owner_run3R', 'owner_slow', 'ema50', 'darvas', 'darvas_nohalf', 'ema20', 'chand3')


def current_entry(f, r):
    """Mirror of the page's price rules (seasons.py / pead_base.py): early, breakout of the first 6 sessions' high,
    or a pullback to the 21 / 10 EMA turning up; stop 1% under the reaction-day low; risk <= 10%; not more than 3%
    over the trigger; gives up on a close under the reaction-day low or after 25 sessions."""
    o, h, l, c, v, e10, e21 = f['o'], f['h'], f['l'], f['c'], f['v'], f['e10'], f['e21']
    react = (c[r] / c[r - 1] - 1) * 100
    rvol = v[r] / (f['v50'][r - 1] or 1)
    rlow, rhigh = l[r], h[r]; stop = rlow * 0.99
    for t in range(r, min(len(c), r + 26)):
        if t > r and c[t] < rlow: return None, 'broke'
        box = max(h[r:min(t, r + 6)]) if t > r else None
        trig = style = None
        if t - r <= 2 and react >= 4 and rvol >= 2 and c[t] >= c[r] * 0.99 and c[t] > rhigh: trig, style = rhigh, 'early'
        elif box is not None and c[t] > box: trig, style = box, 'breakout'
        elif t > r and c[t] > h[t - 1] and ((e21[t] * 0.995 <= c[t] <= e21[t] * 1.03) or (e10[t] * 0.995 <= c[t] <= e10[t] * 1.03 and t - r >= 3)
                                            or (e21[t - 1] * 0.995 <= c[t - 1] <= e21[t - 1] * 1.03) or (e10[t - 1] * 0.995 <= c[t - 1] <= e10[t - 1] * 1.03 and t - 1 - r >= 3)):
            trig, style = h[t - 1], 'pullback'
        if trig is None: continue
        if c[t] > trig * 1.03: continue
        risk = (c[t] - stop) / c[t] * 100
        if risk > 10 or risk <= 0: continue
        return (t, c[t], stop, style), None
    return None, 'none'


def build_rows(events, IR=None):
    rows = []
    for (sym, pe), r in events.items():
        f = F.get(sym)
        if f is None or r < 252 or r + 2 >= len(f['c']): continue
        c, o, h, l, v = f['c'], f['o'], f['h'], f['l'], f['v']
        if f['to20'][r - 1] < 5 or c[r - 1] < 20: continue
        react = (c[r] / c[r - 1] - 1) * 100
        d = f['d'][r]
        base = dict(sym=sym, pe=pe, r=r, date=d, react=react, gap=(o[r] / c[r - 1] - 1) * 100,
                    volx=v[r] / (f['v50'][r - 1] or 1), clv=(c[r] - l[r]) / (h[r] - l[r]) if h[r] > l[r] else 1.0,
                    locked=(h[r] - l[r]) < 0.01 * c[r], rsp=f['rsp'][r - 1], rsp_r=f['rsp'][r],
                    st2=bool(c[r] > f['s50'][r] > f['s150'][r] > f['s200'][r] and f['s200'][r] > f['s200'][r - 20]),
                    nearhi=c[r] / f['hh'][r] - 1, run20=c[r - 1] / c[r - 21] - 1, run60=c[r - 1] / c[r - 61] - 1,
                    mk=MK.get(d), mkd=MKD.get(d), price=c[r], ext50=c[r] / f['s50'][r] - 1,
                    ind=IR.get((IND.get(sym), int(f['cal'][r]))) if IR else None)
        # A: current rules
        cur, why = current_entry(f, r) if react > 0 else (None, 'down')
        if cur:
            t, e, s, style = cur
            row = dict(base, kind='CUR', t=t, e=e, s=s, style=style, wait=t - r, risk=(e - s) / e * 100)
            for x in EXITS:
                z = lab8.exit_sim(f, t, e, s, x); row[x] = z[0] if z else None
                if x == 'owner': row['held'] = z[1] if z else None
            rows.append(row)
        # B: buy the reaction-day close (stop 1% under the day's low, at least 1 ATR), risk <= 10%
        if react > 0 and not base['locked']:
            e = c[r]; s = min(l[r] * 0.99, e - f['atr'][r - 1]); risk = (e - s) / e * 100
            if 0 < risk <= 10:
                row = dict(base, kind='DAY0', t=r, e=e, s=s, style='day0', wait=0, risk=risk)
                for x in EXITS:
                    z = lab8.exit_sim(f, r, e, s, x); row[x] = z[0] if z else None
                    if x == 'owner': row['held'] = z[1] if z else None
                rows.append(row)
        # C: next session's close if it holds above the reaction day's close (one-day confirmation)
        if react > 0 and r + 1 < len(c) and c[r + 1] >= c[r]:
            t = r + 1; e = c[t]; s = min(l[r] * 0.99, e - f['atr'][r]); risk = (e - s) / e * 100
            if 0 < risk <= 10:
                row = dict(base, kind='DAY1', t=t, e=e, s=s, style='day1', wait=1, risk=risk)
                for x in EXITS:
                    z = lab8.exit_sim(f, t, e, s, x); row[x] = z[0] if z else None
                rows.append(row)
        rows.append(dict(base, kind='EVENT', why=why))
    return rows


def report(rows, title):
    print(f"\n######## {title}")
    ev = [r for r in rows if r['kind'] == 'EVENT']
    print(f"result events (liquid, Rs 1,000 Cr+ today): {len(ev)}; up on the day {sum(r['react'] > 0 for r in ev)}")
    for kind, lab in (('CUR', 'CURRENT entry rules'), ('DAY0', 'buy the reaction-day close'), ('DAY1', 'buy day 2 if it holds')):
        g = [r for r in rows if r['kind'] == kind]
        print(f"\n== {lab}: exits")
        for x in EXITS:
            print(lab8.line(x, g, key=x, width=24))
    return ev


def filters(rows, kind, key, width=44):
    g = [r for r in rows if r['kind'] == kind and r.get(key) is not None]
    def b(lab, cond): print(lab8.line(lab, [r for r in g if cond(r)], key=key, width=width))
    print(f"\n== filters on {kind}, exit {key}")
    b('all', lambda r: True)
    for lo, hi in ((0, 2), (2, 4), (4, 8), (8, 15), (15, 99)):
        b(f'reaction day +{lo}-{hi}%', lambda r, lo=lo, hi=hi: lo <= r['react'] < hi)
    for lo, hi in ((0, 1.5), (1.5, 3), (3, 6), (6, 999)):
        b(f'reaction volume {lo}-{hi}x', lambda r, lo=lo, hi=hi: lo <= r['volx'] < hi)
    for lo, hi in ((-99, 1), (1, 4), (4, 99)):
        b(f'opening gap {lo}-{hi}%', lambda r, lo=lo, hi=hi: lo <= r['gap'] < hi)
    for lo, hi in ((0, 0.5), (0.5, 0.8), (0.8, 1.01)):
        b(f'close in day range {lo:.1f}-{hi:.1f}', lambda r, lo=lo, hi=hi: lo <= r['clv'] < hi)
    for lo, hi in ((0, 50), (50, 80), (80, 90), (90, 101)):
        b(f'RS before result {lo}-{hi}', lambda r, lo=lo, hi=hi: r['rsp'] == r['rsp'] and lo <= r['rsp'] < hi)
    b('Stage 2 on the reaction day', lambda r: r['st2']); b('not Stage 2', lambda r: not r['st2'])
    for lo, hi in ((-1, -0.25), (-0.25, -0.10), (-0.10, 0.01)):
        b(f'from 52w high {lo*100:.0f} to {hi*100:.0f}%', lambda r, lo=lo, hi=hi: lo <= r['nearhi'] < hi)
    for lo, hi in ((-1, -0.05), (-0.05, 0.05), (0.05, 0.15), (0.15, 9)):
        b(f'20-day run-up before {lo*100:.0f} to {hi*100:.0f}%', lambda r, lo=lo, hi=hi: lo <= r['run20'] < hi)
    for lo, hi in ((-1, 0), (0, 0.2), (0.2, 0.5), (0.5, 99)):
        b(f'60-day move before {lo*100:.0f} to {hi*100:.0f}%', lambda r, lo=lo, hi=hi: lo <= r['run60'] < hi)
    b('market OK (NIFTY 500 > 50 EMA)', lambda r: r['mk']); b('market weak', lambda r: r['mk'] is False)
    for lo, hi in ((0, 33), (33, 67), (67, 101)):
        b(f'industry RS {lo}-{hi}', lambda r, lo=lo, hi=hi: r['ind'] is not None and lo <= r['ind'] < hi)
    for lo, hi in ((0, 4), (4, 7), (7, 10.01)):
        b(f'risk {lo}-{hi}%', lambda r, lo=lo, hi=hi: lo <= r['risk'] < hi)
    if kind == 'CUR':
        for st in ('early', 'breakout', 'pullback'):
            b(f'style {st}', lambda r, st=st: r['style'] == st)
    for lo, hi in ((0, 200), (200, 1000), (1000, 1e9)):
        b(f'price {lo}-{hi:.0f}', lambda r, lo=lo, hi=hi: lo <= r['price'] < hi)
