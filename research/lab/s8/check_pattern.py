import sys, pickle, random
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_plus, lab8
L = lab8.build(); F = L['F']
U = [x for x in pickle.load(open('sumit_sig.pkl', 'rb')) if x['rule'] == 'darvas' and x['date'] >= '2025']
random.seed(1); sample = random.sample(U, 150)
ok = miss = 0; bad = []
for x in sample:
    f = F[x['sym']]; t = x['t']
    lst = lambda k: [float(v) for v in f[k][:t + 1]]
    r = pead_plus.pattern_state(list(f['d'][:t + 1]), lst('o'), lst('h'), lst('l'), lst('c'))
    hit = [p for p in r if p['state'] == 'today' and p['pattern'].upper() == x['setup']]
    if hit: ok += 1
    else: miss += 1; bad.append((x['sym'], x['date'], x['setup'], [(p['pattern'], p['state']) for p in r]))
print('matched', ok, 'missed', miss); print(bad[:10])
# how many stocks show anything on the last day
cnt = {}
for s, f in F.items():
    if f['to20'][-1] < 5: continue
    r = pead_plus.pattern_state(list(f['d']), *[[float(v) for v in f[k]] for k in 'ohlc'])
    for p in r: cnt[(p['pattern'], p['state'])] = cnt.get((p['pattern'], p['state']), 0) + 1
print('last day', f['d'][-1], cnt)
