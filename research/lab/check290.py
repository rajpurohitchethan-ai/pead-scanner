import json, sys
from collections import Counter
p = json.load(open(sys.argv[1]))
print("version", p.get("version"), p.get("generatedAt"))
plus = p.get("plus") or {}
dv = plus.get("darvas") or p.get("darvas") or {}
bt = dv.get("backtest") or {}
print("darvas rev", dv.get("rev"), "rules", dv.get("rules"), "bt", bt.get("trades"), bt.get("winRate"), bt.get("avgR"),
      "old", (dv.get("oldRule") or {}).get("avgR"), "market", (dv.get("market") or {}).get("ok"))
rows = dv.get("rows") or []
print("rows", len(rows), "watch", sum(1 for r in rows if r.get("watch")), "formed", [r.get("symbol") for r in rows if r.get("formedToday")],
      "noEntry", sum(1 for r in rows if r.get("noEntry")))
edge = plus.get("edge")
print("plus.edge type", type(edge).__name__, (len(edge) if hasattr(edge, "__len__") else edge))
items = p.get("items") or plus.get("items") or []
sc = Counter()
for it in items:
    e = it.get("edge") or (it.get("plus") or {}).get("edge")
    sc[(e or {}).get("score") if isinstance(e, dict) else e] += 1
print("item edge scores", dict(sc))
if isinstance(edge, dict):
    vals = list(edge.values())[:3]
    print("edge sample", json.dumps(vals)[:600])
log = plus.get("tradeLog") or []
print("tradeLog edge", Counter(t.get("edge") for t in log))
bt2 = plus.get("backtest") or p.get("backtest") or {}
def walk(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items(): walk(v, path + "." + k)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            if isinstance(v, dict) and any("Edge score" in str(x) for x in v.values()):
                print("row", path, json.dumps(v)[:300])
            else:
                walk(v, path + f"[{i}]")
walk(p)
print("system", plus.get("system") or p.get("system"))
