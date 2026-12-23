"""2.9.166 (owner, 22 Dec 2026: "All five", from a reading list): decision journal, discipline score, pause check,
skill or luck panel, worst-case view with an "enough" limit. Display only, no trading rule changed."""
import json, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pead_plus as pp  # noqa: E402

JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")
HTML = (ROOT / "index.html").read_text(encoding="utf-8")


def _pos(sym, e, s, x, timing=None, off=False, **kw):
    p = {"symbol": sym, "entryDate": "2026-11-02", "entryPrice": e, "stop": s, "exitPrice": x, "exitDate": "2026-11-20",
         "status": "CLOSED", "setup": "test"}
    if timing:
        p["entryTiming"] = timing
    if off:
        p["offRule"] = True
    p.update(kw)
    return p


class EntryTimingTests(unittest.TestCase):
    def test_values(self):
        self.assertEqual(pp.entry_timing({"entryTiming": "before-confirmation"}), "EARLY")
        self.assertEqual(pp.entry_timing({"entryTiming": "on-time"}), "ON_TIME")
        self.assertEqual(pp.entry_timing({"entryTiming": "next-open"}), "LATE")
        self.assertEqual(pp.entry_timing({}), "UNKNOWN")


class DisciplineViewTests(unittest.TestCase):
    def setUp(self):
        self.raw = [_pos("AAA", 100, 90, 120, "on-time"),                # +2R, rule, on time
                    _pos("BBB", 100, 90, 95, "before-confirmation"),     # -0.5R, early
                    _pos("CCC", 100, 90, 110, off=True),                 # +1R, off-rule, time unknown
                    _pos("DDD", 100, 90, 90, "on-time", decisionGrade="b", decisionNote="sized too big"),
                    {"symbol": "OPEN1", "entryDate": "2026-12-01", "entryPrice": 50, "stop": 45, "status": "OPEN"}]
        journal = {"mistakes": [{"symbol": "DDD", "entryDate": "2026-11-02", "open": False, "code": "SOLD_EARLY", "label": "Sold early"},
                                {"symbol": "BBB", "entryDate": "2026-11-02", "open": False, "code": "BOUGHT_EARLY", "label": "x"}]}
        self.d = pp.discipline_view(self.raw, journal)
        self.by = {r["symbol"]: r for r in self.d["rows"]}

    def test_only_closed_trades(self):
        self.assertEqual(self.d["trades"], 4)
        self.assertNotIn("OPEN1", self.by)

    def test_grade_apart_from_result(self):
        self.assertEqual(self.by["AAA"]["grade"], "A")
        self.assertEqual(self.by["BBB"]["grade"], "B")          # early buy: one slip (BOUGHT_EARLY not counted twice)
        self.assertEqual(self.by["CCC"]["grade"], "B")          # off-rule; timing unknown is not a slip
        self.assertFalse(self.by["CCC"]["timingKnown"])
        self.assertEqual(self.by["DDD"]["autoGrade"], "B")      # sold early = exit slip
        self.assertEqual(self.by["DDD"]["grade"], "B")
        self.assertEqual(self.by["DDD"]["gradeBy"], "owner")
        self.assertEqual(self.by["DDD"]["gradeNote"], "sized too big")

    def test_split(self):
        s = self.d["split"]
        self.assertEqual((s["rule"]["n"], s["offRule"]["n"]), (3, 1))
        self.assertEqual(s["early"]["n"], 1)
        self.assertEqual(s["early"]["avgR"], -0.5)
        self.assertEqual(s["notEarly"]["n"], 3)
        self.assertEqual(s["notEarly"]["avgR"], 0.67)           # (2 + 1 - 1) / 3
        self.assertEqual((s["onTime"]["n"], s["unknown"]["n"]), (2, 1))

    def test_matrix(self):
        m = self.d["matrix"]
        self.assertEqual(sum(m.values()), 4)
        self.assertEqual(m["goodWin"], 2)                        # AAA (A), CCC (B)
        self.assertEqual(m["goodLoss"], 2)                       # BBB (B), DDD (B, -1R)

    def test_no_quantity_fields(self):
        txt = json.dumps(self.d)
        self.assertNotIn("qty", txt.lower())
        self.assertNotIn("quantity", txt.lower())


class SkillOrLuckTests(unittest.TestCase):
    def test_too_few(self):
        x = pp.skill_or_luck([1.0, -0.5, 0.3])
        self.assertEqual(x["verdict"], "TOO_FEW")
        self.assertIn("Too few to judge", x["text"])
        self.assertLess(x["low"], x["avgR"])
        self.assertGreater(x["high"], x["avgR"])

    def test_range_crossing_zero(self):
        x = pp.skill_or_luck([2.0, -1.0] * 12)
        self.assertEqual(x["verdict"], "UNCLEAR")
        self.assertTrue(x["enough"])

    def test_clear_edge(self):
        x = pp.skill_or_luck([1.0, 1.2, 0.8, 1.1] * 6)
        self.assertEqual(x["verdict"], "SKILL")
        self.assertGreater(x["low"], 0)

    def test_empty_and_one(self):
        self.assertEqual(pp.skill_or_luck([])["verdict"], "NONE")
        self.assertEqual(pp.skill_or_luck([1.0])["verdict"], "TOO_FEW")


class RealRecordTests(unittest.TestCase):
    def test_positions_file(self):
        raw = json.loads((ROOT / "master" / "positions.json").read_text(encoding="utf-8"))["positions"]
        d = pp.discipline_view(raw, None)
        # a trade closed without an exit price (owner gave none) cannot be graded and is left out
        closed = [p for p in raw if p.get("status") == "CLOSED" and p.get("exitPrice") is not None]
        self.assertEqual(d["trades"], len(closed))
        self.assertEqual(d["split"]["early"]["n"] + d["split"]["notEarly"]["n"], len(closed))
        for p in raw:
            self.assertNotIn("qty", p)
            self.assertNotIn("quantity", p)


class PageTests(unittest.TestCase):
    def test_blocks_on_journal_tab(self):
        self.assertIn("segBar + disciplineBlock() + skillBlock() + decisionJournal() + journalBlock()", JS)

    def test_pause_check(self):
        self.assertIn("Is this FOMO?", JS)
        self.assertIn("pauseNote('early')", JS)
        self.assertIn("pauseNote('above')", JS)

    def test_enough_limit(self):
        self.assertIn("const ENOUGH_DEFAULT", JS)
        self.assertIn("Enough limit not set", JS)
        self.assertIn("enough-in", JS)
        self.assertIn(".note.pause", HTML)


if __name__ == "__main__":
    unittest.main()
