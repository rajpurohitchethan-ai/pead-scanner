"""Shared 8-year lab: per-stock indicator arrays, cross-sectional RS percentiles, and one exit simulator
with many exit rules, so PEAD and Darvas variants are compared on the same footing (0.25% costs, daily closes)."""
import os, pickle, sys
from collections import defaultdict
import numpy as np
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
sys.path.insert(0, SD); sys.path.insert(0, '/home/claude/pead-scanner')
import daily8
import pead_plus as pp

COST = 0.25
FEAT = SD + '/s8/lab8_feat.pkl'


def ema(x, n):
    a = 2 / (n + 1); out = np.empty(len(x)); m = x[0]
    for i, v in enumerate(x):
        m = v if i == 0 else a * v + (1 - a) * m
        out[i] = m
    return out


def sma(x, n):
    cs = np.cumsum(np.insert(x, 0, 0.0)); out = np.full(len(x), np.nan)
    out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def build():
    if os.path.exists(FEAT):
        return pickle.load(open(FEAT, 'rb'))
    S, _ = daily8.load()
    IX = S.pop('NIFTY500'); S.pop('NIFTY50', None)
    CAL = list(IX[0]); ci = {d: i for i, d in enumerate(CAL)}
    ixc = IX[1][:, 3]; ixe = ema(ixc, 50)
    MK = {d: bool(ixc[i] > ixe[i]) for i, d in enumerate(CAL) if i >= 49}
    MKD = {d: float(ixc[i] / ixe[i] - 1) for i, d in enumerate(CAL) if i >= 49}
    F = {}
    T = len(CAL)
    SC = np.full((len(S), T), np.nan); LQ = np.zeros((len(S), T), bool)
    syms = sorted(S)
    for k, sym in enumerate(syms):
        d, a = S[sym]
        o, h, l, c, v = (a[:, j].astype(float) for j in range(5))
        tr = np.maximum(h[1:], c[:-1]) - np.minimum(l[1:], c[:-1]); tr = np.insert(tr, 0, h[0] - l[0])
        to20 = sma(c * v, 20) / 1e7
        hh = np.array([h[max(0, i - 249):i + 1].max() for i in range(len(h))])
        ll = np.array([l[max(0, i - 249):i + 1].min() for i in range(len(l))])
        f = dict(d=list(d), o=o, h=h, l=l, c=c, v=v, e10=ema(c, 10), e20=ema(c, 20), e21=ema(c, 21), e50=ema(c, 50),
                 s50=sma(c, 50), s150=sma(c, 150), s200=sma(c, 200), atr=ema(tr, 14), to20=to20, hh=hh, ll=ll,
                 v50=sma(v, 50), cal=np.array([ci.get(x, -1) for x in d]))
        sc = np.full(len(c), np.nan)
        with np.errstate(divide='ignore', invalid='ignore'):
            sc[126:] = 2 * (c[126:] / c[63:-63] - 1) + (c[126:] / c[:-126] - 1)
        sc[~np.isfinite(sc)] = np.nan
        f['score'] = sc
        F[sym] = f
        m = f['cal'] >= 0
        SC[k, f['cal'][m]] = sc[m]
        LQ[k, f['cal'][m]] = (to20[m] >= 5) & (c[m] >= 20)
    # RS percentile per date among liquid stocks with a score
    RSP = np.full(SC.shape, np.nan)
    for t in range(T):
        m = LQ[:, t] & ~np.isnan(SC[:, t])
        if m.sum() < 100: continue
        x = SC[m, t]; r = x.argsort().argsort()
        RSP[np.where(m)[0], t] = 100 * r / (len(x) - 1)
    for k, sym in enumerate(syms):
        f = F[sym]; m = f['cal'] >= 0
        rs = np.full(len(f['c']), np.nan); rs[m] = RSP[k, f['cal'][m]]; f['rsp'] = rs
    out = dict(F=F, CAL=CAL, MK=MK, MKD=MKD, syms=syms)
    pickle.dump(out, open(FEAT, 'wb'), protocol=4)
    return out


def industry_rs(L, industry):
    """Industry percentile per (industry, cal index): median member score, ranked among industries with 3+ liquid members."""
    F, CAL = L['F'], L['CAL']
    by = defaultdict(lambda: defaultdict(list))
    for sym, f in F.items():
        ind = industry.get(sym)
        if not ind: continue
        ok = (f['cal'] >= 0) & ~np.isnan(f['score']) & (f['to20'] >= 5)
        for i in np.where(ok)[0]:
            by[int(f['cal'][i])][ind].append(f['score'][i])
    IR = {}
    for t, inds in by.items():
        ms = sorted((np.median(v), k) for k, v in inds.items() if len(v) >= 3)
        n = len(ms)
        for rank, (_, k) in enumerate(ms):
            IR[(k, t)] = 100 * rank / max(1, n - 1)
    return IR


RULES = ('owner', 'darvas', 'ema20', 'ema50', 'owner_slow', 'half2R_ema20', 'half3R_ema20', 'chand3', 'owner_run3R',
         'darvas_nohalf', 'darvas_ema20', 'stop_only_60', 'owner_noBE')


def exit_sim(f, t, e, stop, rule, max_hold=250):
    """Enter at close t at price e with stop. Returns (R after costs, sessions held, still open). Exits on daily closes
    (the +2R / +3R half sales are limit orders on the day's high)."""
    c, h, e10, e20, e50, atr = f['c'], f['h'], f['e10'], f['e20'], f['e50'], f['atr']
    R = e - stop
    if R <= 0: return None
    n = len(c); end = min(n - 1, t + max_hold)
    if end <= t: return None
    left, got = 1.0, 0.0; i = t
    oneR = False; best = e; half_done = False; armed = False
    for i in range(t + 1, end + 1):
        x = c[i]; best = max(best, x)
        if rule in ('darvas', 'darvas_nohalf', 'darvas_ema20', 'half2R_ema20', 'half3R_ema20'):
            tgt = 3 if rule == 'half3R_ema20' else 2
            if rule != 'darvas_nohalf' and not half_done and h[i] >= e + tgt * R:
                got += 0.5 * tgt; left = 0.5; half_done = True
            if rule in ('darvas', 'darvas_nohalf'):
                armed = armed or best >= e + 0.5 * R
                line = max(stop, e10[i]) if armed else stop
            else:
                armed = armed or best >= e + R
                line = max(e, e20[i]) if armed else stop
            if x < line:
                got += left * (x - e) / R; left = 0; break
            continue
        if rule == 'stop_only_60':
            if x < stop or i - t >= 60:
                got += (x - e) / R; left = 0; break
            continue
        if not oneR:
            if x < stop:
                got += (x - e) / R; left = 0; break
            if x >= e + R: oneR = True
            continue
        floor = e if rule != 'owner_noBE' else stop
        if rule in ('owner', 'owner_noBE', 'owner_run3R'):
            slow = rule == 'owner_run3R' and best >= e + 3 * R
            fast, rest = (e20[i], e50[i]) if slow else (e10[i], e20[i])
            if x < floor or x < rest:
                got += left * (x - e) / R; left = 0; break
            if left == 1.0 and x < fast:
                got += 0.5 * (x - e) / R; left = 0.5
        elif rule == 'owner_slow':
            if x < floor or x < e50[i]:
                got += left * (x - e) / R; left = 0; break
            if left == 1.0 and x < e20[i]:
                got += 0.5 * (x - e) / R; left = 0.5
        elif rule == 'ema20':
            if x < max(floor, e20[i]):
                got += (x - e) / R; left = 0; break
        elif rule == 'ema50':
            if x < max(floor, e50[i]):
                got += (x - e) / R; left = 0; break
        elif rule == 'chand3':
            if x < max(floor, best - 3 * atr[i]):
                got += (x - e) / R; left = 0; break
    still = left > 0
    if still:
        got += left * (c[end] - e) / R
    return got - COST / 100 * e / R, (i if not still else end) - t, still


def stats(rs):
    x = np.array([r for r in rs if r is not None])
    if len(x) == 0: return dict(n=0)
    w, lo = x[x > 0], x[x <= 0]
    xs = np.sort(x); k = max(1, int(len(xs) * 0.01)) if len(xs) >= 50 else 0
    trim = xs[:len(xs) - k].mean() if k else xs.mean()
    return dict(n=len(x), won=np.mean(x > 0) * 100, avg=x.mean(), med=np.median(x), pf=(w.sum() / -lo.sum()) if lo.sum() < 0 else np.nan,
                tot=x.sum(), big=np.mean(x >= 3) * 100, trim=trim)


def line(lab, rows, key='r', width=52, years=True):
    rows = [r for r in rows if r.get(key) is not None]
    s = stats([r[key] for r in rows])
    if not s['n']: return f"  {lab:{width}s} n=0"
    out = (f"  {lab:{width}s} n={s['n']:5d} won {s['won']:3.0f}% avg {s['avg']:+.2f}R w/o top1% {s['trim']:+.2f} med {s['med']:+.2f} PF {s['pf']:.2f} "
           f"3R+ {s['big']:3.0f}%")
    if years:
        by = defaultdict(list)
        for r in rows: by[r['date'][:4]].append(r[key])
        out += ' | ' + ' '.join(f"{y[2:]}:{np.mean(v):+.2f}" for y, v in sorted(by.items()))
        a = [r[key] for r in rows if r['date'] < '2023-01-01']; b = [r[key] for r in rows if r['date'] >= '2023-01-01']
        out += f" || 18-22 {np.mean(a) if a else float('nan'):+.2f} 23-26 {np.mean(b) if b else float('nan'):+.2f}"
    return out


def exit_path(f, t, e, stop, rule, max_hold=250):
    """Same rules as exit_sim, as fills: [(local index, fraction of the position, price)]; the last fill may be the
    final bar when the trade is still open (flag)."""
    c, h, e10, e20, e50, atr = f['c'], f['h'], f['e10'], f['e20'], f['e50'], f['atr']
    R = e - stop
    n = len(c); end = min(n - 1, t + max_hold)
    if R <= 0 or end <= t: return None, None
    fills, left = [], 1.0
    oneR = False; best = e; half_done = False; armed = False
    for i in range(t + 1, end + 1):
        x = c[i]; best = max(best, x)
        if rule in ('darvas', 'darvas_nohalf', 'darvas_ema20', 'half2R_ema20', 'half3R_ema20'):
            tgt = 3 if rule == 'half3R_ema20' else 2
            if rule != 'darvas_nohalf' and not half_done and h[i] >= e + tgt * R:
                fills.append((i, 0.5, max(e + tgt * R, f['o'][i]))); left = 0.5; half_done = True
            if rule in ('darvas', 'darvas_nohalf'):
                armed = armed or best >= e + 0.5 * R
                line_ = max(stop, e10[i]) if armed else stop
            else:
                armed = armed or best >= e + R
                line_ = max(e, e20[i]) if armed else stop
            if x < line_:
                fills.append((i, left, x)); return fills, False
            continue
        if rule == 'stop_only_60':
            if x < stop or i - t >= 60:
                fills.append((i, 1.0, x)); return fills, False
            continue
        if not oneR:
            if x < stop:
                fills.append((i, 1.0, x)); return fills, False
            if x >= e + R: oneR = True
            continue
        floor = e if rule != 'owner_noBE' else stop
        if rule in ('owner', 'owner_noBE', 'owner_run3R', 'owner_slow'):
            if rule == 'owner_slow':
                fast, rest = e20[i], e50[i]
            else:
                slow = rule == 'owner_run3R' and best >= e + 3 * R
                fast, rest = (e20[i], e50[i]) if slow else (e10[i], e20[i])
            if x < floor or x < rest:
                fills.append((i, left, x)); return fills, False
            if left == 1.0 and x < fast:
                fills.append((i, 0.5, x)); left = 0.5
        elif rule in ('ema20', 'ema50', 'chand3'):
            ln = e20[i] if rule == 'ema20' else e50[i] if rule == 'ema50' else best - 3 * atr[i]
            if x < max(floor, ln):
                fills.append((i, 1.0, x)); return fills, False
    fills.append((end, left, c[end]))
    return fills, True


def portfolio(L, signals, rule, K=5, risk_pct=1.0, cap_frac=0.25, cost_pct=COST, start='2018-07-01', want_log=False):
    """signals: list of dict(sym, t (local index), date, e, s, prio). One position per stock. Returns stats."""
    F, CAL = L['F'], L['CAL']
    by_date = defaultdict(list)
    for sg in signals:
        by_date[sg['date']].append(sg)
    cash, eq0 = 1.0, 1.0
    open_ = {}           # sym -> dict(shares, fills [(date, frac, px)], e, s)
    curve, taken, skipped, log = [], 0, 0, []
    for d in CAL:
        if d < start: continue
        # exits
        for sym in list(open_):
            p = open_[sym]
            while p['fills'] and p['fills'][0][0] == d:
                _, frac, px = p['fills'].pop(0)
                sh = p['sh0'] * frac
                cash += sh * px * (1 - cost_pct / 200); p['sh'] -= sh
            if not p['fills'] or p['sh'] <= 1e-12:
                if want_log: log.append((p['date'], d, sym))
                del open_[sym]
        # mark to market before entries
        val = cash
        for sym, p in open_.items():
            f = F[sym]; i = p['idx'].get(d)
            px = f['c'][i] if i is not None else p['last']
            p['last'] = px; val += p['sh'] * px
        # entries
        for sg in sorted(by_date.get(d, []), key=lambda x: -x['prio']):
            if sg['sym'] in open_: continue
            if len(open_) >= K: skipped += 1; continue
            path, _ = exit_path(F[sg['sym']], sg['t'], sg['e'], sg['s'], sg.get('rule') or rule)
            if not path: continue
            f = F[sg['sym']]
            rp = risk_pct(d) if callable(risk_pct) else risk_pct
            if not rp: skipped += 1; continue
            sh = min(val * rp / 100 / (sg['e'] - sg['s']), val * cap_frac / sg['e'])
            cost = sh * sg['e'] * (1 + cost_pct / 200)
            if cost > cash:
                sh = cash / (sg['e'] * (1 + cost_pct / 200)); cost = cash
            if sh <= 0: skipped += 1; continue
            cash -= cost; taken += 1
            open_[sg['sym']] = dict(sh0=sh, sh=sh, e=sg['e'], s=sg['s'], last=sg['e'], date=d,
                                     fills=[(f['d'][i], fr, px) for i, fr, px in path],
                                     idx={x: j for j, x in enumerate(f['d'][sg['t']:sg['t'] + 260], sg['t'])})
        val = cash + sum(p['sh'] * p['last'] for p in open_.values())
        curve.append((d, val, len(open_)))
    v = np.array([x[1] for x in curve]); yrs = len(v) / 248
    cagr = v[-1] ** (1 / yrs) - 1
    dd = (1 - v / np.maximum.accumulate(v)).max()
    byy = {}
    for d, x, _ in curve: byy.setdefault(d[:4], [x, x])[1] = x
    yr = {y: b / a - 1 for y, (a, b) in byy.items()}
    expo = np.mean([x[2] for x in curve])
    out = dict(cagr=cagr * 100, dd=dd * 100, taken=taken, skipped=skipped, expo=expo, yr=yr, end=v[-1])
    if want_log: out['log'] = log; out['curve'] = curve
    return out


def pline(lab, P, width=48):
    return (f"  {lab:{width}s} CAGR {P['cagr']:+6.1f}% worst dip {P['dd']:4.0f}% trades {P['taken']:4d} (missed {P['skipped']:4d}) avg open {P['expo']:.1f} | "
            + ' '.join(f"{y[2:]}:{v*100:+4.0f}%" for y, v in sorted(P['yr'].items())))
