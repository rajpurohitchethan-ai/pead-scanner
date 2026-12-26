"""Follow-up cuts (fixed list, not a search for the best one): baselines, clustered errors on differences, depth of the failure, years."""
from study import *
ev = events(); base = [x for x in ev if x['liq'] and x['mk']]
FA = [x for x in base if x['box'] == 'FAIL' and x['first']]; HE = [x for x in base if x['box'] == 'HELD' and x['first']]
WA = [x for x in base if x['box'] == 'WAIT' and x['last'] > 3]
T = lambda rows, fn: [(x, fn(x)) for x in rows]
r1 = lambda x, n=1: (F[x['sym']]['c'][x['t']+n]/x['c']-1)*100 if x['t']+n < len(F[x['sym']]['c']) else None
def diff(a, b, n):
    A = [(r1(x, n), x['sym']) for x in a if r1(x, n) is not None]; Bb = [(r1(x, n), x['sym']) for x in b if r1(x, n) is not None]
    sa, sb = cse(*zip(*A)), cse(*zip(*Bb)); d = np.mean([q[0] for q in A])-np.mean([q[0] for q in Bb]); return f"{d:+.2f} pts (se {np.hypot(sa, sb):.2f})"
print('== Difference in mean return'); 
for n in (1, 3, 5, 10): print(f"  {n}d: failed - waiting {diff(FA, WA, n)}   held - failed {diff(HE, FA, n)}   failed 24-26 - waiting 24-26 {diff([x for x in FA if x['d']>='2024'], [x for x in WA if x['d']>='2024'], n)}")
print('== Buy that close, 5% stop, PEAD exit'); L('waiting in a box (baseline)', T(WA, lambda x: trade(x, 'close'))); L('failed', T(FA, lambda x: trade(x, 'close'))); L('held', T(HE, lambda x: trade(x, 'close')))
print('== The buy-stop filled on the failed day: result at that close, and from there')
v = [(x['c']/x['buyx']-1)*100 for x in FA]; print(f"  at that close: mean {np.mean(v):+.1f}% median {np.median(v):+.1f}% below the buy; under the 5% stop {100*np.mean([q < -5 for q in v]):.0f}%")
print('== One-day trade: buy that close, sell the next close, after 0.6%:', f"{np.mean([r1(x)-.6 for x in FA if r1(x) is not None]):+.2f}%")
print("== After the failed day's high is crossed next session: same day close vs the buy level")
q = [(F[x['sym']]['c'][x['t']+1]/max(F[x['sym']]['o'][x['t']+1], x['hi'])-1)*100 for x in FA if F[x['sym']]['h'][x['t']+1] > x['hi']]; print(f"  n={len(q)} closes above the buy {100*np.mean(np.array(q)>0):.0f}%  mean {np.mean(q):+.1f}%")
print('== By how far under the box it closed (buy-stop at the failed high next session | buy that close)')
for a, b in ((0, 1), (1, 2), (2, 4), (4, 99)):
    g = [x for x in FA if a <= (1-x['c']/x['bh'])*100 < b]; L(f'{a}-{b}% under, close', T(g, lambda x: trade(x, 'close'))); L(f'{a}-{b}% under, failed high', T(g, lambda x: trade(x, 'high')))
pos = lambda x: (x['c']-x['lo'])/max(1e-9, x['hi']-x['lo'])
for nm, g in (('close in the top half of the day', [x for x in FA if pos(x) >= .5]), ('close in the bottom half', [x for x in FA if pos(x) < .5])):
    L(nm+', close', T(g, lambda x: trade(x, 'close'))); L(nm+', failed high', T(g, lambda x: trade(x, 'high')))
print('== By year (n, buy that close R, failed-high buy-stop R)')
for y in range(2018, 2027):
    g = [x for x in FA if x['d'][:4] == str(y)]
    a = [z[1] for z in T(g, lambda x: trade(x, 'close'))]; a = [k[1] for k in a if k]; b = [z[1] for z in T(g, lambda x: trade(x, 'high'))]; b = [k[1] for k in b if k]
    print(f"  {y}: {len(g):3d} | {np.mean(a) if a else 0:+.2f} | {len(b):3d} {np.mean(b) if b else 0:+.2f}")
print("== Next session's own box (live rule): share where its box high is the failed day's high")
k = [pp.newlist_box(list(F[x['sym']]['h'][:x['t']+1]), list(F[x['sym']]['l'][:x['t']+1])) for x in FA]
print(f"  has a box {100*np.mean([b is not None for b in k]):.0f}%, high = failed high {100*np.mean([b is not None and abs(b['high']-x['hi'])<.02 for b, x in zip(k, FA)]):.0f}%")
print('  second buy inside the 3-session gap is left out of the approved backtest (t - last >= 3)')
gap = [x for x in base if x['box'] == 'GAP' and x['c'] <= x['bh']]; print('opened 3%+ above the box and closed under it:', len(gap)); fwd('gap then failed', gap)
