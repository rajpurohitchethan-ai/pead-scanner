"""Owner, 25 Dec (Oravel / Encube / Lalbaba charts): two-step entry on a new listing.
After listing, the stock 'absorbs' for 2+ sessions without closing above the listing-day high.
 Half 1: buy when the price crosses the previous day's high (lower black line), the previous day being a pause
         (high <= the day before's high) still under the listing-day high. Fill = max(open, previous high); skip if it
         opens 3%+ above.
 Half 2: buy when the price crosses the listing-day high (upper black line), fill = max(open, listing high), within
         20 sessions of half 1 and while half 1 is still open.
Stop for both = lowest low since listing before half 1 (skip if over 12% from half 1), or 5% under half 1.
First 30 sessions, one setup per listing, market filter, liquid. Full NSE mainboard data, 0.6% cost."""
import numpy as np, inspect
import lab8
import rec_ideas
from ipo_lab import F, IPOS, LIVE, Ssig, stats, custom_exit, liquid, mk
from small_gain import tpath
COST = 0.6

def setups(N=30, stopk='abs', mkt=True, minabs=2):
    out = []
    for s in IPOS:
        f = F[s]; o, h, l, c = f['o'], f['h'], f['l'], f['c']; H0 = h[0]
        for t in range(minabs + 1, min(N, len(c) - 21)):
            if c[1:t].max() > H0: break                         # already closed above the listing high: no absorption setup
            if not (h[t - 1] < H0 and h[t - 1] <= h[t - 2] and h[t] > h[t - 1]): continue
            if o[t] > h[t - 1] * 1.03 or not liquid(f, t) or not mk(f, t, mkt): break
            e1 = max(o[t], h[t - 1]); ab = l[1:t].min()
            st = ab if stopk == 'abs' else e1 * 0.95
            if not (0.5 < (e1 / st - 1) * 100 <= 12): break
            u = None
            for j in range(t, min(t + 20, len(c) - 1)):
                if j > t and c[j - 1] < st: break               # half 1 stopped before the listing high broke
                if h[j] > H0: u = j; break
            row = dict(sym=s, t=t, date=f['d'][t], e=e1, s=st, risk=(e1 / st - 1) * 100, age=t, H0=H0)
            if u is not None:
                e2 = max(o[u], H0) if u > t else max(e1, H0)
                row.update(t2=u, e2=e2, date2=f['d'][u])
            out.append(row); break
    return out

def leg_r(f, t, e, s, rule):
    """Return of one leg in % of its own entry, after cost."""
    if rule in ('quick', 'half10'):
        r = custom_exit(f, t, e, s, rule); return r * (e - s) / e * 100
    if rule.startswith('T'):
        p = tpath(f, t, e, s, float(rule[1:]), 10); return (p[0][2] / e - 1) * 100 - COST
    res = lab8.exit_sim(f, t, e, s, rule)
    return res[0] * (e - s) / e * 100

def evaluate(rows, rule, mode):
    """mode 'both': half at each line (half 2 only if it fills); 'first': all at the lower line; 'second': all at the
    listing high (only setups where it filled). Result in % of the full position."""
    out = []
    for x in rows:
        f = F[x['sym']]
        if mode == 'first': r = leg_r(f, x['t'], x['e'], x['s'], rule)
        elif mode == 'second':
            if 't2' not in x: continue
            r = leg_r(f, x['t2'], x['e2'], x['s'], rule)
        else:
            r = 0.5 * leg_r(f, x['t'], x['e'], x['s'], rule) + (0.5 * leg_r(f, x['t2'], x['e2'], x['s'], rule) if 't2' in x else 0)
        out.append((r, x['date']))
    return out

def show(lab, res):
    if not res: print(f"   {lab:44s} n=0"); return
    r = np.array([a for a, _ in res]); new = np.array([a for a, d in res if d >= '2024-01-01']); old = np.array([a for a, d in res if d < '2024-01-01'])
    top = np.sort(r)[:-max(1, len(r) // 100)]
    print(f"   {lab:44s} n={len(r):3d} won {100*np.mean(r>0):3.0f}%  avg {r.mean():+5.1f}% a trade (w/o top 1% {top.mean():+5.1f}%) | 2018-23 {old.mean():+5.1f}%  2024-26 {new.mean():+5.1f}% ({len(new)})")

# account: two half-size legs per setup
import gemini_tests2
src = (inspect.getsource(gemini_tests2.pf3).replace("if sg['sym'] in op: continue", "key = sg.get('key', sg['sym'])\n            if key in op: continue")
       .replace("op[sg['sym']] = dict(", "op[key] = dict(").replace("def pf3(", "def pf3w(")
       .replace("i = p['idx'].get(d); px = F[sym]['c'][i]", "i = p['idx'].get(d); px = F[sym.split('#')[0]]['c'][i]")
       .replace("e10 = F[s_]['e10'][i]", "e10 = F[s_.split('#')[0]]['e10'][i]")
       .replace("sh = min(val * rp / 100 / (sg['e'] - sg['s']), val * 0.18 / sg['e'])", "sh = sg.get('w', 1.0) * min(val * rp / 100 / (sg['e'] - sg['s']), val * 0.18 / sg['e'])"))
exec(src, rec_ideas.__dict__); pf3w = rec_ideas.pf3w

def legs(rows, rule, mode):
    sg = []
    for x in rows:
        f = F[x['sym']]
        if mode in ('both', 'first'):
            sg.append(dict(sym=x['sym'], key=x['sym'] + '#a', date=x['date'], t=x['t'], e=x['e'], s=x['s'], kind='IPO', score=0, rule=rule, w=0.5 if mode == 'both' else 1.0))
        if mode in ('both', 'second') and 't2' in x:
            sg.append(dict(sym=x['sym'], key=x['sym'] + '#b', date=x['date2'], t=x['t2'], e=x['e2'], s=x['s'], kind='IPO', score=0, rule=rule, w=0.5 if mode == 'both' else 1.0))
    return sg

def acct(lab, sg):
    R = [pf3w(sg, 0.6, seed=x) for x in range(10)]
    print(f"  {lab:58s} CAGR {np.mean([r['cagr'] for r in R]):5.1f}%  worst fall {np.mean([r['dd'] for r in R]):3.0f}%  2024-26 {np.mean([r['rec'] for r in R]):5.1f}%/yr", flush=True)

if __name__ == '__main__':
    V = {'absorption-low stop': setups(), '5% stop': setups(stopk='f5'), 'absorption-low stop, NO market filter': setups(mkt=False),
         'absorption-low stop, 3+ quiet days': setups(minabs=3)}
    for lab, rows in V.items():
        n2 = sum('t2' in x for x in rows)
        print(f"\n== {lab}: {len(rows)} setups, listing high broke in {n2} ({100*n2/max(1,len(rows)):.0f}%)")
        for rule in ('T5', 'T8', 'quick', 'half10', 'darvas', 'owner_run3R'):
            nm = {'T5': '+5% target', 'T8': '+8% target', 'quick': '+10% target', 'half10': 'half +10%, rest 10 EMA', 'darvas': 'darvas exit', 'owner_run3R': 'PEAD exit'}[rule]
            show(f"{nm:24s} two halves", evaluate(rows, rule, 'both'))
            show(f"{nm:24s} all at lower line", evaluate(rows, rule, 'first'))
            show(f"{nm:24s} all at listing high", evaluate(rows, rule, 'second'))
    base = V['absorption-low stop']
    print("\nExamples:", [(x['sym'], x['date'], round(x['e'], 1), round(x.get('e2', 0), 1), round(x['s'], 1)) for x in base if x['sym'] in ('IREDA', 'KAYNES', 'EMCURE', 'ATHERENERG', 'WAAREEENER', 'HAPPSTMNDS')])
    print("\n== Accounts (10 seeds, 0.6% cost)")
    acct('now (live set)', LIVE)
    for lab in ('absorption-low stop', '5% stop', 'absorption-low stop, NO market filter'):
        for rule in ('owner_run3R', 'darvas'):
            for mode in ('both', 'first', 'second'):
                acct(f"+ {lab[:22]} / {rule} / {mode}", LIVE + legs(V[lab], rule, mode))
    acct('only two halves, absorption stop, PEAD exit', legs(base, 'owner_run3R', 'both'))
