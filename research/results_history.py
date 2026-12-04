"""Research only (not used by the scanner): BSE "Result" announcements since Dec 2017 for the stocks in
research/results_universe.json ({symbol: BSE code}), for the 8-year PEAD backtest (true result days instead of a
volume guess). The first run's 3-year per-stock ranges came back "400 Bad Request", so this run first probes a
few query shapes and then uses the first that works: market-wide by week (all companies, filtered to ours), or
per stock by year. Writes OUT/results.json = {symbol: [[broadcast time, headline], ...]} and OUT/probe.json."""
import json, os, sys, time
from datetime import datetime, timedelta
from bse import BSE

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
os.makedirs(OUT, exist_ok=True)
U = json.load(open(os.path.join(os.path.dirname(__file__), "results_universe.json")))
CODE = {str(c): s for s, c in U.items()}
START, END = datetime(2017, 12, 1), datetime(2025, 7, 31)
GAP = 0.3
client = BSE(OUT)
last = 0.0


def call(**kw):
    global last
    for attempt in range(3):
        wait = GAP - (time.time() - last)
        if wait > 0:
            time.sleep(wait)
        last = time.time()
        try:
            return client.announcements(**kw) or {}
        except Exception as exc:
            if attempt == 2 or "400" in str(exc):
                raise
            time.sleep(3 + 4 * attempt)


def probe(label, **kw):
    try:
        r = call(**kw)
        n = len(r.get("Table") or [])
        tot = (r.get("Table1") or [{}])[0].get("ROWCNT")
        return {"label": label, "ok": True, "rows": n, "total": tot,
                "keys": sorted((r.get("Table") or [{}])[0].keys())[:30] if n else []}
    except Exception as exc:
        return {"label": label, "ok": False, "error": f"{type(exc).__name__}: {str(exc)[:150]}"}


P = [
    probe("market week 2018-05", page_no=1, from_date=datetime(2018, 5, 14), to_date=datetime(2018, 5, 20), category="Result"),
    probe("market day 2018-05-15", page_no=1, from_date=datetime(2018, 5, 15), to_date=datetime(2018, 5, 15), category="Result"),
    probe("market week 2024-05", page_no=1, from_date=datetime(2024, 5, 13), to_date=datetime(2024, 5, 19), category="Result"),
    probe("scrip year 2019", page_no=1, from_date=datetime(2019, 1, 1), to_date=datetime(2019, 12, 31), scripcode="500325", category="Result"),
    probe("scrip quarter 2018", page_no=1, from_date=datetime(2018, 4, 1), to_date=datetime(2018, 6, 30), scripcode="500325", category="Result"),
    probe("scrip year 2024", page_no=1, from_date=datetime(2024, 1, 1), to_date=datetime(2024, 12, 31), scripcode="500325", category="Result"),
    probe("scrip month 2026", page_no=1, from_date=datetime(2026, 10, 1), to_date=datetime(2026, 10, 31), scripcode="500325", category="Result"),
]
for p in P:
    print("probe", json.dumps(p), flush=True)
json.dump(P, open(f"{OUT}/probe.json", "w"), indent=1)
ok = {p["label"]: p["ok"] and p.get("rows") for p in P}

res = {s: [] for s in U}
errs = []
if ok.get("market week 2018-05") or ok.get("market day 2018-05-15"):
    step = 7 if ok.get("market week 2018-05") else 1
    print(f"mode: market-wide, {step}-day windows", flush=True)
    a = START
    k = 0
    while a <= END:
        b = min(END, a + timedelta(days=step - 1))
        page = 1
        while page <= 120:
            try:
                r = call(page_no=page, from_date=a, to_date=b, category="Result")
            except Exception as exc:
                errs.append([a.date().isoformat(), page, f"{type(exc).__name__}: {str(exc)[:100]}"])
                break
            table = r.get("Table") or []
            for t in table:
                sym = CODE.get(str(t.get("SCRIP_CD")))
                if sym:
                    res[sym].append([t.get("NEWS_DT") or t.get("DT_TM"), (t.get("HEADLINE") or t.get("NEWSSUB") or "")[:200]])
            try:
                total = int((r.get("Table1") or [{}])[0].get("ROWCNT"))
            except (TypeError, ValueError):
                total = None
            if not table or total is None or page * len(table) >= total:
                break
            page += 1
        k += 1
        if k % 26 == 0:
            print(f"{a.date()} done; rows kept {sum(len(v) for v in res.values())}; errors {len(errs)}", flush=True)
            json.dump(res, open(f"{OUT}/results.json", "w"))
        a = b + timedelta(days=1)
elif ok.get("scrip year 2019") or ok.get("scrip quarter 2018"):
    months = 12 if ok.get("scrip year 2019") else 3
    print(f"mode: per stock, {months}-month windows", flush=True)
    for n, (sym, code) in enumerate(sorted(U.items()), 1):
        a = START
        while a <= END:
            y, m = a.year + (a.month - 1 + months) // 12, (a.month - 1 + months) % 12 + 1
            b = min(END, datetime(y, m, 1) - timedelta(days=1))
            try:
                r = call(page_no=1, from_date=a, to_date=b, scripcode=code, category="Result")
                for t in r.get("Table") or []:
                    res[sym].append([t.get("NEWS_DT") or t.get("DT_TM"), (t.get("HEADLINE") or t.get("NEWSSUB") or "")[:200]])
            except Exception as exc:
                errs.append([sym, a.date().isoformat(), f"{type(exc).__name__}: {str(exc)[:100]}"])
            a = b + timedelta(days=1)
        if n % 50 == 0:
            print(f"{n}/{len(U)} done; errors {len(errs)}", flush=True)
            json.dump(res, open(f"{OUT}/results.json", "w"))
else:
    print("no query shape worked; see probe.json", flush=True)
res = {s: sorted({tuple(x) for x in v if x[0]}) for s, v in res.items()}
json.dump(res, open(f"{OUT}/results.json", "w"))
json.dump(errs, open(f"{OUT}/errors.json", "w"))
print("stocks with rows", sum(1 for v in res.values() if v), "rows", sum(len(v) for v in res.values()), "errors", len(errs), errs[:5], flush=True)
try:
    client.exit()
except Exception:
    pass
