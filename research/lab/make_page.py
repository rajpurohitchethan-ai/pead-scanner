import json, sys, shutil
sys.path.insert(0, '/home/claude/pead-scanner')
import pead_v2 as v, pead_plus as pp
from pathlib import Path
SD = Path(sys.argv[1])
v.DARVAS_PATH = SD / 'darvas_try3.json'; v.EARLY_PATH = SD / 'early_try3.json'; v.BOARD_LOG_PATH = SD / 'board_log_try.json'
shutil.copy('/home/claude/pead-scanner/master/early_log.json', v.EARLY_PATH)
pg = json.load(open('/home/claude/pead-scanner/page.json'))
intel = json.load(open('/home/claude/pead-scanner/intelligence.json'))
items = intel['items']
out = v.darvas_scan(v.EventStore(), items, intel.get('sectorHeat') or [])
print(pp.apply_evidence(items, out.get('evidence') or {}))
pp.regime_size(items, out.get('gauge'))
closed = v.closed_positions()
evr = pp.add_rule_exits(closed, items)
print('exits vs rule', evr)
by = {i['eventId']: i for i in items}
for it in pg['items']:
    src = by.get(it['eventId'])
    if src:
        for k in ('evidence', 'grade', 'plan'):
            if k in (src.get('plus') or {}): it.setdefault('plus', {})[k] = src['plus'][k]
pg['closedPositions'] = closed; pg['exitsVsRule'] = evr
pg['boardLog'] = out.get('boardLog') or pp.board_log_view({"rows": []})
pg['buyBoard'] = out.get('buyBoard'); pg['market'] = out.get('gauge')
json.dump(pg, open(SD / 'site' / 'page.json', 'w'))
