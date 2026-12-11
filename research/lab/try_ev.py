import json, sys, time, shutil, collections
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_v2 as v, pead_plus as pp
from pathlib import Path
SD = Path(sys.argv[1])
v.DARVAS_PATH = SD / 'darvas_try2.json'; v.EARLY_PATH = SD / 'early_try2.json'
shutil.copy('/home/claude/pead-scanner/master/early_log.json', v.EARLY_PATH)
intel = json.load(open('/home/claude/pead-scanner/intelligence.json'))
items = intel['items']
out = v.darvas_scan(v.EventStore(), items, intel.get('sectorHeat') or [])
ev = out.get('evidence') or {}
print('evidence for', len(ev), 'stocks; board d2', len(out['buyBoard']['d2']), 'evBase', len(out['buyBoard']['evBase']))
print(pp.apply_evidence(items, ev))
c = collections.Counter(e['score'] for e in ev.values()); print(sorted(c.items()))
for s in ('MSUMI', 'BALKRISIND', 'CUPID', 'METROPOLIS', 'SIMPLEXINF', 'POWERINDIA', 'LAURUSLABS', 'ORCHPHARMA'):
    it = next((i for i in items if i['symbol'] == s), None)
    if not it: continue
    e = it['plus'].get('evidence'); g = it['plus'].get('grade') or {}
    print(s, g.get('tier'), g.get('evidenceCap'), e and e['score'], [x['text'] for x in (e or {}).get('checks', [])], (it['plus'].get('plan') or {}).get('evidenceBlock'))
tiers = collections.Counter(((i.get('plus') or {}).get('grade') or {}).get('tier') for i in items if ((i.get('plus') or {}).get('liquidity') or {}).get('pass') and (i.get('plus') or {}).get('evidence'))
print('tiers after cap', tiers)
