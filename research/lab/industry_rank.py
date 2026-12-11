"""Owner's idea (4 Dec): when an industry tops the weekly "Industry movers" panel, buy its stocks (Darvas style or
another way). Replays the panel daily over the past year (median 5-session move of each industry's liquid Rs 1,000 Cr+
stocks, 3+ stocks), then tests what buying in the hot industries did next, against the same trades elsewhere.
Entries: the NEXT session's open (the panel updates after the close). Costs 0.25% round trip."""
import json, glob, pickle, sys
from collections import defaultdict
import numpy as np
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp

SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'; R = '/home/claude/pead-scanner'
COST = 0.25
frames = pickle.load(open(SD + '/dv_frames.pkl', 'rb'))
eod = {}
for f in sorted(glob.glob(R + '/master/eod/*.json')):
    d = json.load(open(f)); eod[d['date']] = d.get('nse') or {}
items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'{R}/{fn}')).get('items') or []:
        items.setdefault(it['symbol'], it)
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
S = {}
for sym, sec, dates, o, h, l, c, v in frames:
    if sym not in IND:
        continue
    dates, o, h, l, c, v = list(dates), list(o), list(h), list(l), list(c), list(v)
    for d in sorted(eod):
        if d > dates[-1] and sym in eod[d] and None not in eod[d][sym][:4]:
            r_ = eod[d][sym]; dates.append(d); o.append(r_[0]); h.append(r_[1]); l.append(r_[2]); c.append(r_[3]); v.append(r_[5] or 0)
    if any(x is None for x in o + h + l + c):
        continue
    S[sym] = dict(d={x: i for i, x in enumerate(dates)}, dates=dates, o=np.array(o), h=np.array(h), l=np.array(l),
                  c=np.array(c), v=np.array(v, dtype=float), e10=np.array(pp._ema_series(c, 10)))
CAL = sorted({x for s in S.values() for x in s['dates']})
CAL = [d for d in CAL if sum(1 for s in S.values() if d in s['d']) > 500]
print(f"{len(S)} stocks with an industry, {len(CAL)} sessions {CAL[0]} .. {CAL[-1]}")

def at(s, d):
    return s['d'].get(d)
# daily panel: industry median 5-session move among liquid stocks (20-day average turnover >= Rs 5 Cr)
rank = {}            # date -> {industry: (rank0 = hottest, n_industries, median5)}
r5 = {}              # date -> {sym: 5-session return}
for k in range(25, len(CAL)):
    d, d5 = CAL[k], CAL[k - 5]
    g = defaultdict(list); rr = {}
    for sym, s in S.items():
        i, j = at(s, d), at(s, d5)
        if i is None or j is None or i < 20:
            continue
        turn = float(np.mean(s['c'][i - 19:i + 1] * s['v'][i - 19:i + 1])) / 1e7
        if turn < 5:
            continue
        x = s['c'][i] / s['c'][j] - 1
        rr[sym] = x; g[IND[sym]].append(x)
    meds = sorted(((float(np.median(xs)), ind) for ind, xs in g.items() if len(xs) >= 3), reverse=True)
    rank[d] = {ind: (n, len(meds), m) for n, (m, ind) in enumerate(meds)}
    r5[d] = rr


pickle.dump({'rank': rank, 'IND': IND}, open(SD + '/industry_rank.pkl', 'wb'))
