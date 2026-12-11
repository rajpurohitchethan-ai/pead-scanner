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

def fwd(s, i, hold):
    """Buy the open of session i, sell the close of session i + hold - 1."""
    j = i + hold - 1
    if j >= len(s['c']):
        return None
    return (s['c'][j] / s['o'][i] - 1) * 100 - COST

def trail(s, i, stop_pct=8.0, max_hold=40):
    """Buy the open of session i; out at the first close under the 10 EMA (from the 3rd session) or 8% under the buy."""
    e = s['o'][i]
    for j in range(i, min(len(s['c']), i + max_hold)):
        if s['c'][j] < e * (1 - stop_pct / 100) or (j >= i + 2 and s['c'][j] < s['e10'][j]):
            return (s['c'][j] / e - 1) * 100 - COST
    j = min(len(s['c']), i + max_hold) - 1
    return (s['c'][j] / e - 1) * 100 - COST if j > i else None

def stat(xs, lab, base=None):
    xs = [x for x in xs if x is not None]
    if not xs:
        print(f"  {lab:64s} n=0"); return None
    a = np.array([x[1] for x in xs]); dts = [x[0] for x in xs]
    h1 = [x[1] for x in xs if x[0] < '2026-06-01']; h2 = [x[1] for x in xs if x[0] >= '2026-06-01']
    print(f"  {lab:64s} n={len(a):5d} avg {a.mean():+6.2f}% median {np.median(a):+6.2f}% won {np.mean(a > 0)*100:3.0f}%"
          f" | Dec-May {np.mean(h1) if h1 else float('nan'):+6.2f}% Jun-Dec {np.mean(h2) if h2 else float('nan'):+6.2f}%")
    return a.mean()

# ---- 1. weekly rebalance (every 5 sessions): hot industries, their leaders / laggards / everything, vs the rest
weeks = [CAL[k] for k in range(25, len(CAL) - 1, 5)]
print(f"\n== 1. Every week ({len(weeks)} weeks): buy next morning, hold 5 / 10 / 20 sessions (or trail the 10 EMA)")
for hold in (5, 10, 20, 'trail'):
    out = defaultdict(list)
    for d in weeks:
        rk = rank.get(d)
        if not rk:
            continue
        nI = len(rk)
        for sym, x in r5[d].items():
            s = S[sym]; i = at(s, d)
            if i is None or i + 1 >= len(s['c']):
                continue
            ind = IND[sym]
            if ind not in rk:
                continue
            f = trail(s, i + 1) if hold == 'trail' else fwd(s, i + 1, hold)
            if f is None:
                continue
            n = rk[ind][0]
            peers = sorted(((r5[d][t], t) for t in r5[d] if IND[t] == ind), reverse=True)
            pos = [t for _, t in peers].index(sym)
            grp = 'top3' if n < 3 else 'top10' if n < 10 else 'bottom10' if n >= nI - 10 else 'middle'
            out[('all', grp)].append((d, f))
            if pos < 3:
                out[('leaders', grp)].append((d, f))
            if pos >= len(peers) - 3:
                out[('laggards', grp)].append((d, f))
            out[('all', 'everything')].append((d, f))
    print(f" hold {hold}{' sessions' if hold != 'trail' else ' (10 EMA / 8% stop, up to 40 sessions)'}:")
    stat(out[('all', 'everything')], 'every liquid stock (the market)')
    for what in ('all', 'leaders', 'laggards'):
        for grp, lab in (('top3', "the week's top 3 industries"), ('top10', 'industries ranked 4-10'), ('middle', 'middle industries'), ('bottom10', 'the 10 weakest industries')):
            stat(out[(what, grp)], f"{what:8s} in {lab}")

# ---- 2. Darvas v2 trades: was the stock's industry hot that week (1-week rank at the entry)?
V = pickle.load(open(SD + '/darvas_variants.pkl', 'rb'))
print("\n== 2. Darvas v2 trades (closed, after costs) by the industry's weekly rank on the entry day")
for key in ('A current', 'B no "red day before"'):
    tr = [t for t in V[key] if not t.get('open')]
    def grp(t):
        rk = rank.get(t['entryDate'], {}); x = rk.get(IND.get(t['symbol']))
        return None if x is None else ('top3' if x[0] < 3 else 'top10' if x[0] < 10 else 'rest')
    print(f" {key}:")
    for g_, lab in (('top3', 'industry in the top 3 that week'), ('top10', 'ranked 4-10'), ('rest', 'all other industries')):
        g = [t['r'] for t in tr if grp(t) == g_]
        if g:
            a = np.array(g); print(f"   {lab:40s} n={len(a):3d} won {np.mean(a > 0)*100:3.0f}% avg {a.mean():+.2f}R total {a.sum():+6.1f}R")

# ---- 3. Breakouts: a new 20-day closing high on 1.5x volume; in a top-3 / top-10 industry vs elsewhere
print("\n== 3. Breakouts (close at a new 20-day high on 1.5x+ volume): buy next open, trail the 10 EMA / 8% stop")
out = defaultdict(list); last = {}
for k in range(25, len(CAL) - 1):
    d = CAL[k]; rk = rank.get(d)
    if not rk:
        continue
    for sym in r5[d]:
        s = S[sym]; i = at(s, d)
        if i is None or i < 21 or i + 1 >= len(s['c']):
            continue
        if not (s['c'][i] >= s['h'][i - 20:i].max() and s['v'][i] >= 1.5 * s['v'][i - 20:i].mean()):
            continue
        if last.get(sym) is not None and k - last[sym] < 10:
            continue
        last[sym] = k
        ind = IND[sym]
        if ind not in rk:
            continue
        f = trail(s, i + 1)
        if f is None:
            continue
        n = rk[ind][0]
        out['top3' if n < 3 else 'top10' if n < 10 else 'rest'].append((d, f))
stat(out['top3'], "breakout in one of the week's top 3 industries")
stat(out['top10'], 'breakout in an industry ranked 4-10')
stat(out['rest'], 'breakout in any other industry')

# ---- 4. The defence example
print("\n== 4. Aerospace & Defense: weekly rank (of ~110 industries) and median 5-day move")
for d in CAL[-30:]:
    x = rank.get(d, {}).get('Aerospace & Defense')
    if x:
        print(f"  {d}: rank {x[0] + 1} of {x[1]}, median 5-day {x[2] * 100:+.1f}%")
