import pickle, numpy as np
import lab8
L = lab8.build(); F = L['F']
for tag in ('A', 'B'):
    rows = pickle.load(open(lab8.SD + f'/s8/darvas_rows_{tag}.pkl', 'rb'))
    sig = []
    for r in rows:
        f = F[r['sym']]; t = f['d'].index(r['date']); e = f['c'][t]; s = e * (1 - r['risk'] / 100)
        sig.append(dict(sym=r['sym'], t=t, date=r['date'], e=e, s=s, prio=r['rsp'] if r['rsp'] == r['rsp'] and r['rsp'] is not None else 0))
    print(f"\n== Darvas {tag} as a portfolio (1% risk per trade, from Jul 2018, 0.25% costs)")
    for K, cap in ((5, 0.25), (10, 0.15)):
        for rule, lab in (('darvas', 'CURRENT exit'), ('darvas_nohalf', 'no half sale'), ('owner', 'your PEAD exit'),
                          ('owner_run3R', 'PEAD exit, 20/50 EMA after +3R'), ('owner_slow', 'half <20 EMA, rest <50 EMA'),
                          ('ema20', 'all <20 EMA after +1R'), ('ema50', 'all <50 EMA after +1R'), ('chand3', '3x ATR trail')):
            P = lab8.portfolio(L, sig, rule, K=K, cap_frac=cap)
            print(lab8.pline(f'max {K} open | {lab}', P))
