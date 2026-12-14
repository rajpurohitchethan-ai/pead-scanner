"""2.9.142 February review trackers (scorecard, slippage, near misses, follow-up). Display only."""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pead_plus as pp  # noqa: E402


def closed(sym, kind=None, strategy=None, setup=None, entry=100.0, stop=95.0, exit_=110.0):
    r = {"symbol": sym, "entryDate": "2026-11-02", "entryPrice": entry, "stop": stop, "status": "CLOSED",
         "exitDate": "2026-11-20", "exitPrice": exit_}
    if kind:
        r["entryKind"] = kind
    if strategy:
        r["strategy"] = strategy
    if setup:
        r["setup"] = setup
    return r


class ReviewKind(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(pp.review_kind({"symbol": "A"}), "PEAD")
        self.assertEqual(pp.review_kind({"entryKind": "PEG"}), "PEG")
        self.assertEqual(pp.review_kind({"entryKind": "dv4", "strategy": "DARVAS"}), "DARVAS_4")
        self.assertEqual(pp.review_kind({"entryKind": "D2"}), "PEAD_D2")
        self.assertEqual(pp.review_kind({"strategy": "DARVAS"}), "DARVAS_PB")
        self.assertEqual(pp.review_kind({"setup": "Off-rule by the owner's choice", "strategy": "DARVAS"}), "OFF_RULE")
        self.assertEqual(pp.review_kind({"offRule": True}), "OFF_RULE")


class Scorecard(unittest.TestCase):
    def test_closed_and_open_apart(self):
        raw = [closed("A", exit_=110), closed("B", exit_=95), closed("C", kind="PEG", exit_=105),
               {"symbol": "D", "entryDate": "2026-12-10", "entryPrice": 50, "stop": 45, "strategy": "DARVAS"}]
        sc = pp.review_scorecard(raw, [{"symbol": "D", "rNow": 0.4}])
        rows = {r["kind"]: r for r in sc["rows"]}
        self.assertEqual(rows["PEAD"]["closed"], 2)
        self.assertEqual(rows["PEAD"]["avgR"], 0.5)          # +2R and -1R
        self.assertEqual(rows["PEAD"]["winRate"], 50.0)
        self.assertEqual(rows["PEAD"]["vsBacktestR"], round(0.5 - pp.REVIEW_BACKTEST["PEAD"]["r2426"], 2))
        self.assertEqual(rows["PEG"]["avgR"], 1.0)
        self.assertEqual(rows["DARVAS_PB"]["closed"], 0)
        self.assertEqual(rows["DARVAS_PB"]["open"], 1)
        self.assertEqual(rows["DARVAS_PB"]["openR"], 0.4)
        self.assertIsNone(rows["OFF_RULE"]["backtest"])
        self.assertFalse(rows["PEAD"]["enough"])
        self.assertEqual(sc["closed"], 3)


class Slippage(unittest.TestCase):
    def test_signal_order_and_log(self):
        raw = [{"symbol": "A", "entryDate": "2026-12-10", "entryPrice": 102, "stop": 92, "signalPrice": 100},
               {"symbol": "B", "entryDate": "2026-12-09", "entryPrice": 51, "stop": 46},
               {"symbol": "C", "entryDate": "2026-12-08", "entryPrice": 20, "stop": 18},
               {"symbol": "E", "entryDate": "2026-12-07", "entryPrice": 30, "stop": 27}]
        board = [{"symbol": "B", "date": "2026-12-09", "entry": 50, "at": "15:16"}]
        items = {"C": {"plus": {"plan": {"triggeredOn": "2026-12-08", "entry": 20.2}}}}
        log = {}
        self.assertTrue(pp.slippage_log_merge(log, raw, board, items, "2026-12-13"))
        self.assertEqual(log["rows"]["B|2026-12-09"]["source"], "board 15:16")
        self.assertEqual(log["rows"]["C|2026-12-08"]["source"], "trigger")
        self.assertFalse(pp.slippage_log_merge(log, raw, [], {}, "2026-12-14"))   # kept once the board log rolls over
        v = pp.slippage_view(log, raw)
        rows = {r["symbol"]: r for r in v["rows"]}
        self.assertEqual(rows["A"]["pct"], 2.0)
        self.assertEqual(rows["A"]["r"], 0.2)
        self.assertEqual(rows["B"]["pct"], 2.0)
        self.assertLess(rows["C"]["pct"], 0)
        self.assertEqual([m["symbol"] for m in v["missing"]], ["E"])

    def test_typed_signal_replaces_logged(self):
        log = {"rows": {"B|2026-12-09": {"signal": 50, "source": "board 15:16", "loggedOn": "2026-12-10"}}}
        raw = [{"symbol": "B", "entryDate": "2026-12-09", "entryPrice": 51, "stop": 46, "signalPrice": 50.5}]
        self.assertTrue(pp.slippage_log_merge(log, raw, [], {}, "2026-12-13"))
        self.assertEqual(log["rows"]["B|2026-12-09"]["source"], "signal")


class NearMissDarvasPullback(unittest.TestCase):
    def row(self, **kw):
        r = {"symbol": "X", "close": 100.0, "high": 101.0, "low": 98.0, "ema10": 98.5, "ema20": 96.0, "live": {"hi250": 105.0}}
        r.update(kw)
        r["v2"] = pp.darvas_v2_setup(r["ema10"], r["ema20"], 90.0, 80.0, r["live"]["hi250"], 99.0, r["high"], r["low"],
                                     r["close"], True, True)
        return r

    def test_only_one_near_miss_is_logged(self):
        r = self.row(ema10=97.0)                               # 3.1% above the 10 EMA, everything else fine
        m = pp.darvas_pb_misses(r)
        self.assertEqual([x["rule"] for x in m], ["dist10"])
        nm = pp.near_miss_row("2026-12-11", "X", "DARVAS_PB", m, 100.0, r["v2"]["stop"])
        self.assertEqual(nm["rule"], "dist10")
        self.assertEqual(nm["stop"], r["v2"]["stop"])

    def test_far_or_two_misses_not_logged(self):
        r = self.row(ema10=94.0, ema20=93.0)                   # 6.4% above the 10 EMA: not near
        self.assertIsNone(pp.near_miss_row("d", "X", "DARVAS_PB", pp.darvas_pb_misses(r), 100))
        r = self.row(close=98.4, ema10=97.0)                    # passes everything: no row
        self.assertEqual(pp.darvas_pb_misses(r) if r["v2"]["ok"] else [], [])
        self.assertIsNone(pp.near_miss_row("d", "X", "DARVAS_PB", [], 100))

    def test_market_never_the_miss(self):
        r = self.row(ema10=97.0)
        r["v2"]["why"].append("NIFTY 500 below its 50 EMA")
        self.assertEqual([x["rule"] for x in pp.darvas_pb_misses(r)], ["dist10"])

    def test_structural_fail_skipped(self):
        r = self.row()
        r["v2"]["why"] = ["not Stage 2"]
        self.assertIsNone(pp.darvas_pb_misses(r))


def uptrend(n=240, seed=1):
    rnd = random.Random(seed)
    c, o, h, l, v = [], [], [], [], []
    p = 100.0
    for i in range(n):
        p *= 1.004 + rnd.uniform(-0.006, 0.006)
        op = p * (1 + rnd.uniform(-0.01, 0.01))
        o.append(op)
        c.append(p)
        h.append(max(op, p) * 1.01)
        l.append(min(op, p) * 0.99)
        v.append(200000 + rnd.randint(0, 50000))
    o[-1] = c[-1] * 1.01                                       # yesterday red
    l[-1] = min(l[-1], c[-1] * 0.99)
    h[-1] = max(h[-1], o[-1] * 1.005)
    d = [f"d{i:03d}" for i in range(n)]
    return d, o, h, l, c, v


class NearMissDarvas4(unittest.TestCase):
    def test_zero_misses_iff_dv4_live(self):
        st = pp.dv4_state("X", *uptrend())
        self.assertIsNotNone(st)
        rnd = random.Random(7)
        checked = buys = 0
        for _ in range(3000):
            pc = st["prevClose"]
            price = pc * (1 + rnd.uniform(-0.01, 0.08))
            hi = price * (1 + rnd.uniform(0, 0.03))
            lo = min(price, pc) * (1 - rnd.uniform(0, 0.06))
            q = {"price": price, "high": hi, "low": lo, "volume": st["prevVolume"] * rnd.uniform(0.6, 1.6)}
            m = pp.dv4_misses(st, q)
            if m is None:
                continue
            checked += 1
            live = pp.dv4_live(st, q, True)
            self.assertEqual(m == [], live is not None, (q, m, live))
            buys += live is not None
        self.assertGreater(checked, 500)
        self.assertGreater(buys, 10)

    def test_up_3_5_is_near(self):
        st = pp.dv4_state("X", *uptrend())
        pc = st["prevClose"]
        q = {"price": pc * 1.035, "high": pc * 1.037, "low": pc * 1.0, "volume": st["prevVolume"] * 1.3}
        m = pp.dv4_misses(st, q)
        if m and len(m) == 1:
            self.assertEqual(m[0]["rule"], "up")
            self.assertTrue(m[0]["near"])


class NearMissPeg(unittest.TestCase):
    def test_peg(self):
        bar = {"open": 104.0, "price": 108.0, "high": 109.0, "low": 103.0, "volume": 400000}
        m = pp.peg_misses(bar, 100.0, 100000)
        self.assertEqual([x["rule"] for x in m], ["gap"])
        self.assertTrue(m[0]["near"])
        self.assertIsNone(pp.peg_live(bar, 100.0, 100000))
        bar["open"] = 106.0
        self.assertEqual(pp.peg_misses(bar, 100.0, 100000), [])
        self.assertIsNotNone(pp.peg_live(bar, 100.0, 100000))
        self.assertEqual([x["rule"] for x in pp.peg_misses(bar, 100.0, 100000, evidence=-1)], ["evidence"])


class NearMissPead(unittest.TestCase):
    def item(self, **plan):
        pl = {"signal": "ENTRY_BREAKOUT", "entry": 100.0, "sl": 93.0}
        pl.update(plan)
        return {"symbol": "X", "priceContext": {"lastClose": 102.0},
                "plus": {"plan": pl, "liquidity": {"pass": True}, "grade": {"tier": "A"}, "evidence": {"score": 2},
                         "price": {"stage": {"stage": 2}}}}

    def test_buy_has_no_miss(self):
        self.assertEqual(pp.pead_misses(self.item()), [])

    def test_evidence_one_is_near(self):
        it = self.item()
        it["plus"]["evidence"]["score"] = 1
        m = pp.pead_misses(it)
        self.assertEqual([(x["rule"], x["near"]) for x in m], [("evidence", True)])

    def test_past_trigger(self):
        it = self.item(sl=95.0)
        it["priceContext"]["lastClose"] = 104.0
        self.assertEqual([(x["rule"], x["near"]) for x in pp.pead_misses(it)], [("past", True)])

    def test_hard_blocks(self):
        for k, v in (("regimeBlock", True), ("handsBlock", True), ("signal", "ENTRY_TRIGGERED")):
            self.assertIsNone(pp.pead_misses(self.item(**{k: v})))
        it = self.item()
        it["plus"]["evidence"]["score"] = -1
        self.assertIsNone(pp.pead_misses(it))
        it = self.item()
        it["priceContext"]["lastClose"] = 99.0
        self.assertIsNone(pp.pead_misses(it))


class Followup(unittest.TestCase):
    def test_horizons_market_and_stop(self):
        sessions = [f"2026-11-{d:02d}" for d in range(1, 26)]
        bars = {"A": {"c": [100.0 + i for i in range(25)], "l": [99.0 + i for i in range(25)]},
                "B": {"c": [100.0] * 3 + [90.0] * 22, "l": [100.0] * 3 + [89.0] * 22}}
        idx = {d: 1000.0 + i for i, d in enumerate(sessions)}
        near = {"rows": [{"date": "2026-11-03", "symbol": "B", "setup": "DARVAS_PB", "close": 100.0, "stop": 95.0}]}
        cands = pp.followup_candidates([{"date": "2026-11-01", "stocks": [{"symbol": "A", "rs": 95}, {"symbol": "Z", "rs": 80}]}],
                                       [], near)
        self.assertEqual(len(cands), 2)
        st = {}
        pp.followup_update(st, cands, sessions[:20], {k: {f: x[:20] for f, x in b.items()} for k, b in bars.items()}, idx)
        a = st["rows"]["policy|2026-11-01|A|"]
        self.assertEqual(a["n"]["5"]["ret"], 5.0)
        self.assertEqual(a["n"]["5"]["mkt"], 0.5)
        self.assertEqual(set(a["n"]), {"5", "10"})
        b = st["rows"]["near|2026-11-03|B|DARVAS_PB"]
        self.assertTrue(b["n"]["5"]["stopHit"])
        self.assertEqual(b["n"]["5"]["r"], -1.0)
        self.assertNotIn("20", b["n"])
        # the window moves on: the base sessions drop out, the 20-session horizon still lands on the right day
        pp.followup_update(st, cands, sessions[5:], {k: {f: x[5:] for f, x in b_.items()} for k, b_ in bars.items()}, idx)
        self.assertEqual(a["n"]["20"]["ret"], 20.0)
        self.assertEqual(b["n"]["20"]["ret"], -10.0)
        v = pp.followup_view(st)
        g = {x["group"]: x for x in v["groups"]}
        self.assertEqual(g["policy"]["d5"]["n"], 1)
        self.assertEqual(g["near:DARVAS_PB"]["d5"]["stopHitPct"], 100.0)

    def test_near_miss_merge_once(self):
        log = {}
        r = {"date": "2026-12-11", "symbol": "X", "setup": "PEG", "rule": "gap"}
        self.assertEqual(pp.near_miss_merge(log, [r, dict(r)]), 1)
        self.assertEqual(pp.near_miss_merge(log, [r]), 0)
        v = pp.near_miss_view(log)
        self.assertEqual(v["bySetup"], {"PEG": 1})


if __name__ == "__main__":
    unittest.main()


class BookedRTests(unittest.TestCase):
    def test_part_sell_banks_r_on_open_trade(self):
        """2.9.151: MARSONS sold 48% at 190.06 (entry 172.74, stop 159.37): 0.48 x 1.2954R = 0.62R banked."""
        import pead_plus as pp
        pos = {"symbol": "MARSONS", "entryDate": "2026-12-10", "entryPrice": 172.74, "stop": 159.37, "status": "OPEN",
               "partialExits": [{"date": "2026-12-14", "price": 190.06, "fraction": 0.48}]}
        sc = pp.review_scorecard([pos], [{"symbol": "MARSONS", "rNow": 1.2}])
        row = next(r for r in sc["rows"] if r["open"])
        self.assertEqual(row["openTrades"][0]["bookedR"], 0.62)
        self.assertEqual(row["openBookedR"], 0.62)
        self.assertEqual(row["openR"], 1.2)
        self.assertTrue(all(r["openBookedR"] is None for r in sc["rows"] if not r["open"]))

