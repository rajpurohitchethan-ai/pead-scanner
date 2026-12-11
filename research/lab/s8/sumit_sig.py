"""Owner, 9 Dec: Sumit Gupta's (Darvas Box Trader) swing setups, as the owner described them.
Universe: liquid (20-day turnover Rs 5 Cr+), Stage 2 (close > 150 > 200 SMA, 50 > 150), RSI(14) >= 60.
Boxes (classic Darvas): a high not beaten for the next 3 sessions is the box top; the lowest low after it that holds for
3 sessions is the bottom; a close above the top is a breakout. A close under the 50-day average resets the count; the
FIRST breakout after a reset is skipped ("let it settle"); from the second breakout on:
  HUMBLE: within 3-20 sessions the low comes to the 10 EMA (low <= 10 EMA x 1.01, close >= 10 EMA x 0.99) and it
          reverses (close above the previous day's high) -> buy that close; stop 1% under the pullback low.
  ZIDDI:  it holds flat for 5+ sessions (range <= 6%) while the 10 EMA catches up (10 EMA within 2% of the flat range's
          low), then closes above the flat range's high -> buy that close; stop 1% under the flat range's low.
Risk <= 10%. Exits: half at +2R + trail 10 EMA (your Darvas exit) and half at +2R + trail 20 EMA (his 10-or-20 trail).
Sector: industry in the top third by RS (his "trending sector, peers moving")."""
import json, pickle, numpy as np
import lab8
L = lab8.build(); F, MK = L['F'], L['MK']
R_ = '/home/claude/pead-scanner'; items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'{R_}/{fn}')).get('items') or []: items.setdefault(it['symbol'], it)
IND = {s: it.get('industry') for s, it in items.items() if it.get('industry')}
IR = lab8.industry_rs(L, IND)
def rsi14(c):
    d = np.diff(c, prepend=c[0]); up = np.where(d > 0, d, 0.0); dn = np.where(d < 0, -d, 0.0)
    au = np.zeros(len(c)); ad = np.zeros(len(c)); a = 1 / 14
    for i in range(1, len(c)): au[i] = au[i - 1] + a * (up[i] - au[i - 1]); ad[i] = ad[i - 1] + a * (dn[i] - ad[i - 1])
    return 100 - 100 / (1 + au / np.where(ad == 0, 1e-9, ad))
def R_of(f, t, e, s, rule):
    p, _ = lab8.exit_path(f, t, e, s, rule)
    if not p: return None
    R = e - s
    return sum(fr * (px - e) / R for _, fr, px in p) - 0.6 / 100 * e / R      # 0.6% a round trip
out = []
for sym, f in F.items():
    o, h, l, c, e10 = f['o'], f['h'], f['l'], f['c'], f['e10']
    n = len(c)
    if n < 300: continue
    rsi = rsi14(c)
    st2 = (c > f['s150']) & (f['s150'] > f['s200']) & (f['s50'] > f['s150'])
    count = 0; i = 210; top = bot = None
    while i < n - 25:
        if c[i] < f['s50'][i]: count = 0; top = bot = None
        # find a box top: high not beaten for 3 sessions
        if top is None:
            if h[i] >= h[i - 1] and all(h[i + k] < h[i] for k in (1, 2, 3)): top, ti, bot = h[i], i, None
            i += 1; continue
        if bot is None:
            j = i
            if all(l[j + k] >= l[j] for k in (1, 2, 3)) and j > ti: bot = min(l[ti:j + 1])
            if h[i] > top: top = None; continue
            i += 1; continue
        if c[i] > top:                                   # breakout
            count += 1; b = i
            ok = count >= 2 and f['to20'][b] >= 5 and st2[b] and rsi[b] >= 60 and f['d'][b] >= '2019-01-01'
            if ok:
                base = dict(sym=sym, bdate=f['d'][b], mk=MK.get(f['d'][b]), ind=IR.get((IND.get(sym), int(f['cal'][b]))))
                # HUMBLE
                for j in range(b + 3, min(b + 21, n - 2)):
                    if c[j] < f['s50'][j]: break
                    if l[j] <= e10[j] * 1.01 and c[j] >= e10[j] * 0.99 and c[j] > h[j - 1]:
                        s = min(l[b:j + 1]) * 0.99; e = c[j]
                        if 0 < (e - s) / e <= 0.10:
                            for rule in ('darvas', 'darvas_ema20'):
                                r = R_of(f, j, e, s, rule)
                                if r is not None: out.append(dict(base, setup='HUMBLE', rule=rule, date=f['d'][j], R=r, t=j, e=e, s=s))
                        break
                # ZIDDI
                for j in range(b + 6, min(b + 31, n - 2)):
                    win = slice(j - 5, j)
                    hi, lo = h[win].max(), l[win].min()
                    if hi / lo - 1 <= 0.06 and abs(e10[j - 1] / lo - 1) <= 0.02 and c[j] > hi:
                        s = lo * 0.99; e = c[j]
                        if 0 < (e - s) / e <= 0.10:
                            for rule in ('darvas', 'darvas_ema20'):
                                r = R_of(f, j, e, s, rule)
                                if r is not None: out.append(dict(base, setup='ZIDDI', rule=rule, date=f['d'][j], R=r, t=j, e=e, s=s))
                        break
            top = bot = None; i += 1; continue
        if l[i] < bot: top = bot = None
        i += 1
pickle.dump(out, open('sumit_sig.pkl', 'wb'))
def st(g):
    if not g: return '   n=0'
    a = np.array([x['R'] for x in g]); w, lo = a[a > 0].sum(), -a[a < 0].sum()
    return f"n={len(a):4d} {a.mean():+.2f}R won {100 * (a > 0).mean():3.0f}% PF {w / lo if lo else 0:.2f}"
per = lambda g, a, b: [x for x in g if a <= x['date'][:4] <= b]
print("R after 0.6% costs. Your current Darvas setups for comparison: see below.")
for setup in ('HUMBLE', 'ZIDDI'):
    for rule, lab in (('darvas', 'half +2R, trail 10 EMA'), ('darvas_ema20', 'half +2R, trail 20 EMA')):
        g = [x for x in out if x['setup'] == setup and x['rule'] == rule]
        print(f"\n{setup} ({lab}): 2019-23 {st(per(g, '2019', '2023'))} | 2024-26 {st(per(g, '2024', '2026'))}")
        for nm, cond in (('trending industry (top third RS)', lambda x: x['ind'] is not None and x['ind'] >= 67),
                         ('market above its 50 EMA', lambda x: x['mk']), ('both', lambda x: x['mk'] and x['ind'] is not None and x['ind'] >= 67)):
            gg = [x for x in g if cond(x)]
            print(f"   + {nm:34s} 2019-23 {st(per(gg, '2019', '2023'))} | 2024-26 {st(per(gg, '2024', '2026'))}")
# yours, same cost
for nm, fn in (('YOUR Darvas pullback', 'darvas_rows_A.pkl'),):
    try:
        rows = pickle.load(open(fn, 'rb'))
        g = [dict(date=r['date'], R=r['darvas'] - 0.35 / 100 * r['price'] / max(1e-9, r['price'] * r['risk'] / 100)) for r in rows if r.get('darvas') is not None]
        print(f"\n{nm} (its own exit, extra cost to 0.6%): 2019-23 {st(per(g, '2019', '2023'))} | 2024-26 {st(per(g, '2024', '2026'))}")
    except Exception as ex:
        print(nm, 'not loaded', ex)
