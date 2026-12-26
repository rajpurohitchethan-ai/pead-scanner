"""2.9.173 (owner, 26 Dec 2026): simpler page. Display only: no rule, stop or size changes."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")
HTML = (ROOT / "index.html").read_text(encoding="utf-8")


class SkipRowsKeepLevels(unittest.TestCase):
    def test_same_sector_rows_show_levels_and_plain_reason(self):
        self.assertIn("'you already hold $1 in $2 (one trade per sector)'", JS)
        self.assertIn("Your rules skip these", JS)
        self.assertIn("const list = all.filter(x => !x.skip), sk = all.filter(x => x.skip);", JS)
        # the skip line replaces only the "what to do" line; the levels (zone, now, stop, risk) stay
        self.assertIn("<div class=\"wlev\">${parts.filter(Boolean).map(x => `<span>${x}</span>`).join('')}</div>${sk.length ?", JS)

    def test_failed_buys_show_price_and_stop(self):
        self.assertIn("Signal near <b class=\"n\">${inr(x.price)}</b> · stop <b class=\"n\">${inr(x.stop)}</b>", JS)
        self.assertIn("Skip: ${esc(blockers(x).map(plainWhy).join('; '))}.", JS)

    def test_setup2_failed_rows_show_price_and_stop(self):
        self.assertIn("const failRow = ({ r, bad }, now) => { const L = s2Levels(r, now);", JS)
        self.assertIn("stop <b class=\"n\">${inr(L.st)}</b>", JS)

    def test_counts_only_buyable(self):
        self.assertIn("tile('Near entry', String(nearL.filter(x => !x.skip).length)", JS)


class KindsApart(unittest.TestCase):
    def test_stock_tabs_by_kind(self):
        self.assertIn("[['radar', 'PEAD'], ['darvas', 'Darvas'], ['newlist', 'New listings'], ['setup2', 'Setup 2'], ['screen', 'Screener'], ['setups', 'All results']", JS)
        self.assertIn("Other kinds of trade", JS)
        self.assertIn("const KN = { PEAD: ['PEAD', 'after results'], Darvas: ['Darvas pullback', 'after a 4% day'] };", JS)


class Wording(unittest.TestCase):
    def test_plain_words(self):
        self.assertNotIn("Closed inside the next session's zone", JS)
        self.assertNotIn("'Extended: wait'", JS)
        self.assertNotIn("Set capital and risk in Stocks → Results", JS)
        self.assertIn("<details class=\"wmore\"><summary>More</summary>", JS)
        self.assertIn(".wmore{", HTML)
        self.assertEqual(HTML, (ROOT / "intelligence.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()


class ScreenerLevels174(unittest.TestCase):
    """2.9.174 (owner, 26 Dec): every Screener and PEAD row shows its levels under the name, or why it has none."""

    def test_levels_from_data_only(self):
        block = JS[JS.index("  function rowLevels0(it) {"):JS.index("  function viewScreen() {")]
        self.assertIn("stopNow(hp)", block)                                   # your trade's own stop
        self.assertIn("num(pl.entry), sl = num(pl.sl)", block)               # the PEAD plan
        self.assertIn("dr.next && dr.next.ok", block)                         # the Darvas zone for the next session
        self.assertIn("No buy level: the stop would be", block)               # a plain reason, never a made-up level
        self.assertIn("'No buy level yet: no entry signal so far'", block)

    def test_on_the_phone_column(self):
        self.assertIn("<span class=\"scr-lv${lv.none ? ' none' : lv.skip ? ' skip' : ''}\">", JS)
        self.assertIn("(rowLevels(it))}</div>", JS)                            # PEAD list rows too
        self.assertIn(".scr-sym span.scr-lv{", HTML)

    def test_same_sector_skip_on_row(self):
        self.assertIn("skip: you hold ${same.join(', ')} in this sector", JS)
