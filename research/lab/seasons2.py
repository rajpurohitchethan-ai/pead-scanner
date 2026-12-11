"""Five result seasons (Q2 FY26 .. Q2 FY27): the biggest post-result movers vs the PEAD entry rules (price part).
Result time = the earliest NSE XBRL filing time for the quarter (nseResultListing); reaction session = that day
if filed before 15:30 IST, else the next session. Entry rules mirror pead_plus.trade_plan: early (<= 2 sessions,
reaction >= 4% on 2x volume, above the result-day high), box breakout (close above the reaction day + 5 sessions
high), pullback (10/21 EMA zone then a close above the previous high); stop 1% under the result-day low, risk <= 10%,
at most 3% above the trigger; no entry once a close is under the result-day low or the reaction was negative.
Exit: the owner's rule (simulate_exit_rule). Costs 0.25%. The earnings filter is applied only where known (Q2 FY27)."""
import json, glob, pickle, sys
from collections import Counter, defaultdict
from datetime import datetime, date
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'; R = '/home/claude/pead-scanner'
frames = pickle.load(open(SD + '/dv_frames.pkl', 'rb'))
eod = {}
for f in sorted(glob.glob(R + '/master/eod/*.json')):
    d = json.load(open(f)); eod[d['date']] = d.get('nse') or {}
items = {}
for fn in ('page.json', 'page-more.json'):
    for i in json.load(open(f'{SD}/verify/{fn}')).get('items') or []: items.setdefault(i['symbol'], i)
SEASONS = {'2025-09-30': 'Q2 FY26', '2025-12-31': 'Q3 FY26', '2026-03-31': 'Q4 FY26', '2026-06-30': 'Q1 FY27', '2026-09-30': 'Q2 FY27'}
H = 20
CHASE = float(sys.argv[1]) if len(sys.argv) > 1 else 3.0
MAXR = float(sys.argv[2]) if len(sys.argv) > 2 else 10.0
ix = json.load(open(SD + '/nifty500.json')); MK = pp.market_ok_by_date(ix['dates'], ix['closes'])

def ema(a, n):
    return pp._ema_series(a, n)

out, check = [], []
for sym, sec, dates, o, h, l, c, v in frames:
    dates, o, h, l, c, v = list(dates), list(o), list(h), list(l), list(c), list(v)
    for d in sorted(eod):
        if d > dates[-1] and sym in eod[d] and None not in eod[d][sym][:4]:
            r_ = eod[d][sym]; dates.append(d); o.append(r_[0]); h.append(r_[1]); l.append(r_[2]); c.append(r_[3]); v.append(r_[5] or 0)
    it = items.get(sym)
    if not it: continue
    isin = str(it.get('eventId') or '').split('|')[0]
    try:
        ev = json.load(open(f'{R}/events/{isin}_2026-09-30.json'))
    except Exception:
        continue
    rows = (ev.get('nseResultListing') or {}).get('rows') or []
    e10, e21 = ema(c, 10), ema(c, 21)
    strength_q2 = (it.get('plus') or {}).get('strength')
    for pe, label in SEASONS.items():
        fl = [r_.get('filedAt') for r_ in rows if r_.get('periodEnd') == pe and r_.get('filedAt') and not r_.get('cumulative')]
        if not fl: continue
        ft = min(datetime.fromisoformat(x) for x in fl)
        day = ft.date().isoformat()
        r = next((k for k, d in enumerate(dates) if d > day or (d == day and (ft.hour, ft.minute) < (15, 30))), None)
        if r is None or r < 60 or r + 5 >= len(c): continue
        if pe == '2026-09-30':
            check.append((((ev.get('fields') or {}).get('reaction_session') or {}).get('value'), dates[r]))
        react = (c[r] / c[r - 1] - 1) * 100
        v50 = sum(v[r - 50:r]) / 50 or 1
        rvol = v[r] / v50
        hi_end = min(len(c) - 1, r + H)
        post = (c[hi_end] / c[r] - 1) * 100                      # reaction close -> +20 sessions
        run_from_prev = (c[hi_end] / c[r - 1] - 1) * 100        # including the result day
        rlow, rhigh = l[r], h[r]
        stop = rlow * 0.99
        why, entry = None, None
        reasons = Counter()
        if react <= 0:
            why = 'reaction negative'
        else:
            for t in range(r, min(len(c), r + 26)):
                if t > r and c[t] < rlow:
                    why = why or 'base broken'; break
                box = max(h[r:min(t, r + 6)]) if t > r else None
                trig = None; style = None
                if t - r <= 2 and react >= 4 and rvol >= 2 and c[t] >= c[r] * 0.99 and c[t] > rhigh:
                    trig, style = rhigh, 'early'
                elif box is not None and c[t] > box:
                    trig, style = box, 'breakout'
                elif t > r and c[t] > h[t - 1] and ((e21[t] * 0.995 <= c[t] <= e21[t] * 1.03) or (e10[t] * 0.995 <= c[t] <= e10[t] * 1.03 and t - r >= 3)
                                                     or (e21[t-1] * 0.995 <= c[t-1] <= e21[t-1] * 1.03) or (e10[t-1] * 0.995 <= c[t-1] <= e10[t-1] * 1.03 and t - 1 - r >= 3)):
                    trig, style = h[t - 1], 'pullback'
                if trig is None:
                    if c[t] > e21[t] * 1.15: reasons['extended'] += 1
                    continue
                if c[t] > trig * (1 + CHASE / 100):
                    reasons['chase >3%'] += 1; continue
                risk = (c[t] - stop) / c[t] * 100
                if risk > MAXR:
                    reasons['risk >10%'] += 1; continue
                if risk <= 0:
                    continue
                entry = (t, c[t], style, risk); break
            if entry is None and why is None:
                why = reasons.most_common(1)[0][0] if reasons else 'no entry pattern'
        rec = dict(sym=sym, sec=sec, season=label, react=react, rvol=rvol, post=post, run=run_from_prev, why=why, strength=strength_q2 if pe == '2026-09-30' else None)
        if entry:
            t, e, style, risk = entry
            sim = pp.simulate_exit_rule(dates, c, dates[t], e, stop)
            if sim:
                rec.update(entered=True, style=style, risk=risk, mkt=MK.get(dates[t]), r=sim['r'] - 0.25 / 100 * e / (e - stop), open=sim['open'], edate=dates[t])
            else:
                rec.update(entered=False, why='sim failed')
        else:
            rec.update(entered=False)
        out.append(rec)
pickle.dump(out, open(SD + f'/seasons_c{CHASE:g}_r{MAXR:g}.pkl', 'wb'))
ok = sum(1 for a, b in check if a and str(a)[:10] == b)
print(f"Reaction-session check on Q2 FY27 (listing time vs the engine's verified session): {ok}/{len(check)} match")

def stats(rs):
    x = [r['r'] for r in rs]
    if not x: return 'n=0'
    w = [a for a in x if a > 0]; lo = [a for a in x if a <= 0]
    return f"n={len(x):3d} won {len(w)/len(x)*100:3.0f}% avg {sum(x)/len(x):+.2f}R pf {sum(w)/-sum(lo) if lo and sum(lo)<0 else float('nan'):.2f}"
print("\nPrice-only PEAD replay by season (no earnings filter, so weaker than your real rules):")
for s in SEASONS.values():
    g = [r for r in out if r['season'] == s]
    e = [r for r in g if r.get('entered')]
    print(f"  {s}: results {len(g):4d}  entries {len(e):3d}  {stats(e)}")
q2 = [r for r in out if r['season'] == 'Q2 FY27' and r.get('entered') and r['strength'] in ('STRONG', 'AVERAGE+')]
print(f"  Q2 FY27 with your earnings filter (STRONG / AVERAGE+): {stats(q2)}")

print("\nTop 25 post-result runners each season (reaction close to +20 sessions): caught or why missed")
allmiss = Counter(); alltop = 0; caught = 0
for s in SEASONS.values():
    g = sorted([r for r in out if r['season'] == s], key=lambda r: -r['post'])[:25]
    alltop += len(g); caught += sum(1 for r in g if r.get('entered'))
    for r in g:
        if not r.get('entered'): allmiss[r['why']] += 1
    print(f"\n  {s}: caught {sum(1 for r in g if r.get('entered'))}/{len(g)}")
    for r in g[:12]:
        tag = f"ENTERED {r['style']} {r['edate'][5:]} -> {r['r']:+.1f}R" if r.get('entered') else f"missed: {r['why']}"
        print(f"    {r['sym']:12s} +{r['post']:5.1f}% after  (result day {r['react']:+5.1f}%, vol {r['rvol']:4.1f}x)  {tag}")
print(f"\nAll seasons: top runners caught {caught}/{alltop}; misses by reason: {allmiss.most_common()}")
miss_rows = [r for r in out if not r.get('entered')]
print("\nWhat the missed groups did over the next 20 sessions (all results, not just the top):")
for w in ('reaction negative', 'base broken', 'risk >10%', 'chase >3%', 'extended', 'no entry pattern'):
    g = [r['post'] for r in miss_rows if r['why'] == w]
    if g: print(f"  {w:18s} n={len(g):4d} avg {sum(g)/len(g):+5.1f}%  up {sum(1 for x in g if x>0)/len(g)*100:3.0f}%  10%+ {sum(1 for x in g if x>=10)/len(g)*100:3.0f}%")
g = [r['post'] for r in out if r.get('entered')]
print(f"  {'(entered)':18s} n={len(g):4d} avg {sum(g)/len(g):+5.1f}%  up {sum(1 for x in g if x>0)/len(g)*100:3.0f}%  10%+ {sum(1 for x in g if x>=10)/len(g)*100:3.0f}%")
print("\nBy market at entry (NIFTY 500 vs its 50 EMA):")
for s in SEASONS.values():
    e = [r for r in out if r['season'] == s and r.get('entered')]
    if not e: continue
    print(f"  {s}: above {stats([r for r in e if r.get('mkt') is True])} | below {stats([r for r in e if r.get('mkt') is False])}")
