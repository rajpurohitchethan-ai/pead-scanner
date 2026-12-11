"""Big up-days (10%+ close to close) in Rs 1,000 Cr+ stocks, 1 Sep - 2 Dec 2026: what drove them,
what the chart looked like the day before, and what happened after."""
import json, pickle, glob, sys
from collections import Counter, defaultdict
sys.path.insert(0, '/home/claude/pead-scanner')
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
R = '/home/claude/pead-scanner'
frames = pickle.load(open(SD + '/dv_frames.pkl', 'rb'))
eod = {}
for f in sorted(glob.glob(R + '/master/eod/*.json')):
    d = json.load(open(f)); eod[d['date']] = d.get('nse') or {}
ix = json.load(open(SD + '/nifty500.json'))
IXC = dict(zip(ix['dates'], ix['closes']))

# reaction sessions of declared results (this and last quarter) from the event store
react = defaultdict(set)
for f in glob.glob(R + '/events/*_2026-09-30.json') + glob.glob(R + '/events/*_2026-06-30.json'):
    try:
        e = json.load(open(f))
    except Exception:
        continue
    sym = (e.get('security') or {}).get('symbol') or (e.get('security') or {}).get('nseSymbol')
    rs = ((e.get('fields') or {}).get('reaction_session') or {}).get('value')
    if sym and rs:
        react[sym].add(str(rs)[:10])

def sma(a, i, n):
    return sum(a[i - n + 1:i + 1]) / n if i >= n - 1 else None

START, END = '2026-09-01', '2026-12-02'
events, base = [], Counter()
feat_all = Counter()
series = {}
for sym, sec, dates, o, h, l, c, v in frames:
    dates, o, h, l, c, v = list(dates), list(o), list(h), list(l), list(c), list(v)
    for d in sorted(eod):                                    # extend to 2 Dec with the exchange files
        if d > dates[-1] and sym in eod[d]:
            r = eod[d][sym]
            if None in r[:4]:
                continue
            dates.append(d); o.append(r[0]); h.append(r[1]); l.append(r[2]); c.append(r[3]); v.append(r[5] or 0)
    series[sym] = (sec, dates, o, h, l, c, v)
    rdays = sorted(react.get(sym, ()))
    for i in range(260, len(c)):
        d = dates[i]
        if d < START or d > END:
            continue
        p = i - 1                                            # features known at the prior close
        if c[p] <= 0:
            continue
        s50, s150, s200 = sma(c, p, 50), sma(c, p, 150), sma(c, p, 200)
        s200o = sum(c[p - 219:p - 19]) / 200
        hi250 = max(h[p - 249:p + 1])
        rng10 = (max(h[p - 9:p + 1]) - min(l[p - 9:p + 1])) / c[p] * 100
        rng50 = (max(h[p - 49:p + 1]) - min(l[p - 49:p + 1])) / c[p] * 100
        v10, v50 = sum(v[p - 9:p + 1]) / 10, sum(v[p - 49:p + 1]) / 50
        r20 = (c[p] / c[p - 20] - 1) * 100
        ixr = None
        if d in IXC and dates[p - 20] in IXC:
            pass
        hit4 = any((c[j] / c[j - 1] - 1) * 100 >= 4 and v[j] > v[j - 1] for j in range(p - 19, p + 1))
        nr7 = (h[p] - l[p]) <= min(h[j] - l[j] for j in range(p - 6, p + 1))
        inside = h[p] <= h[p - 1] and l[p] >= l[p - 1]
        f = {
            'stage2': bool(c[p] > s50 > s150 > s200 and s200 > s200o),
            'above50': c[p] > s50,
            'near_high5': c[p] >= hi250 * 0.95,
            'near_high15': c[p] >= hi250 * 0.85,
            'far_below_high_30': c[p] < hi250 * 0.70,
            'tight10_le8': rng10 <= 8,
            'contracting': rng10 <= rng50 * 0.35,
            'vol_dryup': v10 < v50 * 0.8,
            'runup20_gt15': r20 > 15,
            'down20_lt_minus10': r20 < -10,
            'hit4_20d': hit4,
            'nr7': nr7, 'inside_day': inside,
        }
        chg = (c[i] / c[p] - 1) * 100
        big = chg >= 10
        base['all'] += 1
        for k, x in f.items():
            if x:
                feat_all[k] += 1
        if not big:
            continue
        near_res = any(abs((__import__('datetime').date.fromisoformat(d) - __import__('datetime').date.fromisoformat(x)).days) <= 3 for x in rdays)
        fwd = {n: ((c[i + n] / c[i] - 1) * 100 if i + n < len(c) else None) for n in (1, 5, 10, 20)}
        nd_open = (o[i + 1] / c[i] - 1) * 100 if i + 1 < len(c) else None
        events.append(dict(sym=sym, sec=sec, date=d, chg=chg, atHigh=c[i] >= h[i] * 0.998, volx=v[i] / v50 if v50 else None,
                           result=near_res, f=f, fwd=fwd, gapNext=nd_open, close=c[i]))

pickle.dump({'events': events, 'base': base, 'feat_all': feat_all}, open(SD + '/movers.pkl', 'wb'))
N = base['all']; B = len(events)
print(f"Stock-days studied: {N:,} ({START} to {END}); 10%+ up days: {B} ({B / N * 100:.2f}% of days)")
res = [e for e in events if e['result']]; non = [e for e in events if not e['result']]
print(f"  around a result (within 3 days of the reaction session): {len(res)}  |  NOT around a result: {len(non)}")
print(f"  closed at the day's high (circuit-like): {sum(e['atHigh'] for e in events)}  |  volume >= 5x the 50-day average: {sum(1 for e in events if (e['volx'] or 0) >= 5)}")

print("\nWhat the chart looked like the day before (non-result 10%+ days vs all stock-days):")
print(f"  {'condition':28s} {'share of big days':>18s} {'share of all days':>18s} {'lift':>6s}")
for k in feat_all:
    a = sum(1 for e in non if e['f'][k]) / max(1, len(non)) * 100
    b = feat_all[k] / N * 100
    print(f"  {k:28s} {a:17.0f}% {b:17.0f}% {a / b if b else 0:6.2f}")

def fw(rows, label):
    out = []
    for n in (1, 5, 10, 20):
        xs = [e['fwd'][n] for e in rows if e['fwd'][n] is not None]
        if xs:
            out.append(f"+{n}d avg {sum(xs) / len(xs):+5.1f}% up {sum(1 for x in xs if x > 0) / len(xs) * 100:3.0f}% (n={len(xs)})")
    print(f"  {label:34s} " + " | ".join(out))
print("\nAfter the big day (from that day's close):")
fw(res, 'result-day moves')
fw(non, 'non-result moves')
fw([e for e in non if e['f']['stage2']], '  non-result, Stage 2 before')
fw([e for e in non if not e['f']['stage2']], '  non-result, not Stage 2')
fw([e for e in non if e['f']['near_high15']], '  non-result, within 15% of high')
fw([e for e in non if e['f']['far_below_high_30']], '  non-result, 30%+ below high')
fw([e for e in non if e['atHigh']], '  non-result, closed at the high')
fw([e for e in non if (e['volx'] or 0) >= 5], '  non-result, volume 5x+')
gaps = [e['gapNext'] for e in non if e['gapNext'] is not None]
print(f"  next-day open vs big-day close (non-result): avg {sum(gaps)/len(gaps):+.1f}%, opened higher {sum(1 for g in gaps if g > 0)/len(gaps)*100:.0f}%")

print("\nSectors with the most non-result 10%+ days:")
for s, n in Counter(e['sec'] for e in non).most_common(10):
    print(f"  {s:40s} {n}")
print("\nSame-sector clusters (3+ stocks of one sector up 10%+ the same day):")
cl = Counter((e['date'], e['sec']) for e in events)
for (d, s), n in sorted(cl.items()):
    if n >= 3:
        print(f"  {d} {s}: {n} -> {', '.join(e['sym'] for e in events if e['date'] == d and e['sec'] == s)}")
print("\nRepeat movers (2+ non-result 10% days):")
for s, n in Counter(e['sym'] for e in non).most_common(15):
    if n >= 2:
        print(f"  {s:12s} {n}: " + ", ".join(f"{e['date'][5:]} {e['chg']:+.0f}%" for e in non if e['sym'] == s))

print("\nThis week's top gainers (close 2 Dec vs close 27 Nov), Rs 1,000 Cr+:")
wk = []
for sym, (sec, dates, o, h, l, c, v) in series.items():
    if '2026-11-27' in dates and dates[-1] == '2026-12-02':
        a = dates.index('2026-11-27')
        wk.append(((c[-1] / c[a] - 1) * 100, sym, sec, c[-1], [round((c[j] / c[j - 1] - 1) * 100, 1) for j in range(a + 1, len(c))],
                   max(v[a + 1:]) / (sum(v[a - 49:a + 1]) / 50)))
for g, sym, sec, cl_, days, vx in sorted(wk, reverse=True)[:20]:
    print(f"  {sym:12s} {g:+6.1f}%  {sec[:28]:28s} close {cl_:>9}  daily {days}  peak vol {vx:.1f}x  result-near {bool([x for x in react.get(sym, ()) if x >= '2026-11-20'])}")
print("\nBiggest non-result 10%+ days (for the news check):")
for e in sorted(non, key=lambda e: -e['chg'])[:30]:
    print(f"  {e['date']} {e['sym']:12s} {e['chg']:+5.1f}%  vol {e['volx'] or 0:4.1f}x  stage2 {e['f']['stage2']}  nearHigh15 {e['f']['near_high15']}  +10d {e['fwd'][10] if e['fwd'][10] is None else round(e['fwd'][10],1)}  {e['sec'][:30]}")
