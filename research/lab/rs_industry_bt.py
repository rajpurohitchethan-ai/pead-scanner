"""Owner's idea (4 Dec): buy the strongest stocks in the strongest-RS industries ("leading stock in a leading industry").
Industry RS = median of its liquid Rs 1,000 Cr+ stocks' RS score; stock RS score = 2 x 3-month return + 6-month return
(the page's RS rating formula; 3-month only where 6 months of history is missing, shown separately).
Every 10 sessions: top K industries (3+ liquid stocks), top N stocks by RS inside each; buy the next open, sell the close
20 sessions later. Costs 0.25% round trip. Compared with every liquid stock bought the same way (the market)."""
import json, glob, pickle, sys
from collections import defaultdict
import numpy as np
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp

SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'; R = '/home/claude/pead-scanner'
COST, HOLD, STEP = 0.25, 20, 10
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
    S[sym] = dict(d={x: i for i, x in enumerate(dates)}, o=np.array(o), h=np.array(h), l=np.array(l), c=np.array(c), v=np.array(v, float))
CAL = sorted({x for s in S.values() for x in s['d']})
CAL = [d for d in CAL if sum(1 for s in S.values() if d in s['d']) > 500]

def snapshot(d, six=True):
    """Per liquid stock: RS score, 20-day turnover OK, Stage 2, distance to the 52-week high."""
    out = {}
    for sym, s in S.items():
        i = s['d'].get(d)
        if i is None or i < (126 if six else 63):
            continue
        c = s['c']
        if float(np.mean(c[i - 19:i + 1] * s['v'][i - 19:i + 1])) / 1e7 < 5:
            continue
        r63 = c[i] / c[i - 63] - 1
        score = 2 * r63 + (c[i] / c[i - 126] - 1) if six else r63
        s50, s150 = c[i - 49:i + 1].mean(), c[i - 149:i + 1].mean() if i >= 149 else None
        s200, s200p = (c[i - 199:i + 1].mean(), c[i - 219:i - 19].mean()) if i >= 219 else (None, None)
        st2 = bool(s150 is not None and s200 is not None and c[i] > s50 > s150 > s200 and s200 > s200p)
        hi = s['h'][max(0, i - 249):i + 1].max()
        out[sym] = dict(score=score, stage2=st2, nearHi=c[i] / hi - 1, ext50=c[i] / s50 - 1)
    return out

def ret(sym, d):
    s = S[sym]; i = s['d'].get(d)
    if i is None or i + HOLD >= len(s['c']):
        return None
    return (s['c'][i + HOLD] / s['o'][i + 1] - 1) * 100 - COST

def run(six, K, N, pick='rs', label=None):
    rows = []
    for k in range(0, len(CAL) - HOLD - 1, STEP):
        d = CAL[k]
        snap = snapshot(d, six)
        if len(snap) < 400:
            continue
        g = defaultdict(list)
        for sym, x in snap.items():
            g[IND[sym]].append((x['score'], sym))
        inds = sorted(((np.median([a for a, _ in xs]), ind) for ind, xs in g.items() if len(xs) >= 3), reverse=True)
        if pick == 'market':
            chosen = list(snap)
        elif pick == 'top_rs_any':
            chosen = [s for _, s in sorted(((x['score'], s) for s, x in snap.items()), reverse=True)[:K * N]]
        else:
            band = inds[:K] if pick != 'weak_inds' else inds[-K:]
            chosen = []
            for _, ind in band:
                mem = sorted(g[ind], reverse=True)
                if pick in ('rs', 'weak_inds'):
                    chosen += [s for _, s in mem[:N]]
                elif pick == 'laggard':
                    chosen += [s for _, s in mem[-N:]]
                elif pick == 'rs_stage2_near_hi':
                    chosen += [s for _, s in mem if snap[s]['stage2'] and snap[s]['nearHi'] >= -0.10][:N]
                elif pick == 'rs_not_extended':
                    chosen += [s for _, s in mem if snap[s]['ext50'] <= 0.15][:N]
                elif pick == 'all_members':
                    chosen += [s for _, s in mem]
        for sym in chosen:
            r = ret(sym, d)
            if r is not None:
                rows.append((d, sym, r))
    return rows

def show(rows, lab, mkt=None):
    if not rows:
        print(f"  {lab:62s} n=0"); return
    a = np.array([r for _, _, r in rows])
    per = defaultdict(list)
    for d, _, r in rows:
        per[d].append(r)
    port = np.array([np.mean(v) for _, v in sorted(per.items())])            # equal weight per rebalance
    h1 = [np.mean(v) for d, v in per.items() if d < '2026-06-01']; h2 = [np.mean(v) for d, v in per.items() if d >= '2026-06-01']
    beat = ''
    if mkt:
        m = {d: np.mean(v) for d, v in mkt.items()}
        diff = [np.mean(v) - m[d] for d, v in per.items() if d in m]
        beat = f" beat the market {sum(1 for x in diff if x > 0)}/{len(diff)} times, by {np.mean(diff):+.2f}% avg"
    print(f"  {lab:62s} picks {len(a):4d} won {np.mean(a > 0)*100:3.0f}% | 20-day return avg {port.mean():+5.2f}% "
          f"(Dec-May {np.mean(h1) if h1 else float('nan'):+5.2f}%, Jun-Dec {np.mean(h2) if h2 else float('nan'):+5.2f}%){beat}")

for six, lab6 in ((False, '3-month RS (from Dec 2025)'), (True, 'page RS formula: 2 x 3-month + 6-month (from Mar 2026)')):
    mk = run(six, 0, 0, 'market')
    mkt = defaultdict(list)
    for d, _, r in mk:
        mkt[d].append(r)
    print(f"\n== {lab6}: {len(mkt)} rebalances, buy next open, hold 20 sessions")
    show(mk, 'MARKET: every liquid Rs 1,000 Cr+ stock')
    show(run(six, 10, 1, 'top_rs_any'), 'top 10 RS stocks, any industry', mkt)
    for K, N in ((3, 3), (4, 2), (3, 1), (5, 2)):
        show(run(six, K, N, 'rs'), f'top {K} RS industries, top {N} RS stocks in each', mkt)
    show(run(six, 4, 99, 'all_members'), 'top 4 RS industries, ALL their stocks', mkt)
    print("   which stocks inside the top 4 industries (2 each):")
    show(run(six, 4, 2, 'rs_stage2_near_hi'), '   highest RS that are Stage 2 and within 10% of the 52w high', mkt)
    show(run(six, 4, 2, 'rs_not_extended'), '   highest RS not more than 15% above the 50-day average', mkt)
    show(run(six, 4, 2, 'laggard'), '   the 2 WEAKEST stocks (catch-up idea)', mkt)
    show(run(six, 4, 2, 'weak_inds'), 'contrast: bottom 4 RS industries, their top 2', mkt)
