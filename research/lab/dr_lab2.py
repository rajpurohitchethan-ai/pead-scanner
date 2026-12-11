"""Delayed-reaction (DR) entry vs the current PEAD entries, this season (Q2 FY27), daily OHLC.

DR entry (mechanical, decided on each day's close, no look-ahead):
  universe: declared, liquid, Rs 1,000 Cr+, earnings STRONG or AVERAGE+, reaction day closed up.
  post-result high = highest high from the reaction session up to yesterday;
  pause = the sessions after that high up to yesterday (at least PAUSE_MIN);
  pause low must stay above the result-day low (base intact) and either
    (a) touch the 10 or 21 EMA (within 2%)          -> "pullback and resume", or
    (b) stay within TIGHT_PCT of the post-result high -> "tight hold";
  trigger: today's close above yesterday's high and above the 10 EMA,
           within WINDOW sessions of the reaction;
  stop: 1% under the pause low; risk 1-10% of the close; buy at the close.
Exit: the owner's PEAD exit rule (pead_plus.simulate_exit_rule), open trades marked to the last close.
Costs: 0.25% round trip, taken off every R.
"""
import json, sys, pickle
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_v2 as p, pead_plus as pp

PAUSE_MIN, WINDOW, TIGHT_PCT, MAX_RISK, COST = int(sys.argv[1]) if len(sys.argv) > 1 else 2, 25, 6.0, 10.0, 0.25
H = int(sys.argv[2]) if len(sys.argv) > 2 else 0
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
d = json.load(open('/home/claude/pead-scanner/intelligence.json'))
store = p.EventStore(); days = p.load_eod()
GUIDE = {'LTTS': '2026-10-27', 'PNB': '2026-10-27', 'UNIONBANK': '2026-10-27', 'WIPRO': '2026-10-29', 'ATHERENERG': '2026-10-30',
         'ITCHOTELS': '2026-10-30', 'MODIS': '2026-10-30', 'SYNGENE': '2026-11-03', 'MANAKCOAT': '2026-11-04', 'ZENTEC': '2026-11-04',
         'EUREKAFORB': '2026-11-05', 'MANKIND': '2026-11-05', 'ACUTAAS': '2026-11-08', 'RKFORGE': '2026-11-08', 'TRENT': '2026-11-08',
         'RELIANCE': '2026-11-09', 'XPROINDIA': '2026-11-09', 'YATHARTH': '2026-11-13', 'MSUMI': '2026-11-16', 'PDSL': '2026-11-19'}

def cost_r(e, sl):
    return COST / 100 * e / (e - sl)

cur, dr, uni, guide = [], [], 0, {}
for it in d['items']:
    pl = it.get('plus') or {}
    if not it.get('resultsReleased') or (it.get('marketCapCr') or 0) < 1000 or (pl.get('liquidity') or {}).get('pass') is not True:
        continue
    plan = pl.get('plan') or {}
    sig = plan.get('signal')
    strength = pl.get('strength')
    pc = it.get('priceContext') or {}
    react = pc.get('resultDayPct')
    ok = strength in ('STRONG', 'AVERAGE+') and react is not None and react > 0
    log = pl.get('tradeLog') or {}
    t = log.get('full') or log.get('starter')
    if not ok and not t:
        continue
    ev = store.load(it.get('eventId'))
    fr = p.event_nse_frame(ev, days) if ev else None
    if fr is None or len(fr) < 40:
        continue
    dates = [x.date().isoformat() for x in fr['Date']]
    o, h, l, c = ([float(x) for x in fr[k].tolist()] for k in ('Open', 'High', 'Low', 'Close'))
    if any(x != x for x in c[-60:]) or any(x != x for x in h[-60:]) or any(x != x for x in l[-60:]):
        continue
    # current rules: the logged entry
    if t and pp._num(t.get('entry')) and pp._num(t.get('sl')):
        kk = next((i for i, x in enumerate(dates) if x >= t['date']), None)
        sim = None
        if kk is not None and (not H or kk + H < len(c)):
            lim = kk + H + 1 if H else len(c)
            sim = pp.simulate_exit_rule(dates[:lim], c[:lim], t['date'], pp._num(t['entry']), pp._num(t['sl']))
        if sim:
            e_, s_ = pp._num(t['entry']), pp._num(t['sl'])
            cur.append(dict(sym=it['symbol'], date=t['date'], r=sim['r'] - cost_r(e_, s_), open=sim['open'], oneR=sim['oneR'],
                            risk=(e_ - s_) / e_ * 100, sessions=sim.get('sessions')))
    if not ok:
        continue
    rs = it.get('reactionSession') or (pl.get('price') or {}).get('reaction_session')
    rlow = pp._num(it.get('resultDayLow'))
    if not rs or rlow is None:
        continue
    r = next((i for i, x in enumerate(dates) if x >= rs), None)
    if r is None or r < 21:
        continue
    uni += 1
    e10, e21 = pp._ema_series(c, 10), pp._ema_series(c, 21)
    entry = None
    for k in range(r + PAUSE_MIN + 1, min(len(c), r + WINDOW + 1)):
        hi_i = max(range(r, k), key=lambda i: h[i])
        pause = list(range(hi_i + 1, k))
        if len(pause) < PAUSE_MIN:
            continue
        pl_low = min(l[i] for i in pause)
        if pl_low < rlow:
            break                                    # base broken: no setup for this result
        touched = any(l[i] <= e10[i] * 1.02 or l[i] <= e21[i] * 1.02 for i in pause)
        tight = (h[hi_i] - pl_low) / h[hi_i] * 100 <= TIGHT_PCT
        if not (touched or tight):
            continue
        if not (c[k] > h[k - 1] and c[k] > e10[k]):
            continue
        sl = pl_low * 0.99
        risk = (c[k] - sl) / c[k] * 100
        if not (1.0 <= risk <= MAX_RISK):
            continue
        entry = (k, c[k], sl, risk, 'tight' if tight and not touched else 'pullback')
        break
    if entry is None:
        if it['symbol'] in GUIDE:
            guide[it['symbol']] = None
        continue
    k, e, sl, risk, shape = entry
    if H and k + H >= len(c):
        continue
    lim = k + H + 1 if H else len(c)
    sim = pp.simulate_exit_rule(dates[:lim], c[:lim], dates[k], e, sl)
    if not sim:
        continue
    row = dict(sym=it['symbol'], date=dates[k], r=sim['r'] - cost_r(e, sl), open=sim['open'], oneR=sim['oneR'], risk=risk, shape=shape,
               cur_sig=sig, cur_logged=bool(t), sessions=sim.get('sessions'))
    dr.append(row)
    if it['symbol'] in GUIDE:
        guide[it['symbol']] = (dates[k], round(sim['r'] - cost_r(e, sl), 2))

pickle.dump({'cur': cur, 'dr': dr}, open(SD + f'/dr_rows_p{PAUSE_MIN}_h{H}.pkl', 'wb'))




def st(rows, label):
    x = [r['r'] for r in rows]
    if not x:
        print(f"{label:52s} n=0"); return
    w = [v for v in x if v > 0]; lo = [v for v in x if v <= 0]
    pf = sum(w) / -sum(lo) if lo and sum(lo) < 0 else float('nan')
    closed = sum(1 for r in rows if not r['open'])
    print(f"{label:52s} n={len(x):3d} (closed {closed:3d})  won {len(w)/len(x)*100:3.0f}%  avg {sum(x)/len(x):+.2f}R  "
          f"total {sum(x):+6.1f}R  pf {pf:4.2f}  reached +1R {sum(r['oneR'] for r in rows)/len(rows)*100:3.0f}%  avg risk {sum(r['risk'] for r in rows)/len(rows):.1f}%")

print(f"Universe (liquid, Rs 1,000 Cr+, STRONG/AVERAGE+ earnings, reaction up): {uni} results.  pause >= {PAUSE_MIN} sessions\n")
st(cur, "CURRENT rules: every logged entry (liquid, 1,000 Cr+)")
st(dr, "DELAYED REACTION entry: all")
st([r for r in dr if not r['cur_logged']], "  DR on results the current rules never entered")
st([r for r in dr if r['cur_sig'] == 'RISK_TOO_WIDE'], "    of which current plan = RISK_TOO_WIDE")
st([r for r in dr if r['cur_logged']], "  DR on results the current rules also entered")
st([r for r in dr if r['shape'] == 'pullback'], "  DR shape: pullback and resume")
st([r for r in dr if r['shape'] == 'tight'], "  DR shape: tight hold")
st([r for r in dr if r['risk'] <= 6], "  DR risk <= 6%")
st([r for r in dr if r['risk'] > 6], "  DR risk > 6%")
both = {r['sym'] for r in dr if r['cur_logged']} & {r['sym'] for r in cur}
print("\nHead to head on the same results:")
st([r for r in cur if r['sym'] in both], "  current entry")
st([r for r in dr if r['sym'] in both], "  DR entry")
print("\nThe guide's 20 names:")
for s, v in GUIDE.items():
    print(f"  {s:11s} guide {v[5:]}  DR test: {guide.get(s, 'not in universe (earnings / size / reaction rule)')}")
print("\nBy month of entry:")
for m in ('2026-10', '2026-11'):
    st([r for r in cur if r['date'].startswith(m)], f"  {m} current")
    st([r for r in dr if r['cur_sig'] == 'RISK_TOO_WIDE' and r['date'].startswith(m)], f"  {m} DR on RISK_TOO_WIDE")
