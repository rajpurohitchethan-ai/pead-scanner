"""2.9.165 (owner, 21 Dec 2026: "All four", ScreeningMantis ideas): results warning badge, breakout age with a quick
filter, industry rank trail and industry / sector trend age. Display only, no trading rule changed."""
import sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pead_plus as pp  # noqa: E402
import pead_v2 as v2  # noqa: E402

JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")
HTML = (ROOT / "index.html").read_text(encoding="utf-8")


def _it(sym, ind, r63, r126, scores, liquid=True):
    return {"symbol": sym, "industry": ind, "plus": {"liquidity": {"pass": liquid},
            "price": {"ret_63d_pct": r63, "ret_126d_pct": r126, "rs_scores": scores}}}


class RankTrailTests(unittest.TestCase):
    def _items(self):
        # rs_scores: index 0 = today, 1 = 5 sessions ago, 3 = 15 ago, 6 = 30 ago
        a = [_it(f"A{i}", "Alpha", 10, 10, [30, 30, 0, 5, 0, 0, -20]) for i in range(3)]   # heating: last -> first
        b = [_it(f"B{i}", "Beta", 5, 5, [15, 10, 0, 10, 0, 0, 10]) for i in range(3)]
        c = [_it(f"C{i}", "Gamma", 0, 0, [0, 20, 0, 20, 0, 0, 40]) for i in range(3)]       # cooling
        small = [_it("D0", "Delta", 50, 50, [150] * 7)]                                     # 1 member: not ranked
        illiquid = [_it(f"E{i}", "Eps", 50, 50, [150] * 7, liquid=False) for i in range(3)]
        return a + b + c + small + illiquid

    def test_trail_ranks_each_point(self):
        t = pp.industry_rank_trail(self._items(), "2026-12-18")
        self.assertEqual(t["offsets"], [30, 15, 5, 0])
        self.assertEqual(t["n"], [3, 3, 3, 3])
        self.assertEqual(t["ranks"]["Alpha"], [3, 3, 1, 1])
        self.assertEqual(t["ranks"]["Gamma"], [1, 1, 2, 3])
        self.assertNotIn("Delta", t["ranks"])
        self.assertNotIn("Eps", t["ranks"])

    def test_today_matches_industry_ranks(self):
        items = self._items()
        t, pct = pp.industry_rank_trail(items), pp.industry_ranks(items)
        order = [k for k, _ in sorted(pct.items(), key=lambda kv: -kv[1])]
        self.assertEqual([t["ranks"][k][-1] for k in order], list(range(1, len(order) + 1)))

    def test_past_point_needs_most_scores(self):
        items = self._items()
        for it in items[:6]:
            it["plus"]["price"]["rs_scores"] = it["plus"]["price"]["rs_scores"][:2]   # only today and 5 ago
        t = pp.industry_rank_trail(items)
        self.assertIsNone(t["n"][0])
        self.assertIsNone(t["ranks"]["Alpha"][0])
        self.assertEqual(t["ranks"]["Alpha"][2], 1)


def _member(closes):
    return {f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}": c for i, c in enumerate(closes)}


class TrendAgeTests(unittest.TestCase):
    def test_cross_age_counted_from_last_close(self):
        down = [100 - i for i in range(50)]
        up = [down[-1] + 2 * i for i in range(1, 21)]
        g = {"X": [_member(down + up)] * 3}
        t = pp.group_trend(g)["X"]
        self.assertTrue(t["up"])
        self.assertFalse(t["atLeast"])
        self.assertTrue(0 <= t["age"] < 20)
        self.assertEqual(t["n"], 3)
        self.assertEqual(t["asOf"], sorted(_member(down + up))[-1])

    def test_no_cross_is_a_lower_bound(self):
        g = {"Y": [_member([100 + i for i in range(60)])] * 4}
        t = pp.group_trend(g)["Y"]
        self.assertTrue(t["up"])
        self.assertTrue(t["atLeast"])
        self.assertEqual(t["age"], 59 - pp.TREND_WARM)

    def test_falling_and_small_groups(self):
        g = {"Z": [_member([200 - i for i in range(60)])] * 3, "tiny": [_member([100 + i for i in range(60)])] * 2}
        out = pp.group_trend(g)
        self.assertFalse(out["Z"]["up"])
        self.assertNotIn("tiny", out)

    def test_too_short_history(self):
        self.assertEqual(pp.group_trend({"S": [_member([1, 2, 3])] * 3}), {})

    def test_scan_views_never_raise(self):
        out = v2.darvas_group_views([], {"X": [_member([100 + i for i in range(60)])] * 3}, {}, "2026-12-18")
        self.assertIn("industryTrend", out)
        self.assertEqual(out["sectorTrend"], {})
        self.assertEqual(out["industryTrail"]["ranks"], {})


class PageWiringTests(unittest.TestCase):
    def test_results_badge(self):
        self.assertIn("const resBadge = sym =>", JS)
        self.assertIn("d <= 1 ? 'bad' : 'warn'", JS)
        self.assertIn("d > 7) return ''", JS)
        self.assertIn("${ageTag(r)}${rowBadges(r.symbol)}${indTag(r.symbol)}", JS)   # Darvas card top

    def test_breakout_age_and_filter(self):
        self.assertIn("segs('dvage'", JS)
        self.assertIn("const ageLbl = a => a === 0 ? 'T' : 'T-' + a;", JS)
        self.assertIn("cardsA.filter(f)", JS)

    def test_trail_and_trend(self):
        self.assertIn("(S.data.darvas || {}).industryTrail", JS)
        self.assertIn("'sectorTrend' : 'industryTrend'", JS)
        self.assertIn("Rank trail</th>", JS)
        self.assertIn("small.trail", HTML)

    def test_versions_in_step(self):
        self.assertEqual(v2.ENGINE_VERSION, pp.MODULE_VERSION)
        self.assertIn(f"const PAGE_VERSION = '{v2.ENGINE_VERSION}'", JS)
        self.assertEqual(v2.DARVAS_REV, "2.9.168")


if __name__ == "__main__":
    unittest.main()
