import pickle
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
rows = pickle.load(open(SD + '/pead_rows.pkl', 'rb'))
def st(rs, label):
    x = [r['r'] for r in rs]
    if not x:
        print(f"{label:52s} n=0"); return
    w = [v for v in x if v > 0]; lo = [v for v in x if v <= 0]
    cl = [r['r'] for r in rs if not r['open']]
    print(f"{label:52s} n={len(x):3d}  won {len(w)/len(x)*100:4.0f}%  avg {sum(x)/len(x):+.2f}R  pf {sum(w)/-sum(lo) if lo and sum(lo)<0 else float('nan'):4.2f}  reached+1R {sum(r['oneR'] for r in rs)/len(rs)*100:3.0f}%  closed {len(cl)} avg {sum(cl)/len(cl) if cl else float('nan'):+.2f}R")
base = [r for r in rows if r['liquid'] and r['big']]
st(rows, 'All logged entries')
st(base, 'BASE: liquid and Rs 1,000 Cr+ (your universe)')
print('-- one condition at a time, within BASE --')
tests = [
  ('signal: early entry', lambda r: r['sig'] == 'ENTRY_EARLY'),
  ('signal: pullback entry', lambda r: r['sig'] == 'ENTRY_PULLBACK'),
  ('signal: breakout entry', lambda r: r['sig'] == 'ENTRY_BREAKOUT'),
  ('market: NIFTY 500 above 50 EMA', lambda r: r['market'] is True),
  ('market: NIFTY 500 below 50 EMA', lambda r: r['market'] is False),
  ('strict Stage 2 at entry', lambda r: r['stage2']),
  ('not Stage 2 at entry', lambda r: not r['stage2']),
  ('within 15% of 52-week high', lambda r: r['nearHigh']),
  ('within 5% of 52-week high', lambda r: r['within5']),
  ('beating NIFTY 500 over 1 month', lambda r: r['rs']),
  ('risk <= 6%', lambda r: r['risk'] <= 6),
  ('risk > 6%', lambda r: r['risk'] > 6),
  ('reaction >= 5%', lambda r: (r['react'] or 0) >= 5),
  ('reaction < 5%', lambda r: (r['react'] or 0) < 5),
  ('result-day volume >= 3x', lambda r: (r['rvol'] or 0) >= 3),
  ('run-up into result < 10%', lambda r: r['runup'] is not None and r['runup'] < 10),
  ('run-up into result >= 10%', lambda r: r['runup'] is not None and r['runup'] >= 10),
  ('earnings STRONG', lambda r: r['strength'] == 'STRONG'),
  ('profit growth >= 25%', lambda r: (r['pat'] or -999) >= 25),
  ('strong hands at entry', lambda r: r['hands'] == 'STRONG'),
  ('earnings quality CLEAN', lambda r: r['quality'] == 'CLEAN'),
]
for label, f in tests:
    st([r for r in base if f(r)], '  ' + label)
