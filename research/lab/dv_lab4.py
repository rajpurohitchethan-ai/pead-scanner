"""4% screen vs NSE daily top gainers as the starting list, same Darvas v2 rules (scratch study)."""
import sys
sys.path.insert(0, '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad')
import dv_lab as L

B = dict(stop='ema20', half_at=2.0, near_high=15)      # = rules v2 (entry at close, trail after +0.5R, NIFTY 500 > 50 EMA)
# daily % change for every stock, then the day's ranking
chg = {}
for k, s in enumerate(L.P):
    for i in range(1, len(s['c'])):
        if s['c'][i - 1]:
            chg.setdefault(s['d'][i], []).append(((s['c'][i] / s['c'][i - 1] - 1) * 100, k, i))
orig = [s['hits'][:] for s in L.P]

def set_top(n, min_pct=None, min_vol_x=None):
    for s in L.P:
        s['hits'] = [False] * len(s['c'])
    for d, rows in chg.items():
        rows = sorted(rows, reverse=True)[:n]
        for pct, k, i in rows:
            s = L.P[k]
            if pct <= 0 or (min_pct is not None and pct < min_pct):
                continue
            if min_vol_x is not None and not (s['v'][i - 1] and s['v'][i] >= s['v'][i - 1] * min_vol_x):
                continue
            s['hits'][i] = True

def count_hits():
    return sum(sum(s['hits']) for s in L.P)

def show(label):
    t = L.run(**B)
    st = L.stats(t)
    print(f"{label:58s} hits {count_hits():5d} |", {k: st.get(k) for k in ('trades', 'won', 'avgR', 'pf', 'totalR', 'worst', 'MarJul', 'nA', 'AugNov', 'nB')})

for s, h in zip(L.P, orig):
    s['hits'] = h
show("Your 4% screen (8 conditions)")
for n in (10, 20, 50):
    set_top(n)
    show(f"NSE top {n} gainers of the day")
set_top(20, min_pct=4.0)
show("Top 20 gainers, only those up 4%+")
set_top(20, min_vol_x=1.0)
show("Top 20 gainers with volume above the day before")
# both lists together
set_top(20)
top = [s['hits'][:] for s in L.P]
for s, h, o in zip(L.P, top, orig):
    s['hits'] = [a or b for a, b in zip(h, o)]
show("4% screen OR top 20 gainers")
for s, h, o in zip(L.P, top, orig):
    s['hits'] = [a and b for a, b in zip(h, o)]
show("4% screen AND top 20 gainers")
