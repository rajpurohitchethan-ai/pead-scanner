"""Evidence grade: which features predict the PEAD rule's R (owner_run3R) on 2019-2023, and do they hold 2024-2026?"""
import pickle, numpy as np, math
rows = pickle.load(open('pead8_rows.pkl', 'rb'))
K = 'owner_run3R'
def yr(r): return int(str(r['date'])[:4])
def ok(x): return x is not None and not (isinstance(x, float) and math.isnan(x))
FEATS = {
    'react 2-4%': lambda r: 2 <= r['react'] < 4, 'react 4%+': lambda r: r['react'] >= 4, 'react <2%': lambda r: r['react'] < 2,
    'vol <3x': lambda r: r['volx'] < 3, 'vol 3x+': lambda r: r['volx'] >= 3, 'vol 6x+': lambda r: r['volx'] >= 6,
    'close top 20%': lambda r: r['clv'] >= 0.8, 'close bottom half': lambda r: r['clv'] < 0.5,
    'gap 4%+': lambda r: r['gap'] >= 4,
    'near high (<=10%)': lambda r: r['nearhi'] >= -0.10, 'far from high (25%+)': lambda r: r['nearhi'] < -0.25,
    'stage 2': lambda r: bool(r['st2']),
    'RS 80+': lambda r: ok(r['rsp']) and r['rsp'] >= 80, 'RS <50': lambda r: ok(r['rsp']) and r['rsp'] < 50,
    'run20 >15%': lambda r: r['run20'] > 0.15, 'run20 <-5%': lambda r: r['run20'] < -0.05,
    'run60 >50%': lambda r: r['run60'] > 0.5, 'run60 <0': lambda r: r['run60'] < 0,
    'risk <=6%': lambda r: r['risk'] <= 6, 'risk >8%': lambda r: r['risk'] > 8,
    'market ok': lambda r: r['mk'] is True, 'market weak': lambda r: r['mk'] is False,
    'industry RS 67+': lambda r: ok(r['ind']) and r['ind'] >= 67, 'industry RS <33': lambda r: ok(r['ind']) and r['ind'] < 33,
    'ext50 >25%': lambda r: r['ext50'] > 0.25,
    'style early': lambda r: r.get('style') == 'early', 'style breakout': lambda r: r.get('style') == 'breakout', 'style pullback': lambda r: r.get('style') == 'pullback',
    'wait 0-2': lambda r: r.get('wait', 0) <= 2, 'wait 10+': lambda r: r.get('wait', 0) >= 10,
}
def stats(g):
    v = np.array([r[K] for r in g]); return len(v), (v.mean() if len(v) else float('nan'))
for kind in ('CUR', 'DAY1', 'DAY0'):
    g = [r for r in rows if r['kind'] == kind and r.get(K) is not None]
    tr = [r for r in g if 2019 <= yr(r) <= 2023]; te = [r for r in g if yr(r) >= 2024]
    n1, m1 = stats(tr); n2, m2 = stats(te)
    print(f"\n#### {kind}: train n={n1} avg {m1:+.2f}R | test n={n2} avg {m2:+.2f}R")
    print(f"{'feature':24s} {'train n':>7s} {'with':>6s} {'without':>8s} {'yrs+':>5s} | {'test n':>6s} {'with':>6s} {'without':>8s}")
    for name, fn in FEATS.items():
        a = [r for r in tr if fn(r)]; b = [r for r in tr if not fn(r)]
        c = [r for r in te if fn(r)]; d = [r for r in te if not fn(r)]
        if len(a) < 40: continue
        yrs = sum(1 for y in range(2019, 2024) if stats([r for r in a if yr(r) == y])[1] > stats([r for r in b if yr(r) == y])[1])
        print(f"{name:24s} {len(a):7d} {stats(a)[1]:+6.2f} {stats(b)[1]:+8.2f} {yrs:4d}/5 | {len(c):6d} {stats(c)[1]:+6.2f} {stats(d)[1]:+8.2f}")
