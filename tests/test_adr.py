"""2.9.153 (owner, 14 Dec 2026: "Add the display"): average daily range (ADR) on Today and stock cards.
Display only; Today's buys sort by range band (4%+, 3-4%, under 3%, unknown), then RS."""
import sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pead_plus as plus  # noqa: E402


class Adr(unittest.TestCase):
    def test_mean_range(self):
        highs = [110.0] * 10 + [103.0] * 10
        lows = [100.0] * 20
        self.assertAlmostEqual(plus.daily_range_pct(highs, lows), 6.5, places=2)

    def test_uses_last_20(self):
        highs = [200.0] * 5 + [102.0] * 20
        lows = [100.0] * 25
        self.assertAlmostEqual(plus.daily_range_pct(highs, lows), 2.0, places=2)

    def test_short_or_bad_data(self):
        self.assertIsNone(plus.daily_range_pct([101.0] * 19, [100.0] * 19))
        h = [101.0] * 20; l = [100.0] * 20; l[5] = None
        self.assertIsNone(plus.daily_range_pct(h, l))
        h = [101.0] * 20; l = [100.0] * 20; l[3] = 0
        self.assertIsNone(plus.daily_range_pct(h, l))
        h = [101.0] * 20; h[2] = 99.0
        self.assertIsNone(plus.daily_range_pct(h, [100.0] * 20))

    def test_published(self):
        self.assertIn("adr20", plus.PAGE_PRICE_KEEP)


class Page(unittest.TestCase):
    def test_page(self):
        js = (ROOT / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("function adrOf(sym)", js)
        self.assertIn("function adrChip(it)", js)
        self.assertIn("return out.join('') + adrChip(it);", js)
        self.assertIn("return adrChip(it);", js)
        self.assertIn("sort((a, z) => adrBand(z.sym) - adrBand(a.sym) || rsKey(z) - rsKey(a))", js)
        self.assertIn("adrTag(x.sym), x.ev !== null", js)   # 2.9.173: the range chip is behind More
        self.assertIn("Widest daily range first", js)
        self.assertIn("v >= 4 ? 2 : v >= 3 ? 1 : 0", js)


if __name__ == "__main__":
    unittest.main()
