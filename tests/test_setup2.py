"""2.9.168: Setup 2 (trend leaders list), display only."""
import json
import math
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import live_prices as lp      # noqa: E402
import pead_plus as pp        # noqa: E402
import pead_v2 as v2          # noqa: E402

JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")
HTML = (ROOT / "index.html").read_text(encoding="utf-8")
N = 330


def sessions(n, end=date(2026, 12, 23)):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


DATES = sessions(N)
INDEX = {d: 20000 * (1 + 0.0002 * i) for i, d in enumerate(DATES)}


def bars(k, n=N, dates=DATES):
    """A deterministic stock: drift and wave differ by k; about a third trend up."""
    c = [100 * math.exp((k % 9 - 3) * 0.0006 * i + 0.05 * math.sin(i / (6 + k % 7) + k)) for i in range(n)]
    o = [x * 0.998 for x in c]
    h = [x * (1.012 + 0.004 * math.sin(i + k)) for i, x in enumerate(c)]
    lo = [x * (0.985 - 0.004 * math.cos(i + k)) for i, x in enumerate(c)]
    return dates[-n:], *([round(x, 2) for x in col] for col in (o, h, lo, c)), [2e6] * n


def market(upto=N, n_stocks=620):
    """Series of every stock cut at session `upto`, as the scan builds them."""
    out = {}
    for k in range(n_stocks):
        b = tuple(col[:upto] for col in bars(k))
        x = pp.setup2_series(*b, INDEX)
        out[f"S{k}"] = {**x, "ext": pp.setup2_extremes(b[0], b[4], "2026-12-01")}
    return out


INFO = {f"S{k}": {"name": f"Stock {k}", "industry": f"I{k % 10}", "sector": f"Sec{k % 4}"} for k in range(620)}
IND = {f"I{i}": 100.0 * i / 9 for i in range(10)}


class SeriesTests(unittest.TestCase):
    def test_no_look_ahead(self):
        full = pp.setup2_series(*bars(5), INDEX)
        cut = pp.setup2_series(*(c[:N - 20] for c in bars(5)), INDEX)
        a = {d: (full["aligned"][i], full["stage"][i], full["rsm"][i], full["atr"][i]) for i, d in enumerate(full["dates"])}
        for i, d in enumerate(cut["dates"]):
            if d in a:
                self.assertEqual(a[d], (cut["aligned"][i], cut["stage"][i], cut["rsm"][i], cut["atr"][i]))

    def test_short_or_broken_history_is_left_out(self):
        self.assertIsNone(pp.setup2_series(*(c[:40] for c in bars(1)), INDEX))
        b = [list(c) for c in bars(1)]
        b[3][10] = None
        self.assertIsNone(pp.setup2_series(*b, INDEX))

    def test_weekly_higher_high_and_low(self):
        d, o, h, lo, c, v = (list(x) for x in bars(8))
        wk = [i for i, x in enumerate(d) if date.fromisoformat(x).isocalendar()[:2] == date.fromisoformat(d[-1]).isocalendar()[:2]]
        pv = [i for i, x in enumerate(d[:wk[0]]) if i >= wk[0] - 5]
        for i in wk:
            lo[i] = min(lo[j] for j in pv) * 0.99          # this week undercuts last week
        self.assertFalse(pp.setup2_series(d, o, h, lo, c, v, INDEX)["parts"][-1][6])

    def test_atr_is_the_tested_ema_of_true_range(self):
        x = pp.setup2_series(*bars(3), INDEX)
        d, o, h, lo, c, v = bars(3)
        a = h[0] - lo[0]
        for i in range(1, N):
            a += 2 / 15 * (max(h[i], c[i - 1]) - min(lo[i], c[i - 1]) - a)
        self.assertAlmostEqual(x["atr"][-1], a, places=9)


class RuleTests(unittest.TestCase):
    def test_stop(self):
        self.assertEqual(pp.setup2_stop(100, [99, 98, 99.5])["stop"], 97)            # closer than 3%: moved to 3%
        self.assertEqual(pp.setup2_stop(100, [95, 98, 99.5]), {"stop": 95, "low5": 95, "riskPct": 5, "r": 5, "under": False})

    def test_circuit(self):
        self.assertTrue(pp.setup2_circuit(105, 105, 100))
        self.assertTrue(pp.setup2_circuit(110, 110, 100))
        self.assertTrue(pp.setup2_circuit(120, 120, 100))
        self.assertFalse(pp.setup2_circuit(105, 106, 100))     # closed off its high
        self.assertFalse(pp.setup2_circuit(107, 107, 100))     # not a band

    def test_leader_needs_all_three_parts(self):
        self.assertTrue(pp.setup2_leader(85, 90, 60))
        for bad in ((80, 90, 60), (85, 80, 60), (85, 90, 95), (85, None, 60)):
            self.assertFalse(pp.setup2_leader(*bad))

    def fake(self, on):
        m = len(on)
        return {"start": 260, "dates": DATES[-m:], "c": [100.0] * m, "h": [101.0] * m, "l": [96.0] * m, "to20": [9.0] * m,
                "aligned": on, "stage": [7] * m, "rk": [50.0] * 5 + [90.0] * (m - 5)}

    def test_joined_and_repeat_signal(self):
        x = self.fake([False] * 30 + [True] * 2 + [False] * 4 + [True])
        x["rk"] = [90.0 + i * 0.01 for i in range(37)]
        h = pp.setup2_history(x)
        self.assertEqual((h["on"], h["days"], h["joined"], h["lastBuy"]), (True, 1, DATES[-1], 6))
        self.assertEqual(pp.setup2_history(x, 36), {"on": False})
        self.assertEqual(pp.setup2_history(x, 32)["days"], 2)

    def test_extremes_give_highest_and_lowest_close_since(self):
        d, c = DATES[-6:], [10.0, 14.0, 12.0, 13.0, 9.0, 11.0]
        e = pp.setup2_extremes(d, c, d[0])
        for k in range(6):
            self.assertEqual(next(x for x in e["hi"] if x[0] >= d[k])[1], max(c[k:]))
            self.assertEqual(next(x for x in e["lo"] if x[0] >= d[k])[1], min(c[k:]))
        self.assertEqual(pp.setup2_extremes(d, c, d[4])["hi"][0][0], d[5])


class ViewAndLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.before = pp.setup2_view(market(N - 1), INFO, IND, DATES[-2], False)
        cls.after = pp.setup2_view(market(N), INFO, IND, DATES[-1], False)
        cls.px, cls.q = {}, {}
        for k in range(620):
            d, o, h, lo, c, v = bars(k)
            cls.px[f"S{k}"] = c[-1]
            cls.q[f"S{k}"] = {"price": c[-1], "high": h[-1], "low": lo[-1], "prevClose": c[-2]}

    def test_rows_hold_every_check_value(self):
        self.assertTrue(self.after["rows"])
        for r in self.after["rows"]:
            for k in ("industry", "indRank", "indOk", "to20", "prevClose", "circuit", "lows", "stop", "riskPct", "joined", "days", "atr"):
                self.assertIn(k, r)
            self.assertEqual(r["indOk"], r["indRank"] <= self.after["indMax"])
            self.assertEqual(len(r["lows"]), 5)
        json.dumps(self.after)

    def test_todays_prices_give_the_same_list_as_the_close(self):
        got = pp.setup2_live(json.loads(json.dumps(self.before)), self.px, self.q, INDEX[DATES[-1]], DATES[-1])
        key = lambda rows: {r["symbol"]: (r["days"], r["joined"], r["lastBuy"], r["stop"], r["riskPct"], r["circuit"], r["lows"]) for r in rows}
        self.assertEqual(key(got["rows"]), key(self.after["rows"]))
        self.assertEqual(got["ranked"], 620)

    def test_live_refuses_bad_input(self):
        b, t = self.before, DATES[-1]
        self.assertIsNone(pp.setup2_live(b, self.px, self.q, None, t))                         # no index level
        self.assertIsNone(pp.setup2_live(b, self.px, self.q, 20000.0, DATES[-2]))               # same session as the list
        self.assertIsNone(pp.setup2_live(b, dict(list(self.px.items())[:400]), self.q, 20000.0, t))
        split = {s: {**q, "prevClose": q["prevClose"] / 2} for s, q in self.q.items()}
        self.assertEqual(pp.setup2_live(b, self.px, split, INDEX[t], t)["rows"], [])

    def test_live_step_writes_only_its_own_block(self):
        now = datetime(2026, 12, 23, 15, 13, tzinfo=lp.IST)
        prices = {s: {"price": p, "prevClose": self.q[s]["prevClose"], "volume": 1} for s, p in self.px.items()}
        ohlc = {**{s: {k: q[k] for k in ("price", "high", "low")} for s, q in self.q.items()}, v2.UPSTOX_NIFTY500_KEY: {"price": INDEX[DATES[-1]]}}
        with mock.patch.dict(lp._PAGE, {"setup2": self.before}, clear=True), mock.patch.dict(lp._SETUP2, {}, clear=True), \
                mock.patch.object(v2, "upstox_ohlc", return_value=ohlc) as call, mock.patch.object(v2, "trading_sessions_between", return_value=1):
            n = lp.setup2_step(now, {s: "" for s in prices}, prices)
            self.assertEqual(n, len(self.after["rows"]))
            self.assertLessEqual(len(call.call_args[0][0]), len(self.before["live"]["cand"]))
            snap = lp.snapshot({s: "" for s in prices}, prices, now)
            self.assertEqual((snap["setup2"]["date"], snap["setup2"]["at"]), ("2026-12-23", "15:13"))
            self.assertNotIn("setup2", lp.snapshot({}, {}, now + timedelta(days=1)))
        with mock.patch.dict(lp._PAGE, {"setup2": self.before}, clear=True), mock.patch.object(v2, "trading_sessions_between", return_value=2), \
                mock.patch.object(v2, "upstox_ohlc") as call:
            self.assertIsNone(lp.setup2_step(now, {}, {}))                                       # a list two sessions old is not moved on
            call.assert_not_called()


class WiringTests(unittest.TestCase):
    def test_no_rule_reads_it(self):
        """Information only: nothing outside its own block uses the list, and no alert is built from it."""
        live = (ROOT / "live_prices.py").read_text(encoding="utf-8")
        body = live[live.index("def main()"):]
        self.assertGreater(body.index("setup2_step("), body.index("send_alerts(alerts_for("))    # after the alerts of the round
        step = live[live.index("def setup2_step"):live.index("def git(")]
        self.assertNotIn("send_alerts", step)
        page = JS[JS.index("2.9.168 Setup 2 (owner"):JS.index("const RS_NOTE = '")]
        self.assertNotIn("fetch(", page)
        rest = JS.replace(page, "")
        for name in ("s2Levels", "s2Checks", "s2Exit", "s2Today"):
            self.assertNotIn(name, rest)

    def test_cached_block_stays_out_of_the_darvas_copy(self):
        src = (ROOT / "pead_v2.py").read_text(encoding="utf-8")
        self.assertIn('"boardLog", "setup2")} if isinstance(darvas, dict)', src)

    def test_checks_added_each_run(self):
        b = {"rows": [{"symbol": "AAA"}], "live": {"cand": [{"symbol": "BBB"}]}}
        with mock.patch.object(v2, "price_bands_map", return_value={"AAA": 5}), mock.patch.object(v2, "surveillance_for", side_effect=lambda s: {"tags": ["x"]} if s == "BBB" else None), \
                mock.patch.object(v2, "next_results_for", return_value={"AAA": {"date": "2026-12-30"}}):
            v2.setup2_checks(None, b, date(2026, 12, 25))
        self.assertEqual((b["rows"][0]["band"], b["rows"][0]["nextResult"]["date"], b["live"]["cand"][0]["surveillance"]["tags"]), (5, "2026-12-30", ["x"]))
        self.assertIsNone(v2.setup2_checks(None, None, date(2026, 12, 25)))

    def test_page_texts(self):
        self.assertIn("['setup2', 'Setup 2']", JS)
        self.assertIn("setup2: viewSetup2", JS)
        self.assertIn("For information only.", JS)
        self.assertIn("saved on this phone only", JS)
        self.assertIn(".s2-ck", HTML)


if __name__ == "__main__":
    unittest.main()
