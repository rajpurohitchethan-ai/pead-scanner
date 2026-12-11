"""Owner, 9 Dec: before marking RS 90+, check it on the live Darvas watch lists of the last sessions.
RS = the lab's RS percentile on the list date (Dec 2 value for later dates: no look-ahead)."""
import json, glob, numpy as np, lab8
L = lab8.build(); F = L['F']
H = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad/dvhist'
EOD = {}
for f in sorted(glob.glob('/home/claude/pead-scanner/master/eod/*.json')):
    d = json.load(open(f)); EOD[d['date']] = d['nse']
days = sorted(EOD)
live = json.load(open('/home/claude/pead-scanner/live.json'))
LV = live.get('prices') or {}          # today (9 Dec) so far: [last, high, volume]
def rs_at(sym, date):
    f = F.get(sym)
    if not f: return None
    ds = list(f['d']); k = max(i for i, x in enumerate(ds) if x <= date) if ds[0] <= date else None
    v = None if k is None else float(f['rsp'][k])
    return None if v is None or v != v else v
snaps = {}
for fn in glob.glob(H + '/*.json'):
    d = json.load(open(fn)); snaps[d['asOf']] = d          # the last version per asOf wins either way (same rows)
out = []
for asof, d in sorted(snaps.items()):
    nxt = [x for x in days if x > asof][:3]
    for r in d['rows']:
        s, c = r['symbol'], r.get('close')
        if not c: continue
        bars = [EOD[x].get(s) for x in nxt]
        bars = [b for b in bars if b]
        hi = [b[1] for b in bars]; lo = [b[2] for b in bars]; cl = [b[3] for b in bars]
        if len(bars) < 3 and s in LV and LV[s][1]: hi.append(LV[s][1]); cl.append(LV[s][0])   # add today if short of 3 sessions
        if not hi: continue
        z = r.get('next') or {}
        entry = None
        if r.get('watch') and z.get('ok') and bars:
            o, h, l, cc = bars[0][:4]
            if l <= z['touch'] and z['low'] <= cc <= z['high'] and cc >= l + (h - l) / 2: entry = cc
        out.append(dict(asof=asof, sym=s, watch=bool(r.get('watch')), rs=rs_at(s, asof), up3=(max(hi) / c - 1) * 100,
                        chg=(cl[-1] / c - 1) * 100, d1=(hi[0] / c - 1) * 100, entry=entry,
                        after=((cl[-1] / entry - 1) * 100 if entry else None), sector=r.get('sector')))
def show(title, g):
    print(f"\n{title}")
    for lab, f in (('RS 90+', lambda x: x['rs'] is not None and x['rs'] >= 90), ('RS under 90', lambda x: x['rs'] is not None and x['rs'] < 90)):
        a = [x for x in g if f(x)]
        if not a: print(f"  {lab}: none"); continue
        u = {}
        for x in a: u.setdefault(x['sym'], x)          # first appearance per stock
        u = list(u.values())
        print(f"  {lab:12s} stock-days {len(a):3d} | unique stocks {len(u):3d}: max rise in next 3 sessions avg {np.mean([x['up3'] for x in u]):+5.1f}% ,"
              f" rose 5%+ {100*np.mean([x['up3'] >= 5 for x in u]):3.0f}% , close change {np.mean([x['chg'] for x in u]):+5.1f}% ,"
              f" fell 3%+ {100*np.mean([x['chg'] <= -3 for x in u]):3.0f}%")
w = [x for x in out if x['watch']]
show('Darvas watch list (pullback zone), 30 Nov - 8 Dec', w)
show('Whole Darvas radar (4% day hits), 23 Nov - 8 Dec', out)
print("\nWatch-list stocks, first appearance, with RS on that day:")
seen = {}
for x in sorted(w, key=lambda x: x['asof']):
    seen.setdefault(x['sym'], x)
for x in sorted(seen.values(), key=lambda x: -(x['rs'] or 0)):
    print(f"  {x['sym']:12s} listed {x['asof']}  RS {'-' if x['rs'] is None else round(x['rs']):>4}  max rise 3 sessions {x['up3']:+5.1f}%  close change {x['chg']:+5.1f}%"
          + (f"  ENTRY triggered {x['entry']:.1f} -> {x['after']:+.1f}%" if x['entry'] else '') + f"  ({x['sector']})")
ent = [x for x in w if x['entry']]
print("\nZone entries that actually triggered:", len(ent))
for x in ent: print(f"  {x['sym']:12s} {x['asof']} RS {round(x['rs']) if x['rs'] else None}  since entry {x['after']:+.1f}%")

items = {}
for fn in ('page.json', 'page-more.json'):
    for it in json.load(open('/home/claude/pead-scanner/' + fn)).get('items') or []: items.setdefault(it['symbol'], it)
print("\nLatest list (8 Dec) -> today 9 Dec so far (live price), with the page's RS rating now:")
for r in sorted(snaps['2026-12-08']['rows'], key=lambda r: -((items.get(r['symbol']) or {}).get('plus') or {}).get('rsRating', 0) or 0):
    if not r.get('watch'): continue
    s_ = r['symbol']; lv = LV.get(s_); prs = ((items.get(s_) or {}).get('plus') or {}).get('rsRating')
    print(f"  {s_:12s} page RS {prs!s:>4}  lab RS {('-' if rs_at(s_, '2026-12-08') is None else round(rs_at(s_, '2026-12-08'))):>4}  today: "
          + (f"last {(lv[0] / r['close'] - 1) * 100:+5.1f}%  high {(lv[1] / r['close'] - 1) * 100:+5.1f}%" if lv else "no live price"))
for s_ in ('ZENTEC', 'GESHIP', 'ETERNAL', 'ICICIBANK', 'UDS', 'IGIL'):
    prs = ((items.get(s_) or {}).get('plus') or {}).get('rsRating'); lv = LV.get(s_)
    rows_ = [(a, r['close']) for a, d in sorted(snaps.items()) for r in d['rows'] if r['symbol'] == s_ and r.get('watch')]
    print(f"  {s_:10s} page RS {prs}  on watch list: {[a for a, _ in rows_]}  live {lv}")
