"""Research only (not used by the scanner): one year of 5-minute candles for the
NSE F&O stocks plus NIFTY 50 / NIFTY BANK, from the Upstox v3 historical candle
API, for the intraday setup study. Writes one gzip CSV per symbol:
    yyyymmddHHMM,open,high,low,close,volume
The token comes from the UPSTOX_TOKEN environment variable and is never printed.
Requests are spaced so the live-price job keeps most of the rate limit."""
import csv, gzip, io, json, os, sys, time
from datetime import date, timedelta
import requests

OUT = sys.argv[1] if len(sys.argv) > 1 else "out"
MODE = sys.argv[2] if len(sys.argv) > 2 else "year"      # "today": today's 5-minute candles so far; "daily": 2018- daily
DAILY = MODE in ("daily", "dailyfix", "dailyall", "dailyidx")                    # "dailyfix": the daily run's empty symbols, keyed by trading symbol
START, END = date(2025, 11, 1), date(2026, 12, 2)
GAP = float(os.getenv("GAP_SEC", "0.3" if MODE == "today" else "1.0" if DAILY else "1.15"))
DAILY_FROM = date(2018, 1, 1)
TOKEN = os.getenv("UPSTOX_TOKEN", "")
H = {"Accept": "application/json"}
if TOKEN:
    H["Authorization"] = "Bearer " + TOKEN
os.makedirs(OUT, exist_ok=True)

raw = requests.get("https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz", timeout=120).content
rows = json.loads(gzip.decompress(raw))
under = {}
for r in rows:
    if r.get("segment") == "NSE_FO" and r.get("instrument_type") == "FUT" and r.get("underlying_type") == "EQUITY":
        k, s = r.get("underlying_key"), r.get("underlying_symbol")
        if k and s:
            under[s] = k
eq_names = {r.get("instrument_key"): r.get("name") for r in rows if r.get("segment") == "NSE_EQ"}
keys = dict(sorted(under.items()))
keys["NIFTY50"] = "NSE_INDEX|Nifty 50"
keys["NIFTYBANK"] = "NSE_INDEX|Nifty Bank"
if MODE == "daily":                     # Rs 1,000 Cr+ stocks from the scanner's page (research/daily_universe.json)
    keys = json.load(open(os.path.join(os.path.dirname(__file__), "daily_universe.json")))
if MODE == "dailyfix":
    # 4 Dec: 290 symbols came back empty because the page's ISIN is the pre-split one (HDFCBANK INE040A01018,
    # trading under INE040A01034): look the current NSE_EQ key up by trading symbol instead.
    by_sym = {}
    for r in rows:
        if r.get("segment") == "NSE_EQ" and r.get("trading_symbol"):
            if r.get("instrument_type") == "EQ" or r["trading_symbol"] not in by_sym:
                by_sym[r["trading_symbol"]] = r.get("instrument_key")
    miss = json.load(open(os.path.join(os.path.dirname(__file__), "daily_missing.json")))
    keys = {s: by_sym[s] for s in miss if by_sym.get(s)}
    print("not in the instrument list:", [s for s in miss if not by_sym.get(s)], flush=True)
if MODE == "dailyidx":
    # 25 Dec: NSE index daily history (NIFTY IPO for the new-listing filter test, plus NIFTY 500 / SMALLCAP for comparison). Research only.
    want = ("ipo", "nifty 500", "smallcap 250", "midcap 150")
    keys = {}
    for r in rows:
        nm = f"{r.get('trading_symbol') or ''} {r.get('name') or ''}".lower()
        if r.get("segment") == "NSE_INDEX" and any(w in nm for w in want) and r.get("instrument_key"):
            keys[(r.get("trading_symbol") or r.get("name")).replace(" ", "_").replace("/", "_")] = r["instrument_key"]
    print("index keys:", keys)
if MODE == "dailyall":
    # 25 Dec: every NSE mainboard stock (series EQ / BE) NOT in the first daily run, so the IPO study also has the
    # listings that later fell below Rs 1,000 Cr (survivor bias check). Research only.
    have = set(json.load(open(os.path.join(os.path.dirname(__file__), "daily_universe.json"))))
    have |= set(json.load(open(os.path.join(os.path.dirname(__file__), "daily_missing.json"))))
    keys = {}
    for r in rows:
        if r.get("segment") == "NSE_EQ" and r.get("instrument_type") in ("EQ", "BE") and r.get("trading_symbol"):
            s_ = r["trading_symbol"]
            if s_ not in have and s_ not in keys:
                keys[s_] = r.get("instrument_key")
    keys = dict(sorted(keys.items()))
print(f"F&O stocks {len(under)}; fetching {len(keys)} symbols, {START} to {END}", flush=True)
json.dump({s: {"key": k, "name": eq_names.get(k)} for s, k in keys.items()}, open(f"{OUT}/universe.json", "w"), indent=0)

months = []
a = START if MODE != "today" else END + timedelta(days=99999)
while a <= END:
    b = min(END, (date(a.year + (a.month == 12), a.month % 12 + 1, 1) - timedelta(days=1)))
    months.append((a, b))
    a = b + timedelta(days=1)

last = 0.0
def get(url):
    global last
    for attempt in range(6):
        wait = GAP - (time.time() - last)
        if wait > 0:
            time.sleep(wait)
        last = time.time()
        try:
            r = requests.get(url, headers=H, timeout=30)
        except Exception as e:
            print("  net error", type(e).__name__, flush=True); time.sleep(5); continue
        if r.status_code == 429:
            print("  429, backing off", flush=True); time.sleep(65); continue
        if r.status_code >= 500:
            time.sleep(5); continue
        return r
    return None

bad = []
for n, (sym, key) in enumerate(keys.items(), 1):
    candles = {}
    errs = 0
    ranges = ([("today", "today")] if MODE == "today" else [(DAILY_FROM, END)] if DAILY else months)
    for a, b in ranges:
        q = requests.utils.quote(key, safe='')
        url = (f"https://api.upstox.com/v3/historical-candle/intraday/{q}/minutes/5" if MODE == "today"
               else f"https://api.upstox.com/v3/historical-candle/{q}/days/1/{b}/{a}" if DAILY
               else f"https://api.upstox.com/v3/historical-candle/{q}/minutes/5/{b}/{a}")
        r = get(url)
        if DAILY and r is not None and r.status_code == 400:      # range too long for one call: 2-year pieces
            print(f"  {sym}: HTTP 400 {r.text[:120]}", flush=True)
            for y in range(DAILY_FROM.year, END.year + 1, 2):
                a2, b2 = date(y, 1, 1), min(END, date(y + 1, 12, 31))
                r2 = get(f"https://api.upstox.com/v3/historical-candle/{q}/days/1/{b2}/{a2}")
                for c in ((r2.json().get("data") or {}).get("candles") or []) if r2 is not None and r2.status_code == 200 else []:
                    candles[c[0][:10].replace("-", "")] = c[1:6]
            continue
        if r is None or r.status_code != 200:
            errs += 1
            if r is not None and errs == 1:
                print(f"  {sym} {a}: HTTP {r.status_code} {r.text[:160]}", flush=True)
            continue
        for c in (r.json().get("data") or {}).get("candles") or []:
            ts = c[0][:10].replace("-", "") if DAILY else c[0][:16].replace("-", "").replace("T", "").replace(":", "")
            candles[ts] = c[1:6]
    if not candles:
        bad.append(sym)
        continue
    buf = io.StringIO()
    w = csv.writer(buf)
    for ts in sorted(candles):
        o, h, l, cl, v = candles[ts]
        w.writerow([ts, o, h, l, cl, int(v or 0)])
    with gzip.open(f"{OUT}/{sym}.csv.gz", "wt") as f:
        f.write(buf.getvalue())
    if n % 10 == 0 or n == len(keys):
        print(f"{n}/{len(keys)} done ({sym}: {len(candles)} bars, month errors {errs})", flush=True)
print("no data:", bad, flush=True)
