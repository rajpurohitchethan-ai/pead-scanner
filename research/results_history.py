"""Research only (not used by the scanner): every BSE "Result" announcement since Dec 2017 for the stocks in
research/results_universe.json ({symbol: BSE code}), for the 8-year PEAD backtest (true result days instead of a
volume guess). Writes OUT/results.json = {symbol: [[broadcast time, headline], ...]} and OUT/errors.json."""
import json, os, sys, time
from datetime import datetime
from bse import BSE

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
os.makedirs(OUT, exist_ok=True)
U = json.load(open(os.path.join(os.path.dirname(__file__), "results_universe.json")))
CHUNKS = [(datetime(2017, 12, 1), datetime(2020, 11, 30)), (datetime(2020, 12, 1), datetime(2023, 11, 30)),
          (datetime(2023, 12, 1), datetime(2026, 11, 30))]
GAP = 0.35
res, errs = {}, {}
client = BSE(OUT)
last = 0.0


def call(**kw):
    global last
    for attempt in range(4):
        wait = GAP - (time.time() - last)
        if wait > 0:
            time.sleep(wait)
        last = time.time()
        try:
            return client.announcements(**kw) or {}
        except Exception as exc:
            if attempt == 3:
                raise
            time.sleep(3 + 5 * attempt)


for n, (sym, code) in enumerate(sorted(U.items()), 1):
    rows = []
    try:
        for a, b in CHUNKS:
            page = 1
            while page <= 6:
                r = call(page_no=page, from_date=a, to_date=b, scripcode=code, category="Result")
                table = r.get("Table") or []
                if n == 1 and page == 1 and a == CHUNKS[0][0]:
                    print("sample keys:", sorted(table[0].keys()) if table else "empty", flush=True)
                for t in table:
                    rows.append([t.get("NEWS_DT") or t.get("DT_TM"), (t.get("HEADLINE") or t.get("NEWSSUB") or "")[:200]])
                total = None
                try:
                    total = int((r.get("Table1") or [{}])[0].get("ROWCNT"))
                except (TypeError, ValueError):
                    pass
                if not table or total is None or page * len(table) >= total or len(table) < 20:
                    break
                page += 1
    except Exception as exc:
        errs[sym] = f"{type(exc).__name__}: {str(exc)[:120]}"
    res[sym] = sorted({tuple(x) for x in rows if x[0]})
    if n == 10 and len(errs) == 10:                      # every call failing: stop instead of retrying for hours
        print("first 10 stocks all failed:", list(errs.items())[:3], flush=True)
        break
    if n % 50 == 0 or n == len(U):
        print(f"{n}/{len(U)} done ({sym}: {len(res[sym])} result announcements; errors so far {len(errs)})", flush=True)
        json.dump(res, open(f"{OUT}/results.json", "w"))
json.dump(res, open(f"{OUT}/results.json", "w"))
json.dump(errs, open(f"{OUT}/errors.json", "w"), indent=0)
try:
    client.exit()
except Exception:
    pass
print("errors:", len(errs), list(errs.items())[:5], flush=True)
