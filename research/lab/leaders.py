import json, pickle, glob, statistics as stt
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'; R = '/home/claude/pead-scanner'
frames = pickle.load(open(SD + '/dv_frames.pkl', 'rb'))
eod = {}
for f in sorted(glob.glob(R + '/master/eod/*.json')):
    d = json.load(open(f)); eod[d['date']] = d.get('nse') or {}
items = {}
for fn in ('page.json', 'page-more.json'):
    for i in json.load(open(f'{SD}/verify/{fn}')).get('items') or []: items.setdefault(i['symbol'], i)
H = 15
rows = []
for sym, sec, dates, o, h, l, c, v in frames:
    dates, c = list(dates), list(c)
    for d in sorted(eod):
        if d > dates[-1] and sym in eod[d] and eod[d][sym][3]: dates.append(d); c.append(eod[d][sym][3])
    it = items.get(sym)
    if not it or not it.get('resultsReleased'): continue
    pl = it.get('plus') or {}; rs = it.get('reactionSession')
    if not rs: continue
    r = next((k for k, d in enumerate(dates) if d >= rs), None)
    if r is None: continue
    t = r + 5
    if t + H >= len(c) or t < 220: continue
    sma = lambda n, k: sum(c[k-n+1:k+1]) / n
    s50, s150, s200, s200o = sma(50, t), sma(150, t), sma(200, t), sum(c[t-219:t-19]) / 200
    stage2 = c[t] > s50 > s150 > s200 and s200 > s200o
    mc = it.get('marketCapCr') or 0
    fwd = (c[t + H] / c[t] - 1) * 100
    tl = pl.get('tradeLog') or {}
    rows.append(dict(sym=sym, strong=pl.get('strength') == 'STRONG', stage2=stage2, small=1000 <= mc <= 10000, big=mc >= 1000, fwd=fwd,
                     pead=bool(tl.get('full') or tl.get('starter')), react=(it.get('priceContext') or {}).get('resultDayPct')))
def st(g, label):
    x = [r['fwd'] for r in g]
    if not x: print(f"{label:58s} n=0"); return
    print(f"{label:58s} n={len(x):4d}  avg {sum(x)/len(x):+5.1f}%  median {stt.median(x):+5.1f}%  higher {sum(1 for a in x if a > 0)/len(x)*100:3.0f}%")
U = [r for r in rows if r['big']]
print(f"Return over the {H} sessions starting 5 sessions after the Q2 result (Rs 1,000 Cr+):")
st(U, 'All results')
L = [r for r in U if r['strong'] and r['stage2'] and r['small']]
st(L, 'LEADERS: strong earnings + Stage 2 + Rs 1,000-10,000 Cr')
st([r for r in L if (r['react'] or 0) <= 0], '  leaders whose result day was DOWN')
st([r for r in L if (r['react'] or 0) > 0], '  leaders whose result day was UP')
st([r for r in U if r['strong'] and not r['stage2']], 'Strong earnings, NOT Stage 2')
st([r for r in U if not r['strong'] and r['stage2']], 'Stage 2, earnings not strong')
st([r for r in U if r['strong'] and r['stage2'] and not r['small']], 'Strong + Stage 2, above Rs 10,000 Cr')
st([r for r in U if r['pead']], 'Your PEAD screener logged an entry')
st([r for r in L if not r['pead']], 'Leaders the PEAD screener did NOT enter')
