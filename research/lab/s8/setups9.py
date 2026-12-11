"""New setups from the traders the owner asked about, on 8 years of daily bars (Rs 1,000 Cr+ universe, 0.25% costs):
 DBOX  classic Darvas box (Nicolas Darvas / Jaynesh Kasliwal on X): a new 52-week high, the ceiling holds 3 days,
       the floor holds 3 days; buy the first close above the ceiling (volume 1.5x+ variant); stop under the floor;
       trail to each new box floor. Above the 200-day; market bullish recorded, not required.
 QBO   Qullamaggie breakout: up 30%+ within 3 months into a high, then 10-40 sessions of consolidation, at most 25%
       deep, last 5 sessions tight, above the 20-day; buy the close above the consolidation high; stop under the
       breakout day's low (at least 1 ATR); exits: his (half on day 5, rest on the 10 / 20 EMA by ADR) and others.
 VCP   Minervini: trend template, 3 shrinking pullbacks in the last 60 sessions, last one <= 10%, volume dry-up,
       buy the close above the pivot on 1.5x volume; stop under the last contraction low (risk <= 10%).
 PEG   power earnings gap (O'Neil / Stockbee EP) on TRUE result days: gap 5%+ on 3x volume, closed in the upper half;
       buy the reaction-day close; stop 1% under its low (risk <= 12%)."""
import pickle, sys
import numpy as np
import lab8

L = lab8.build(); F = L['F']; MK = L['MK']
REG = pickle.load(open('regime.pkl', 'rb'))
COST = lab8.COST


def box_exit(f, t, e, stop, max_hold=250):
    """Darvas: the stop rises to each new box floor (new high, ceiling holds 3 days, floor holds 3 days)."""
    h, l, c = f['h'], f['l'], f['c']
    n = len(c); end = min(n - 1, t + max_hold)
    R = e - stop
    ceil = max(h[t], e); cnt_c = 0; floor = None; cnt_f = 0; phase = 'ceil'
    for i in range(t + 1, end + 1):
        if c[i] < stop:
            return (c[i] - e) / R - COST / 100 * e / R, i - t, False
        if phase == 'ceil':
            if h[i] > ceil: ceil, cnt_c = h[i], 0
            else:
                cnt_c += 1
                if cnt_c >= 3: phase, floor, cnt_f = 'floor', min(l[i - 2:i + 1]), 0
        else:
            if h[i] > ceil:
                ceil, cnt_c, phase = h[i], 0, 'ceil'
                continue
            if l[i] < floor: floor, cnt_f = l[i], 0
            else:
                cnt_f += 1
                if cnt_f >= 3:
                    stop = max(stop, floor * 0.99)
                    phase = 'done'
        if phase == 'done' and h[i] > ceil:
            ceil, cnt_c, phase = h[i], 0, 'ceil'
    return (c[end] - e) / R - COST / 100 * e / R, end - t, True


def q_exit(f, t, e, stop, max_hold=250):
    """Qullamaggie: stop until day 5; on day 5 sell half if in profit (stop to cost); the rest trails the 10 EMA
    (ADR >= 5%) or the 20 EMA on the close."""
    h, l, c, e10, e20 = f['h'], f['l'], f['c'], f['e10'], f['e20']
    n = len(c); end = min(n - 1, t + max_hold)
    R = e - stop
    adr = np.mean((h[t - 20:t] / l[t - 20:t] - 1)) * 100
    trail = e10 if adr >= 5 else e20
    got, left = 0.0, 1.0
    for i in range(t + 1, end + 1):
        if i - t == 5 and left == 1.0 and c[i] > e:
            got += 0.5 * (c[i] - e) / R; left = 0.5; stop = max(stop, e)
        line = max(stop, trail[i]) if i - t >= 5 else stop
        if c[i] < line:
            return got + left * (c[i] - e) / R - COST / 100 * e / R, i - t, False
    return got + left * (c[end] - e) / R - COST / 100 * e / R, end - t, True


EXITS = ('owner', 'owner_run3R', 'darvas', 'ema50')


def finish(f, row, t, e, s, extra=()):
    for x in EXITS:
        z = lab8.exit_sim(f, t, e, s, x); row[x] = z[0] if z else None
    for name, fn in extra:
        z = fn(f, t, e, s); row[name] = z[0]; row[name + '_held'] = z[1]
    reg = REG.get(f['d'][t]) or {}
    row.update(date=f['d'][t], reg=reg.get('reg'), p50=reg.get('p50'), rsp=f['rsp'][t], t=t, e=e, s=s, risk=(e - s) / e * 100)
    return row


def liquid(f, i):
    return f['to20'][i - 1] >= 5 and f['c'][i - 1] >= 20


rows = []
for sym, f in F.items():
    o, h, l, c, v = f['o'], f['h'], f['l'], f['c'], f['v']
    n = len(c)
    if n < 300: continue
    # ---------------- DBOX ----------------
    i = 252; busy_until = 0
    while i < n - 1:
        if h[i] >= f['hh'][i - 1] and c[i] > f['s200'][i] and liquid(f, i):
            ceil, j, cnt = h[i], i, 0
            k = i + 1; floor = None; cntf = 0; done = False; entry = None
            while k < min(n, i + 60):
                if floor is None:
                    if h[k] > ceil: ceil, cnt = h[k], 0
                    else:
                        cnt += 1
                        if cnt >= 3: floor, cntf = min(l[k - 2:k + 1]), 0
                else:
                    if not done:
                        if h[k] > ceil:
                            ceil, cnt, floor = h[k], 0, None
                        elif l[k] < floor: floor, cntf = l[k], 0
                        else:
                            cntf += 1
                            if cntf >= 3: done = True
                    else:
                        if c[k] < floor: break
                        if c[k] > ceil:
                            entry = k; break
                k += 1
            if entry is not None and entry > busy_until:
                e, s = c[entry], floor * 0.99
                risk = (e - s) / e * 100
                if 0 < risk <= 15 and (ceil - floor) / ceil <= 0.25:
                    row = dict(kind='DBOX', sym=sym, volx=v[entry] / (f['v50'][entry - 1] or 1), depth=(ceil - floor) / ceil * 100,
                               fromlow=c[entry] / f['ll'][entry] - 1, chase=(e / ceil - 1) * 100)
                    finish(f, row, entry, e, s, extra=(('box', box_exit), ('q', q_exit)))
                    rows.append(row)
                    busy_until = entry + (row.get('box_held') or 0)
            i = max(i + 1, (entry or k))
        else:
            i += 1
    # ---------------- QBO ----------------
    last_q = -99
    for t in range(260, n - 1):
        if t - last_q < 10 or not liquid(f, t): continue
        win = c[t - 40:t]
        p = t - 40 + int(np.argmax(win))                 # the consolidation starts at the highest close of the last 40
        L_ = t - p
        if not 10 <= L_ <= 40: continue
        hi_ = h[p:t].max(); lo_ = l[p + 1:t].min() if t > p + 1 else l[p]
        if c[t] <= hi_ or c[t] > hi_ * 1.05: continue
        if (hi_ - lo_) / hi_ > 0.25: continue
        prior_low = c[max(0, p - 63):p + 1].min()
        if c[p] / prior_low < 1.30: continue
        r5 = (h[t - 5:t].max() - l[t - 5:t].min()) / hi_
        if r5 > 0.6 * (hi_ - lo_) / hi_ or r5 > 0.12: continue
        if c[t - 1] < f['e20'][t - 1]: continue                 # surfing above the 20-day
        e = c[t]; s = min(l[t] * 0.995, e - f['atr'][t])
        risk = (e - s) / e * 100
        if not 0 < risk <= 10: continue
        row = dict(kind='QBO', sym=sym, volx=v[t] / (f['v50'][t - 1] or 1), prior=(c[p] / prior_low - 1) * 100, base=L_,
                   depth=(hi_ - lo_) / hi_ * 100, adr=np.mean(h[t - 20:t] / l[t - 20:t] - 1) * 100)
        finish(f, row, t, e, s, extra=(('box', box_exit), ('q', q_exit)))
        rows.append(row); last_q = t
    # ---------------- VCP ----------------
    last_v = -99
    for t in range(260, n - 1):
        if t - last_v < 10 or not liquid(f, t): continue
        if not (c[t] > f['s50'][t] > f['s150'][t] > f['s200'][t] and f['s200'][t] > f['s200'][t - 20]): continue
        if c[t] < 1.3 * f['ll'][t] or c[t] < 0.75 * f['hh'][t]: continue
        seg = [(t - 60, t - 40), (t - 40, t - 20), (t - 20, t)]
        depths = [(h[a:b].max() - l[a:b].min()) / h[a:b].max() for a, b in seg]
        if not (depths[0] > depths[1] > depths[2] and depths[2] <= 0.10): continue
        if v[t - 5:t].mean() > 0.75 * f['v50'][t - 1]: continue
        pivot = h[t - 10:t].max()
        if not (c[t] > pivot and c[t] <= pivot * 1.05 and v[t] >= 1.5 * f['v50'][t - 1]): continue
        e = c[t]; s = min(l[t - 20:t].min() * 0.99, e - f['atr'][t])
        risk = (e - s) / e * 100
        if not 0 < risk <= 10: continue
        row = dict(kind='VCP', sym=sym, volx=v[t] / (f['v50'][t - 1] or 1), d1=depths[0] * 100, d3=depths[2] * 100)
        finish(f, row, t, e, s, extra=(('box', box_exit), ('q', q_exit)))
        rows.append(row); last_v = t

# ---------------- PEG on true result days ----------------
E = pickle.load(open('events_true.pkl', 'rb'))
for (sym, pe), r in E.items():
    f = F.get(sym)
    if f is None or r < 252 or r + 2 >= len(f['c']) or not liquid(f, r): continue
    o, h, l, c, v = f['o'], f['h'], f['l'], f['c'], f['v']
    gap = o[r] / c[r - 1] - 1; volx = v[r] / (f['v50'][r - 1] or 1)
    cir = (c[r] - l[r]) / (h[r] - l[r]) if h[r] > l[r] else 1
    if gap < 0.05 or volx < 3 or cir < 0.5 or (h[r] - l[r]) < 0.01 * c[r]: continue
    e, s = c[r], l[r] * 0.99
    if not 0 < (e - s) / e * 100 <= 12: continue
    row = dict(kind='PEG', sym=sym, volx=volx, gap=gap * 100, nearhi=c[r] / f['hh'][r] - 1)
    finish(f, row, r, e, s, extra=(('box', box_exit), ('q', q_exit)))
    rows.append(row)

pickle.dump(rows, open('setups9_rows.pkl', 'wb'))
from collections import Counter
print(Counter(r['kind'] for r in rows))
for kind, lab in (('DBOX', 'Classic Darvas box breakout'), ('QBO', 'Qullamaggie breakout'), ('VCP', 'Minervini VCP'), ('PEG', 'Power earnings gap')):
    g = [r for r in rows if r['kind'] == kind]
    print(f"\n######## {lab} ({len(g)} trades)")
    for x in ('box', 'q', 'darvas', 'owner', 'owner_run3R', 'ema50'):
        print(lab8.line(f'exit {x}', g, key=x, width=20))
    for reg in ('BULL', 'MIXED', 'BEAR'):
        print(lab8.line(f'{reg} (exit run3R)', [r for r in g if r['reg'] == reg], key='owner_run3R', width=20, years=False))
