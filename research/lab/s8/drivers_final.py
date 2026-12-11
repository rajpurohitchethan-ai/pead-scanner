import json, sys, numpy as np
from collections import defaultdict
exec(open('drivers_week.py').read().split("links = defaultdict(list)")[0])
links = defaultdict(list)
for sym, f in F.items():
    if np.nanmedian(f['to20'][-250:]) < 5: continue
    y = sret(f)
    for t, x in DR.items():
        a, b, te = cb(x, y, P1), cb(x, y, P2), cb(x, y, TE)
        stable = a and b and te and np.sign(a[0]) == np.sign(b[0]) == np.sign(te[0]) and min(abs(a[0]), abs(b[0])) >= 0.2 and abs(te[0]) >= 0.1
        recent = te and te[2] >= 100 and abs(te[0]) >= 0.3
        if stable or recent:
            links[t].append(dict(sym=sym, c_train=round((a[0] + b[0]) / 2, 3) if (a and b) else None, c_test=round(te[0], 3),
                                 beta=round(te[1], 3), basis="2019-26" if stable else "since 2024"))
out = {t: sorted(v, key=lambda z: -abs(z['c_test']))[:15] for t, v in links.items()}
for t, v in out.items():
    print(names[t], [(z['sym'], z['c_test'], z['basis']) for z in v])
json.dump({"asOf": CAL[-1], "method": "weekly moves with the market move removed; kept if linked the same way in 2019-21, 2021-23 and 2024-26, or strongly (corr 0.3+) since 2024",
           "links": out}, open('driver_links_final.json', 'w'), indent=1)
