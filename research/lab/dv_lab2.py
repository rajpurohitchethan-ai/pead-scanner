import sys
sys.path.insert(0, '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad')
import dv_lab as L
import pead_plus as pp
ix = L.ix
e20, e50 = pp._ema_series(ix['closes'], 20), pp._ema_series(ix['closes'], 50)
FAST = {d: (i >= 49 and ix['closes'][i] > e20[i] and e20[i] > e50[i]) for i, d in enumerate(ix['dates'])}
months = {}
for d, ok in L.MKT.items():
    if d >= '2026-03-23': months.setdefault(d[:7], [0, 0]); months[d[:7]][0] += ok; months[d[:7]][1] += 1
print('days NIFTY 500 above 50 EMA by month:', {m: f"{a}/{b}" for m, (a, b) in sorted(months.items())})
tests = [
    ('BASE', {}),
    ('BASE, market = NIFTY 500 above 20 EMA and 20 EMA above 50 EMA', 'FAST'),
    ('A: stop under 20 EMA + half at +2R', dict(stop='ema20', half_at=2.0)),
    ('B: A + within 15% of 52w high', dict(stop='ema20', half_at=2.0, near_high=15)),
    ('C: B + beating NIFTY 500', dict(stop='ema20', half_at=2.0, near_high=15, rs=True)),
    ('D: A + faster market filter', ('FAST', dict(stop='ema20', half_at=2.0))),
    ('E: B + faster market filter', ('FAST', dict(stop='ema20', half_at=2.0, near_high=15))),
]
for label, kw in tests:
    if kw == 'FAST' or isinstance(kw, tuple):
        saved = L.MKT
        L.MKT = FAST
        r = L.stats(L.run(**(kw[1] if isinstance(kw, tuple) else {})))
        L.MKT = saved
    else:
        r = L.stats(L.run(**kw))
    print(f"{label:66s}", r)
