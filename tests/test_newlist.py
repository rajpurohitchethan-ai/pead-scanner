"""2.9.169: new-listing box breakouts (owner-approved 25 Dec 2026)."""
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import live_prices as lp      # noqa: E402
import pead_plus as pp        # noqa: E402
import pead_v2 as v2          # noqa: E402

JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")


def listing(n_box=6, top=100.0, low=92.0):
    """Listing day 90-100, a pop to `top`, then a tight box under it."""
    o, h, l, c, v = [90.0], [100.0], [88.0], [99.0], [1e7]
    o.append(99.0); h.append(top); l.append(97.0); c.append(98.0); v.append(2e6)
    for i in range(n_box):
        o.append(96.0); h.append(top - 1 - (i % 2)); l.append(low + (i % 3)); c.append(95.0 + (i % 2)); v.append(1e6)
    return o, h, l, c, v


class BoxTests(unittest.TestCase):
    def test_box_is_longest_tight_run_at_the_highs(self):
        o, h, l, c, v = listing()
        b = pp.newlist_box(h, l)
        self.assertEqual(b["high"], 100.0)
        self.assertLessEqual(b["widthPct"], 15.0)
        self.assertGreaterEqual(b["days"], 3)

    def test_no_box_when_far_below_the_high(self):
        h = [100.0, 101.0, 80.0, 79.0, 80.0, 79.5]
        l = [90.0, 95.0, 76.0, 77.0, 77.0, 77.0]
        self.assertIsNone(pp.newlist_box(h, l))        # box high 80 is 21% under the 101 high

    def test_no_box_when_too_wide(self):
        h = [100.0, 100.0, 99.0, 98.0]
        l = [70.0, 75.0, 74.0, 73.0]
        self.assertIsNone(pp.newlist_box(h, l))

    def test_too_young(self):
        self.assertIsNone(pp.newlist_box([100.0, 101.0], [95.0, 96.0]))

    def test_cross_fill_and_gap(self):
        box = {"high": 100.0, "low": 92.0, "days": 6, "widthPct": 8.7}
        x = pp.newlist_cross(99.0, 104.0, box)
        self.assertEqual((x["buy"], x["stop"], x["gap"]), (100.0, 95.0, False))
        x = pp.newlist_cross(102.0, 104.0, box)
        self.assertEqual((x["buy"], x["gap"]), (102.0, False))
        self.assertTrue(pp.newlist_cross(103.5, 106.0, box)["gap"])
        self.assertIsNone(pp.newlist_cross(99.0, 100.0, box))   # touching is not crossing


class RowTests(unittest.TestCase):
    def dates(self, n):
        d, out = date(2026, 11, 2), []
        while len(out) < n:
            if d.weekday() < 5:
                out.append(d.isoformat())
            d += timedelta(days=1)
        return out

    def test_waiting_row_has_buy_stop(self):
        o, h, l, c, v = listing()
        r = pp.newlist_row("NEWCO", self.dates(len(c)), o, h, l, c, v, True, issue=80.0)
        self.assertEqual(r["status"], "waiting")
        self.assertEqual((r["buy"], r["stop"]), (100.0, 95.0))
        self.assertEqual(r["kind"], "listing-high")           # never closed above the listing-day high
        self.assertTrue(r["absorbed"])
        self.assertEqual(r["issue"], 80.0)

    def test_today_cross(self):
        o, h, l, c, v = listing()
        o.append(99.5); h.append(105.0); l.append(99.0); c.append(104.0); v.append(5e6)
        r = pp.newlist_row("NEWCO", self.dates(len(c)), o, h, l, c, v, True)
        self.assertEqual(r["status"], "today")
        self.assertEqual(r["today"]["buy"], 100.0)

    def test_gap_is_not_a_buy(self):
        o, h, l, c, v = listing()
        o.append(104.0); h.append(108.0); l.append(103.0); c.append(107.0); v.append(5e6)
        r = pp.newlist_row("NEWCO", self.dates(len(c)), o, h, l, c, v, True)
        self.assertTrue(r["today"]["gap"])
        self.assertNotEqual(r["status"], "today")

    def test_old_listing(self):
        n = pp.NEWLIST["maxAge"] + 5
        h = [100.0] * n; l = [95.0] * n; c = [97.0] * n; o = [96.0] * n; v = [1e6] * n
        self.assertEqual(pp.newlist_row("OLD", self.dates(n), o, h, l, c, v, True)["status"], "old")

    def test_view_order(self):
        rows = [{"symbol": "B", "status": "waiting", "toBuyPct": 4.0}, {"symbol": "A", "status": "nobox"},
                {"symbol": "C", "status": "today"}, {"symbol": "D", "status": "waiting", "toBuyPct": 1.0}]
        self.assertEqual([r["symbol"] for r in pp.newlist_view(rows, "2026-12-24", {"ok": True})["rows"]], ["C", "D", "B", "A"])

    def test_live_cross(self):
        o, h, l, c, v = listing()
        r = pp.newlist_row("NEWCO", self.dates(len(c)), o, h, l, c, v, True)
        hits = pp.newlist_live([r], {"NEWCO": {"open": 99.0, "high": 101.0, "price": 100.5}})
        self.assertEqual(hits[0]["cross"]["buy"], 100.0)
        self.assertEqual(pp.newlist_live([r], {"NEWCO": {"open": 99.0, "high": 99.9, "price": 99.5}}), [])


class EngineTests(unittest.TestCase):
    def test_valid(self):
        bars = [("2026-11-03", 90, 100, 88, 99, 2e6)] + [("2026-11-04", 99, 100, 97, 98, 1e5)] * 5
        self.assertIsNone(v2.newlist_valid(bars, "New Co Limited", date(2026, 11, 3)))
        self.assertEqual(v2.newlist_valid(bars, "Some Nifty ETF", None), "fund / ETF")
        self.assertEqual(v2.newlist_valid([("2025-01-01",) + bars[0][1:]] + bars[1:], "X", date(2026, 11, 3)), "older history")
        self.assertEqual(v2.newlist_valid([("2026-11-03", 90, 100, 88, 99, 1e4)] + bars[1:], "X", None), "small first day")
        self.assertEqual(v2.newlist_valid([], "X", None), "no history")

    def test_scan_from_files(self):
        """Seeded register + Upstox history + end-of-day files -> page block, cached once per file."""
        with tempfile.TemporaryDirectory() as td:
            eod, path = Path(td) / "eod", Path(td) / "new_listings.json"
            eod.mkdir()
            o, h, l, c, v = listing()
            ds = RowTests().dates(len(c))
            for i, d in enumerate(ds[-3:]):                          # the last 3 sessions are in the stored files
                j = len(c) - 3 + i
                (eod / f"{d}.json").write_text(json.dumps({"date": d, "nse": {"NEWCO": [o[j], h[j], l[j], c[j], c[j - 1], v[j]], "OLDCO": [1, 1, 1, 1, 1, 1]}}))
            path.write_text(json.dumps({"seed": ["NEWCO"]}))
            hist = [(ds[i], o[i], h[i], l[i], c[i], v[i]) for i in range(len(c))]
            calls = []
            ipo_bars = [(f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}", 0, 0, 0, 1000.0 + i, 0) for i in range(60)]
            def daily(key, frm, to, token, timeout=20):
                calls.append(key)
                return ipo_bars if key == v2.NEWLIST_IPO_KEY else hist
            with mock.patch.object(v2, "EOD_DIR", eod), mock.patch.object(v2, "NEWLIST_PATH", path), \
                    mock.patch.object(v2, "NEWLIST_IPO_PATH", Path(td) / "index_ipo.json"), \
                    mock.patch.object(v2, "_EOD_CACHE", {}), mock.patch.object(v2, "upstox_token", return_value="t"), \
                    mock.patch.object(v2, "upstox_daily", side_effect=daily), mock.patch.object(v2.time, "sleep"), \
                    mock.patch.object(v2, "load_holidays", return_value=set()), \
                    mock.patch.object(v2, "fetch_filing_pdf", side_effect=ValueError("no network in tests")), \
                    mock.patch.object(v2, "upstox_instrument_keys", return_value={"symbol": {"NEWCO": "NSE_EQ|INE000N01011"}, "etype": {"NEWCO": "EQ"}, "name": {"NEWCO": "New Co Ltd"}}), \
                    mock.patch.object(v2, "load_index_cache", return_value={"dates": [], "closes": []}), \
                    mock.patch.object(v2, "surveillance_for", return_value=None):
                view = v2.new_listings_scan()
                self.assertEqual([r["symbol"] for r in view["rows"]], ["NEWCO"])
                self.assertTrue(view["market"]["ipo"]["ok"])                 # rising NIFTY IPO: above its 50-day
                self.assertEqual(len(view["rows"][0]["chart"]["c"]), len(c))  # 2.9.172 chart bars since listing
                self.assertEqual(view["rows"][0]["status"], "waiting")
                n = len(calls)
                v2.new_listings_scan()
                self.assertEqual(len(calls), n)                      # cached for the same end-of-day file
            st = json.loads(path.read_text())
            self.assertIn("NEWCO", st["rows"])
            self.assertEqual(st["seed"], [])


class IpoIndexFilterTests(unittest.TestCase):
    """2.9.171: new-listing buys also need NIFTY IPO above its 50-day EMA (owner-approved 25 Dec 2026)."""
    def test_state(self):
        ds = [f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(80)]
        up = pp.newlist_ipo_state(ds, [1000.0 + i for i in range(80)], ds[-1])
        self.assertTrue(up["ok"])
        down = pp.newlist_ipo_state(ds, [1000.0 + i for i in range(70)] + [900.0] * 10, ds[-1])
        self.assertFalse(down["ok"])
        self.assertIsNone(pp.newlist_ipo_state(ds[:30], [1000.0] * 30, ds[29]))   # under 50 closes
        self.assertEqual(pp.newlist_ipo_state(ds, [1000.0 + i for i in range(80)], ds[60])["asOf"], ds[60])

    def test_combined(self):
        self.assertFalse(pp.newlist_market_ok(True, {"ok": False}))
        self.assertFalse(pp.newlist_market_ok(False, {"ok": True}))
        self.assertTrue(pp.newlist_market_ok(True, {"ok": True}))
        self.assertTrue(pp.newlist_market_ok(True, None))                   # no index data: NIFTY 500 alone
        self.assertIsNone(pp.newlist_market_ok(None, None))

    def test_page_shows_both(self):
        self.assertIn("NIFTY IPO ${ip.ok ? 'above' : 'below'} its 50-day", JS)


class LiveTests(unittest.TestCase):
    def test_step_alerts_once_per_cross(self):
        o, h, l, c, v = listing()
        r = pp.newlist_row("NEWCO", RowTests().dates(len(c)), o, h, l, c, v, True)
        page = {"newListings": {"asOf": "2026-12-23", "rows": [r]}}
        now = datetime(2026, 12, 24, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
        with mock.patch.dict(lp._PAGE, page, clear=True), mock.patch.object(lp, "_NEWLIST", {}), \
                mock.patch.object(lp.p, "upstox_ohlc", return_value={"NEWCO": {"open": 99.0, "high": 101.0, "price": 100.5}}), \
                mock.patch.object(lp.p, "trading_sessions_between", return_value=1):
            out = lp.newlist_step(now)
            self.assertEqual(out[0][0], "NEWCO:newlist")
            self.assertIn("100.00", out[0][1])
            self.assertIn("NEWCO", lp._NEWLIST["hits"])
        with mock.patch.dict(lp._PAGE, page, clear=True), mock.patch.object(lp, "_NEWLIST", {}), \
                mock.patch.object(lp.p, "upstox_ohlc", return_value={"NEWCO": {"open": 104.0, "high": 106.0, "price": 105.0}}), \
                mock.patch.object(lp.p, "trading_sessions_between", return_value=1):
            self.assertEqual(lp.newlist_step(now), [])                 # 3%+ gap: recorded, not alerted
            self.assertTrue(lp._NEWLIST["hits"]["NEWCO"]["gap"])

    def test_alert_cap(self):
        sent = {f"S{i}:newlist" for i in range(lp.MAX_NEWLIST_ALERTS)}
        with mock.patch.object(lp.tg, "configured", return_value=True), mock.patch.object(lp.tg, "send", return_value=True) as snd:
            lp.send_alerts([("X:newlist", "t", "b", "high")], set(sent), None)
            snd.assert_not_called()


class NewListReviewKindTests(unittest.TestCase):
    """2.9.178: trades in a new-listing box breakout have their own line on the review scorecard."""
    def test_review_kind(self):
        self.assertEqual(pp.review_kind({"entryKind": "NEWLIST", "strategy": "PEAD"}), "NEWLIST")
        self.assertIn("NEWLIST", pp.REVIEW_BACKTEST)


class LivePriceFeedTests(unittest.TestCase):
    """2.9.177: new listings get live prices even when they are not page items; the tab measures To go from them."""
    def test_watch_list_includes_new_listings(self):
        page = {"items": [{"symbol": "ABC", "eventId": "INE000A01011|2026-09-30"}],
                "newListings": {"rows": [{"symbol": "NEWCO", "status": "waiting"}, {"symbol": "OLDCO", "status": "old"}]}}
        with mock.patch.object(lp, "load_page", return_value=page), mock.patch.object(lp.tg, "load_watchlist", return_value=[]):
            w = lp.watch_list()
        self.assertIn("NEWCO", w)
        self.assertNotIn("OLDCO", w)
        self.assertEqual(w["ABC"], "INE000A01011")

    def test_page_uses_live_price(self):
        self.assertIn("const nlAway = r =>", JS)
        self.assertIn("To go = from the live price", JS)


class PageTests(unittest.TestCase):
    def test_wiring(self):
        self.assertIn("['newlist', 'New listings']", JS)
        self.assertIn("newlist: viewNewlist", JS)
        self.assertIn("function viewNewlist()", JS)
        self.assertIn("(S.tab === 'newlist' && lv.newListings)", JS)
        self.assertIn("tile('New listings'", JS)
        self.assertIn("Buy orders for the next session", JS)      # 2.9.170 table layout
        self.assertNotIn("nlBuyCard", JS)
        self.assertIn("function nlChart(r, box, buy, stop)", JS)     # 2.9.172 row chart
        self.assertIn("Open in TradingView", JS)

    def test_engine_publishes_block(self):
        src = (ROOT / "pead_v2.py").read_text(encoding="utf-8")
        self.assertIn('"newListings": new_listings,', src)
        self.assertIn("new_listings = new_listings_scan()", src)


if __name__ == "__main__":
    unittest.main()
