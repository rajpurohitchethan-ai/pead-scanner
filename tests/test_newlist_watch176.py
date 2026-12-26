"""2.9.176 (owner, 26 Dec 2026): the "crossed the box, closed back below" group can be bought from. Not a buy rule: no alert."""
import json
import shutil
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
import live_prices as lp      # noqa: E402
import pead_plus as pp        # noqa: E402
from test_newlist import RowTests, listing      # noqa: E402

JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")


def fallen(extra=()):
    """A listing that crossed its box high (100) to 105 and closed at 99, then any extra sessions (o, h, l, c)."""
    o, h, l, c, v = listing()
    for a in ((99.0, 105.0, 97.0, 99.0), *extra):
        for x, y in zip((o, h, l, c), a):
            x.append(y)
        v.append(5e6)
    r = pp.newlist_row("NEWCO", RowTests().dates(len(c)), o, h, l, c, v, True)
    r["chart"] = {"h": h, "c": c}
    return r


class WatchTests(unittest.TestCase):
    def test_on_the_watch_with_that_days_high(self):
        r = fallen()
        self.assertEqual(pp.newlist_fell(r), {"high": 105.0, "boxHigh": 100.0})
        self.assertNotIn("was", r)

    def test_next_session_not_crossed_crossed_and_gap(self):
        w = fallen([(99.0, 103.0, 98.0, 102.0)])
        self.assertEqual((w["was"]["crossed"], w["was"]["level"], w["was"]["buy"]), (False, 105.0, None))
        self.assertEqual((w["status"], w["buy"]), ("waiting", 105.0))          # it moves to the normal buy orders
        self.assertIsNone(pp.newlist_fell(w))                                  # watched for one session only
        x = fallen([(101.0, 109.0, 100.0, 108.0)])["was"]
        self.assertEqual((x["crossed"], x["gap"], x["buy"], x["close"]), (True, False, 105.0, 108.0))
        g = fallen([(109.0, 112.0, 107.0, 111.0)])["was"]
        self.assertTrue(g["crossed"] and g["gap"])

    def step(self, quote, store):
        page = {"newListings": {"asOf": "2026-12-24", "rows": [fallen()]}}
        now = datetime(2026, 12, 28, 10, 5, tzinfo=ZoneInfo("Asia/Kolkata"))
        with mock.patch.dict(lp._PAGE, page, clear=True), mock.patch.object(lp, "_NEWLIST", store), \
                mock.patch.object(lp.p, "upstox_ohlc", return_value={"NEWCO": quote}), mock.patch.object(lp.p, "trading_sessions_between", return_value=1):
            return lp.newlist_step(now)

    def test_live_mark_without_an_alert(self):
        s = {}
        self.assertEqual(self.step({"open": 99.0, "high": 104.0, "price": 103.0}, s), [])
        self.assertEqual(s["watch"]["NEWCO"], {"level": 105.0, "price": 103.0})
        self.assertEqual(self.step({"open": 99.0, "high": 106.0, "price": 104.0}, s), [])      # crossed, back under: still no alert
        x = s["watch"]["NEWCO"]
        self.assertEqual((x["buy"], x["stop"], x["gap"], x["at"], x["price"]), (105.0, 99.75, False, "10:05", 104.0))
        self.assertEqual(s["hits"], {})                                                        # and not in the rule's own record
        g = {}
        self.step({"open": 109.0, "high": 110.0, "price": 109.5}, g)
        self.assertTrue(g["watch"]["NEWCO"]["gap"])


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ExitTests(unittest.TestCase):
    def run_js(self, trade, closes, e0=None):
        block = JS[JS.index("  function nlPead(t, bars, e0) {"):JS.index("  function nlBars(sym) {")]
        bars = [[f"2026-12-{i + 1:02d}", c] for i, c in enumerate(closes)]
        src = ("const num = v => v === null || v === undefined || isNaN(v) ? null : Number(v);\n" + block
               + f"console.log(JSON.stringify(nlPead({json.dumps(trade)}, {json.dumps(bars)}, {json.dumps(e0)})));")
        return json.loads(subprocess.run(["node", "-e", src], capture_output=True, text=True, check=True).stdout)

    def test_stop_then_cost_and_emas(self):
        t = {"p": 100.0, "st": 95.0, "d": "2026-12-01"}
        o = self.run_js(t, [101.0, 103.0])
        self.assertEqual((o["rest"], o["restName"], o["one"], o["out"]), (95.0, "your stop", False, None))
        self.assertEqual(self.run_js(t, [101.0, 94.0, 120.0])["out"]["d"], "2026-12-02")       # the first close under the stop ends it
        o = self.run_js(t, [101.0, 106.0, 107.0, 102.5])
        self.assertTrue(o["one"])
        self.assertEqual(o["half"]["d"], "2026-12-04")                                         # under the 10 EMA, above the 20 EMA / cost
        self.assertIsNone(o["out"])
        self.assertEqual(self.run_js(t, [101.0, 106.0, 99.0])["out"]["d"], "2026-12-03")

    def test_not_started_yet(self):
        o = self.run_js({"p": 100.0, "st": 95.0, "d": "2026-12-28"}, [101.0, 94.0])
        self.assertEqual((o["n"], o["rest"], o["out"]), (0, 95.0, None))


class PageOnlyTests(unittest.TestCase):
    def test_trades_stay_on_the_device(self):
        self.assertIn("store.set('nlt',", JS)
        self.assertIn("No phone alert is sent for this group.", JS)
        src = (ROOT / "live_prices.py").read_text(encoding="utf-8") + (ROOT / "pead_v2.py").read_text(encoding="utf-8")
        self.assertNotIn("nlt", src.replace("nltk", ""))

    def test_versions_and_html(self):
        self.assertEqual((ROOT / "index.html").read_text(encoding="utf-8"), (ROOT / "intelligence.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
