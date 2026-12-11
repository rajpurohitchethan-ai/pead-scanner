"""Which conditions at entry raise the PEAD win rate? (scratch study over the logged entries)"""
import json, sys, pickle
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_v2 as p, pead_plus as pp
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
d = json.load(open('/home/claude/pead-scanner/intelligence.json'))
store = p.EventStore(); days = p.load_eod()
ix = json.load(open(SD + '/nifty500.json')); ie = pp._ema_series(ix['closes'], 50)
MK = {dd: (i >= 49 and ix['closes'][i] > ie[i]) for i, dd in enumerate(ix['dates'])}
IR = {dd: (ix['closes'][i] / ix['closes'][i - 21] - 1) * 100 for i, dd in enumerate(ix['dates']) if i >= 21}
rows = []
for it in d['items']:
    pl = it.get('plus') or {}
    log = pl.get('tradeLog') or {}
    t = log.get('full') or log.get('starter')
    if not isinstance(t, dict):
        continue
    ev = store.load(it.get('eventId'))
    fr = p.event_nse_frame(ev, days) if ev else None
    if fr is None or len(fr) < 30:
        continue
    dates = [x.date().isoformat() for x in fr['Date']]
    c = [float(x) for x in fr['Close'].tolist()]; h = [float(x) for x in fr['High'].tolist()]
    if any(x != x for x in c):
        continue
    entry, sl = pp._num(t.get('entry')), pp._num(t.get('sl'))
    sim = pp.simulate_exit_rule(dates, c, t.get('date'), entry, sl)
    if not sim:
        continue
    k = next((i for i, x in enumerate(dates) if x >= t['date']), None)
    sma = lambda n: sum(c[k - n + 1:k + 1]) / n if k >= n - 1 else None
    s50, s150, s200 = sma(50), sma(150), sma(200)
    s200o = (sum(c[k - 219:k - 19]) / 200) if k >= 219 else None
    hi = max(h[max(0, k - 249):k + 1])
    r21 = (c[k] / c[k - 21] - 1) * 100 if k >= 21 else None
    pc = it.get('priceContext') or {}
    rows.append(dict(sym=it['symbol'], date=t['date'], r=sim['r'], open=sim['open'], oneR=sim['oneR'], sig=t.get('signal'),
                     liquid=(pl.get('liquidity') or {}).get('pass') is True, big=(it.get('marketCapCr') or 0) >= 1000,
                     risk=(entry - sl) / entry * 100,
                     stage2=bool(s200 and s150 and s50 and c[k] > s50 > s150 > s200 and s200o and s200 > s200o),
                     above50=bool(s50 and c[k] > s50), nearHigh=c[k] >= hi * 0.85, within5=c[k] >= hi * 0.95,
                     rs=(r21 is not None and t['date'] in IR and r21 > IR[t['date']]), market=MK.get(t['date']),
                     react=pc.get('resultDayPct'), rvol=pc.get('relativeVolume'), runup=pc.get('pre20dPct'),
                     strength=pl.get('strength'), hands=t.get('hands'), quality=(pl.get('earningsQuality') or {}).get('label'),
                     rev=it.get('revenueYoY'), pat=it.get('patYoY')))
pickle.dump(rows, open(SD + '/pead_rows.pkl', 'wb'))
print(len(rows), 'entries;', sum(r['open'] for r in rows), 'still open')
