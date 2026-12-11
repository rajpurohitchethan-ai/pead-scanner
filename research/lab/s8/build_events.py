"""True 8-year result reaction sessions: BSE 'Result' announcements (research-results branch) up to mid-2025,
then the stored NSE listing (truth.pkl) for 2025-26. Period = the quarter the filing date belongs to (results come
within 45 / 60 days); reaction session = the filing day if before 15:30, else the next session."""
import json, pickle, sys
from collections import defaultdict
from datetime import datetime, date
import numpy as np
sys.path.insert(0, '..')
import lab8

SD = lab8.SD
L = lab8.build(); F = L['F']


def period_of(d):
    y, m = d.year, d.month
    if m <= 3: return f'{y - 1}-12-31'
    if m <= 6: return f'{y}-03-31'
    if m <= 9: return f'{y}-06-30'
    return f'{y}-09-30'


def parse_ts(s):
    s = str(s).replace('Z', '')
    for fmt in ('%Y-%m-%dT%H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S', '%d/%m/%Y %H:%M:%S', '%Y-%m-%d %H:%M:%S', '%d %b %Y %H:%M:%S'):
        try: return datetime.strptime(s[:26], fmt)
        except ValueError: pass
    try: return datetime.fromisoformat(s[:19])
    except ValueError: return None


SKIP = ('board meeting', 'intimation', 'trading window', 'newspaper', 'audio', 'transcript', 'investor', 'presentation',
        'analyst', 'earnings call', 'conference call', 'press release', 'clarification', 'delay', 'typographical', 'revised', 'corrigendum')


def bse_events(path):
    res = json.load(open(path))
    ev, first = {}, {}
    for sym, rows in res.items():
        f = F.get(sym)
        if f is None: continue
        d = f['d']
        by = {}
        for ts, head in rows:
            t = parse_ts(ts)
            if t is None: continue
            h = (head or '').lower()
            if any(k in h for k in SKIP[-4:]): continue
            if any(k in h for k in SKIP) and 'result' not in h: continue
            pe = period_of(t.date())
            if pe not in by or t < by[pe][0]: by[pe] = (t, head)
        for pe, (t, head) in by.items():
            day = t.date().isoformat()
            r = next((k for k, x in enumerate(d) if x > day or (x == day and (t.hour, t.minute) < (15, 30))), None)
            if r is not None:
                ev[(sym, pe)] = r; first[(sym, pe)] = (t.isoformat(), head)
    return ev, first


if __name__ == '__main__':
    B, first = bse_events(SD + '/s8/results/results.json')
    T = pickle.load(open(SD + '/s8/truth.pkl', 'rb'))
    both = [k for k in T if k in B]
    ex = sum(B[k] == T[k] for k in both); near = sum(abs(B[k] - T[k]) <= 1 for k in both)
    print(f"BSE events {len(B)}; overlap with the NSE listing {len(both)}: same session {ex} ({ex / max(1, len(both)) * 100:.0f}%), within 1 {near / max(1, len(both)) * 100:.0f}%")
    bad = [(k, F[k[0]]['d'][B[k]], F[k[0]]['d'][T[k]], first[k]) for k in both if abs(B[k] - T[k]) > 1][:10]
    for x in bad: print('  differs', x)
    ALL = {k: v for k, v in B.items() if k[1] < '2025-03-31'}
    ALL.update({k: v for k, v in T.items() if k[1] >= '2025-03-31'})
    by = defaultdict(int)
    for (s, pe) in ALL: by[pe[:4]] += 1
    print('events by year of period:', sorted(by.items()))
    pickle.dump(ALL, open(SD + '/s8/events_true.pkl', 'wb'))
