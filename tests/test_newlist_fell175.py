"""2.9.175 (owner, 26 Dec 2026): new listings that crossed their box or the previous day's high and closed below. Display only."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")


def pick(rows):
    """Run the page's own helpers on rows; returns the symbols in each group."""
    block = JS[JS.index("  const nlBar = r =>"):JS.index("  // 2.9.176 (owner, 26 Dec: \"make it properly")]
    src = ("const num = v => v === null || v === undefined || isNaN(v) ? null : Number(v);\n" + block
           + "const R = " + json.dumps(rows) + ";\nconsole.log(JSON.stringify([R.filter(nlFell).map(r => r.symbol), R.filter(nlMissHigh).map(r => r.symbol)]));")
    return json.loads(subprocess.run(["node", "-e", src], capture_output=True, text=True, check=True).stdout)


def row(sym, close, high, prev_high, box_high=None, gap=False, status="today", liquid=True):
    r = {"symbol": sym, "close": close, "status": status, "liquid": liquid, "chart": {"h": [prev_high, high], "c": [90, close]}}
    if box_high:
        r["today"] = {"buy": box_high, "stop": box_high * .95, "gap": gap, "openPct": 4.0 if gap else -1.0, "box": {"high": box_high, "low": 90, "days": 4}}
    return r


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Groups(unittest.TestCase):
    def test_groups(self):
        fell, missed = pick([
            row("FELL", 99, 105, 100, 100), row("ATBOX", 100, 105, 100, 100), row("HELD", 104, 105, 100, 100),
            row("THIN", 99, 105, 100, 100, liquid=False), row("GAPNOBOX", 99, 108, 100, 100, gap=True, status="nobox"),
            row("GAPORDER", 99, 108, 100, 100, gap=True, status="waiting"),
            row("PDH", 99, 105, 100, status="nobox"), row("PDHELD", 101, 105, 100, status="nobox"),
            row("NOCROSS", 99, 100, 100, status="waiting"), row("OLD", 99, 105, 100, status="old")])
        self.assertEqual(fell, ["FELL", "ATBOX", "GAPNOBOX"])
        self.assertEqual(missed, ["PDH"])

    def test_row_without_chart_is_left_out(self):
        r = row("X", 99, 105, 100, 100)
        r["chart"] = None
        self.assertEqual(pick([r]), [[], []])


class DisplayOnly(unittest.TestCase):
    def test_levels_and_wording(self):
        block = JS[JS.index("  function nlFellRow(r, day, short) {"):JS.index("  function viewNewlist() {")]
        for x in ("Buy above", "Stop <b", "Shares <b", "Close <b", "Box high", "<summary>More</summary>", "I bought this"):
            self.assertIn(x, block)
        self.assertIn("A separate kind of trade, not one of your buy rules.", JS)

    def test_no_engine_or_alert_reads_it(self):
        for f in ("pead_plus.py", "pead_v2.py", "live_prices.py"):
            self.assertNotIn("nlFell", (ROOT / f).read_text(encoding="utf-8"))
        # orders and their count still come from the waiting rows only
        self.assertIn("okAll = by('waiting').filter(r => r.liquid)", JS)


if __name__ == "__main__":
    unittest.main()
