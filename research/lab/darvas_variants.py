"""Darvas v2 replay on every Rs 1,000 Cr+ stock: the current screen vs fixes for the misses of the late-Nov defence run.
  A  current rules (pead_plus.darvas_backtest_v2, after 0.25% costs)
  B  the 4% screen without rule 5 ("the day before the jump must be red or flat")
  C  B, and a close in the top third of the range (not the top quarter)
Then, for each trade: how strong its INDUSTRY (page's industry, e.g. Aerospace & Defense) and its broad SECTOR were over
the month before the entry (median 21-session return of the group's stocks minus the median of all stocks)."""
import json, glob, pickle, sys
from collections import defaultdict
import numpy as np
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp

SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
R = '/home/claude/pead-scanner'
frames = pickle.load(open(SD + '/dv_frames.pkl', 'rb'))
eod = {}
for f in sorted(glob.glob(R + '/master/eod/*.json')):
    d = json.load(open(f)); eod[d['date']] = d.get('nse') or {}
items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'{R}/{fn}')).get('items') or []:
        items.setdefault(it['symbol'], it)
IND = {s: (it.get('industry') or None) for s, it in items.items()}
SEC = {s: (it.get('sector') or None) for s, it in items.items()}
ix = json.load(open(R + '/master/index_nifty500.json'))
mk = pp.market_ok_by_date(ix['dates'], ix['closes'])
ix2 = json.load(open(SD + '/nifty500.json'))
mk = {**pp.market_ok_by_date(ix2['dates'], ix2['closes']), **mk}
print(f"market filter known {min(mk)} .. {max(mk)}")

series = {}
for sym, sec, dates, o, h, l, c, v in frames:
    dates, o, h, l, c, v = list(dates), list(o), list(h), list(l), list(c), list(v)
    for d in sorted(eod):
        if d > dates[-1] and sym in eod[d] and None not in eod[d][sym][:4]:
            r = eod[d][sym]; dates.append(d); o.append(r[0]); h.append(r[1]); l.append(r[2]); c.append(r[3]); v.append(r[5] or 0)
    if any(x is None for x in c + h + l):
        continue
    series[sym] = (dates, o, h, l, c, v)
print(f"{len(series)} stocks, {min(s[0][0] for s in series.values())} .. {max(s[0][-1] for s in series.values())}")

# group strength by date: median 21-session return of the group minus the median of all stocks
r21 = defaultdict(dict)
for sym, (dates, o, h, l, c, v) in series.items():
    for i in range(21, len(c)):
        r21[dates[i]][sym] = c[i] / c[i - 21] - 1
def group_rs(lab):
    out = {}
    for d, m in r21.items():
        allmed = np.median(list(m.values()))
        g = defaultdict(list)
        for s, x in m.items():
            if lab.get(s):
                g[lab[s]].append(x)
        ranked = sorted(((np.median(xs) - allmed, k) for k, xs in g.items() if len(xs) >= 3), reverse=True)
        out[d] = {k: (rs, rank / max(1, len(ranked) - 1)) for rank, (rs, k) in enumerate(ranked)}   # 0 = strongest
    return out
IRS, SRS = group_rs(IND), group_rs(SEC)

orig_hit = pp.darvas_hit
def hit_no_red(o, h, l, c, v, i, top=0.25):
    if i < 20 or None in (o[i], h[i], l[i], c[i], v[i], c[i - 1], o[i - 1], v[i - 1]):
        return False
    hi20 = max(x for x in h[i - 20:i] if x is not None)
    sma50 = sum(c[i - 49:i + 1]) / 50 if i >= 49 and None not in c[i - 49:i + 1] else None
    return (c[i] >= c[i - 1] * 1.04 and v[i] > v[i - 1] and v[i] > 100000 and c[i] >= h[i] - (h[i] - l[i]) * top
            and c[i] >= hi20 and sma50 is not None and c[i] > sma50)

def run(label, hit):
    pp.darvas_hit = hit
    out = []
    for sym, (dates, o, h, l, c, v) in series.items():
        for t in pp.darvas_backtest_v2(sym, dates, o, h, l, c, v, mk):
            d = t['entryDate']
            t['ind'], t['sec'] = IND.get(sym), SEC.get(sym)
            t['indRs'], t['indRank'] = IRS.get(d, {}).get(t['ind'], (None, None))
            t['secRs'], t['secRank'] = SRS.get(d, {}).get(t['sec'], (None, None))
            out.append(t)
    pp.darvas_hit = orig_hit
    return out

def st(tr, lab):
    cl = [t for t in tr if not t.get('open')]
    x = np.array([t['r'] for t in cl])
    if not len(x):
        print(f"  {lab:52s} n=0"); return
    w, lo = x[x > 0], x[x <= 0]
    cl = sorted(cl, key=lambda t: t['exitDate']); eq = np.cumsum([t['r'] for t in cl])
    dd = (np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]).max()
    h1 = [t['r'] for t in cl if t['entryDate'] < '2026-08-01']; h2 = [t['r'] for t in cl if t['entryDate'] >= '2026-08-01']
    print(f"  {lab:52s} closed {len(x):4d} (+{sum(1 for t in tr if t.get('open'))} open)  won {len(w)/len(x)*100:3.0f}%  avg {x.mean():+.2f}R  "
          f"total {x.sum():+6.1f}R  PF {w.sum()/-lo.sum() if lo.sum() < 0 else float('nan'):.2f}  worst dip {dd:4.1f}R  "
          f"(to Jul {np.mean(h1) if h1 else float('nan'):+.2f}, Aug-Dec {np.mean(h2) if h2 else float('nan'):+.2f})")

V = {'A current': run('A', orig_hit), 'B no "red day before"': run('B', hit_no_red),
     'C B + top-third close': run('C', lambda o, h, l, c, v, i: hit_no_red(o, h, l, c, v, i, top=1/3))}
pickle.dump(V, open(SD + '/darvas_variants.pkl', 'wb'))
print("\n== Darvas v2 replay (after 0.25% costs)")
for k, tr in V.items():
    st(tr, k)
a_keys = {(t['symbol'], t['entryDate']) for t in V['A current']}
st([t for t in V['B no "red day before"'] if (t['symbol'], t['entryDate']) not in a_keys], 'only the EXTRA trades B adds')

print("\n== By the strength of the stock's group over the month before entry (0 = strongest)")
for k in ('A current', 'B no "red day before"'):
    tr = V[k]
    print(f" {k}")
    for nm, key in (('industry', 'indRank'), ('broad sector', 'secRank')):
        for lo_, hi_, lab in ((0, 0.2, 'top fifth'), (0.2, 0.8, 'middle'), (0.8, 1.01, 'bottom fifth')):
            st([t for t in tr if t[key] is not None and lo_ <= t[key] < hi_], f"{nm}: {lab}")
        st([t for t in tr if t[key] is None], f"{nm}: unknown / under 3 stocks")

print("\n== Did the defence run show up? (entries 25 Nov - 3 Dec)")
for k, tr in V.items():
    rec = sorted([t for t in tr if t['entryDate'] >= '2026-11-25'], key=lambda t: t['entryDate'])
    print(f" {k}: " + ", ".join(f"{t['symbol']} {t['entryDate'][5:]} ({t['ind']})" for t in rec[:30]))
