"""Owner, 7 Dec: test Minervini's tight base (VCP) on the waiting PEAD entries (CUR, 2019-2026, true result days).
Every feature uses data up to the entry day (the entry is at the trigger day's close). Choose on 2019-23, check 2024-26.
R = the live PEAD exit rule (owner_run3R)."""
import pickle, numpy as np
from collections import defaultdict
import lab8, daily8
L = lab8.build(); F = L['F']
S, _ = daily8.load(); IX = S['NIFTY500']; IXC = dict(zip(list(IX[0]), IX[1][:, 3]))
rows = pickle.load(open('pead8_rows.pkl', 'rb'))
K = 'owner_run3R'
def ema(x, n):
    a = 2 / (n + 1); out = np.empty(len(x)); out[0] = x[0]
    for i in range(1, len(x)): out[i] = a * x[i] + (1 - a) * out[i - 1]
    return out
E21 = {}
def hands(sym, r, t):
    f = F[sym]; h, l, c, v, d = f['h'], f['l'], f['c'], f['v'], f['d']
    if sym not in E21: E21[sym] = ema(c, 21)
    e21 = E21[sym]
    if t - r < 3: return None
    pre, rc, last = c[r - 1], c[r], c[t]; ck = {}
    gain = rc - pre
    if gain > 0: ck['held'] = (c[r + 1:t + 1].min() - pre) / gain >= 0.5
    ch = np.diff(c[r:t + 1]); vv = v[r + 1:t + 1]; ups, dns = vv[ch > 0], vv[ch < 0]
    if len(ups) and len(dns) and dns.mean() > 0: ck['volume'] = ups.mean() / dns.mean() > 1
    elif len(ups) and not len(dns): ck['volume'] = True
    ck['ema'] = int((c[r + 1:t + 1] < e21[r + 1:t + 1]).sum()) == 0
    ck['nearHigh'] = last / c[r:t + 1].max() - 1 >= -0.05
    a, b = max(r + 1, t - 9), t + 1; rng = h[a:b] - l[a:b]; ok = rng > 0
    if ok.sum() >= 3: ck['closes'] = (((c[a:b] - l[a:b]) / np.where(ok, rng, 1))[ok] >= 0.5).mean() >= 0.6
    if t - r >= 10: ck['higherLows'] = l[t - 4:t + 1].min() > l[t - 9:t - 4].min()
    i0, i1 = IXC.get(d[r]), IXC.get(d[t])
    if i0 and i1: ck['rs'] = (last / rc - 1) - (i1 / i0 - 1) > 0
    known = len(ck); passed = sum(ck.values())
    return None if known < 4 else 'STRONG' if passed / known >= 0.8 else 'MIXED' if passed / known >= 0.5 else 'WEAK'
def score(x):
    s = 0
    s += x['nearhi'] >= -0.10; s -= x['nearhi'] < -0.25; s += bool(x['st2'])
    if x['rsp'] == x['rsp']: s += x['rsp'] >= 80; s -= x['rsp'] < 50
    s -= x['run60'] < 0
    if x['ind'] == x['ind'] and x['ind'] is not None: s -= x['ind'] < 33
    return s
def atr(h, l, c, i, n):
    tr = np.maximum(h[i - n + 1:i + 1] - l[i - n + 1:i + 1], np.maximum(abs(h[i - n + 1:i + 1] - c[i - n:i]), abs(l[i - n + 1:i + 1] - c[i - n:i])))
    return tr.mean()
def feats(x):
    f = F[x['sym']]; o, h, l, c, v = f['o'], f['h'], f['l'], f['c'], f['v']; r, t = x['r'], x['t']
    if r < 70: return None
    v50 = v[r - 50:r].mean()
    if not v50 > 0: return None
    out = {}
    # A: the base before the result (Minervini's VCP is the base before the breakout; the result day is the breakout)
    out['pre_rng10'] = (h[r - 10:r].max() / l[r - 10:r].min() - 1) * 100            # 10-day range before the result, %
    out['pre_vdry5'] = v[r - 5:r].mean() / v50                                       # 5-day volume before it / 50-day
    out['pre_atrc'] = atr(h, l, c, r - 1, 5) / atr(h, l, c, r - 1, 20)              # ATR 5 / ATR 20 before it
    # contractions: the 3 last 10-day ranges before the result each smaller than the one before
    rg = [(h[a:a + 10].max() / l[a:a + 10].min() - 1) for a in (r - 30, r - 20, r - 10)]
    out['pre_vcp'] = rg[0] > rg[1] > rg[2]
    # B: the base after the result, before the trigger (only when it had 3+ sessions)
    if t - r >= 4:
        out['post_rng'] = (h[r + 1:t].max() / l[r + 1:t].min() - 1) * 100
        out['post_vdry'] = v[r + 1:t].mean() / v50
        out['post_undercut'] = l[r + 1:t].min() < l[r]                               # the base dipped under the result-day low
        out['post_vs_react'] = (h[r + 1:t].max() / l[r + 1:t].min() - 1) / max(h[r] / l[r] - 1, 1e-6)
    # C: the trigger day itself
    out['t_vol'] = v[t] / v50
    out['t_clv'] = (c[t] - l[t]) / (h[t] - l[t]) if h[t] > l[t] else 0.5
    return out
cur = [x for x in rows if x['kind'] == 'CUR' and x.get(K) is not None and int(x['date'][:4]) >= 2019]
for x in cur:
    x['ft'] = feats(x); x['hands'] = hands(x['sym'], x['r'], x['t']); x['ev'] = score(x)
cur = [x for x in cur if x['ft']]
yr = lambda x: int(str(x['date'])[:4])
live = [x for x in cur if x['ev'] >= 2 and x['hands'] != 'WEAK']
pickle.dump([{k: x[k] for k in ('sym', 'date', 'r', 't', 'e', 's', 'risk', K, 'ev', 'hands', 'ft', 'mk')} for x in cur], open('vcp_rows.pkl', 'wb'))
def st(g):
    if not g: return '   n=0'
    v = np.array([x[K] for x in g]); return f"n={len(v):4d} {v.mean():+.2f}R won {100 * (v > 0).mean():3.0f}%"
def split(name, g, cond):
    a = [x for x in g if cond(x)]; b = [x for x in g if not cond(x)]
    tr = lambda q: [x for x in q if yr(x) <= 2023]; te = lambda q: [x for x in q if yr(x) >= 2024]
    print(f"  {name:38s} yes 19-23 {st(tr(a))} | 24-26 {st(te(a))} || no 19-23 {st(tr(b))} | 24-26 {st(te(b))}")
def q(g, k, qs=(0.25, 0.5, 0.75)):
    vals = np.array([x['ft'][k] for x in g if k in x['ft'] and yr(x) <= 2023])
    return np.quantile(vals, qs)
for nm, g in (('ALL waiting PEAD entries', cur), ('LIVE SET (evidence +2, hands not weak)', live)):
    print(f"\n==== {nm}: {len(g)} (2019-23 {sum(yr(x) <= 2023 for x in g)}, 2024-26 {sum(yr(x) >= 2024 for x in g)}); all {st(g)}")
    for k in ('pre_rng10', 'pre_vdry5', 'pre_atrc', 'post_rng', 'post_vdry', 'post_vs_react', 't_vol', 't_clv'):
        has = [x for x in g if k in x['ft']]
        if len(has) < 40: continue
        qq = q(has, k)
        print(f"  -- {k} (quartiles on 2019-23: {', '.join(f'{v:.2f}' for v in qq)}; n with it {len(has)})")
        edges = [-np.inf, *qq, np.inf]
        for i in range(4):
            part = [x for x in has if edges[i] <= x['ft'][k] < edges[i + 1]]
            print(f"     Q{i + 1} [{edges[i]:.2f}, {edges[i + 1]:.2f}) 19-23 {st([x for x in part if yr(x) <= 2023])} | 24-26 {st([x for x in part if yr(x) >= 2024])}")
    split('pre_vcp (3 shrinking 10-day ranges)', g, lambda x: x['ft']['pre_vcp'])
    split('post_undercut (base under result low)', [x for x in g if 'post_undercut' in x['ft']], lambda x: x['ft']['post_undercut'])
    split('post_vdry < 0.75 (quiet base)', [x for x in g if 'post_vdry' in x['ft']], lambda x: x['ft']['post_vdry'] < 0.75)
    split('pre_vdry5 < 0.75', g, lambda x: x['ft']['pre_vdry5'] < 0.75)
    split('risk <= 6%', g, lambda x: x['risk'] <= 6)
    split('base sessions >= 4', g, lambda x: x['t'] - x['r'] >= 4)
