"""Owner, 9 Dec: 'if we know which sector moves next, we can ride the trend'. Can sector momentum be ridden in India?
Every 21 sessions, rank groups (macro sector / industry) by the median 63-day return of their liquid stocks; then the
equal-weight return of the top 3 vs bottom 3 vs all over the next 21 and 63 sessions. 2019-23 vs 2024-26."""
import json, numpy as np
from collections import defaultdict
import lab8
L = lab8.build(); F, CAL = L['F'], L['CAL']
R_ = '/home/claude/pead-scanner'; items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open(f'{R_}/{fn}')).get('items') or []: items.setdefault(it['symbol'], it)
for key in ('sector', 'industry'):
    G = {s: it.get(key) for s, it in items.items() if it.get(key) and s in F}
    pos = {s: {int(t): i for i, t in enumerate(F[s]['cal']) if t >= 0} for s in G}
    res = defaultdict(lambda: defaultdict(list)); start = CAL.index(next(d for d in CAL if d >= '2019-01-01'))
    for t in range(start, len(CAL) - 64, 21):
        past = defaultdict(list); fut21 = defaultdict(list); fut63 = defaultdict(list)
        for s, g in G.items():
            f = F[s]; p = pos[s]
            if t not in p or t - 63 not in p or t + 63 not in p or f['to20'][p[t]] < 5: continue
            i = p[t]; past[g].append(f['c'][i] / f['c'][p[t - 63]] - 1)
            fut21[g].append(np.clip(f['c'][p[t + 21]] / f['c'][i] - 1, -0.6, 1.5) if t + 21 in p else np.nan); fut63[g].append(np.clip(f['c'][p[t + 63]] / f['c'][i] - 1, -0.6, 1.5))
        ok = [g for g in past if len(past[g]) >= (5 if key == 'sector' else 4)]
        if len(ok) < 8: continue
        rk = sorted(ok, key=lambda g: np.median(past[g]), reverse=True)
        allf21 = np.nanmean([x for g in ok for x in fut21[g]]); allf63 = np.nanmean([x for g in ok for x in fut63[g]])
        per = '2019-23' if CAL[t] < '2024' else '2024-26'
        for lab, grp in (('top 3', rk[:3]), ('bottom 3', rk[-3:])):
            res[per][lab + ' 21'].append(np.nanmean([x for g in grp for x in fut21[g]]) - allf21)
            res[per][lab + ' 63'].append(np.nanmean([x for g in grp for x in fut63[g]]) - allf63)
        res[per]['n'].append(len(ok))
    print(f"\n== groups by {key} (groups ranked each month: about {int(np.mean(res['2019-23']['n']))})")
    for per in ('2019-23', '2024-26'):
        r = res[per]
        f_ = lambda k: f"{100 * np.mean(r[k]):+.1f}% (beat the average {100 * np.mean(np.array(r[k]) > 0):.0f}% of months)"
        print(f"  {per}: top 3 next month {f_('top 3 21')}, next 3 months {f_('top 3 63')} | bottom 3 next month {f_('bottom 3 21')}, next 3 months {f_('bottom 3 63')}")
