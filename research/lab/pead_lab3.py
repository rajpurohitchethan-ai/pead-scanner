"""Same study at a fixed horizon: each entry's R after 10 sessions (or at its exit if earlier)."""
import json, sys, pickle
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_v2 as p, pead_plus as pp
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
rows = pickle.load(open(SD + '/pead_rows.pkl', 'rb'))
d = json.load(open('/home/claude/pead-scanner/intelligence.json'))
store = p.EventStore(); days = p.load_eod()
by = {it['symbol']: it for it in d['items']}
H = int(sys.argv[1]) if len(sys.argv) > 1 else 10
out = []
for r in rows:
    it = by[r['sym']]; t = (it['plus']['tradeLog'].get('full') or it['plus']['tradeLog'].get('starter'))
    fr = p.event_nse_frame(store.load(it['eventId']), days)
    dates = [x.date().isoformat() for x in fr['Date']]; c = [float(x) for x in fr['Close'].tolist()]
    k = next(i for i, x in enumerate(dates) if x >= t['date'])
    if k + H >= len(c):
        continue                                   # not enough sessions yet
    sim = pp.simulate_exit_rule(dates[:k + H + 1], c[:k + H + 1], t['date'], pp._num(t['entry']), pp._num(t['sl']))
    out.append({**r, 'rH': sim['r'], 'oneRH': sim['oneR']})
pickle.dump(out, open(SD + f'/pead_rows_h{H}.pkl', 'wb'))
def st(rs, label):
    x = [r['rH'] for r in rs]
    if not x:
        print(f"{label:46s} n=0"); return
    w = [v for v in x if v > 0]; lo = [v for v in x if v <= 0]
    print(f"{label:46s} n={len(x):3d}  won {len(w)/len(x)*100:4.0f}%  avg {sum(x)/len(x):+.2f}R  pf {sum(w)/-sum(lo) if lo and sum(lo)<0 else float('nan'):5.2f}  +1R by day {H}: {sum(r['oneRH'] for r in rs)/len(rs)*100:3.0f}%")
base = [r for r in out if r['liquid'] and r['big']]
print(f"R after {H} sessions (entries with {H}+ sessions of data)")
st(base, 'BASE: your universe')
tests = [
  ('market above 50 EMA', lambda r: r['market'] is True), ('market below 50 EMA', lambda r: r['market'] is False),
  ('strict Stage 2', lambda r: r['stage2']), ('within 15% of 52w high', lambda r: r['nearHigh']),
  ('beating NIFTY 500 (1 month)', lambda r: r['rs']), ('not beating NIFTY 500', lambda r: not r['rs']),
  ('risk <= 6%', lambda r: r['risk'] <= 6), ('risk > 6%', lambda r: r['risk'] > 6),
  ('reaction >= 5%', lambda r: (r['react'] or 0) >= 5), ('reaction < 5%', lambda r: (r['react'] or 0) < 5),
  ('result-day volume >= 3x', lambda r: (r['rvol'] or 0) >= 3), ('result-day volume < 3x', lambda r: (r['rvol'] or 0) < 3),
  ('pullback entry', lambda r: r['sig'] == 'ENTRY_PULLBACK'), ('breakout entry', lambda r: r['sig'] == 'ENTRY_BREAKOUT'),
  ('earnings STRONG', lambda r: r['strength'] == 'STRONG'), ('earnings quality CLEAN', lambda r: r['quality'] == 'CLEAN'),
  ('COMBO: beating NIFTY 500 + within 15% of high', lambda r: r['rs'] and r['nearHigh']),
  ('COMBO: + risk <= 6%', lambda r: r['rs'] and r['nearHigh'] and r['risk'] <= 6),
]
for label, f in tests:
    st([r for r in base if f(r)], '  ' + label)
