from ipo_lab import *
lh = LH('f5'); lh8 = LH('f8'); lhn = LH('f5', mkt=False)
def age(rows, a, b): return [x for x in rows if a <= x['age'] <= b]
print('per trade, PEAD exit / darvas exit')
for a in (15, 20, 25, 30, 40):
    for b in (120, 250):
        g = age(lh, a, b)
        print(f"  age {a:2d}-{b:3d} 5% stop  PEAD {stats(with_r(g,'owner_run3R'))}")
for a in (20, 25, 30):
    g = age(lh, a, 120)
    print(f"  age {a:2d}-120 5% darvas   {stats(with_r(g,'darvas'))}")
    print(f"  age {a:2d}-120 8% PEAD     {stats(with_r(age(lh8,a,120),'owner_run3R'))}")
    print(f"  age {a:2d}-120 no mkt PEAD {stats(with_r(age(lhn,a,120),'owner_run3R'))}")
acct('now (live set)', LIVE)
for a in (20, 25, 30, 40):
    acct(f'+ LH age {a}-120, 5% stop, PEAD exit', LIVE + Ssig(age(lh, a, 120), 'owner_run3R', 'IPO'))
acct('+ LH age 25-250, 5% stop, PEAD exit', LIVE + Ssig(age(lh, 25, 250), 'owner_run3R', 'IPO'))
acct('+ LH age 25-120, 5% stop, darvas exit', LIVE + Ssig(age(lh, 25, 120), 'darvas', 'IPO'))
acct('+ LH age 25-120, 8% stop, PEAD exit', LIVE + Ssig(age(lh8, 25, 120), 'owner_run3R', 'IPO'))
acct('+ LH age 25-120, no market filter, PEAD exit', LIVE + Ssig(age(lhn, 25, 120), 'owner_run3R', 'IPO'))
acct('+ LH age 25-120 + strong listing day', LIVE + Ssig(age(lh, 25, 120), 'owner_run3R', 'IPO') + Ssig(LM('f5'), 'darvas', 'IPO'))
acct('only LH age 25-120 (PEAD exit)', Ssig(age(lh, 25, 120), 'owner_run3R', 'IPO'))
