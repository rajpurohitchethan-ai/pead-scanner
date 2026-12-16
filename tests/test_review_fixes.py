"""2.9.157 (owner, 16 Dec 2026: "Build all 7" + industry movers expand): display only, no rule changed.
Already-held badge, open risk, liquidity / circuit / results tags, freshness line, compact trade cards,
live-price exit marks (3:15-3:30 pm) and industry movers that open to show eligible buys."""
import sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pead_plus as plus  # noqa: E402

JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")
HTML = (ROOT / "index.html").read_text(encoding="utf-8")

SEC = """Symbol,Series,Security Name,Band,Remarks
AAA,EQ,Aaa Ltd,20,
AAA,BE,Aaa Ltd,5,
BBB,BE,Bbb Ltd,5,
CCC,EQ,Ccc Ltd,No Band,
DDD,EQ,Ddd Ltd,10,
EEE,N1,Eee Bond,2,
"""


class Bands(unittest.TestCase):
    def test_parse(self):
        b = plus.parse_price_bands(SEC)
        self.assertEqual(b["AAA"], 20)          # EQ wins over BE
        self.assertEqual(b["BBB"], 5)
        self.assertEqual(b["CCC"], 0)           # no band
        self.assertEqual(b["DDD"], 10)
        self.assertNotIn("EEE", b)              # bonds and other series ignored

    def test_empty(self):
        self.assertEqual(plus.parse_price_bands(""), {})
        self.assertEqual(plus.parse_price_bands(None), {})

    def test_view(self):
        v = plus.bands_view(plus.parse_price_bands(SEC), ["aaa", "CCC", "ZZZ"])
        self.assertEqual(v, {"20": ["AAA"], "0": ["CCC"]})


class Page(unittest.TestCase):
    def test_held_badge(self):
        self.assertIn("Already held: not a new buy", JS)
        self.assertIn("verdictPead(it, true)", JS)
        self.assertIn("held-row", HTML)

    def test_open_risk(self):
        self.assertIn("function openRiskPill", JS)
        self.assertIn("const leftFrac", JS)
        self.assertIn('id="orisk"', HTML)

    def test_facts(self):
        for s in ("function factTags", "Cr/day", "No circuit band", "stockInfo"):
            self.assertIn(s, JS)

    def test_freshness(self):
        self.assertIn("function freshness", JS)
        self.assertNotIn("Files out of sync", JS)

    def test_compact_cards(self):
        self.assertIn('data-act="tog"', JS)
        self.assertIn("tcard:", JS)
        self.assertIn("t-key", HTML)

    def test_live_exit_mark(self):
        self.assertIn("function provTag", JS)
        self.assertIn("not the close", JS)

    def test_movers_expand(self):
        self.assertIn("function moverSets", JS)
        self.assertIn("Meets your buy rules now", JS)
        self.assertIn("mov:", JS)


class Engine(unittest.TestCase):
    def test_payload(self):
        src = (ROOT / "pead_v2.py").read_text(encoding="utf-8")
        self.assertIn('"stockInfo": stock_info', src)
        self.assertIn("def stock_info_view", src)


if __name__ == "__main__":
    unittest.main()
