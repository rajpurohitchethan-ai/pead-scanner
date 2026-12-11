"""Every setup tested, one basis: R per trade after 0.6% round-trip cost, by year 2019-2026."""
import pickle, numpy as np
def adj(R, risk, base=0.25):
    if R is None or risk is None or risk != risk or risk <= 0: return None
    rp = risk * 100 if risk < 1 else risk
    return R - (0.6 - base) / rp
def score(x):
    s = 0; s += x['nearhi'] >= -0.10; s -= x['nearhi'] < -0.25; s += bool(x['st2'])
    if x['rsp'] == x['rsp'] and x['rsp'] is not None: s += x['rsp'] >= 80; s -= x['rsp'] < 50
    s -= x['run60'] < 0
    if x['ind'] is not None and x['ind'] == x['ind']: s -= x['ind'] < 33
    return s
if __name__ == "__main__":
  exec(compile(open(__file__).read().split("#REPORT\n",1)[1],"r","exec"))
#REPORT
S = {}
P = pickle.load(open('pead8_rows.pkl', 'rb'))
S['PEAD day 2 (evidence 0+)  [yours]'] = [(x['date'], adj(x['owner_run3R'], x['risk'])) for x in P if x['kind'] == 'DAY1' and score(x) >= 0]
S['PEAD waiting entry, evidence +2  [yours]'] = [(x['date'], adj(x['owner_run3R'], x['risk'])) for x in P if x['kind'] == 'CUR' and score(x) >= 2]
S['PEAD waiting entry, any evidence'] = [(x['date'], adj(x['owner_run3R'], x['risk'])) for x in P if x['kind'] == 'CUR']
S['Result-day close entry (rejected)'] = [(x['date'], adj(x['owner_run3R'], x['risk'])) for x in P if x['kind'] == 'DAY0']
Q = pickle.load(open('setups9_rows.pkl', 'rb'))
S['Earnings gap, PEG  [yours]'] = [(x['date'], adj(x['owner_run3R'], x['risk'])) for x in Q if x['kind'] == 'PEG']
S['Darvas box breakout (classic)'] = [(x['date'], adj(x['darvas'], x['risk'])) for x in Q if x['kind'] == 'DBOX']
S['Quick breakout (QBO)'] = [(x['date'], adj(x['darvas'], x['risk'])) for x in Q if x['kind'] == 'QBO']
S['VCP tight base breakout'] = [(x['date'], adj(x['darvas'], x['risk'])) for x in Q if x['kind'] == 'VCP']
H = pickle.load(open('hitday_rows.pkl', 'rb'))
S['Darvas 4% day, Stage 2  [yours]'] = [(x['date'], adj(x['darvas'], x['risk'])) for x in H if x['st2']]
D = pickle.load(open('darvas_rows_A.pkl', 'rb'))
S['Darvas pullback  [yours]'] = [(x['date'], adj(x['darvas'], x['risk'])) for x in D]
U = pickle.load(open('sumit_rows.pkl', 'rb'))
S['Sumit HUMBLE (20 EMA trail)'] = [(x['date'], x['R']) for x in U if x['setup'] == 'HUMBLE' and x['rule'] == 'darvas_ema20']
S['Sumit ZIDDI (20 EMA trail)'] = [(x['date'], x['R']) for x in U if x['setup'] == 'ZIDDI' and x['rule'] == 'darvas_ema20']
N = pickle.load(open('newsgap_rows.pkl', 'rb'))
S['News spike, buy day 1 close'] = [(x['date'], adj(x['R'], x['risk'])) for x in N if x['ent'] == 'day 1 close' and x['rule'] == 'owner_run3R']
YRS = [str(y) for y in range(2019, 2027)]
print(f"{'setup':42s} " + ' '.join(f'{y[2:]:>6s}' for y in YRS) + "  yrs+   19-23    24-26   PF24-26     n")
rows = []
for k, v in S.items():
    v = [(d, r) for d, r in v if r is not None and d >= '2019']
    by = {y: [r for d, r in v if d[:4] == y] for y in YRS}
    m = {y: (np.mean(by[y]) if len(by[y]) >= 10 else None) for y in YRS}
    a = np.array([r for d, r in v if d < '2024']); b = np.array([r for d, r in v if d >= '2024'])
    pf = b[b > 0].sum() / -b[b < 0].sum() if len(b) and (b < 0).any() else float('nan')
    pos = sum(1 for y in YRS if m[y] is not None and m[y] > 0); tot = sum(1 for y in YRS if m[y] is not None)
    rows.append((b.mean() if len(b) else -9, k, m, pos, tot, a.mean() if len(a) else float('nan'), b.mean() if len(b) else float('nan'), pf, len(v)))
for _, k, m, pos, tot, a, b, pf, n in sorted(rows, reverse=True):
    print(f"{k:42s} " + ' '.join(f"{m[y]:+6.2f}" if m[y] is not None else '     -' for y in YRS) + f"  {pos}/{tot}   {a:+.2f}R  {b:+.2f}R    {pf:4.2f}  {n:6d}")
print()
for k, v in S.items():
    b = np.array([r for d, r in v if r is not None and d >= '2024'])
    print(f"{k:42s} n={len(b):5d}  win%={100*(b>0).mean():4.1f}  sumR={b.sum():+7.1f}  per-year trades={len(b)/2.92:5.0f}")
