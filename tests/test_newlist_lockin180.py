"""2.9.180 (owner, 30 Dec 2026: "Yes"): anchor lock-in expiry dates on New listings. Display only."""
import json
import shutil
import subprocess
import unittest
from datetime import date
from pathlib import Path

import pead_plus as pp
import pead_v2 as v2

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")
RENTO = ("BASIS OF ALLOTMENT The Board of Directors of our Company at its meeting held on September 15, 2026 has taken on record\nthe basis of allotment of "
         "Equity Shares approved by the Designated Stock Exchange, being NSE and has allotted the Equity Shares to various successful Bidders. The Equity Shares "
         "Allotted to the successful Allottees have been uploaded on September 16, 2026 for credit. The Company, in consultation with the BRLMs, has allocated "
         "9,308,667 Equity Shares to 27 Anchor Investors at the Anchor Investor Offer Price of 404 per Equity Share.")


class Notice(unittest.TestCase):
    def test_rentomojo(self):
        a = pp.newlist_allotment(RENTO, date(2026, 9, 17))
        self.assertEqual((a["allot"], a["anchor"], a["anchorShares"]), ("2026-09-15", 27, 9308667))

    def test_other_wordings(self):
        t = ("The IPO Committee of our Company at its meeting held on 29th October, 2026 has taken on record the basis of allotment. "
             "A total of 2,162,161 Equity Shares were allocated under the Anchor Investor Portion aggregating to 3,599,998,065.")
        a = pp.newlist_allotment(t, date(2026, 11, 2))
        self.assertEqual((a["allot"], a["anchorShares"]), ("2026-10-29", 2162161))

    def test_wordings_seen_on_nse(self):
        base = "The Board of Directors of our Company on October 01, 2026 has taken on record the Basis of Allotment of Equity Shares. "
        L = date(2026, 10, 6)
        for txt, n, m in (("The Company, in consultation with the BRLM has allotted 10,585,015 Equity Shares to 31 Anchor Investors (through 42 forms)", 10585015, 31),       # INTEGRIS
                          ("The Company, in consultation with the BRLM has allotted [17708332] Equity Shares to [12] Anchor Investors", 17708332, 12),                      # SILLVERTON
                          ("were allocated 1,06,85,841 Equity Shares at a price of ` 339/- per Equity Share under the Anchor Investor Portion", 10685841, None)):         # MPIMANIPAL
            a = pp.newlist_allotment(base + txt, L)
            self.assertEqual((a["allot"], a["anchorShares"], a["anchor"]), ("2026-10-01", n, m))
        self.assertIsNone(pp.newlist_allotment(base, L)["anchorShares"])                      # a notice that names no anchor investors
        self.assertIsNone(pp.newlist_allotment(base + "12,34,567 Equity Shares went to the Anchor Investors", L))
        circ = base.replace("Company on October 01, 2026 has", "Company vide its resolution passed through circulation on October 01, 2026 has")
        self.assertEqual(pp.newlist_allotment(circ, L)["allot"], "2026-10-01")

    def test_no_guess(self):
        self.assertIsNone(pp.newlist_allotment(RENTO, date(2026, 12, 11)))                    # does not fit the listing
        self.assertIsNone(pp.newlist_allotment(RENTO.replace("held on September 15, 2026", "held"), date(2026, 9, 17)))
        self.assertIsNone(pp.newlist_allotment("", date(2026, 9, 17)))
        two = RENTO + " The IPO Committee at its meeting held on September 14, 2026 has taken on record the basis of allotment."
        self.assertIsNone(pp.newlist_allotment(two, date(2026, 9, 17)))                       # two dates: unclear

    def test_dates(self):
        # SMT allotted 21 Oct 2026: last locked days 19 Nov and 18 Jan, so sales from 20 Nov and 19 Jan
        self.assertEqual(pp.newlist_lockin({"allot": "2026-10-21", "anchorShares": 5}), {"allot": "2026-10-21", "d30": "2026-11-20", "d90": "2027-01-19"})
        self.assertIsNone(pp.newlist_lockin({"allot": "2026-10-21", "anchorShares": None}))
        self.assertIsNone(pp.newlist_lockin({}))

    def test_register(self):
        reg = {"RENTOMOJO": {"listed": "2026-09-17"}, "NEWCO": {"listed": "2026-12-28"}, "NOKEY": {"listed": "2026-12-28"}}
        keys = {"symbol": {"RENTOMOJO": "NSE_EQ|INE08T701025", "NEWCO": "NSE_EQ|INE000000001"}}
        seen, old = [], v2.pdf_to_text
        def fetch(u):
            seen.append(u)
            if "INE08T701025_16SEP2026" in u: return b"x"
            raise ValueError("404")
        v2.pdf_to_text = lambda b: RENTO
        try:
            st = v2.newlist_notices(reg, keys, date(2026, 12, 29), fetch)
            n = len(seen)
            v2.newlist_notices(reg, keys, date(2026, 12, 29), fetch)
        finally:
            v2.pdf_to_text = old
        self.assertEqual(st, {"read": 1, "missing": 1, "left": 0})
        self.assertEqual(reg["RENTOMOJO"]["allot"], "2026-09-15")
        self.assertEqual(reg["NEWCO"]["allotTries"], 1)
        self.assertNotIn("allot", reg["NOKEY"])
        self.assertEqual(len(seen), n)                                                        # once a file, no repeat
        self.assertIn("ADV_INE000000001_24DEC2026", seen[0])                                  # the session before a Monday listing after a holiday


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Page(unittest.TestCase):
    def test_soon(self):
        a = JS.index("  const nlLockSoon ="); b = JS.index("  function nlLockHtml(rows)")
        rows = [{"symbol": "INTEGRIS", "liquid": True, "lockin": {"allot": "2026-12-09", "d30": "2027-01-08", "d90": "2027-03-09"}},
                {"symbol": "GONE", "liquid": True, "lockin": {"allot": "2026-09-27", "d30": "2026-10-27", "d90": "2026-12-28"}},
                {"symbol": "THIN", "liquid": False, "lockin": {"allot": "2026-12-09", "d30": "2027-01-08", "d90": "2027-03-09"}},
                {"symbol": "NODATE", "liquid": True}]
        src = JS[a:b] + f"console.log(JSON.stringify(nlLockSoon({json.dumps(rows)}, '2026-12-30').map(x => [x.r.symbol, x.k, x.n])));"
        out = json.loads(subprocess.run(["node", "-e", src], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out, [["INTEGRIS", "30 days", 9], ["GONE", "90 days", -2]])

    def test_nothing_else_reads_it(self):
        self.assertNotIn("lockin", (ROOT / "live_prices.py").read_text(encoding="utf-8"))
        for fn in ("nlWarn", "nlLimits", "nlSize"):
            i = JS.index(fn); self.assertNotIn("lockin", JS[i:i + 900])
