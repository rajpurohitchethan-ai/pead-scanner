"""2.9.163 (owner, 19 Dec 2026: "go through my webpage, make it best ui, check corrections"): display only, no
trading rule changed. Rule-failing signals off the buy list, "closed below" after the close, a +2R limit level
that traded intraday, open risk net of the buy prices, matching % to the stop, cards in action order."""
import sys, unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pead_v2 as v2  # noqa: E402

JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")
HTML = (ROOT / "index.html").read_text(encoding="utf-8")


def _days(rows):
    return [{"date": date.fromisoformat(d), "nse": {"XYZ": r}} for d, r in rows]


class SessionMarksTests(unittest.TestCase):
    DAYS = _days([("2026-12-14", [100, 101, 98, 100, 99, 1]),
                  ("2026-12-17", [104, 111, 103, 108, 104, 1]),
                  ("2026-12-18", [108, 112.5, 106, 109, 108, 1])])

    def test_darvas_half_touched_intraday(self):
        pos = {"symbol": "XYZ", "entryDate": "2026-12-14"}
        view = {"strategy": "DARVAS", "halfTarget": 111.5}
        out = v2.position_session_marks(pos, view, self.DAYS)
        self.assertEqual(out["lastBar"], {"date": "2026-12-18", "high": 112.5, "low": 106})
        self.assertEqual(out["halfTouched"], {"date": "2026-12-18", "high": 112.5, "target": 111.5})

    def test_buy_day_high_does_not_count(self):
        pos = {"symbol": "XYZ", "entryDate": "2026-12-17"}
        out = v2.position_session_marks(pos, {"strategy": "DARVAS", "halfTarget": 110.0}, self.DAYS)
        self.assertEqual(out["halfTouched"]["date"], "2026-12-18")     # 17 Dec (111) is the buy day itself

    def test_no_mark_after_a_part_sell_or_for_pead(self):
        pos = {"symbol": "XYZ", "entryDate": "2026-12-14", "partialExits": [{"date": "2026-12-18", "fraction": 0.5}]}
        self.assertNotIn("halfTouched", v2.position_session_marks(pos, {"strategy": "DARVAS", "halfTarget": 111.5}, self.DAYS))
        self.assertNotIn("halfTouched", v2.position_session_marks({"symbol": "XYZ", "entryDate": "2026-12-14"},
                                                                  {"strategy": "PEAD", "halfTarget": 111.5}, self.DAYS))

    def test_owner_says_not_filled(self):
        pos = {"symbol": "XYZ", "entryDate": "2026-12-14", "halfNotFilled": "2026-12-18"}
        out = v2.position_session_marks(pos, {"strategy": "DARVAS", "halfTarget": 111.5}, self.DAYS)
        self.assertNotIn("halfTouched", out)
        self.assertEqual(out["halfNotFilled"], "2026-12-18")
        pos["halfNotFilled"] = "2026-12-17"                            # a later touch still shows
        self.assertEqual(v2.position_session_marks(pos, {"strategy": "DARVAS", "halfTarget": 111.5}, self.DAYS)["halfTouched"]["date"], "2026-12-18")

    def test_unknown_symbol(self):
        self.assertEqual(v2.position_session_marks({"symbol": "NOPE", "entryDate": "2026-12-14"}, {}, self.DAYS), {})

    def test_wired_into_position_views(self):
        self.assertIn("view.update(position_session_marks(p_, view))", (ROOT / "pead_v2.py").read_text(encoding="utf-8"))


class PageWordingTests(unittest.TestCase):
    def test_rule_failing_signal_is_not_a_buy(self):
        self.assertIn("const open = sortBuys(buys.filter(x => !x.held && !blockers(x).length))", JS)
        self.assertIn("Not a buy: fails your rules", JS)
        self.assertIn("!/^exchange caution/.test(t)", JS)            # a caution (ASM stage 1) stays a buy
        self.assertIn("sv.level === 'BLOCK'", JS)

    def test_closed_below_after_the_close(self):
        self.assertIn("const atClose = p => !p.live || !sessionOpenNow();", JS)
        self.assertIn("': it closed below'", JS)
        self.assertIn("function tradeActionNow(p)", JS)

    def test_half_touched_shown(self):
        self.assertIn("+2R reached: half sold?", JS)
        self.assertIn("!p.halfHit && !p.halfTouched", JS)

    def test_risk_net_and_gap_match(self):
        self.assertIn("o.rEnd += (s - e) / (e - s0) * leftFrac(p)", JS)
        self.assertIn("on your buys", JS)   # 2.9.173: one figure first
        self.assertIn("bpct: below ? (last - below) / last * 100 : null", JS)

    def test_cards_in_action_order_and_labels(self):
        self.assertIn("byUrgency(list).map(p =>", JS)
        self.assertIn("const stale = n.date && !freshNote(n);", JS)
        self.assertIn("if the day's low reaches", JS)   # 2.9.173 shorter wording
        self.assertNotIn("Buy only if the day's low touches", JS)
        self.assertIn("Max per trade <input", HTML)
        self.assertNotIn(">PEAD cap <input", HTML)


if __name__ == "__main__":
    unittest.main()
