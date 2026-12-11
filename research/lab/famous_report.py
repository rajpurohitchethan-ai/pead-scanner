import pickle, numpy as np
from collections import defaultdict
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
rows = pickle.load(open(SD + '/famous_rows.pkl', 'rb'))
P = [r for r in rows if r['kind'] == 'PEAD' and 'owner' in r['ex']]
EP = [r for r in rows if r['kind'] == 'EP' and 'owner' in r['ex']]
H1 = ('Q2 FY26', 'Q3 FY26', 'Q4 FY26')
def st(g, lab, ex='owner'):
    if not g:
        print(f"  {lab:60s} n=0"); return None
    x = np.array([r['ex'][ex][1] for r in g]); p = np.array([r['ex'][ex][0] for r in g])
    w, lo = x[x > 0], x[x <= 0]
    a = [r['ex'][ex][1] for r in g if r['season'] in H1]; b = [r['ex'][ex][1] for r in g if r['season'] not in H1]
    print(f"  {lab:60s} n={len(x):4d} won {np.mean(x > 0)*100:3.0f}% avg {x.mean():+.2f}R ({p.mean():+5.2f}%) total {x.sum():+6.1f}R "
          f"PF {w.sum()/-lo.sum() if lo.sum() < 0 else float('nan'):4.2f} | Dec-May {np.mean(a) if a else float('nan'):+.2f} ({len(a)}) Jul-Nov {np.mean(b) if b else float('nan'):+.2f} ({len(b)})")
    return x.mean()
print("BASE: our PEAD price rules on 4 seasons (no earnings filter; owner's exit; 0.25% costs)")
st(P, 'all entries')
for s_ in ('early', 'breakout', 'pullback'):
    st([r for r in P if r['style'] == s_], f'  style {s_}')
print("\n== Qullamaggie / Stockbee: the result-day gap, volume and neglect")
for lo_, hi_, lab in ((10, 999, 'gap 10%+'), (5, 10, 'gap 5-10%'), (2, 5, 'gap 2-5%'), (-99, 2, 'gap under 2%')):
    st([r for r in P if lo_ <= r['gap'] < hi_], lab)
for lo_, hi_, lab in ((5, 999, 'result-day volume 5x+'), (3, 5, '3-5x'), (2, 3, '2-3x'), (0, 2, 'under 2x')):
    st([r for r in P if lo_ <= r['rvol'] < hi_], lab)
for lo_, hi_, lab in ((-99, 0, 'neglected: down over the 3 months before'), (0, 15, 'flat-ish: 0-15% in 3 months'), (15, 40, 'up 15-40% in 3 months'), (40, 999, 'already ran 40%+ in 3 months')):
    st([r for r in P if lo_ <= r['prior3m'] < hi_], lab)
print("\n== O'Neil CANSLIM: new highs, leaders, market direction, current earnings")
for lo_, hi_, lab in ((-5, 99, 'within 5% of the 52-week high'), (-15, -5, '5-15% below'), (-30, -15, '15-30% below'), (-99, -30, '30%+ below')):
    st([r for r in P if lo_ <= r['nearHi'] < hi_], lab)
for lo_, hi_, lab in ((80, 101, 'RS rank 80+ (3-month)'), (50, 80, 'RS 50-80'), (0, 50, 'RS under 50')):
    st([r for r in P if r['rs'] is not None and lo_ <= r['rs'] < hi_], lab)
st([r for r in P if r['market'] is True], 'NIFTY 500 above its 50 EMA at entry')
st([r for r in P if r['market'] is False], 'NIFTY 500 below its 50 EMA')
q2 = [r for r in P if r['season'] == 'Q2 FY27']
st([r for r in q2 if (r['patYoY'] or -999) >= 25 and (r['revYoY'] or -999) >= 15], 'Q2 FY27: PAT +25%+ and revenue +15%+ (C)')
st([r for r in q2 if not ((r['patYoY'] or -999) >= 25 and (r['revYoY'] or -999) >= 15)], 'Q2 FY27: not')
st([r for r in q2 if r['strength'] in ('STRONG', 'AVERAGE+')], 'Q2 FY27: our STRONG / AVERAGE+ (real system filter)')
st([r for r in q2 if r['strength'] not in ('STRONG', 'AVERAGE+')], 'Q2 FY27: weaker results')
print("\n== Minervini SEPA: trend template, sequential acceleration")
st([r for r in P if r['trend'] is True], 'trend template met at entry')
st([r for r in P if r['trend'] is False], 'trend template NOT met')
st([r for r in q2 if (r['revQoQ'] or -999) > 0 and (r['patQoQ'] or -999) > 0], 'Q2 FY27: revenue and PAT up vs last quarter too')
st([r for r in q2 if not ((r['revQoQ'] or -999) > 0 and (r['patQoQ'] or -999) > 0)], 'Q2 FY27: not')
print("\n== Exits on the same entries")
for ex, lab in (('owner', "yours: stop to cost at +1R, half on 10 EMA, rest on 20 EMA"), ('oneil_8_20', "O'Neil: cut at 8%, sell all at +20%"),
                ('qulla_10', 'Qullamaggie: half after 3 days, rest trails 10-day SMA'), ('qulla_20', 'Qullamaggie: half after 3 days, rest trails 20-day SMA')):
    st(P, lab, ex)
print("\n== Episodic Pivot ENTRY (buy the result-day close: gap 5%+, volume 3x+, closed in the upper half; stop under its low)")
st(EP, 'EP entries, your exit')
st([r for r in EP if r['gap'] >= 10], '  gap 10%+')
st([r for r in EP if r['prior3m'] < 15], '  not already run up (3 months under +15%)')
st([r for r in EP if r['prior3m'] >= 15], '  already up 15%+')
for ex in ('qulla_10', 'qulla_20', 'oneil_8_20'):
    st(EP, f'  EP with exit {ex}', ex)
