"""8-year result-day events. True reaction sessions exist only from 2025 (stored NSE listing), so for every
stock and every results window the reaction day is taken as the session with the largest volume jump
(volume / median volume of the 50 sessions before the window). Validated against the true 2025-26 dates."""
import json, pickle, sys
from datetime import date, datetime, timedelta
import numpy as np
SD = '/tmp/claude-0/-home-claude/a01df051-1efc-51e6-9924-e2b0f9614f76/scratchpad'
sys.path.insert(0, SD); sys.path.insert(0, '/home/claude/pead-scanner')
import daily8
R = '/home/claude/pead-scanner'

def windows():
    out = []
    for y in range(2018, 2027):
        for pe, a, b in ((f'{y-1}-12-31', f'{y}-01-10', f'{y}-02-16'), (f'{y}-03-31', f'{y}-04-10', f'{y}-05-31'),
                         (f'{y}-06-30', f'{y}-07-10', f'{y}-08-16'), (f'{y}-09-30', f'{y}-10-10', f'{y}-11-16')):
            if pe == '2020-03-31': b = '2020-07-31'          # COVID extensions (SEBI)
            if pe == '2020-06-30': b = '2020-09-16'
            out.append((pe, a, b))
    return out

def proxy(S, how='vol'):
    ev = {}
    W = windows()
    for sym, (d, a) in S.items():
        if sym.startswith('NIFTY'): continue
        dd = np.array(d); c, v = a[:, 3], a[:, 4]
        for pe, wa, wb in W:
            i0, i1 = np.searchsorted(dd, wa), np.searchsorted(dd, wb, 'right')
            if i0 < 60 or i1 - i0 < 5 or i1 > len(d): continue
            base = np.median(v[i0 - 50:i0])
            if base <= 0: continue
            ratio = v[i0:i1] / base
            if how == 'vol':
                score = ratio
            else:
                ret = np.abs(c[i0:i1] / c[i0 - 1:i1 - 1] - 1)
                score = ratio * (1 + 10 * ret)
            k = int(np.argmax(score))
            if ratio[k] >= 2.0:
                ev[(sym, pe)] = i0 + k
    return ev

def truth(S):
    items = {}
    for fn in ('page.json', 'page-more.json'):
        for it in json.load(open(f'{R}/{fn}')).get('items') or []:
            items.setdefault(it['symbol'], it)
    out = {}
    for sym in S:
        it = items.get(sym)
        if not it or not it.get('eventId'): continue
        isin = it['eventId'].split('|')[0]
        try: e = json.load(open(f'{R}/events/{isin}_2026-09-30.json'))
        except Exception: continue
        rows = (e.get('nseResultListing') or {}).get('rows') or []
        d = S[sym][0]
        by = {}
        for x in rows:
            if x.get('filedAt') and x.get('periodEnd') and not x.get('cumulative'):
                ft = datetime.fromisoformat(x['filedAt'])
                by[x['periodEnd']] = min(by.get(x['periodEnd'], ft), ft)
        for pe, ft in by.items():
            if pe < '2025-03-31': continue
            day = ft.date().isoformat()
            r = next((k for k, x in enumerate(d) if x > day or (x == day and (ft.hour, ft.minute) < (15, 30))), None)
            if r is not None: out[(sym, pe)] = r
    return out

if __name__ == '__main__':
    S, _ = daily8.load()
    T = truth(S); print('true reaction sessions (2025-26):', len(T))
    pickle.dump(T, open(SD + '/s8/truth.pkl', 'wb'))
    for how in ('vol', 'volret'):
        P = proxy(S, how)
        both = [k for k in T if k in P]
        ex = sum(P[k] == T[k] for k in both); near = sum(abs(P[k] - T[k]) <= 1 for k in both)
        miss = sum(1 for k in T if k not in P and k[1] in {w[0] for w in windows()})
        print(f"{how}: proxy events {len(P)}; of {len(T)} true: matched exactly {ex}/{len(both)} ({ex/len(both)*100:.0f}%), within 1 session {near/len(both)*100:.0f}%, no proxy (spike < 2x) {miss}")
        pickle.dump(P, open(SD + f'/s8/proxy_{how}.pkl', 'wb'))
