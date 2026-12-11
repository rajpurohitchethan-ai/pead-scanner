"""What-if study of Darvas entry variants (scratch analysis; not the engine)."""
import pickle, sys
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp

frames = pickle.load(open(sys.argv[1], 'rb'))

def sma(c, i, n):
    return sum(c[i-n+1:i+1]) / n if i >= n-1 else None

def run(entry_mode, strict_stage2, trail_from_r=None, zone=2.0, max_risk=5.0):
    trades = []
    for sym, sec, dates, o, h, l, c, v in frames:
        n = len(c)
        if n < 60 or any(x is None for x in c) or any(x is None for x in h) or any(x is None for x in l):
            continue
        e10 = pp._ema_series(c, 10)
        e20 = pp._ema_series(c, 20)
        hits = [pp.darvas_hit(o, h, l, c, v, i) for i in range(n)]
        pend = pos = None
        for i in range(21, n):
            # entries
            if pos is None and pend is not None:
                s = pend; pend = None
                pdh = s['pdh']
                if h[i] > pdh:
                    fill = max(o[i] or pdh, pdh)
                    if fill <= pdh * 1.03 and fill > s['stop'] and (fill - s['stop']) / fill * 100 <= max_risk:
                        pos = {'entry': fill, 'stop': s['stop'], 'risk': fill - s['stop'], 'i': i, 'd': dates[i]}
            if pos is not None and pos['i'] < i or (pos is not None and entry_mode == 'next_pdh' and pos['i'] == i):
                if trail_from_r is not None and c[i] >= pos['entry'] + trail_from_r * pos['risk']:
                    pos['armed'] = True
                trail = max(pos['stop'], e10[i]) if trail_from_r is None or pos.get('armed') else pos['stop']
                if c[i] < trail:
                    trades.append({'sym': sym, 'entry': pos['d'], 'exit': dates[i], 'r': (c[i] - pos['entry']) / pos['risk'], 'sess': i - pos['i']})
                    pos = None
                continue
            if pos is not None:
                continue
            if not any(hits[j] for j in range(max(21, i - 7), i + 1)):
                continue
            s50, s150, s200 = sma(c, i, 50), sma(c, i, 150), sma(c, i, 200)
            if s200 is None or s50 is None:
                continue
            if strict_stage2:
                s200_old = sma(c, i - 20, 200) if i - 20 >= 199 else None
                st2 = c[i] > s50 and c[i] > s150 and c[i] > s200 and s50 > s150 > s200 and s200_old is not None and s200 > s200_old
            else:
                st2 = c[i] > s50 and s50 > s200
            if not st2 or c[i] < e20[i]:
                continue
            dist = (c[i] / e10[i] - 1) * 100
            tagged = l[i] <= e10[i] * (1 + zone / 100)
            upper = c[i] >= l[i] + (h[i] - l[i]) / 2
            stop = l[i] * 0.998
            if entry_mode == 'next_pdh':          # today's rule: reversal candle, buy next day above its high
                if tagged and upper and c[i] >= e10[i] and -zone <= dist <= zone and (h[i] - stop) / h[i] * 100 <= max_risk:
                    pend = {'pdh': h[i], 'stop': stop}
            else:
                ok = tagged and upper and c[i] >= e10[i] and dist <= (zone if entry_mode == 'close_zone' else 3.0)
                if entry_mode == 'close_pdh':      # reversal near the 10 EMA that also closes above the previous day's high
                    ok = ok and c[i] > h[i - 1]
                if ok and (c[i] - stop) / c[i] * 100 <= max_risk:
                    pos = {'entry': c[i], 'stop': stop, 'risk': c[i] - stop, 'i': i, 'd': dates[i]}
    # summary (closed only)
    rs = [t['r'] for t in sorted(trades, key=lambda t: t['exit'])]
    if not rs:
        return {'trades': 0}
    w = [x for x in rs if x > 0]; lo = [x for x in rs if x <= 0]
    streak = worst = 0
    for x in rs:
        streak = streak + 1 if x <= 0 else 0; worst = max(worst, streak)
    return {'trades': len(rs), 'won': round(len(w)/len(rs)*100), 'avgR': round(sum(rs)/len(rs), 2),
            'pf': round(sum(w)/-sum(lo), 2) if lo and sum(lo) < 0 else None, 'totalR': round(sum(rs), 1),
            'big2R': sum(1 for x in rs if x >= 2), 'held': round(sum(t['sess'] for t in trades)/len(trades), 1), 'worst': worst}

rows = []
for mode, label in (('next_pdh', "Today's rule: reversal, buy next day above its high"),
                    ('close_zone', 'Buy the reversal candle at its close (near 10 EMA)'),
                    ('close_pdh', 'Buy at close: reversal near 10 EMA that closes above the previous high')):
    for strict in (False, True):
        for tf in (None, 0.5):
            r = run(mode, strict, tf)
            print(label, '| Stage 2 strict' if strict else '| loose', '| trail', 'from +0.5R' if tf else 'from day 1', r)
