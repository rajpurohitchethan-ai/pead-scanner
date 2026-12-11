"""The real Darvas pullback rule (engine darvas_backtest_v2) with the 10 EMA zone at 2% (now) vs wider:
a wider zone lets in reversals whose low stayed above the 10 EMA (the 'EMA rises to meet the price' case)."""
import sys, numpy as np
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus as pp, lab8
L = lab8.build(); F = L['F']; MK = L['MK']
print('cost in engine', pp.DARVAS_COST_PCT, 'zone now', pp.DARVAS_ZONE_PCT)
out = {}
for z in (2.0, 2.5):
    pp.DARVAS_ZONE_PCT = z; T = []
    for sym, f in F.items():
        if f['to20'][-1] < 5 and max(f['to20']) < 5: continue
        lst = lambda k: [float(x) for x in f[k]]
        try: tr = pp.darvas_backtest_v2(sym, list(f['d']), lst('o'), lst('h'), lst('l'), lst('c'), lst('v'), MK)
        except Exception as ex: continue
        di = {d: i for i, d in enumerate(f['d'])}
        for t in tr:
            d = t.get('entryDate') or t.get('date'); i = di.get(d)
            t['rsp'] = float(f['rsp'][i]) if i is not None and f['rsp'][i] == f['rsp'][i] else 0
            t['_d'] = d
        T += tr
    out[z] = T
    if z == 2.0: print('trade keys', sorted(T[0].keys()))
    def line(g):
        R = np.array([t['r'] for t in g if t.get('r') is not None]) - (0.6 - pp.DARVAS_COST_PCT) / 100 * 0  # engine cost kept
        return f"n={len(R):4d} {R.mean():+.2f}R PF {R[R > 0].sum() / -R[R < 0].sum():.2f}" if len(R) > 10 else f"n={len(R)}"
    for lab, f_ in (('all', lambda t: True), ('RS 85+', lambda t: t['rsp'] >= 85)):
        g = [t for t in T if f_(t) and t['_d'] >= '2019']
        print(f"zone {z:.0f}%  {lab:7s} 2019-23 {line([t for t in g if t['_d'] < '2024'])} | 2024-26 {line([t for t in g if t['_d'] >= '2024'])}", flush=True)
