import sys, statistics
sys.path.insert(0, '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad')
import dv_lab as L
B = dict(stop='ema20', half_at=2.0, near_high=15)
print('B (best)                     ', L.stats(L.run(**B)))
# "sector not weak": sector median 1-month return not more than 3 points under the all-stock median
weak = {}
for d, secs in L.by_date.items():
    m = statistics.median([x for v in secs.values() for x in v])
    weak[d] = {k: (len(v) >= 3 and statistics.median(v) < m - 3) for k, v in secs.items()}
L.SEC_OK = {d: {k: not w for k, w in v.items()} for d, v in weak.items()}
print('B + sector not weak          ', L.stats(L.run(sector=True, **B)))
