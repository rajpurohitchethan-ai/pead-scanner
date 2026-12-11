"""Darvas v2 trades: does a 10%+ non-result spike in the 8 sessions before entry change the result?"""
import json, pickle, sys, glob
from datetime import date
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
frames = pickle.load(open(SD + '/dv_frames.pkl', 'rb'))
ix = json.load(open(SD + '/nifty500.json'))
mk = pp.market_ok_by_date(ix['dates'], ix['closes'])
react = {}
for f in glob.glob('/home/claude/pead-scanner/events/*_2026-*-30.json') + glob.glob('/home/claude/pead-scanner/events/*_2026-03-31.json'):
    try: e = json.load(open(f))
    except Exception: continue
    s = (e.get('security') or {}).get('symbol'); r = ((e.get('fields') or {}).get('reaction_session') or {}).get('value')
    if s and r: react.setdefault(s, set()).add(str(r)[:10])
rows = []
for sym, sec, dates, o, h, l, c, v in frames:
    tr = pp.darvas_backtest_v2(sym, dates, o, h, l, c, v, mk)
    for t in tr:
        k = dates.index(t['entryDate']) if t['entryDate'] in dates else None
        if k is None: continue
        rd = react.get(sym, set())
        spike = res_spike = False
        for j in range(max(1, k - 8), k + 1):
            if (c[j] / c[j - 1] - 1) * 100 >= 10:
                near = any(abs((date.fromisoformat(dates[j]) - date.fromisoformat(x)).days) <= 3 for x in rd)
                if near: res_spike = True
                else: spike = True
        rows.append(dict(r=t['r'], spike=spike, res=res_spike, open=t.get('open', False)))
def st(rs, label):
    x = [r['r'] for r in rs]
    if not x: print(label, 'n=0'); return
    w = [a for a in x if a > 0]; lo = [a for a in x if a <= 0]
    print(f"{label:48s} n={len(x):4d} won {len(w)/len(x)*100:3.0f}% avg {sum(x)/len(x):+.2f}R pf {sum(w)/-sum(lo) if lo and sum(lo)<0 else float('nan'):.2f}")
st(rows, 'Darvas v2 all trades (Mar-Nov)')
st([r for r in rows if r['spike']], '  10%+ NON-result spike in the 8 days before')
st([r for r in rows if r['res'] and not r['spike']], '  10%+ result-day spike in the 8 days before')
st([r for r in rows if not r['spike'] and not r['res']], '  no 10% spike')
