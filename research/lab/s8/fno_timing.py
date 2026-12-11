"""Owner, 9 Dec: "3:15 pm F&O stocks will not work?" (1) Darvas R for F&O vs other stocks, (2) on F&O stocks Nov 2025 -
Dec 2026 (5-minute candles): does a Darvas 4% day seen at 3:00 / 3:15 / 3:25 still hold at the close, and what price you pay."""
import gzip, os, pickle, numpy as np, lab8
from collections import defaultdict
C = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad/intra/candles'
FNO = {f.split('.')[0] for f in os.listdir(C)}
W = pickle.load(open('darvas_winners.pkl', 'rb'))
def line(g):
    if len(g) < 15: return f"n={len(g)}"
    R = np.array([x['R'] for x in g]); return f"n={len(g):4d} {R.mean():+.2f}R PF {R[R>0].sum()/-R[R<0].sum():.2f}"
print("(1) Darvas signals, R per trade after 0.6% cost")
for lab, f in (('F&O stocks', lambda x: x['sym'] in FNO), ('other stocks', lambda x: x['sym'] not in FNO)):
    for rsl, rf in (('all', lambda x: True), ('RS 90+', lambda x: (x['rsp'] or 0) >= 90)):
        g = [x for x in W if f(x) and rf(x)]
        print(f"  {lab:13s} {rsl:7s} 2019-23 {line([x for x in g if x['date'] < '2024'])} | 2024-26 {line([x for x in g if x['date'] >= '2024'])}")
L = lab8.build(); F = L['F']
TIMES = {'3:00': '1455', '3:15': '1510', '3:25': '1520'}     # the 5-minute candle that ENDS at that time
res = defaultdict(lambda: defaultdict(int)); drift = defaultdict(list)
for sym in sorted(FNO):
    f = F.get(sym)
    if not f: continue
    di = {d: i for i, d in enumerate(f['d'])}
    by = defaultdict(list)
    for ln in gzip.open(f'{C}/{sym}.csv.gz', 'rt'):
        t, o, h, l, c, v = ln.strip().split(','); by[t[:8]].append((t[8:], float(h), float(l), float(c), float(v)))
    for day, cs in by.items():
        d = f'{day[:4]}-{day[4:6]}-{day[6:]}'; i = di.get(d)
        if i is None or i < 51: continue
        pc, pv, pdo = f['c'][i - 1], f['v'][i - 1], f['o'][i - 1]
        hi20 = max(f['h'][i - 20:i]); s50 = np.mean(f['c'][i - 49:i + 1]); red = pc <= pdo
        def sig(hh, ll, cc, vv, s50x):
            return cc >= pc * 1.04 and vv > pv and cc >= hh - (hh - ll) * 0.25 and red and cc >= hi20 and cc > s50x
        at_close = sig(f['h'][i], f['l'][i], f['c'][i], f['v'][i], s50)
        for lab, tt in TIMES.items():
            part = [x for x in cs if x[0] <= tt]
            if not part or part[-1][0] != tt: continue
            hh, ll, cc = max(x[1] for x in part), min(x[2] for x in part), part[-1][3]
            vv = sum(x[4] for x in part)
            s50x = (s50 * 50 - f['c'][i] + cc) / 50
            now = sig(hh, ll, cc, vv, s50x)
            r = res[lab]
            if now and at_close: r['both'] += 1; drift[lab].append((f['c'][i] / cc - 1) * 100)
            elif now: r['seen, failed by close'] += 1
            elif at_close: r['not yet, formed by close'] += 1
print("\n(2) Darvas 4% day on F&O stocks, Nov 2025 - Dec 2026: signal seen at that time vs at the close")
for lab in TIMES:
    r = res[lab]; seen = r['both'] + r['seen, failed by close']; fin = r['both'] + r['not yet, formed by close']
    print(f"  at {lab}: seen {seen:3d}, still valid at close {r['both']:3d} ({100 * r['both'] / max(1, seen):3.0f}%), failed {r['seen, failed by close']:3d};"
          f" of {fin} real close signals, visible this early {100 * r['both'] / max(1, fin):3.0f}%;"
          f" close vs this price {np.mean(drift[lab]) if drift[lab] else float('nan'):+.2f}%")
