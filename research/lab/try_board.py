import json, sys, time
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_v2 as v, pead_plus as pp
from pathlib import Path
SD = Path(sys.argv[1])
v.DARVAS_PATH = SD / 'darvas_try.json'; v.EARLY_PATH = SD / 'early_try.json'
import shutil; shutil.copy('/home/claude/pead-scanner/master/early_log.json', v.EARLY_PATH)
intel = json.load(open('/home/claude/pead-scanner/intelligence.json'))
items = intel['items']
store = v.EventStore()
t = time.time()
out = v.darvas_scan(store, items, intel.get('sectorHeat') or [])
print('secs', round(time.time() - t))
g = out.get('gauge'); print(json.dumps(g, indent=1))
b = out.get('buyBoard'); print('d2', len(b['d2']), 'dv4', len(b['dv4']), 'vol50', len(b['vol50']))
for r in b['d2'][:10]: print(r)
print(b['dv4'][:2])
