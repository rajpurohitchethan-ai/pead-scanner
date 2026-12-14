"""2.9.150 (owner, 14 Dec 2026: "Top 3 and the check"): RS line / RS days chips, Today buys by RS, the 2:50 pm
live-price check. All display only."""
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pandas as pd  # noqa: E402
import pead_plus as pp  # noqa: E402
import live_watchdog as lw  # noqa: E402


def days(n, start=date(2026, 1, 5)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class RsLine(unittest.TestCase):
    def test_new_high_and_days(self):
        ds = days(200)
        idx = {d: 100.0 for d in ds}                      # flat index
        closes = [100 + i * 0.5 for i in range(200)]       # steady riser
        r = pp.rs_line_stats(ds, closes, idx)
        self.assertTrue(r["high"])
        self.assertEqual(r["win"], 200)
        self.assertEqual((r["days"], r["daysN"]), (20, 20))
        self.assertEqual((r["dn"], r["dnN"]), (0, 0))
        self.assertEqual(r["asOf"], ds[-1])
        self.assertEqual(r["offPct"], 0.0)

    def test_off_high_and_down_days(self):
        ds = days(200)
        idx = {d: 100.0 - (5 if i % 2 else 0) for i, d in enumerate(ds)}   # index down every other day
        closes = [150.0] * 150 + [150.0 - i for i in range(50)]
        r = pp.rs_line_stats(ds, closes, idx)
        self.assertFalse(r["high"])
        self.assertLess(r["offPct"], 0)
        self.assertEqual(r["daysN"], 20)
        self.assertEqual(r["dnN"], 10)
        self.assertEqual(r["dn"], 0)

    def test_too_few_common_sessions(self):
        ds = days(200)
        idx = {d: 100.0 for d in ds[-100:]}
        self.assertIsNone(pp.rs_line_stats(ds, [100.0] * 200, idx))

    def test_extended_features_carries_rsl(self):
        ds = days(260)
        f = pd.DataFrame({"Date": ds, "Open": 100.0, "High": 101.0, "Low": 99.0,
                          "Close": [100 + i * 0.2 for i in range(260)], "Volume": 1000})
        old = pp.INDEX_LOADER
        try:
            pp.INDEX_LOADER = lambda: {"dates": ds, "closes": [100.0] * 260}
            pp.reset_index_series()
            x = pp.extended_features(f, None, released=False)
            self.assertTrue(x["rsl"]["high"])
            pp.INDEX_LOADER = lambda: {}
            pp.reset_index_series()
            self.assertNotIn("rsl", pp.extended_features(f, None, released=False))
        finally:
            pp.INDEX_LOADER = old
            pp.reset_index_series()

    def test_page_keeps_rsl(self):
        self.assertIn("rsl", pp.PAGE_PRICE_KEEP)

    def test_engine_hands_in_the_index(self):
        src = (ROOT / "pead_v2.py").read_text(encoding="utf-8")
        self.assertIn("pead_plus.INDEX_LOADER = load_index_cache", src)
        self.assertIn("pead_plus.reset_index_series()", src)
        self.assertIn('and "rsl" in (plus.get("price") or {})', src)     # an up-to-date stock without rsl is rebuilt once


class Page(unittest.TestCase):
    def test_chips_and_order(self):
        js = (ROOT / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("function rslChips(it)", js)
        self.assertIn("+ rslChips(it)", js)
        self.assertIn("rsKey(z) - rsKey(a)", js)   # 2.9.153: RS now orders buys inside each daily-range band
        self.assertIn("slots free", js)
        for f in ("index.html", "intelligence.html"):
            self.assertIn(".emc.flat{", (ROOT / f).read_text(encoding="utf-8"))


IST = timezone(timedelta(hours=5, minutes=30))


class Watchdog(unittest.TestCase):
    def at(self, y, m, d, hh, mm):
        return datetime(y, m, d, hh, mm, tzinfo=IST)

    def live(self, t):
        return {"generatedAt": t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "prices": {"A": [1, 1, 1]}}

    def test_fresh_is_quiet(self):
        now = self.at(2026, 12, 14, 14, 50)
        self.assertIsNone(lw.check(self.live(now - timedelta(minutes=4)), now, set()))

    def test_stale_today(self):
        now = self.at(2026, 12, 14, 14, 52)
        t, body = lw.check(self.live(now - timedelta(minutes=40)), now, set())
        self.assertIn("stale", t)
        self.assertIn("14:12 IST, 40 minutes ago", body)

    def test_last_update_yesterday(self):
        now = self.at(2026, 12, 14, 14, 50)
        _, body = lw.check(self.live(self.at(2026, 12, 11, 15, 30)), now, set())
        self.assertIn("not today", body)

    def test_missing_file_alerts(self):
        self.assertIsNotNone(lw.check({}, self.at(2026, 12, 14, 14, 50), set()))

    def test_no_prices_alerts(self):
        now = self.at(2026, 12, 14, 14, 50)
        self.assertIsNotNone(lw.check({"generatedAt": self.live(now)["generatedAt"], "prices": {}}, now, set()))

    def test_quiet_on_holiday_weekend_and_outside_window(self):
        stale = self.live(self.at(2026, 12, 1, 10, 0))
        self.assertIsNone(lw.check(stale, self.at(2026, 12, 25, 14, 50), {"2026-12-25"}))
        self.assertIsNone(lw.check(stale, self.at(2026, 12, 19, 14, 50), set()))
        self.assertIsNone(lw.check(stale, self.at(2026, 12, 14, 15, 40), set()))
        self.assertIsNone(lw.check(stale, self.at(2026, 12, 14, 11, 0), set()))

    def test_no_secrets_or_push_in_workflow(self):
        y = (ROOT / ".github" / "workflows" / "live_watchdog.yml").read_text(encoding="utf-8")
        self.assertIn("contents: read", y)
        self.assertNotIn("git push", y)
        self.assertIn('cron: "20 9 * * 1-5"', y)


if __name__ == "__main__":
    unittest.main()
