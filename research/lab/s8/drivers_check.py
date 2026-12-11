import json, sys, numpy as np
exec(open('drivers_week.py').read().split("links = defaultdict(list)")[0])
pairs = [('GC=F', s) for s in ('SHANTIGOLD', 'TITAN', 'KALYANKJIL', 'SENCO', 'MUTHOOTFIN', 'MANAPPURAM')] + \
        [('SI=F', s) for s in ('HINDZINC', 'VEDL')] + [('DX-Y.NYB', s) for s in ('TATASTEEL', 'JSWSTEEL', 'VEDL', 'NATIONALUM', 'HINDALCO', 'NMDC', 'SAIL')] + \
        [('HG=F', 'VEDL'), ('BZ=F', 'BPCL'), ('BZ=F', 'IOC'), ('BZ=F', 'INDIGO'), ('USDINR=X', 'TCS'), ('USDINR=X', 'INFY'), ('NG=F', 'IGL'), ('NG=F', 'GUJGASLTD')]
ALL = np.ones(len(WD), bool)
for t, s in pairs:
    f = F.get(s)
    if not f: print(f"{s:11s} vs {names[t]:13s} no data"); continue
    y = sret(f); x = DR[t]
    out = []
    for lab, mk in (('2019-23', P1 | P2), ('2024-26', TE)):
        r = cb(x, y, mk); out.append(f"{lab} corr {r[0]:+.2f}, {r[1]:+.2f}% per 1%" if r else f"{lab} -")
    print(f"{s:11s} vs {names[t]:13s} " + " | ".join(out))
