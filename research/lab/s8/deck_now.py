import json, os, re, pickle, numpy as np
import lab8
L = lab8.build(); F = L['F']
R_ = '/home/claude/pead-scanner'
days = sorted(x[:-5] for x in os.listdir(R_ + '/master/eod') if x[:10] > L['CAL'][-1])
EOD = {d: json.load(open(f'{R_}/master/eod/{d}.json'))['nse'] for d in days}
items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'{R_}/{fn}')).get('items') or []: items.setdefault(it['symbol'], it)
DV = json.load(open(f'{R_}/master/darvas.json'))
dvrows = {r['symbol']: r for r in (DV.get('rows') or [])} if isinstance(DV, dict) else {}
def indrank(it):
    for ch in ((it.get('plus') or {}).get('evidence') or {}).get('checks') or []:
        if ch.get('key') == 'industry':
            m = re.search(r'ranks (\d+) of 100', ch.get('text', '')); return int(m.group(1)) if m else None
out = {'breakout': [], 'setup': []}
for sym, f in F.items():
    o, h, l, c, v = (list(f[k]) for k in 'ohlcv')
    if f['d'][-1] != L['CAL'][-1]: continue
    miss = False
    for d in days:
        r = EOD[d].get(sym)
        if not r or r[3] is None: miss = True; break
        o.append(r[0]); h.append(r[1]); l.append(r[2]); c.append(r[3]); v.append(r[5])
    if miss or len(c) < 270: continue
    h, l, c, v = map(np.array, (h, l, c, v)); t = len(c) - 1
    to20 = (c[-20:] * v[-20:]).mean() / 1e7
    if to20 < 5 or c[t] < 20: continue
    s50, s150, s200 = c[-50:].mean(), c[-150:].mean(), c[-200:].mean()
    if not (c[t] > s50 > s150 > s200): continue
    it = items.get(sym) or {}; rs = (it.get('plus') or {}).get('rsRating'); ind = indrank(it)
    tag = dict(sym=sym, close=round(float(c[t]), 2), rs=rs, ind=ind, industry=it.get('industry'),
               darvas=(dvrows.get(sym) or {}).get('watch'), pead=((it.get('plus') or {}).get('plan') or {}).get('signal'))
    # breakout today: base = the 10 sessions before today
    H52 = h[t - 260:t - 10].max(); bh, bl = h[t - 10:t].max(), l[t - 10:t].min(); lvl = max(bh, H52)
    if (bh / bl - 1) * 100 <= 8 and bh >= 0.95 * H52 and c[t] > lvl and c[t - 1] <= lvl:
        out['breakout'].append(dict(tag, base=round((bh / bl - 1) * 100, 1), trigger=round(float(lvl), 2), stop=round(float(bl), 2),
                                    risk=round((c[t] - bl) / c[t] * 100, 1), vol=round(float(v[t] / v[-51:-1].mean()), 1)))
    # setting up: last 10 sessions incl. today tight, near the old high, not broken out
    H52b = h[t - 259:t - 9].max(); bh2, bl2 = h[t - 9:t + 1].max(), l[t - 9:t + 1].min(); lvl2 = max(bh2, H52b)
    if (bh2 / bl2 - 1) * 100 <= 8 and bh2 >= 0.95 * H52b and c[t] <= lvl2 and c[t] >= 0.97 * lvl2:
        out['setup'].append(dict(tag, base=round((bh2 / bl2 - 1) * 100, 1), trigger=round(float(lvl2), 2), stop=round(float(bl2), 2),
                                 away=round((lvl2 / c[t] - 1) * 100, 1), risk=round((lvl2 - bl2) / lvl2 * 100, 1)))
print('data to', days[-1])
for k, g in out.items():
    g.sort(key=lambda x: -(x['rs'] or 0))
    print(f"\n== {k}: {len(g)}")
    for x in g:
        if (x['rs'] or 0) >= 80: print(x)
