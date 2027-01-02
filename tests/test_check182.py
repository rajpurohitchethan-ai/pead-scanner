"""2.9.182 (owner, 2 Jan 2027: "go through my web page properly ... make all the necessary changes ... clear out any pending work")."""
import json
import re
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

import live_prices as lp
import pead_v2 as v2

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")
IST = ZoneInfo("Asia/Kolkata")


def row(sym="NEWCO", **k):
    return {"symbol": sym, "status": "waiting", "liquid": True, "marketOk": True, "listed": "2026-11-04", "age": 40, "close": 99.0,
            "buy": 100.0, "stop": 95.0, "box": {"high": 100.0, "low": 92.0, "days": 5, "widthPct": 8.7}, **k}


class NewListingAlertTests(unittest.TestCase):
    """1 Jan: MKJEWELS said "Rule check: passes" with BLUESTONE held in the same sector; INTEGRIS, already held, was alerted."""
    PAGE = {"positions": [{"symbol": "BLUESTONE", "sector": "Consumer Durables"}], "market": {"regime": "MIXED", "maxTrades": 5}}

    def step(self, rows, page=None):
        pg = {**(page or self.PAGE), "newListings": {"asOf": "2026-12-31", "rows": rows}}
        ohlc = {r["symbol"]: {"open": 99.0, "high": 101.0, "price": 100.5} for r in rows}
        with mock.patch.dict(lp._PAGE, pg, clear=True), mock.patch.object(lp, "_NEWLIST", {}), \
                mock.patch.object(lp.p, "upstox_ohlc", return_value=ohlc), mock.patch.object(lp.p, "trading_sessions_between", return_value=1):
            return lp.newlist_step(datetime(2027, 1, 1, 10, 0, tzinfo=IST), {})

    def test_sector_held_is_a_skip(self):
        (key, title, body, prio), = self.step([row(sector="Consumer Durables")])
        self.assertEqual(key, "NEWCO:newlistskip")
        self.assertIn("your rules skip it", title)
        self.assertIn("already holding BLUESTONE in Consumer Durables, one trade per sector", body)
        self.assertNotIn("passes", body)
        self.assertEqual(prio, "default")

    def test_free_sector_passes(self):
        (key, title, body, _), = self.step([row(sector="Chemicals")])
        self.assertEqual(key, "NEWCO:newlist")
        self.assertIn("Rule check: passes.", body)

    def test_unknown_sector_is_said(self):
        for sec in (None, "—", "-"):
            (key, _, body, _), = self.step([row(sector=sec)])
            self.assertEqual(key, "NEWCO:newlist")
            self.assertIn("Its sector is not known: check yourself that you hold nothing similar.", body)
            self.assertNotIn("passes", body)

    def test_held_stock_is_not_alerted(self):
        self.assertEqual(self.step([row("BLUESTONE", sector="Consumer Durables")]), [])

    def test_full_book_and_bear_market(self):
        pg = {"positions": [{"symbol": f"S{i}", "sector": f"X{i}"} for i in range(5)], "market": {"regime": "BEAR", "maxTrades": 5}}
        (_, _, body, _), = self.step([row(sector="Chemicals")], pg)
        self.assertIn("5 trades already open (limit 5)", body)
        self.assertIn("bear market", body)

    def test_caution_is_a_note_and_block_is_a_skip(self):
        (k1, _, b1, _), = self.step([row(sector="Chemicals", surveillance={"level": "CAUTION", "tags": ["ASM-1"]})])
        (k2, _, b2, _), = self.step([row(sector="Chemicals", surveillance={"level": "BLOCK", "tags": ["GSM"]})])
        self.assertEqual((k1, k2), ("NEWCO:newlist", "NEWCO:newlistskip"))
        self.assertIn("Exchange caution: ASM-1.", b1)
        self.assertIn("exchange blocks new buys: GSM", b2)

    def test_skips_do_not_use_up_the_daily_five(self):
        sent = {f"S{i}:newlistskip" for i in range(lp.MAX_NEWLIST_SKIP_ALERTS)}
        with mock.patch.object(lp.tg, "configured", return_value=True), mock.patch.object(lp.tg, "send", return_value=True) as snd:
            self.assertEqual(lp.send_alerts([("X:newlist", "t", "b", "high"), ("Y:newlistskip", "t", "b", "default")], set(sent), None), ["X:newlist"])
            self.assertEqual(snd.call_count, 1)
            self.assertEqual(lp.send_alerts([("S0:newlist", "t", "b", "high")], set(sent), None), [])       # told once already


class HolidayTests(unittest.TestCase):
    """NSE circular NSE/CMTR/78111 of 22 Dec 2026."""
    def test_2027_list(self):
        h = {d for d in v2.load_holidays() if d.year == 2027}
        self.assertEqual(sorted(d.isoformat() for d in h), ["2027-01-26", "2027-03-10", "2027-03-22", "2027-03-26", "2027-04-14", "2027-04-15",
                                                            "2027-04-19", "2027-05-17", "2027-06-16", "2027-10-29"])
        self.assertIn(date(2027, 10, 29), v2.load_special_sessions())
        self.assertFalse(v2.is_trading_day(date(2027, 10, 29)))                 # Muhurat evening is not a normal session
        self.assertEqual(v2.next_trading_day(date(2027, 3, 19)), date(2027, 3, 23))

    def test_lock_in_moves_off_a_holiday(self):
        x = v2.pead_plus.newlist_lockin({"allot": "2026-12-22", "anchor": 1, "anchorShares": 1},
                                        trading_day=lambda d: d if v2.is_trading_day(d) else v2.next_trading_day(d))
        self.assertEqual(x["d90"], "2027-03-23")


class RevisedFilingTests(unittest.TestCase):
    """HEGAM: Q2 filed 3 Nov 2026, a revised copy on 1 Jan 2027 moved the result's dates every run."""
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = v2.EventStore(Path(self.tmp.name) / "events")
        self.master = mock.Mock()

    def cand(self, ts):
        return {"security": {"symbol": "REVCO", "nseSymbol": "REVCO", "isin": "INE545A01024", "name": "Rev Co"}, "periodEnd": date(2026, 9, 30),
                "quarter": "Q2 FY27", "released": True, "periodSource": "FILING_TEXT", "source": "BSE_RESULT_ANNOUNCEMENT", "headline": "results",
                "filingTimestamp": datetime.fromisoformat(ts).replace(tzinfo=IST)}

    def test_later_copy_keeps_the_dates(self):
        v2.apply_discovery(self.store, self.master, self.cand("2026-11-03T23:13:54"))
        e = v2.apply_discovery(self.store, self.master, self.cand("2027-01-01T12:36:59"))
        self.assertEqual(self.store.value(e, "result_date"), "2026-11-03")
        self.assertTrue(self.store.value(e, "filing_timestamp").startswith("2026-11-03T23:13"))
        self.assertEqual(len(e["filings"]), 2)                                   # kept as evidence

    def test_an_earlier_copy_still_moves_them_back(self):
        v2.apply_discovery(self.store, self.master, self.cand("2026-11-04T18:17:22"))
        e = v2.apply_discovery(self.store, self.master, self.cand("2026-11-03T23:13:54"))
        self.assertEqual(self.store.value(e, "result_date"), "2026-11-03")


class SplitLevelTests(unittest.TestCase):
    """TECHM: 1:1 bonus on 30 Nov 2026, the result-day low stayed at 1,690.10 against a price of 914.50."""
    def event(self, store, saved):
        e = store.ensure_event(security={"symbol": "TECHM", "nseSymbol": "TECHM", "isin": "INE669C01028"}, period_end=date(2026, 9, 30), quarter="Q2 FY27")
        store.merge_field(e, "reaction_session", "2026-10-16", source="DERIVED")
        for f, x in (("result_day_low", 1690.1), ("result_day_high", 1797.0), ("box_high", 1845.0)):
            store.merge_field(e, f, x, source="EOD_PRICE", fetched_at=saved)
        e["plus"] = {"corporateActions": [{"index": 313, "factor": 0.5, "date": "2026-11-30"}]}
        store.save(e)
        return e

    def test_rescaled_once(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            store = v2.EventStore(Path(t) / "events")
            self.event(store, "2026-11-27T11:25:27Z")
            self.assertEqual(v2.rescale_split_levels(store), 1)
            e = store.all()[0]
            self.assertEqual([store.value(e, f) for f in v2.SPLIT_FIELDS], [845.05, 898.5, 922.5])
            self.assertEqual(v2.rescale_split_levels(store), 0)

    def test_saved_after_the_ex_date_is_left_alone(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            store = v2.EventStore(Path(t) / "events")
            self.event(store, "2026-12-01T11:25:27Z")
            self.assertEqual(v2.rescale_split_levels(store), 0)


class NewListingSectorTests(unittest.TestCase):
    def test_etf_names_are_not_listings(self):
        for n in ("RELIGARAMC - IVZSILVER", "EDELAMC - ELMDIV"):
            self.assertTrue(v2._NEWLIST_FUND.search(n))
        self.assertIsNone(v2._NEWLIST_FUND.search("ICICI PRUDENTIAL AMC LTD"))

    def test_sector_from_the_exchange(self):
        self.assertEqual(v2.newlist_sector_from({"exchangeSector": "Healthcare", "basicIndustry": "Pharmaceuticals"}), ("Healthcare", "Pharmaceuticals"))
        self.assertIsNone(v2.newlist_sector_from({"exchangeSector": "-"}))

    def test_nse_names_the_sector_itself(self):
        import tempfile
        quote = {"metaData": {"symbol": "SVATANTRA", "isinCode": "INE00MX01016"},
                 "secInfo": {"basicIndustry": "Microfinance Institutions", "industryInfo": "Finance", "sector": "Financial Services"}}
        nse = mock.MagicMock()
        nse.__enter__.return_value = nse
        nse.__exit__.return_value = False
        nse.quote.return_value = (quote, None)
        with tempfile.TemporaryDirectory() as t:
            reg, out = Path(t) / "nl.json", Path(t) / "sec.json"
            reg.write_text(json.dumps({"rows": {"SVATANTRA": {"listed": "2026-12-23"}}}))
            out.write_text(json.dumps({"SVATANTRA": {"tried": v2.iso_now()}}))                    # an older look without an answer
            with mock.patch.object(v2, "NEWLIST_PATH", reg), mock.patch.object(v2, "NEWLIST_SECTOR_PATH", out), \
                    mock.patch.object(v2, "upstox_instrument_keys", return_value={"symbol": {"SVATANTRA": "NSE_EQ|INE00MX01016"}, "etype": {"SVATANTRA": "BE"}}), \
                    mock.patch.object(v2, "BSEAdapter", side_effect=RuntimeError("off")), mock.patch.object(v2, "NSEAdapter", return_value=nse):
                v2.refresh_newlist_sectors(v2.EventStore(Path(t) / "events"), None)
            self.assertEqual(json.loads(out.read_text())["SVATANTRA"]["sector"], "Financial Services")
            self.assertEqual(nse.quote.call_args.kwargs["series"], "BE")

    def test_bse_answer_needs_the_same_isin(self):
        import tempfile
        meta = {"IndustryNew": "Healthcare", "IGroup": "Pharmaceuticals & Biotechnology", "ISubGroup": "Pharmaceuticals"}
        for isin, want in (("INE302V01026", "Healthcare"), ("INE000A01010", None)):
            bse = mock.MagicMock()
            bse.__enter__.return_value = bse
            bse.__exit__.return_value = False
            bse.lookup.return_value = ({"bse_code": "545001", "isin": isin}, None)
            bse.meta.return_value = (meta, None)
            with tempfile.TemporaryDirectory() as t:
                reg, out = Path(t) / "nl.json", Path(t) / "sec.json"
                reg.write_text(json.dumps({"rows": {"ENCUBE": {"listed": "2026-12-10"}}}))
                store = v2.EventStore(Path(t) / "events")
                with mock.patch.object(v2, "NEWLIST_PATH", reg), mock.patch.object(v2, "NEWLIST_SECTOR_PATH", out), \
                        mock.patch.object(v2, "upstox_instrument_keys", return_value={"symbol": {"ENCUBE": "NSE_EQ|INE302V01026"}}), \
                        mock.patch.object(v2, "BSEAdapter", return_value=bse), mock.patch.object(v2, "NSEAdapter", side_effect=RuntimeError("off")):
                    v2.refresh_newlist_sectors(store, None)
                    self.assertEqual((json.loads(out.read_text())["ENCUBE"]).get("sector"), want)
                    bse.lookup.reset_mock()
                    v2.refresh_newlist_sectors(store, None)                          # found, or tried just now: not asked again
                    bse.lookup.assert_not_called()


class PageTests(unittest.TestCase):
    def test_a_price_inside_the_zone_says_so(self):
        self.assertIn("const inZ = x.key === 'zone' || (x.p >= z.low && x.p <= z.high);", JS)
        self.assertIn("where = inZ ? 'In the zone'", JS)

    def test_one_base_for_percent_above_the_buy_point(self):
        self.assertIn("`${((last / trig - 1) * 100).toFixed(1)}% above`", JS)

    def test_new_listings_count_leaves_out_what_a_rule_skips(self):
        self.assertIn("r.status === 'waiting' && r.liquid && !nlSkip(r).length", JS)
        self.assertIn("nlN = nlReady(nlB).length", JS)
        self.assertIn("newlist: (() => { const b = NL(); if (!b || !b.rows) return ''; const n = nlReady(b).length", JS)
        self.assertIn("Sector not known, check it yourself:", JS)

    def test_exchange_holidays_are_not_sessions(self):
        self.assertIn("!((S.data || {}).holidays || []).includes(d)", JS)
        self.assertIsNone(re.search(r"wk >= 1 && wk <= 5", JS))

    def test_closed_trades_without_a_price_are_named(self):
        import tempfile
        rows = [{"symbol": "A", "status": "CLOSED", "exitPrice": 10}, {"symbol": "B", "status": "CLOSED", "exitPrice": None}, {"symbol": "C", "status": "OPEN"}]
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "p.json"
            f.write_text(json.dumps({"positions": rows}))
            with mock.patch.object(v2, "POSITIONS_PATH", f):
                self.assertEqual(v2.closed_without_price(), ["B"])
        self.assertIn("not counted:</b>", JS)

    def test_tip_box(self):
        for x in ('id="tipf"', "const tipBox = ", "already hold ${same.join(', ')} in ${sec} (one trade per sector)", "const jumpTag = ", "const rslTag = "):
            self.assertIn(x, JS)


class PeadExitOnAnOffRuleBuyTests(unittest.TestCase):
    """INTEGRIS (28 Dec): bought off the rules, its record says "Exit: PEAD exit" with the stop 555.56. The page and the
    phone said "half below the 10 EMA 559.00", so a close at 557 would have read as a sale above the stop."""
    POS = {"symbol": "INTEGRIS", "strategy": "PEAD", "offRule": True, "entryPrice": 584.2, "initialStop": 555.56, "oneR": 612.84,
           "ema10": 559.0, "ema20": 539.1, "restStop": 555.56, "restLine": "stop"}

    def test_phone(self):
        self.assertIsNone(lp.off_rule_action({**self.POS, "setup": "Off-rule: new listing. Exit: PEAD exit."}, 557.0))
        self.assertEqual(lp.off_rule_action({**self.POS, "setup": "Off-rule by choice. Owner's exit: half on a close below the 10 EMA"}, 557.0)[0], "HALF")

    def test_page(self):
        self.assertIn("function ownExit(p) { return isOffRule(p) && !/\\bexit: PEAD exit\\b/i", JS)
        self.assertEqual(JS.count("if (ownExit(p)) {"), 3)

    def test_the_record_on_file_says_so(self):
        d = json.loads((ROOT / "master" / "positions.json").read_text(encoding="utf-8"))["positions"]
        for r in d:
            if r["symbol"] == "INTEGRIS" and r["status"] == "OPEN":
                self.assertRegex(r["setup"], r"Exit: PEAD exit")


class PolicyTests(unittest.TestCase):
    """185 of the 200 stored headlines were one theme, and the page said "59 headlines in 21 days" for two days."""
    def test_one_theme_cannot_push_the_others_out(self):
        pp = v2.pead_plus
        rows = [{"title": f"Trade deal news {i}", "date": "2027-01-01", "themes": ["trade"]} for i in range(300)]
        rows += [{"title": f"Farm policy {i}", "date": "2026-12-20", "themes": ["agri"]} for i in range(3)]
        m = pp.policy_merge(rows, [], "2027-01-02")
        c = pp.policy_counts(m)
        self.assertEqual((c["trade"]["n"], c["trade"]["capped"], c["agri"]["n"], c["agri"]["from"]), (pp.POLICY_THEME_KEEP, True, 3, "2026-12-20"))
        self.assertEqual([len([r for r in pp.policy_page_rows(m) if r["themes"][0] == k]) for k in ("trade", "agri")], [5, 3])

    def test_stock_pick_lists_are_not_news(self):
        x = [{"title": "AMD Was an $11 Stock", "link": "https://a.example/1", "publisher": "24/7 Wall St."}, {"title": "Copper rallies", "link": "https://a.example/2", "publisher": "Proactive"}]
        self.assertEqual([r["title"] for r in v2.pead_plus.normalize_news(x)], ["Copper rallies"])


if __name__ == "__main__":
    unittest.main()
