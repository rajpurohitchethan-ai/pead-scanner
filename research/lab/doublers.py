import json, pickle, glob, statistics as stt
from collections import Counter
import sys
START = sys.argv[1] if len(sys.argv) > 1 else '2026-04-01'
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'; R = '/home/claude/pead-scanner'
frames = pickle.load(open(SD + '/dv_frames.pkl', 'rb'))
eod = {}
for f in sorted(glob.glob(R + '/master/eod/*.json')):
    d = json.load(open(f)); eod[d['date']] = d.get('nse') or {}
items = {}
for fn in ('page.json', 'page-more.json'):
    try:
        for i in json.load(open(f'{SD}/verify/{fn}')).get('items') or []: items.setdefault(i['symbol'], i)
    except Exception: pass
rows = []
for sym, sec, dates, o, h, l, c, v in frames:
    dates, c = list(dates), list(c)
    for d in sorted(eod):
        if d > dates[-1] and sym in eod[d] and eod[d][sym][3]: dates.append(d); c.append(eod[d][sym][3])
    if dates[-1] != '2026-12-02': continue
    s = next((k for k, d in enumerate(dates) if d >= START), None)
    if s is None or dates[0] > START: continue
    ret = c[-1] / c[s]
    win = c[s:]
    peak, mdd = win[0], 0
    for x in win:
        peak = max(peak, x); mdd = min(mdd, x / peak - 1)
    above50 = [c[k] > sum(c[k-49:k+1]) / 50 for k in range(max(s, 49), len(c))]
    big = sum(1 for k in range(s + 1, len(c)) if c[k] / c[k-1] - 1 >= 0.10)
    it = items.get(sym) or {}; pl = it.get('plus') or {}
    tl = pl.get('tradeLog') or {}; t = tl.get('full') or tl.get('starter')
    rows.append(dict(sym=sym, sec=sec, ret=ret, mdd=mdd * 100, above50=sum(above50) / len(above50) * 100 if above50 else None, big=big,
                     mcap=it.get('marketCapCr'), rev=it.get('revenueYoY'), pat=it.get('patYoY'), strength=pl.get('strength'),
                     react=(it.get('priceContext') or {}).get('resultDayPct'), logged=bool(t), sig=(pl.get('plan') or {}).get('signal'),
                     tret=(t or {}).get('returnPct')))
dbl = [r for r in rows if r['ret'] >= 2]; half = [r for r in rows if 1.5 <= r['ret'] < 2]; rest = [r for r in rows if r['ret'] < 1.5]
print(f"From {START}: universe {len(rows)} stocks. Doubled (2x+): {len(dbl)}; 1.5-2x: {len(half)}")
def med(xs): xs = [x for x in xs if x is not None]; return round(stt.median(xs), 1) if xs else None
def share(rs, f): rs2 = [r for r in rs if f(r) is not None]; return round(sum(1 for r in rs2 if f(r)) / len(rs2) * 100) if rs2 else None
for label, g in (('2x+', dbl), ('1.5-2x', half), ('rest', rest)):
    print(f"\n{label} (n={len(g)}):")
    print(f"  median revenue YoY {med([r['rev'] for r in g])}%, median profit YoY {med([r['pat'] for r in g])}% (Q2 FY27)")
    print(f"  earnings STRONG {share(g, lambda r: r['strength'] == 'STRONG' if r['strength'] else None)}%, STRONG/AVERAGE+ {share(g, lambda r: r['strength'] in ('STRONG','AVERAGE+') if r['strength'] else None)}%")
    print(f"  revenue growth >= 20%: {share(g, lambda r: r['rev'] >= 20 if r['rev'] is not None else None)}%  profit growth >= 25%: {share(g, lambda r: r['pat'] >= 25 if r['pat'] is not None else None)}%")
    print(f"  Q2 result day up: {share(g, lambda r: r['react'] > 0 if r['react'] is not None else None)}%, median result-day move {med([r['react'] for r in g])}%")
    print(f"  days above the 50 DMA: median {med([r['above50'] for r in g])}%   worst fall from a peak: median {med([r['mdd'] for r in g])}%   10%+ days: median {med([r['big'] for r in g])}")
    print(f"  market cap now: median Rs {med([r['mcap'] for r in g])} Cr; start (now / gain) median Rs {med([r['mcap'] / r['ret'] for r in g if r['mcap']])} Cr")
    print(f"  our PEAD screener logged an entry this season: {share(g, lambda r: r['logged'])}%")
print("\nSectors of the 2x+ stocks:", Counter(r['sec'] for r in dbl).most_common(10))
print("\nThe 2x+ stocks:")
for r in sorted(dbl, key=lambda r: -r['ret']):
    print(f"  {r['sym']:12s} {r['ret']:.1f}x  {r['sec'][:26]:26s} rev {r['rev']} pat {r['pat']} {r['strength']} above50 {r['above50'] and round(r['above50'])}% dd {round(r['mdd'])}% logged {r['logged']} now {r['sig']}")
