"""Refinements: skip entries in the anchor-unlock windows (sessions 14-24, 55-65); combine strong listing day + listing-high."""
from ipo_lab import *
import collections
lh = LH('f5'); lm = LM('f5')
skip = lambda rows: [x for x in rows if not (14 <= x['age'] <= 24 or 55 <= x['age'] <= 65)]
inwin = lambda rows: [x for x in rows if (14 <= x['age'] <= 24 or 55 <= x['age'] <= 65)]
print('LH entries by age bucket (PEAD exit):')
r = with_r(lh, 'owner_run3R')
for a, b in ((1, 13), (14, 24), (25, 54), (55, 65), (66, 120), (121, 250)):
    g = [x for x in r if a <= x['age'] <= b]
    print(f"   age {a:3d}-{b:3d}: {stats(g)}")
print('LM by year', sorted(collections.Counter(x['date'][:4] for x in lm).items()))
print('LM top winners', sorted([(round(x['r'],1), x['sym'], x['date']) for x in with_r(lm, 'darvas')])[-5:])
print('LM losers avg', np.mean([x['r'] for x in with_r(lm, 'darvas') if x['r'] < 0]))
lhs = skip(lh)
print('LH skipping unlock windows, PEAD exit:', stats(with_r(lhs, 'owner_run3R')))
seen = {x['sym'] for x in lm}
combo = lm + [x for x in lhs if x['sym'] not in seen]
acct('now (live set)', LIVE)
acct('+ LH 5% stop, skip unlock windows / PEAD exit', LIVE + Ssig(lhs, 'owner_run3R', 'IPO'))
acct('+ LH 5% stop, skip unlock windows / darvas', LIVE + Ssig(lhs, 'darvas', 'IPO'))
acct('+ strong listing day 5% / darvas + LH skip / PEAD', LIVE + Ssig(lm, 'darvas', 'IPO') + Ssig([x for x in lhs if x['sym'] not in seen], 'owner_run3R', 'IPO'))
acct('only strong listing day (5% stop, darvas)', Ssig(lm, 'darvas', 'IPO'))
acct('only LH skip windows (PEAD exit)', Ssig(lhs, 'owner_run3R', 'IPO'))
