"""8-year backtest (2019-2026) of the owner's idea: leading stocks in leading RS industries.
Universe at each date: today's Rs 1,000 Cr+ stocks (survivorship bias: stocks that died or shrank are missing, so absolute
returns are flattered; the comparison with the same universe's 'market' is the fair one), with 20-day average turnover
>= Rs 5 Cr on that date and 126+ sessions of history. Stock RS score = 2 x 3-month + 6-month return (page formula).
Industry RS = median of its stocks' scores (3+ stocks). Buy the next session's open, hold H sessions, 0.25% costs."""
import json, sys
from collections import defaultdict
import numpy as np
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp
import daily8

R = '/home/claude/pead-scanner'
COST = 0.25
S, _ = daily8.load()
IX = S.pop('NIFTY500'); S.pop('NIFTY50', None)
items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'{R}/{fn}')).get('items') or []:
        items.setdefault(it['symbol'], it)
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
CAL = IX[0]
ixc = IX[1][:, 3]
ixe = np.array(pp._ema_series(list(ixc), 50))
MK = {d: ixc[i] > ixe[i] for i, d in enumerate(CAL) if i >= 49}
POS = {}
for sym, (d, a) in S.items():
    POS[sym] = {x: i for i, x in enumerate(d)}
print(f"{len(S)} stocks, index {CAL[0]} .. {CAL[-1]} ({len(CAL)} sessions)")

_SNAP = {}
def snapshot(day):
    if day in _SNAP:
        return _SNAP[day]
    out = _SNAP[day] = {}
    for sym, (d, a) in S.items():
        i = POS[sym].get(day)
        if i is None or i < 130 or sym not in IND:
            continue
        c = a[:, 3]
        if np.mean(c[i - 19:i + 1] * a[i - 19:i + 1, 4]) / 1e7 < 5 or c[i] < 20:
            continue
        sc = 2 * (c[i] / c[i - 63] - 1) + (c[i] / c[i - 126] - 1)
        out[sym] = (sc, c[i] / c[i - 49:i + 1].mean() - 1)
    return out

def fwd(sym, day, H):
    d, a = S[sym]; i = POS[sym].get(day)
    if i is None or i + H >= len(d):
        return None
    return (a[i + H, 3] / a[i + 1, 0] - 1) * 100 - COST

def picks(snap, how, K, N):
    if how == 'market':
        return list(snap)
    if how == 'top_rs':
        return [s for _, s in sorted(((v[0], s) for s, v in snap.items()), reverse=True)[:N]]
    g = defaultdict(list)
    for s, v in snap.items():
        g[IND[s]].append((v[0], s, v[1]))
    inds = sorted(((np.median([x[0] for x in m]), k) for k, m in g.items() if len(m) >= 3), reverse=True)
    band = inds[:K] if how != 'weak_inds' else inds[-K:]
    out = []
    for _, k in band:
        m = sorted(g[k], reverse=True)
        if how == 'not_extended':
            m = [x for x in m if x[2] <= 0.15]
        if how == 'all_members':
            out += [x[1] for x in m]
        else:
            out += [x[1] for x in m[:N]]
    return out

def run(how, K=3, N=3, H=20, step=20, market=False):
    """Non-overlapping when step == H: an equal-weight portfolio rebalanced every H sessions (cash when filtered out)."""
    per = []
    for k in range(130, len(CAL) - H - 1, step):
        day = CAL[k]
        if market and not MK.get(day, False):
            per.append((day, 0.0, 0)); continue
        snap = snapshot(day)
        if len(snap) < 150:
            continue
        rs = [fwd(s, day, H) for s in picks(snap, how, K, N)]
        rs = [x for x in rs if x is not None]
        if rs:
            per.append((day, float(np.mean(rs)), len(rs)))
    return per

def summary(per, lab, base=None):
    if not per:
        print(f"  {lab:58s} none"); return
    r = np.array([x[1] for x in per]) / 100
    eq = np.cumprod(1 + r)
    years = len(per) * 20 / 250
    cagr = eq[-1] ** (1 / years) - 1
    dd = (1 - eq / np.maximum.accumulate(eq)).max()
    byy = defaultdict(list)
    for dday, x, _ in per:
        byy[dday[:4]].append(x / 100)
    yr = ' '.join(f"{y[2:]}:{(np.prod([1 + v for v in vs]) - 1) * 100:+4.0f}%" for y, vs in sorted(byy.items()))
    vs = ''
    if base:
        b = {d: x for d, x, _ in base}
        diff = [x - b[d] for d, x, _ in per if d in b]
        vs = f" beat mkt {sum(1 for x in diff if x > 0)}/{len(diff)}"
    print(f"  {lab:58s} CAGR {cagr*100:+5.1f}% worst dip {dd*100:4.0f}%{vs} | {yr}")

if __name__ == '__main__':
    print("\n== Equal-weight portfolios rebalanced every 20 sessions (about monthly), 2019-2026, after 0.25% per trade")
    mkt = run('market')
    summary(mkt, 'MARKET: every liquid Rs 1,000 Cr+ stock (same universe)')
    n500 = [(CAL[k], (ixc[k + 20] / ixc[k] - 1) * 100, 1) for k in range(130, len(CAL) - 21, 20)]
    summary(n500, 'NIFTY 500 index (no costs)')
    for how, K, N, lab in (('top_rs', 0, 10, 'top 10 RS stocks, any industry'), ('top_rs', 0, 20, 'top 20 RS stocks, any industry'),
                           ('rs', 3, 3, 'top 3 RS industries x top 3 RS stocks'), ('rs', 4, 2, 'top 4 RS industries x top 2'),
                           ('rs', 5, 3, 'top 5 RS industries x top 3'), ('not_extended', 3, 3, 'top 3 industries x top 3 not stretched (<=15% over 50d)'),
                           ('not_extended', 5, 3, 'top 5 industries x top 3 not stretched'), ('all_members', 3, 0, 'top 3 RS industries, ALL their stocks'),
                           ('weak_inds', 3, 3, 'contrast: bottom 3 industries x top 3')):
        summary(run(how, K, N), lab, mkt)
    print("\n== The same with the market filter (cash when the NIFTY 500 is under its 50-day EMA at the rebalance)")
    summary(run('market', market=True), 'MARKET with the filter')
    for how, K, N, lab in (('top_rs', 0, 10, 'top 10 RS stocks, any industry'), ('rs', 3, 3, 'top 3 RS industries x top 3 RS stocks'),
                           ('not_extended', 3, 3, 'top 3 industries x top 3 not stretched'), ('not_extended', 5, 3, 'top 5 industries x top 3 not stretched')):
        summary(run(how, K, N, market=True), lab + ' + filter', mkt)
    print("\n== Holding period (top 3 industries x top 3 not stretched, no filter)")
    for H in (10, 40, 60):
        per = run('not_extended', 3, 3, H=H, step=H)
        r = np.array([x[1] for x in per]) / 100; eq = np.cumprod(1 + r); yrs = len(per) * H / 250
        print(f"  hold {H:2d} sessions: CAGR {(eq[-1] ** (1 / yrs) - 1) * 100:+5.1f}%  worst dip {(1 - eq / np.maximum.accumulate(eq)).max() * 100:4.0f}%")
