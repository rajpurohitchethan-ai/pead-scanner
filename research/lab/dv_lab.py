"""Darvas what-if lab (scratch analysis, not the engine). One change at a time vs a base."""
import json, pickle, statistics, sys
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp

SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
frames = pickle.load(open(SD + '/dv_frames.pkl', 'rb'))
ix = json.load(open(SD + '/nifty500.json'))
ie = pp._ema_series(ix['closes'], 50)
MKT = {d: (i >= 49 and ix['closes'][i] > ie[i]) for i, d in enumerate(ix['dates'])}
IRET = {d: (ix['closes'][i] / ix['closes'][i - 21] - 1) * 100 for i, d in enumerate(ix['dates']) if i >= 21}
START = '2026-03-23'           # market filter needs 50 sessions of index history
COST_PCT = 0.25                # round-trip costs (STT, stamp, brokerage, DP) as % of the entry

def roll_sma(c, n):
    out, s = [None] * len(c), 0.0
    for i, x in enumerate(c):
        s += x
        if i >= n: s -= c[i - n]
        if i >= n - 1: out[i] = s / n
    return out

# precompute per stock
P = []
for sym, sec, dates, o, h, l, c, v in frames:
    n = len(c)
    if n < 60 or any(x is None for x in c + h + l):
        continue
    v = [x or 0.0 for x in v]
    P.append(dict(sym=sym, sec=sec or '?', d=dates, o=o, h=h, l=l, c=c, v=v, e10=pp._ema_series(c, 10), e20=pp._ema_series(c, 20),
                  s50=roll_sma(c, 50), s150=roll_sma(c, 150), s200=roll_sma(c, 200), av20=roll_sma(v, 20),
                  hits=[pp.darvas_hit(o, h, l, c, v, i) for i in range(n)],
                  r21=[(c[i] / c[i - 21] - 1) * 100 if i >= 21 else None for i in range(n)],
                  hi=[max(h[max(0, i - 249):i + 1]) for i in range(n)]))
# sector strength by date: sector median 1-month return above the all-stock median
by_date = {}
for s in P:
    for i, d in enumerate(s['d']):
        if s['r21'][i] is not None:
            by_date.setdefault(d, {}).setdefault(s['sec'], []).append(s['r21'][i])
SEC_OK = {}
for d, secs in by_date.items():
    allv = [x for v in secs.values() for x in v]
    m = statistics.median(allv)
    SEC_OK[d] = {k: (len(v) >= 3 and statistics.median(v) > m) for k, v in secs.items()}

BASE = dict(entry='close', trail=10, arm=0.5, market=True, stage='engine', fresh=8, vol_dry=False, rs=False, sector=False,
            near_high=None, half_at=None, time_stop=None, max_risk=5.0, stop='low')

def run(**kw):
    cfg = {**BASE, **kw}
    trades = []
    for s in P:
        d, o, h, l, c, v = s['d'], s['o'], s['h'], s['l'], s['c'], s['v']
        tr = s['e10'] if cfg['trail'] == 10 else s['e20']
        n, pend, pos = len(c), None, None
        for i in range(21, n):
            if pos is None and pend is not None:
                q, pend = pend, None
                if h[i] > q['pdh']:
                    fill = max(o[i] or q['pdh'], q['pdh'])
                    if fill <= q['pdh'] * 1.03 and fill > q['stop'] and (fill - q['stop']) / fill * 100 <= cfg['max_risk']:
                        pos = dict(entry=fill, stop=q['stop'], risk=fill - q['stop'], i=i, d=d[i], best=fill, half=None)
            if pos is not None and (pos['i'] < i or cfg['entry'] == 'next_pdh'):
                e, R = pos['entry'], pos['risk']
                if cfg['half_at'] and pos['half'] is None and h[i] >= e + cfg['half_at'] * R:
                    pos['half'] = cfg['half_at']
                pos['best'] = max(pos['best'], c[i])
                armed = cfg['arm'] is None or pos['best'] >= e + cfg['arm'] * R
                line = max(pos['stop'], tr[i]) if armed else pos['stop']
                out = c[i] < line
                if cfg['time_stop'] and i - pos['i'] >= cfg['time_stop'] and pos['best'] < e + 0.5 * R:
                    out = True
                if out:
                    r = (c[i] - e) / R
                    if pos['half'] is not None:
                        r = 0.5 * pos['half'] + 0.5 * r
                    r -= COST_PCT / 100 * e / R
                    trades.append(dict(sym=s['sym'], entry=pos['d'], r=r, sess=i - pos['i']))
                    pos = None
                continue
            if pos is not None or d[i] < START:
                continue
            if not any(s['hits'][j] for j in range(max(21, i - cfg['fresh'] + 1), i + 1)):
                continue
            s50, s150, s200 = s['s50'][i], s['s150'][i], s['s200'][i]
            if s50 is None:
                continue
            if cfg['stage'] == 'engine':
                st2 = c[i] > s50 and (s200 is None or s50 > s200)
            else:
                st2 = s200 is not None and s150 is not None and c[i] > s50 > s150 > s200
            e10, e20 = s['e10'][i], s['e20'][i]
            if not st2 or c[i] < e20:
                continue
            dist = (c[i] / e10 - 1) * 100
            if not (l[i] <= e10 * 1.02 and c[i] >= l[i] + (h[i] - l[i]) / 2 and c[i] >= e10 and dist <= 2):
                continue
            if cfg['market'] and not MKT.get(d[i], False):
                continue
            if cfg['vol_dry'] and not (s['av20'][i] and v[i] < s['av20'][i]):
                continue
            if cfg['rs'] and not (s['r21'][i] is not None and d[i] in IRET and s['r21'][i] > IRET[d[i]]):
                continue
            if cfg['sector'] and not SEC_OK.get(d[i], {}).get(s['sec'], False):
                continue
            if cfg['near_high'] and c[i] < s['hi'][i] * (1 - cfg['near_high'] / 100):
                continue
            stop = l[i] * 0.998 if cfg['stop'] == 'low' else min(l[i] * 0.998, e20 * 0.99)
            if cfg['entry'] == 'next_pdh':
                if (h[i] - stop) / h[i] * 100 <= cfg['max_risk']:
                    pend = dict(pdh=h[i], stop=stop)
            elif (c[i] - stop) / c[i] * 100 <= cfg['max_risk']:
                pos = dict(entry=c[i], stop=stop, risk=c[i] - stop, i=i, d=d[i], best=c[i], half=None)
    return trades

def stats(t):
    rs = [x['r'] for x in sorted(t, key=lambda x: x['entry'])]
    if not rs:
        return dict(trades=0)
    w = [x for x in rs if x > 0]; lo = [x for x in rs if x <= 0]
    a = [x['r'] for x in t if x['entry'] < '2026-08-01']; b = [x['r'] for x in t if x['entry'] >= '2026-08-01']
    streak = worst = 0
    for x in rs:
        streak = streak + 1 if x <= 0 else 0; worst = max(worst, streak)
    return dict(trades=len(rs), won=round(len(w) / len(rs) * 100), avgR=round(sum(rs) / len(rs), 2),
                pf=round(sum(w) / -sum(lo), 2) if lo and sum(lo) < 0 else None, totalR=round(sum(rs), 1),
                held=round(sum(x['sess'] for x in t) / len(t), 1), worst=worst,
                MarJul=round(sum(a) / len(a), 2) if a else None, nA=len(a), AugNov=round(sum(b) / len(b), 2) if b else None, nB=len(b))

if __name__ == '__main__':
    tests = [
        ("Today's rule as is (next-day PDH, trail day 1, no market filter)", dict(entry='next_pdh', arm=None, market=False)),
        ('BASE: buy reversal at close, trail after +0.5R, NIFTY 500 > 50 EMA', {}),
        ('+ stock beating NIFTY 500 over 1 month', dict(rs=True)),
        ('+ sector stronger than the market (1 month)', dict(sector=True)),
        ('+ quiet volume on the reversal day (below 20-day avg)', dict(vol_dry=True)),
        ('+ screen hit fresh (last 3 sessions)', dict(fresh=3)),
        ('+ within 15% of the 52-week high', dict(near_high=15)),
        ('+ strict Stage 2', dict(stage='strict')),
        ('exit: trail the 20 EMA instead of the 10 EMA', dict(trail=20)),
        ('exit: trail after +1R', dict(arm=1.0)),
        ('exit: sell half at +2R, trail the rest', dict(half_at=2.0)),
        ('exit: time stop, out after 7 sessions if never +0.5R', dict(time_stop=7)),
        ('stop: below the 20 EMA when lower than the candle low', dict(stop='ema20')),
        ('risk cap 3% instead of 5%', dict(max_risk=3.0)),
    ]
    for label, kw in tests:
        print(f"{label:72s}", stats(run(**kw)))
