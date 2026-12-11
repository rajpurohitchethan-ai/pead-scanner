"""Owner, 7 Dec: does a tight base before the result help the waiting PEAD entries in one account (live rules)?"""
import pickle
from port10f import *
V = {(x['sym'], x['t']): x['ft'] for x in pickle.load(open('vcp_rows.pkl', 'rb'))}
NOCUR = D2 + PEG + DV4 + DVP
pos = lambda xs, m=0: [x for x in xs if x['kind'] not in ('CUR', 'D2', 'D0', 'PEG') or x['score'] >= m]
curr = {(r['sym'], r['t']): r['r'] for r in P8 if r['kind'] == 'CUR'}
C2 = [dict(x, score=-9, hands=hands(x['sym'], curr[(x['sym'], x['t'])], x['t'])[0]) for x in CUR if x['score'] >= 2]
W = [x for x in C2 if x['hands'] != 'WEAK']
ft = lambda x: V.get((x['sym'], x['t'])) or {}
kw = dict(K='reg', prio='score', swap=(10, 0.5), seeds=10)
run('Live rules now', pos(NOCUR) + W, **kw)
run('+ waiting entries only after a quiet run-up (ATR5/ATR20 <= 1.02)', pos(NOCUR) + [x for x in W if ft(x).get('pre_atrc', 9) <= 1.02], **kw)
run('+ waiting entries only with 3 shrinking ranges before the result', pos(NOCUR) + [x for x in W if ft(x).get('pre_vcp')], **kw)
run('+ waiting entries only with a quiet base (volume < 0.75x)', pos(NOCUR) + [x for x in W if ft(x).get('post_vdry', 9) < 0.75 or 'post_vdry' not in ft(x)], **kw)
run('without any waiting PEAD entry', pos(NOCUR), **kw)
