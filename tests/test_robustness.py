"""Engine 2.9.4 regression tests: run guard and the 10 Oct 2026 data audit."""
import sys
import unittest
import json
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pead_v2 as p  # noqa: E402


class HttpError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.status_code = status


class RunGuardTests(unittest.TestCase):
    """9 Oct 23:58 run: NSE stopped answering, every call waited out the
    library's retries, the job hit the 60-minute kill and the hour was lost."""

    def setUp(self):
        p.RUN_GUARD.reset()
        self.sleep = mock.patch.object(p.time, "sleep", lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()
        p.RUN_GUARD.reset()

    def test_host_switched_off_after_repeated_outage_failures(self):
        calls = {"n": 0}

        def down():
            calls["n"] += 1
            raise TimeoutError("read timeout")

        for _ in range(10):
            with self.assertRaises(Exception):
                p.with_retry(down, source="NSE_PRICE")
        self.assertIn("NSE", p.RUN_GUARD.down)
        # Once off, calls fail fast without touching the network.
        self.assertEqual(calls["n"], p.SOURCE_BREAKER_ATTEMPTS)
        with self.assertRaises(p.SourceSkipped):
            p.with_retry(down, source="NSE")
        # Other hosts are unaffected.
        self.assertEqual(p.with_retry(lambda: 7, source="BSE"), 7)

    def test_missing_pages_do_not_trip_the_breaker(self):
        def missing():
            raise HttpError(404)

        for _ in range(20):
            with self.assertRaises(HttpError):
                p.with_retry(missing, source="NSE")
        self.assertNotIn("NSE", p.RUN_GUARD.down)

    def test_success_resets_the_streak(self):
        for _ in range(3):
            with self.assertRaises(TimeoutError):
                p.with_retry(lambda: (_ for _ in ()).throw(TimeoutError()), source="BSE")
        p.with_retry(lambda: 1, source="BSE")
        self.assertEqual(p.RUN_GUARD.streak["BSE"], 0)
        self.assertNotIn("BSE", p.RUN_GUARD.down)

    def test_slow_failures_trip_on_time(self):
        p.RUN_GUARD.failed("NSE", TimeoutError(), p.SOURCE_BREAKER_FAIL_SEC + 1)
        self.assertIn("NSE", p.RUN_GUARD.down)

    def test_budget_spent_skips_calls(self):
        p.RUN_GUARD.reset(started=p.time.monotonic() - p.RUN_BUDGET_SEC - 1)
        with self.assertRaises(p.SourceSkipped):
            p.with_retry(lambda: 1, source="BSE")
        self.assertTrue(p.RUN_GUARD.summary()["budgetHit"])
        self.assertFalse(p._yahoo_budget("price", 99))

    def test_calls_without_source_are_unguarded(self):
        p.RUN_GUARD.reset(started=p.time.monotonic() - p.RUN_BUDGET_SEC - 1)
        self.assertEqual(p.with_retry(lambda: 3), 3)


def bse_row(code, dt, headline, name="Test Co"):
    return {"SCRIP_CD": code, "DT_TM": dt, "NEWS_DT": dt, "HEADLINE": headline, "NEWSSUB": f"{name} - {code} - Result",
            "MORE": "", "SLONGNAME": name, "CATEGORYNAME": "Result"}


class _StoreCase(unittest.TestCase):
    def setUp(self):
        import json
        import tempfile
        self.td = tempfile.TemporaryDirectory()
        root = Path(self.td.name)
        self.raw = root / "raw"
        (self.raw / "bse" / "DISCOVERY").mkdir(parents=True)
        (self.raw / "bse" / "DISCOVERY" / "result_announcements-x.json").write_text(json.dumps(self.rows()))
        self.store = p.EventStore(root / "events")

    def rows(self):
        return []

    def tearDown(self):
        self.td.cleanup()

    def make(self, code, fields, state):
        e = self.store.ensure_event(security={"symbol": f"S{code}", "bseCode": str(code)}, period_end=date(2026, 9, 30))
        for f, v, src in fields:
            self.store.merge_field(e, f, v, source=src)
        e["state"] = state
        self.store.save(e)
        return e["eventId"]


from datetime import date, timedelta  # noqa: E402


class InferredPeriodTests(_StoreCase):
    """NATURO: "Revised Outcome Of The Board Meeting Held On Thursday, November
    20, 2025", filed 9 Oct 2026, was shown as a declared Q2 FY27 result."""
    HEADLINE = "Revised Outcome Of The Board Meeting Held On Thursday, November 20, 2025"

    def rows(self):
        return [bse_row(543579, "2026-10-09T14:45:47.217", self.HEADLINE, "Naturo Indiabull Ltd")]

    def test_inferred_period_filing_does_not_declare(self):
        c = p.normalize_bse_announcement(self.rows()[0])
        self.assertEqual(c["periodSource"], "INFERRED_FROM_FILING_DATE")
        self.assertEqual(p.apply_discovery(self.store, p.SymbolMaster(), c, None), {})
        self.assertEqual(self.store.all(), [])

    def test_declaration_resting_on_inferred_evidence_is_revoked(self):
        eid = self.make(543579, [("results_released", True, "BSE_RESULT_ANNOUNCEMENT"),
                                 ("filing_timestamp", "2026-10-09T14:45:47+05:30", "BSE_RESULT_ANNOUNCEMENT")],
                        "RESULT_FILED")
        stats = p.integrity_pass(self.store, today=date(2026, 10, 10), raw_root=self.raw)
        e = self.store.load(eid)
        self.assertIsNot(p.boolish(self.store.value(e, "results_released")), True)
        self.assertIn("ONLY_DATE_INFERRED_EVIDENCE", stats["revocations"][0]["reasons"])


class LateEarlierQuarterMeetingTests(_StoreCase):
    """SRUSTEELS met on 9 Oct 2026 for its June-2026 results; the BSE calendar
    row (no period) put that date on the Q2 event as a result due that day."""

    def rows(self):
        return [bse_row(540914, "2026-10-09T16:13:02.943", "Unaudited Financial Results for Quarter ended 30th June 2026")]

    def test_calendar_date_detached_and_not_reapplied(self):
        cal = p.normalize_bse_calendar({"scrip_Code": "540914", "short_name": "SRUSTEELS", "meeting_date": "09 Oct 2026"})
        eid = p.apply_discovery(self.store, p.SymbolMaster(), cal, None)["eventId"]
        self.assertEqual(self.store.value(self.store.load(eid), "result_date"), "2026-10-09")
        stats = p.integrity_pass(self.store, today=date(2026, 10, 10), raw_root=self.raw)
        e = self.store.load(eid)
        self.assertIsNone(self.store.value(e, "result_date"))
        self.assertIsNot(p.boolish(self.store.value(e, "results_released")), True)
        self.assertEqual(stats.get("calendarDatesDetached"), 1)
        p.apply_discovery(self.store, p.SymbolMaster(), cal, None)
        self.assertEqual(len(self.store.all()), 1)
        self.assertIsNone(self.store.value(self.store.load(eid), "result_date"))
        # A later, genuine Q2 meeting date is accepted.
        cal2 = p.normalize_bse_calendar({"scrip_Code": "540914", "short_name": "SRUSTEELS", "meeting_date": "12 Nov 2026"})
        p.apply_discovery(self.store, p.SymbolMaster(), cal2, None)
        self.assertEqual(self.store.value(self.store.load(eid), "result_date"), "2026-11-12")

    def test_q2_meeting_with_no_earlier_filing_is_kept(self):
        eid = self.make(777777, [("result_date", "2026-10-09", "BSE_RESULT_ANNOUNCEMENT")], "SCHEDULED")
        p.integrity_pass(self.store, today=date(2026, 10, 10), raw_root=self.raw)
        self.assertEqual(self.store.value(self.store.load(eid), "result_date"), "2026-10-09")


class PatModelQoQTests(unittest.TestCase):
    """HATHWAYB 0.04 -> -0.10 Cr was published as "-350.0% profit"."""

    def test_profit_to_loss_has_no_ordinary_percent(self):
        self.assertIsNone(p.pat_change_pct(-0.10, 0.04))
        self.assertEqual(p.pat_trend(-0.10, 0.04)[0], "DETERIORATION")
        self.assertIsNone(p.pat_change_pct(-3.8, 0.02))
        self.assertIsNone(p.pat_change_pct(-1.0, -2.0))
        self.assertAlmostEqual(p.pat_change_pct(12.0, 10.0), 20.0)

    def _listing(self):
        return [{"periodEnd": pe, "fromDate": fd, "basis": "STANDALONE", "cumulative": False, "xbrlUrl": u, "filedAt": None}
                for pe, fd, u in (("2025-09-30", "2025-07-01", "ya"), ("2026-06-30", "2026-04-01", "pq"))]

    def test_comparatives_use_pat_model_and_exact_values(self):
        # INDBANK: PAT Rs 16,149k / 18,556k (year ago) / 23,753k (last quarter).
        C = {"revenue": "rev", "pat": "pat"}
        docs = {"ya": (10.0, 1.8556), "pq": (11.0, 2.3753)}
        fetch = lambda u, pe: {"revenue_cr": docs[u][0], "pat_cr": round(docs[u][1], 2),
                               "_meta": {"concepts": C, "exact": {"revenue_cr": docs[u][0], "pat_cr": docs[u][1]}}}
        parsed = {"revenue_cr": 10.5, "pat_cr": 1.61, "_meta": {"concepts": C, "exact": {"revenue_cr": 10.5, "pat_cr": 1.6149}}}
        p.fill_comparatives_from_listing(parsed, self._listing(), date(2026, 9, 30), "STANDALONE", fetch)
        self.assertEqual(parsed["pat_yoy_pct"], -12.97)       # -13.44 from rounded crores
        self.assertEqual(parsed["pat_qoq_pct"], -32.01)       # -32.35 from rounded crores

        docs["pq"] = (11.0, 0.04)
        parsed = {"revenue_cr": 10.5, "pat_cr": -0.1, "_meta": {"concepts": C}}
        p.fill_comparatives_from_listing(parsed, self._listing(), date(2026, 9, 30), "STANDALONE", fetch)
        self.assertIsNone(parsed["pat_qoq_pct"])
        self.assertEqual(parsed["pat_qoq_trend"], "DETERIORATION")
        # The unit check still sees the size of the swing.
        self.assertEqual(parsed["_meta"]["patQoQRawPct"], -350.0)


class ExchangeZeroPlaceholderTests(unittest.TestCase):
    """NSE sends pdSectorPe "0" (RALLIS, WESTLIFE, COFFEEDAY) and BSE ROE/OPM
    "0.00" (TIAANC, GOLKONDA) when it has no figure; missing is not zero."""

    def test_parsers_return_null(self):
        self.assertIsNone(p.parse_nse_quote({"metadata": {"pdSectorPe": "0", "pdSymbolPe": "25.1"}})["sector_pe"])
        m = p.parse_bse_meta({"PE": "0", "ROE": "0.00", "OPM": "0.00"})
        self.assertIsNone(m["roe_pct"])
        self.assertIsNone(m["exchange_opm_ttm_pct"])
        self.assertEqual(p.parse_bse_meta({"OPM": "-4.5"})["exchange_opm_ttm_pct"], -4.5)

    def test_stored_zeros_publish_as_null(self):
        import pead_plus as pp
        v = pp.valuation_view(20, 0.0, 0.0, 10)
        self.assertIsNone(v["sectorPe"])
        self.assertIsNone(v["roe"])
        self.assertIsNone(v["peVsSector"])
        self.assertIsNone(p.nonzero(0.0))
        self.assertEqual(p.nonzero(-3.2), -3.2)



def _frame(closes, start, vols=None):
    import pandas as pd
    from datetime import timedelta
    rows, d = [], start
    for i, c in enumerate(closes):
        while d.weekday() >= 5:
            d += timedelta(days=1)
        rows.append({"Date": pd.Timestamp(d), "Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c,
                     "Volume": (vols[i] if vols else 1000)})
        d += timedelta(days=1)
    return pd.DataFrame(rows)


class Q1IntradayWindowTests(unittest.TestCase):
    """GMBREW's Q1 result was filed 09 Jul 12:04 (market hours): the replay
    measured 09 Jul close -> 10 Jul close (-2.66%, RVOL 1.9) instead of
    08 Jul close -> 10 Jul close (-2.07%, RVOL 19 on the filing day)."""

    def test_two_session_window(self):
        import pead_plus as pp
        closes = [100.0] * 30 + [98.0, 96.0] + [96.0] * 10
        vols = [1000] * 30 + [20000, 1500] + [1000] * 10
        f = _frame(closes, date(2026, 5, 25), vols)
        d1, d2 = f["Date"].iloc[30].date(), f["Date"].iloc[31].date()
        one = pp.extended_features(f, None, released=False, q1_reaction_date=d2)
        two = pp.extended_features(f, None, released=False, q1_reaction_date=d2, q1_window_start=d1)
        self.assertEqual(one["q1_reaction_return_pct"], -2.04)    # old: from the filing day's close
        self.assertEqual(two["q1_reaction_return_pct"], -4.0)     # from the close before the filing day
        self.assertEqual(two["q1_reaction_rvol"], 20.0)           # filing-day volume counts


class StaleRunUpTests(unittest.TestCase):
    """ALSTONE (no trades since May) showed 5D / 10D 0.0% from months-old closes."""

    def test_untraded_scrip_has_no_run_up(self):
        old = _frame([50.0] * 40, date(2026, 3, 2))
        m = p.price_metrics(old, None)
        self.assertIsNone(m["pre_result_5d_pct"])
        self.assertTrue(m["_preResultStale"])

    def test_recent_prices_keep_run_up(self):
        from datetime import timedelta
        today = p.now_ist().date()
        fresh = _frame([100.0 + i for i in range(40)], today - timedelta(days=58))
        m = p.price_metrics(fresh, None)
        self.assertIsNotNone(m["pre_result_5d_pct"])
        self.assertFalse(m["_preResultStale"])

    def test_stored_stale_values_are_withdrawn(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            store = p.EventStore(Path(td) / "events")
            e = store.ensure_event(security={"symbol": "ALSTONE", "bseCode": "1"}, period_end=date(2026, 9, 30))
            store.merge_field(e, "pre_result_5d_pct", 0.0, source="BSE_PRICE")
            m = p.price_metrics(_frame([50.0] * 40, date(2026, 3, 2)), None)
            self.assertTrue(p.drop_stale_pre_result(store, e, m))
            self.assertIsNone(store.value(e, "pre_result_5d_pct"))
            self.assertNotIn("_preResultStale", m)



class NseSeriesFallbackTests(unittest.TestCase):
    """KABRAEXTRU's EQ history stopped on 30 Sep 2026 and its EQ quote was all
    nulls: the stock trades in another series (BE, trade-to-trade)."""

    class Client:
        def __init__(self, eq_end, active):
            self.eq_end, self.active, self.calls = eq_end, active, []

        def fetch_equity_historical_data(self, symbol, from_date=None, to_date=None, series="eq"):
            from datetime import timedelta
            self.calls.append(series)
            if series == "eq":
                d0 = self.eq_end - timedelta(days=3)
                return [{"mtimestamp": (d0 + timedelta(days=i)).strftime("%d-%b-%Y"), "chClosingPrice": 100 + i,
                         "chSeries": "EQ"} for i in range(4)]
            return [{"mtimestamp": "06-Oct-2026", "chClosingPrice": 120, "chSeries": "BE"},
                    {"mtimestamp": "09-Oct-2026", "chClosingPrice": 121, "chSeries": "BE"}]

        def equity_meta_info(self, symbol):
            self.calls.append("meta")
            return {"symbol": symbol, "activeSeries": self.active}

    def adapter(self, client):
        a = p.NSEAdapter.__new__(p.NSEAdapter)
        a.client = client
        a.ctx = mock.Mock()
        a.ctx.raw.save.return_value = "raw/ref"
        return a

    def setUp(self):
        p.RUN_GUARD.reset()
        p._EXTRA_CALLS_USED["n"] = 0
        self.sleep = mock.patch.object(p.time, "sleep", lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()

    def test_stale_eq_history_is_extended_with_active_series(self):
        c = self.Client(date(2026, 9, 30), ["BE"])
        a = self.adapter(c)
        rows, _ = a.history("KABRAEXTRU", date(2025, 8, 1), date(2026, 10, 10), "e1")
        self.assertEqual(a.last_series, "BE")
        self.assertEqual(p.nse_rows_last_date(rows), date(2026, 10, 9))
        self.assertEqual(len(rows), 6)
        saved = a.ctx.raw.save.call_args[0][3]
        self.assertEqual(saved, rows)          # one combined payload for replays

    def test_fresh_eq_history_needs_no_extra_calls(self):
        c = self.Client(date(2026, 10, 9), ["EQ"])
        a = self.adapter(c)
        a.history("TCS", date(2025, 8, 1), date(2026, 10, 10), "e2")
        self.assertEqual(c.calls, ["eq"])
        self.assertEqual(a.last_series, "EQ")

    def test_untraded_stock_without_other_series(self):
        c = self.Client(date(2026, 3, 18), [])
        a = self.adapter(c)
        rows, _ = a.history("VIJIFIN", date(2025, 8, 1), date(2026, 10, 10), "e3")
        self.assertEqual(c.calls, ["eq", "meta"])
        self.assertIsNone(a.last_series)
        self.assertEqual(len(rows), 4)

    def test_quote_uses_series(self):
        client = mock.Mock()
        client.quote.return_value = {"x": 1}
        a = self.adapter(client)
        a.quote("KABRAEXTRU", "e1", series="BE")
        client.quote.assert_called_with("KABRAEXTRU", series="be")


class ProvenanceTests(unittest.TestCase):
    """GMBREW showed standalone figures but its fields still pointed at the
    consolidated XBRL (same numbers, so force_field skipped the write)."""

    def test_same_value_new_document_updates_provenance(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            store = p.EventStore(Path(td) / "events")
            e = store.ensure_event(security={"symbol": "GMBREW"}, period_end=date(2026, 9, 30))
            store.force_field(e, "revenue_cr", 860.62, source="NSE_XBRL", raw_ref="cons.xml", note="basis=CONSOLIDATED")
            self.assertTrue(store.force_field(e, "revenue_cr", 860.62, source="NSE_XBRL", raw_ref="stand.xml",
                                              note="basis=STANDALONE"))
            meta = e["fields"]["revenue_cr"]
            self.assertEqual((meta["rawRef"], meta["note"]), ("stand.xml", "basis=STANDALONE"))
            self.assertFalse(e.get("fieldHistory"))
            self.assertFalse(store.force_field(e, "revenue_cr", 860.62, source="NSE_XBRL", raw_ref="stand.xml",
                                               note="basis=STANDALONE"))



class ReparsedSnapshotTests(unittest.TestCase):
    """After the PAT-model fix re-parsed HATHWAYB's BSE table, the snapshot no
    longer had pat_qoq_pct but the visible field kept the old -350.0."""

    def test_field_missing_from_applied_snapshot_is_cleared(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            store = p.EventStore(Path(td) / "events")
            e = store.ensure_event(security={"symbol": "HATHWAYB"}, period_end=date(2026, 9, 30))
            base = {"revenue_cr": 0.51, "pat_cr": -0.10, "revenue_qoq_pct": -10.53,
                    "_meta": {"periodEnd": "2026-09-30", "revenueDefinition": "BSE_SNAPSHOT_REVENUE",
                              "concepts": {"revenue": "Revenue", "pat": "Net Profit"}}}
            old = dict(base, pat_qoq_pct=-350.0)
            p.store_financial_snapshot(e, "BSE_RESULTS_SNAPSHOT", old, raw_ref="r1")
            p.apply_financial_snapshots(store, e)
            self.assertEqual(store.value(e, "pat_qoq_pct"), -350.0)
            new = dict(base, pat_qoq_trend="DETERIORATION")
            p.store_financial_snapshot(e, "BSE_RESULTS_SNAPSHOT", new, raw_ref="r1")
            p.apply_financial_snapshots(store, e)
            self.assertIsNone(store.value(e, "pat_qoq_pct"))
            self.assertEqual(store.value(e, "pat_qoq_trend"), "DETERIORATION")
            self.assertEqual(store.value(e, "pat_cr"), -0.10)



class TradingViewEmbedTests(unittest.TestCase):
    """2.9.5: TradingView's embed shows BSE (EOD) but not NSE, and only BSE's
    own ticker resolves (BSE:532540 -> "This symbol doesn't exist")."""

    def test_embed_symbol_needs_bse_ticker(self):
        self.assertEqual(p.screener_links({"nseSymbol": "TCS", "bseSymbol": "TCS", "bseCode": "532540"})["tvEmbed"], "BSE:TCS")
        self.assertIsNone(p.screener_links({"nseSymbol": "NSEONLY"})["tvEmbed"])
        self.assertIsNone(p.screener_links({"symbol": "X", "bseCode": "500001"})["tvEmbed"])



class HalfYearOnlyFilingTests(unittest.TestCase):
    """CORDELIA's Sep-2026 XBRL carries only the Apr-Sep (six-month) figure.
    Not a parse failure: the self-check flagged it red as "not parsed"."""

    def test_half_year_only_document(self):
        import pead_plus as pp
        blob = (Path(__file__).parent / "fixtures" / "nse" / "CORDELIA_H1_2026-09-30.xml").read_bytes()
        out = p.parse_xbrl_financials([blob], date(2026, 9, 30))
        issues = out.get("_meta", {}).get("issues") or []
        self.assertIn("HALF_YEAR_ONLY", issues)
        self.assertIsNone(out.get("revenue_cr"))      # no quarter figure invented from H1
        items = [{"symbol": "CORDELIA", "resultsReleased": True, "resultDate": "2026-10-09", "halfYearOnly": True,
                  "fundamentalSnapshot": {}, "plus": {"price": {"last_session": "2026-10-09"}}}]
        audit = pp.self_audit(items, {"asOf": "2026-10-09"}, {}, date(2026, 10, 11))
        bad = [c for c in audit["checks"] if c["status"] == "FAIL"]
        self.assertEqual(bad, [])


    def test_suspect_figures_warn_not_fail(self):
        import pead_plus as pp
        items = [{"symbol": "LCCINFOTEC", "resultsReleased": True, "resultDate": "2026-10-08",
                  "financialIssues": ["EXTREME_REVENUE_YOY", "UNIT_SUSPECT"], "fundamentalSnapshot": {},
                  "plus": {"price": {"last_session": "2026-10-09"}}}]
        audit = pp.self_audit(items, {"asOf": "2026-10-09"}, {}, date(2026, 10, 11))
        st = {c["check"]: c["status"] for c in audit["checks"]}
        self.assertEqual(st["Declared results withheld as suspect figures"], "WARN")
        self.assertEqual(st["Declared results have revenue/profit (filed 2+ days ago)"], "OK")



class Audit11OctTests(unittest.TestCase):
    """Second audit (11 Oct 2026)."""

    def setUp(self):
        p.RUN_GUARD.reset()
        p._SERIES_CALLS["n"] = 0
        self.sleep = mock.patch.object(p.time, "sleep", lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()

    def _adapter(self, client):
        a = p.NSEAdapter.__new__(p.NSEAdapter)
        a.client, a.ctx = client, mock.Mock()
        a.ctx.raw.save.return_value = "raw/ref"
        return a

    def test_gap_in_eq_history_fetches_be(self):
        # FAIRCHEMOR: EQ rows jump from 03 Jul to 05 Oct 2026 (stock was in BE).
        calls = []

        def hist(symbol, from_date=None, to_date=None, series="eq"):
            calls.append(series)
            if series == "eq":
                return [{"mtimestamp": d, "chClosingPrice": 100} for d in ("02-Jul-2026", "03-Jul-2026", "05-Oct-2026", "09-Oct-2026")]
            return [{"mtimestamp": d, "chClosingPrice": 90} for d in ("06-Jul-2026", "15-Sep-2026", "01-Oct-2026")]
        c = mock.Mock(spec=["fetch_equity_historical_data"])
        c.fetch_equity_historical_data.side_effect = hist
        a = self._adapter(c)
        rows, _ = a.history("FAIRCHEMOR", date(2025, 8, 1), date(2026, 10, 10), "e")
        self.assertEqual(calls, ["eq", "be"])
        self.assertEqual(len(rows), 7)
        self.assertEqual(a.last_series, "EQ")

    def test_known_series_used_without_meta_call(self):
        # VIJIFIN trades in BE; the stored series is reused directly.
        calls = []

        def hist(symbol, from_date=None, to_date=None, series="eq"):
            calls.append(series)
            return ([{"mtimestamp": "18-Mar-2026", "chClosingPrice": 3.18}] if series == "eq"
                    else [{"mtimestamp": "09-Oct-2026", "chClosingPrice": 13.46}])
        c = mock.Mock(spec=["fetch_equity_historical_data", "equity_meta_info"])
        c.fetch_equity_historical_data.side_effect = hist
        a = self._adapter(c)
        rows, _ = a.history("VIJIFIN", date(2025, 8, 1), date(2026, 10, 10), "e", series_hint="BE")
        self.assertEqual(calls, ["eq", "be"])
        c.equity_meta_info.assert_not_called()
        self.assertEqual(p.nse_rows_last_date(rows), date(2026, 10, 9))

    def test_run_up_and_q1_replay_never_span_a_gap(self):
        import pead_plus as pp
        import pandas as pd
        from datetime import timedelta
        ds = [date(2026, 6, 1) + timedelta(days=i) for i in range(40) if (date(2026, 6, 1) + timedelta(days=i)).weekday() < 5]
        later = [p.now_ist().date() - timedelta(days=k) for k in range(12, 0, -1)]
        later = [d for d in later if d.weekday() < 5]
        f = pd.DataFrame([{"Date": pd.Timestamp(d), "Open": 100, "High": 101, "Low": 99, "Close": 100 if d in ds else 130,
                           "Volume": 1000} for d in ds + later])
        m = p.price_metrics(f, None)
        self.assertIsNone(m["pre_result_20d_pct"])        # 20 sessions back crosses the gap
        x = pp.extended_features(f, None, released=False, q1_reaction_date=date(2026, 8, 13))
        self.assertNotIn("q1_reaction_return_pct", x)       # TIGERLOGS: reaction day missing
        import tempfile
        with tempfile.TemporaryDirectory() as td:   # stored FAIRCHEMOR +31% run-up is withdrawn
            store = p.EventStore(Path(td) / "events")
            e = store.ensure_event(security={"symbol": "FAIRCHEMOR"}, period_end=date(2026, 9, 30))
            store.merge_field(e, "pre_result_20d_pct", 31.37, source="NSE_PRICE")
            self.assertTrue(p.drop_stale_pre_result(store, e, p.price_metrics(f, None)))
            self.assertIsNone(store.value(e, "pre_result_20d_pct"))

    def test_concall_notice_date_from_file_name(self):
        import pead_plus as pp
        from datetime import datetime
        filings = [  # NSE lists newest first
            {"filedAt": datetime(2026, 10, 1, 17, 23), "url": "https://x/CRAMC_01102026172256_Investor_Meet_October_12_2026.pdf",
             "text": "Analysts/Institutional Investor Meet/Con. Call Updates Intimation under Regulation 30"},
            {"filedAt": datetime(2026, 9, 22, 18, 16), "url": "https://x/CRAMC_22092026181511_InvestorMeet_28092026.pdf",
             "text": "Analysts/Institutional Investor Meet/Con. Call Updates the Management will meet investors"},
        ]
        c = pp.concall_status(filings, date(2026, 10, 9), date(2026, 10, 12))
        self.assertEqual((c["status"], c["callDate"]), ("SCHEDULED", "2026-10-12"))
        self.assertIn("October_12", c["noticeUrl"])

    def test_past_meeting_date_does_not_replace_future_one(self):
        import tempfile
        rows = [{"bm_symbol": "BSHSL", "bm_date": "15-Oct-2026", "bm_purpose": "Board Meeting Intimation",
                 "bm_desc": "Board Meeting to be held on 15-Oct-2026 to consider the Half Yearly Unaudited Financial results"},
                {"bm_symbol": "BSHSL", "bm_date": "10-Oct-2026", "bm_purpose": "Financial Results",
                 "bm_desc": "To consider and approve the financial results for the period ended September 30, 2026"}]
        with tempfile.TemporaryDirectory() as td, mock.patch.object(p, "now_ist", lambda: p.datetime(2026, 10, 11, 9, 0)):
            store = p.EventStore(Path(td) / "events")
            for r in rows:
                c = p.normalize_nse_meeting(r)
                self.assertIsNotNone(c)
                e = p.apply_discovery(store, p.SymbolMaster(), c, None)
            self.assertEqual(store.value(store.load(e["eventId"]), "result_date"), "2026-10-15")

    def test_breadth_ignores_untraded(self):
        import pead_plus as pp
        items = [{"priceContext": {"lastClose": 10}, "plus": {"price": {"ema21": 20, "ema63": 20, "last_session": "2021-03-22"}}},
                 {"priceContext": {"lastClose": 30}, "plus": {"price": {"ema21": 20, "ema63": 20, "last_session": "2026-10-09"}}}]
        b = pp.market_internals(items, None, date(2026, 10, 11))["breadth"]
        self.assertEqual((b["n"], b["above21Pct"]), (1, 100.0))



class GrowthLensAndSectorChecklistTests(unittest.TestCase):
    """2.9.8: QoQ / YoY / YTD lens and the 5-question sector checklist."""

    def test_ytd_from_filing_and_year_ago_document(self):
        # TCS Q2 FY27: Apr-Sep revenue 1,45,463 Cr; last year's from last year's filing.
        C = {"revenue": "rev", "pat": "pat"}
        parsed = {"revenue_cr": 73188.0, "pat_cr": 13884.0, "ytd_revenue_cr": 145463.0, "ytd_pat_cr": 26662.0,
                  "_meta": {"concepts": C}}
        other = {"revenue_cr": 65799.0, "pat_cr": 12075.0, "ytd_revenue_cr": 129236.0, "ytd_pat_cr": 24313.0,
                 "_meta": {"concepts": C}}
        listing = [{"periodEnd": "2025-09-30", "fromDate": "2025-07-01", "basis": "CONSOLIDATED", "cumulative": False,
                    "xbrlUrl": "ya", "filedAt": None}]
        p.fill_comparatives_from_listing(parsed, listing, date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: other)
        self.assertEqual(parsed["ytd_revenue_yoy_pct"], 12.56)
        self.assertEqual(parsed["ytd_pat_yoy_pct"], 9.66)

    def test_low_base_and_acceleration_notes(self):
        import pead_plus as pp
        L = pp.growth_lens(12.3, 70.2, 73.5, 21.8, 405.2, 399.0)   # POONAWALLA
        self.assertTrue(any("low base" in n for n in L["notes"]))
        L = pp.growth_lens(1.3, 11.2, 12.6, 4.0, 15.0, 9.7)        # TCS
        self.assertTrue(any("speeding up" in n for n in L["notes"]))
        self.assertIsNone(pp.growth_lens(None, None, None, None, None, None))
        L = pp.growth_lens(15.0, 38.3, 36.5, 8.0, 22.5, 34.8)      # PREMIERPOL: profit slowing, not "consistent"
        self.assertFalse(any("Consistent" in n for n in L["notes"]))

    def _it(self, sym, sector, rev, pat, prev, released=True, last=110, ema=100):
        return {"symbol": sym, "resultsReleased": released, "revenueYoY": rev, "patYoY": pat,
                "priceContext": {"lastClose": last},
                "plus": {"sectorKey": sector, "liquidity": {"pass": True}, "growth": {"prevRevenueYoY": prev},
                         "margins": {}, "price": {"ema63": ema, "last_session": "2026-10-09"}}}

    def test_sector_checklist_and_execution(self):
        import pead_plus as pp
        items = [self._it("A", "IT", 12, 15, 8), self._it("B", "IT", 10, 9, 7), self._it("C", "IT", 14, 20, 9),
                 self._it("D", "IT", 4, -2, 6), self._it("E", "IT", None, None, None, released=False)]
        sectors = {"IT": {"sector": "IT", "relativeToMarket": 5.0}}
        pp.sector_checklists(items, sectors, date(2026, 10, 11))
        cl = sectors["IT"]["checklist"]
        st = {c["key"]: c["status"] for c in cl["checks"]}
        self.assertEqual(st["orders"], "na")                  # never invented
        self.assertEqual(st["demand"], "ok")                  # median 11.0 vs 7.5 last quarter
        self.assertEqual(st["peers"], "ok")
        self.assertEqual(st["market"], "ok")
        self.assertEqual((cl["score"], cl["measured"]), (4, 4))
        self.assertEqual(items[3]["plus"]["execution"]["label"], "BEHIND")
        self.assertEqual(items[2]["plus"]["execution"]["label"], "AHEAD")

    def test_too_few_reports_is_not_scored(self):
        import pead_plus as pp
        items = [self._it("A", "FMCG", 12, 15, 8)]
        sectors = {"FMCG": {"sector": "FMCG", "relativeToMarket": -3.0}}
        pp.sector_checklists(items, sectors, date(2026, 10, 11))
        st = {c["key"]: c["status"] for c in sectors["FMCG"]["checklist"]["checks"]}
        self.assertEqual((st["demand"], st["earnings"], st["peers"]), ("na", "na", "na"))



class LiveQuoteTests(unittest.TestCase):
    """NSE's getSymbolData quote keeps the last price under orderBook; reading
    priceInfo.lastPrice gave None, so no live price was ever stored."""

    def test_last_price_from_real_quote(self):
        import json
        q = json.loads((Path(__file__).parent / "fixtures" / "nse" / "quote_PREMIERPOL_2026-10-13.json").read_text())
        self.assertEqual(p.quote_last_price(q), 109.12)
        self.assertEqual(p.quote_last_price({"priceInfo": {"lastPrice": 50.5}}), 50.5)
        self.assertIsNone(p.quote_last_price({"priceInfo": {}, "orderBook": {}}))


class OwnersZeroComparativeTests(unittest.TestCase):
    """SWANDEF Q2 FY27 (13 Oct 2026): last year's consolidated filing put the
    owners' PAT line at 0 (profit for period -19.86 Cr), so its parse used the
    total-profit concept and fill_comparatives_from_listing refused it as a
    "different concept". The card showed no PAT change at all instead of
    TURNAROUND (loss -> profit). This year's owners line equals total profit
    (no minority interest), so the two concepts are the same number."""

    def _parse(self, name, pe):
        blob = (Path(__file__).parent / "fixtures" / "nse" / name).read_bytes()
        return p.parse_xbrl_financials([blob], pe)

    def _listing(self):
        return [{"periodEnd": "2025-09-30", "fromDate": "2025-07-01", "basis": "CONSOLIDATED", "cumulative": False,
                 "xbrlUrl": "ya"}]

    def test_turnaround_against_owners_zero_year_ago_filing(self):
        cur = self._parse("SWANDEF_CONS_2026-09-30.xml", date(2026, 9, 30))
        ya = self._parse("SWANDEF_CONS_2025-09-30.xml", date(2025, 9, 30))
        self.assertIn("OWNERS_PAT_ZERO_USED_TOTAL", ya["_meta"]["issues"])
        self.assertAlmostEqual(ya["pat_cr"], -19.86, places=2)
        self.assertIsNone(cur["prior_year_pat_cr"])
        p.fill_comparatives_from_listing(cur, self._listing(), date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: ya)
        self.assertEqual(cur["prior_year_pat_cr"], -19.86)
        self.assertEqual(cur["pat_trend"], "TURNAROUND")
        self.assertIsNone(cur["pat_yoy_pct"])                  # no % across a loss
        self.assertAlmostEqual(cur["revenue_yoy_pct"], 73.99, places=2)

    def test_not_mixed_when_owners_differ_from_total(self):
        concepts = {"revenue": "revenuefromoperations", "pat": "profitorlossattributabletoownersofparent"}
        cur = {"revenue_cr": 100.0, "pat_cr": 10.0, "revenue_qoq_pct": 1.0,
               "_meta": {"concepts": concepts, "patTotalCr": 12.0}}       # minority interest 2 Cr
        ya = {"revenue_cr": 90.0, "pat_cr": 5.0,
              "_meta": {"concepts": {**concepts, "pat": "profitlossforperiod"}, "issues": ["OWNERS_PAT_ZERO_USED_TOTAL"]}}
        p.fill_comparatives_from_listing(cur, self._listing(), date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: ya)
        self.assertIsNone(cur.get("prior_year_pat_cr"))
        self.assertIsNone(cur.get("pat_yoy_pct"))
        # without the zero-owners fallback a different concept is never mixed either
        ya2 = {**ya, "_meta": {**ya["_meta"], "issues": []}}
        cur2 = {**cur, "_meta": {**cur["_meta"], "patTotalCr": 10.0}}
        p.fill_comparatives_from_listing(cur2, self._listing(), date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: ya2)
        self.assertIsNone(cur2.get("prior_year_pat_cr"))



class UnpricedResultAuditTests(unittest.TestCase):
    """TYPHOON (BSE XT group, no price history, no results table) turned the
    whole page red; only possible trade candidates should FAIL."""

    def test_unpriced_result_warns_not_fails(self):
        import pead_plus as pp
        items = [{"symbol": "TYPHOON", "resultsReleased": True, "resultDate": "2026-10-12", "reactionSession": "2026-10-13",
                  "fundamentalSnapshot": {}, "priceContext": {}, "plus": {"liquidity": {"pass": None}}}]
        audit = pp.self_audit(items, {"asOf": "2026-10-13"}, {}, date(2026, 10, 14))
        self.assertEqual([c["check"] for c in audit["checks"] if c["status"] == "FAIL"], [])
        st = {c["check"]: c["status"] for c in audit["checks"]}
        self.assertEqual(st["Illiquid or unpriced results not parsed (2+ days)"], "WARN")
        self.assertEqual(st["Reaction not measurable (no price history or illiquid)"], "WARN")

    def test_liquid_candidate_still_fails(self):
        import pead_plus as pp
        items = [{"symbol": "BIGCO", "resultsReleased": True, "resultDate": "2026-10-12", "reactionSession": "2026-10-13",
                  "fundamentalSnapshot": {}, "priceContext": {}, "marketCapCr": 5000,
                  "plus": {"liquidity": {"pass": True}, "price": {"last_session": "2026-10-13"}}}]
        audit = pp.self_audit(items, {"asOf": "2026-10-13"}, {}, date(2026, 10, 14))
        fails = {c["check"] for c in audit["checks"] if c["status"] == "FAIL"}
        self.assertIn("Declared results have revenue/profit (filed 2+ days ago)", fails)
        self.assertIn("Reaction measured once the session has closed", fails)



class EarlyEntryStrictTests(unittest.TestCase):
    def test_close_at_result_day_high_is_near_not_triggered(self):
        import pead_plus as pp
        x = {"sessions_since_reaction": 0, "reaction_close": 1326.0, "ema10": 1250, "ema21": 1240, "ema63": 1200}
        kw = dict(released=True, reaction_traded=True, quality_ok=True, x=x, result_return=8.4, rvol=7.8,
                  result_low=1238.2, result_high=1326.0, box_high=None)
        import inspect
        params = inspect.signature(pp.trade_plan).parameters
        kw = {k: v for k, v in kw.items() if k in params}
        if "last_price" in params:
            kw["last_price"] = 1326.0
        plan = pp.trade_plan(**kw)
        self.assertEqual(plan["signal"], "NEAR_ENTRY")
        self.assertEqual(plan["entry"], 1326.0)
        kw["last_price"] = 1330.0
        self.assertEqual(pp.trade_plan(**kw)["signal"], "ENTRY_EARLY")



class PositionTrackerTests(unittest.TestCase):
    """2.9.12 My trades: HCLTECH bought 14 Oct at 1331.80, stop 1225.82."""
    POS = {"symbol": "HCLTECH", "entryDate": "2026-10-14", "entryPrice": 1331.80, "stop": 1225.82}

    def item(self, close, live=None, e10=None, e20=None):
        return {"symbol": "HCLTECH", "resultDayLow": 1238.2, "priceContext": {"lastClose": close},
                "plus": {"price": {"ema10": e10, "ema20": e20, "ema21": 1242.8, "ema63": 1257.66, "last_session": "2026-10-20"},
                         "live": {"price": live, "at": "x"} if live else {}}}

    def test_broker_average_moves_pnl_not_r(self):
        """2.9.145: after an add, avgPrice (broker average) drives P&L %; R, stops and targets stay on entryPrice."""
        import pead_plus as pp
        base, _ = pp.position_view(self.POS, self.item(1326.0, live=1351.9), None, date(2026, 10, 14))
        v, _ = pp.position_view(dict(self.POS, avgPrice=1320.0), self.item(1326.0, live=1351.9), None, date(2026, 10, 14))
        self.assertEqual(v["avgPrice"], 1320.0)
        self.assertAlmostEqual(v["pnlPct"], 2.42, places=2)
        self.assertAlmostEqual(base["pnlPct"], 1.51, places=2)
        for k in ("rNow", "oneR", "swingStop", "initialStop", "entryPrice"):
            self.assertEqual(v[k], base[k])
        self.assertIsNone(base["avgPrice"])

    def test_stop_exit_note_names_what_to_sell(self):
        """2.9.167: a close below the stop before +1R read "the plan says sell ." (CMLL, 22 Dec 2026)."""
        import pead_plus as pp
        v, _ = pp.position_view(self.POS, self.item(1200.0, e10=1300, e20=1280), None, date(2026, 10, 14))
        self.assertEqual(v["status"], "EXIT")
        self.assertNotIn("sell .", v["note"])
        self.assertIn("sell the whole position", v["note"])

    def test_hold_then_cost_then_ten_and_twenty_ema(self):
        """2.9.48, the owner's rule: stop until +1R, then cost; half out on a
        close below the 10 EMA, the rest on a close below the 20 EMA."""
        import pead_plus as pp
        v, st = pp.position_view(self.POS, self.item(1326.0, live=1351.9, e10=1300, e20=1280), None, date(2026, 10, 14))
        self.assertEqual(v["status"], "HOLD")
        self.assertEqual((v["oneR"], v["swingStop"], v["halfStop"]), (1437.78, 1225.82, None))   # EMAs do not act before +1R
        self.assertAlmostEqual(v["rNow"], 0.19, places=2)
        v, st = pp.position_view(self.POS, self.item(1445.0, e10=1400, e20=1360), st, date(2026, 10, 20))
        self.assertEqual(v["status"], "TRAILING")
        self.assertEqual((v["halfStop"], v["restStop"], v["swingStop"]), (1400.0, 1360.0, 1360.0))
        v, st = pp.position_view(self.POS, self.item(1395.0, e10=1405, e20=1365), st, date(2026, 10, 21))
        self.assertEqual(v["status"], "SELL_HALF")                       # closed under the 10 EMA, above the 20
        self.assertIn("sell half", v["note"].lower())
        v, st = pp.position_view(self.POS, self.item(1420.0, e10=1404, e20=1368), st, date(2026, 10, 22))
        self.assertEqual(v["status"], "TRAILING")
        self.assertTrue(v["halfHit"])                                    # remembered after the price recovers
        v, st = pp.position_view(self.POS, self.item(1362.0, e10=1400, e20=1370), st, date(2026, 10, 23))
        self.assertEqual(v["status"], "EXIT")                            # closed under the 20 EMA: the rest goes
        v, st = pp.position_view(self.POS, self.item(1340.0, e10=1335, e20=1320), st, date(2026, 10, 26))
        self.assertEqual(v["restStop"], 1331.8)                          # 20 EMA under cost: cost is the floor

    def test_close_below_stop_says_exit(self):
        import pead_plus as pp
        v, _ = pp.position_view(self.POS, self.item(1220.0), None, date(2026, 10, 16))
        self.assertEqual(v["status"], "EXIT")

    def test_missing_item_is_waiting_not_crash(self):
        import pead_plus as pp
        v, _ = pp.position_view(self.POS, None, None, date(2026, 10, 14))
        self.assertEqual(v["status"], "NO_DATA")


class LiveQuoteAfterCloseTests(unittest.TestCase):
    """14 Oct 2026 evening: My trades showed HCLTECH "Live 1,327.80 - close
    1,327.00" at 20:21 IST. The live quote was read at 15:19 IST; once the
    day's close is stored (after 15:45 IST) the close is the newer price and
    the 15:19 snapshot must not drive last price, R or P&L."""

    def test_quote_superseded_by_stored_close(self):
        import pead_plus as pp
        from datetime import datetime, timedelta, timezone
        ist = timezone(timedelta(hours=5, minutes=30))
        at = "2026-10-14T09:49:13Z"                                   # 15:19 IST
        evening = datetime(2026, 10, 14, 20, 21, tzinfo=ist)
        self.assertFalse(pp.live_quote_current(at, "2026-10-14", evening))
        # 3 pm alert run: session still open -> the quote is the latest price
        self.assertTrue(pp.live_quote_current(at, "2026-10-13", datetime(2026, 10, 14, 15, 20, tzinfo=ist)))
        # even if a partial row for today is already stored, before 15:45 the quote stands
        self.assertTrue(pp.live_quote_current(at, "2026-10-14", datetime(2026, 10, 14, 15, 30, tzinfo=ist)))
        # evening, but today's close not yet stored -> keep the quote
        self.assertTrue(pp.live_quote_current(at, "2026-10-13", evening))
        # yesterday's quote is never current
        self.assertFalse(pp.live_quote_current(at, "2026-10-13", datetime(2026, 10, 15, 10, 0, tzinfo=ist)))
        self.assertFalse(pp.live_quote_current(None, "2026-10-13", evening))

    def test_position_uses_close_when_no_current_quote(self):
        import pead_plus as pp
        pos = {"symbol": "HCLTECH", "entryDate": "2026-10-14", "entryPrice": 1331.80, "stop": 1225.82}
        item = {"symbol": "HCLTECH", "resultDayLow": 1238.2, "priceContext": {"lastClose": 1327.0},
                "plus": {"price": {"ema21": 1250.46, "ema63": 1259.83, "last_session": "2026-10-14"}, "live": None}}
        v, _ = pp.position_view(pos, item, None, date(2026, 10, 14))
        self.assertEqual((v["last"], v["live"]), (1327.0, False))



class BseDiscoveryTimeoutTests(unittest.TestCase):
    """2.9.40: two runs on 4 Nov read no BSE filing at all: a timeout during the
    30-page announcement read dropped every page and skipped the calendar too."""

    def _adapter(self, client):
        a = p.BSEAdapter.__new__(p.BSEAdapter)
        a.client = client
        a.ctx = mock.Mock()
        a.ctx.raw.save.return_value = "raw/x"
        return a

    def test_timeout_on_a_later_page_keeps_the_pages_read(self):
        class C:
            def announcements(self, page_no, from_date, to_date, category):
                if page_no == 3:
                    raise TimeoutError("Request timed out")
                return {"Table": [{"page": page_no}], "Table1": [{"ROWCNT": 9}]}
        with mock.patch.object(p, "SOURCE_DELAY_SEC", 0):
            rows, _ = self._adapter(C()).result_announcements(p.datetime(2026, 10, 5), p.datetime(2026, 11, 4))
        self.assertEqual([r["page"] for r in rows], [1, 2])

    def test_timeout_on_the_first_page_still_fails(self):
        class C:
            def announcements(self, **k):
                raise TimeoutError("Request timed out")
        with mock.patch.object(p, "SOURCE_DELAY_SEC", 0), self.assertRaises(TimeoutError):
            self._adapter(C()).result_announcements(p.datetime(2026, 10, 5), p.datetime(2026, 11, 4))

    def test_announcement_failure_does_not_lose_the_calendar(self):
        seen = []

        class FakeBSE:
            def __init__(self, ctx):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def result_announcements(self, a, b):
                raise TimeoutError("Request timed out")

            def result_calendar(self, a, b):
                seen.append("calendar")
                return [], None

        class FakeNSE(FakeBSE):
            def financial_results(self, *a, **k):
                return [], None

            def board_meetings(self, *a, **k):
                return [], None

        with tempfile.TemporaryDirectory() as td, mock.patch.object(p, "BSEAdapter", FakeBSE), \
                mock.patch.object(p, "NSEAdapter", FakeNSE):
            store = p.EventStore(Path(td) / "events")
            stats = p.discover_events(store, mock.Mock(), mock.Mock())
        self.assertEqual(seen, ["calendar"])
        self.assertTrue(any("BSE announcements: TimeoutError" in e for e in stats["errors"]))


class OverdueFilingCheckTests(_StoreCase):
    """2.9.40 (evening check, 4 Nov 2026): HDFCBANK (17 Oct), WIPRO, TECHM, LT,
    COALINDIA, TRENT and 280 others were still "awaiting result" with a past
    date. BSE's rows do not name the period ("Outcome of Board Meeting", "As
    attached"), so since 2.9.4 they rightly do not declare; the company's own NSE
    listing would, but it was only read on declared events (or once for the
    previous quarter's time), so it was never read after the result date."""

    def _nse_event(self, sym, rd):
        e = self.store.ensure_event(security={"symbol": sym, "nseSymbol": sym}, period_end=date(2026, 9, 30))
        self.store.merge_field(e, "result_date", rd, source="BSE_RESULT_CALENDAR")
        e["state"] = "SCHEDULED"
        e["nseResultListing"] = {"v": 2, "fetchedAt": "2026-10-08T16:50:50Z", "rows": []}
        self.store.save(e)
        return e

    def _now(self):
        from datetime import datetime as _dt
        return _dt(2026, 11, 4, 21, 0, tzinfo=p.IST)

    def _run(self, events, rows_by_symbol, maximum=80):
        calls = []

        class FakeNSE:
            def __init__(self, ctx):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def integrated_filings(self, symbol, event_id=None):
                calls.append(symbol)
                return rows_by_symbol.get(symbol, []), None

            def financial_results(self, *a, **k):
                return [], None

        with mock.patch.object(p, "now_ist", return_value=self._now()), mock.patch.object(p, "NSEAdapter", FakeNSE), \
                mock.patch.object(p, "OVERDUE_CHECK_MAX", maximum):
            stats = p.check_overdue_filings(events, self.store, None)
        return calls, stats

    def _row(self, sym, filed="17-Oct-2026 16:01:12"):
        return {"symbol": sym, "type": "Integrated Filing- Financials", "qe_Date": "30-Sep-2026", "broadcast_Date": filed,
                "consolidated": "Consolidated", "xbrl": "https://nsearchives.nseindia.com/corporate/xbrl/x.xml"}

    def test_past_date_is_declared_from_the_companys_own_filing(self):
        e = self._nse_event("HDFCBANK", "2026-10-17")
        calls, stats = self._run([e], {"HDFCBANK": [self._row("HDFCBANK")]})
        self.assertEqual(calls, ["HDFCBANK"])
        self.assertEqual(stats["declared"], 1)
        self.assertIs(p.boolish(self.store.value(e, "results_released")), True)
        self.assertEqual(self.store.value(e, "result_date"), "2026-10-17")
        self.assertEqual(self.store.value(e, "filing_timestamp")[:10], "2026-10-17")
        self.assertEqual(e["state"], "RESULT_FILED")
        self.assertTrue(e.get("lateDeclaredAt"))

    def test_no_filing_stays_scheduled(self):
        e = self._nse_event("POSTPONED", "2026-10-30")
        calls, stats = self._run([e], {"POSTPONED": []})
        self.assertEqual(calls, ["POSTPONED"])
        self.assertEqual(stats["declared"], 0)
        self.assertIsNot(p.boolish(self.store.value(e, "results_released")), True)
        self.assertEqual(e["state"], "SCHEDULED")

    def test_calendar_date_alone_never_declares_and_other_period_does_not_count(self):
        e = self._nse_event("OLDROW", "2026-10-30")
        row = dict(self._row("OLDROW"), qe_Date="30-Jun-2026", broadcast_Date="18-Jul-2026 16:01:12")
        _, stats = self._run([e], {"OLDROW": [row]})
        self.assertEqual(stats["declared"], 0)
        self.assertIsNot(p.boolish(self.store.value(e, "results_released")), True)

    def test_future_date_and_released_are_not_checked(self):
        future = self._nse_event("LATER", "2026-11-12")
        done = self._nse_event("DONE", "2026-10-20")
        self.store.merge_field(done, "results_released", True, source="NSE_INTEGRATED_FILING")
        calls, _ = self._run([future, done], {})
        self.assertEqual(calls, [])

    def test_today_is_checked_and_recent_listing_is_not_read_again(self):
        today = self._nse_event("TODAY", "2026-11-04")
        recent = self._nse_event("RECENT", "2026-10-30")
        recent["nseResultListing"]["fetchedAt"] = "2026-11-04T14:00:00Z"
        calls, _ = self._run([today, recent], {})
        self.assertEqual(calls, ["TODAY"])

    def test_cap_takes_largest_never_rechecked_first_and_keeps_declared_budget(self):
        small = self._nse_event("SMALL", "2026-10-17")
        big = self._nse_event("BIG", "2026-10-17")
        self.store.merge_field(small, "market_cap_cr", 2000.0, source="NSE_QUOTE")
        self.store.merge_field(big, "market_cap_cr", 900000.0, source="NSE_QUOTE")
        p._EXTRA_CALLS_USED["n"] = 0
        calls, stats = self._run([small, big], {}, maximum=1)
        self.assertEqual(calls, ["BIG"])
        self.assertEqual(stats["overdue"], 2)
        self.assertEqual(p._EXTRA_CALLS_USED["n"], 0)  # the declared rows keep their whole budget

    def test_late_declared_without_figures_goes_first(self):
        from datetime import datetime as _dt
        e = self._nse_event("HDFCBANK", "2026-10-17")
        self.store.merge_field(e, "results_released", True, source="NSE_INTEGRATED_FILING")
        e["lateDeclaredAt"] = "2026-11-04T14:00:00Z"
        e.setdefault("fetch", {})["PRICE_HISTORY"] = {"lastAttempt": "2026-10-24T09:54:25Z"}
        e["plus"] = {"price": {"last_session": "2026-10-23"}}
        now = _dt(2026, 11, 4, 21, 0, tzinfo=p.IST)
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(e, now.date()), ("A", 0))
        # the repeat jump is only for the first days once it has had a real pass
        # (2.9.43: until then it keeps its place, however old the declaration)
        e["lateDeclaredAt"] = "2026-10-20T14:00:00Z"
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertNotEqual(p.enrichment_group(e, now.date()), ("A", 0))

    def test_the_listing_read_itself_does_not_count_as_tried(self):
        """2.9.41: the first live run declared 77 and enriched none: the listing
        read had just stamped lastAttempt, so "tried < 2 h ago" held them back."""
        from datetime import datetime as _dt
        e = self._nse_event("HDFCBANK", "2026-10-17")
        self.store.merge_field(e, "results_released", True, source="NSE_INTEGRATED_FILING")
        e["lateDeclaredAt"] = "2026-11-04T16:21:34Z"
        e["fetch"] = {"NSE_RESULT_LISTING": {"lastAttempt": "2026-11-04T16:21:34Z"},
                      "NSE_INTEGRATED_FILING": {"lastAttempt": "2026-11-04T16:21:34Z"},
                      "PRICE_HISTORY": {"lastAttempt": "2026-10-24T09:54:25Z"}}
        e["plus"] = {"price": {"last_session": "2026-10-23"}}
        now = _dt(2026, 11, 4, 22, 0, tzinfo=p.IST)
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(e, now.date()), ("A", 0))
            e["fetch"]["PRICE_HISTORY"]["lastAttempt"] = "2026-11-04T16:25:00Z"   # really tried: wait 2 h
            self.assertNotEqual(p.enrichment_group(e, now.date()), ("A", 0))

    def test_self_check_lists_past_dates_of_tradable_companies(self):
        from datetime import date as _d
        import pead_plus as pp
        base = {"resultsReleased": False, "plus": {"liquidity": {"pass": True}}, "priceContext": {}}
        items = [dict(base, symbol="HDFCBANK", eventId="a", name="HDFC", resultDate="2026-10-17"),
                 dict(base, symbol="TODAY", eventId="b", name="T", resultDate="2026-11-03"),
                 dict(base, symbol="LATER", eventId="c", name="L", resultDate="2026-11-12"),
                 dict(base, symbol="THIN", eventId="d", name="N", resultDate="2026-10-17", plus={"liquidity": {"pass": False}})]
        out = pp.self_audit(items, {"asOf": "2026-11-04"}, {}, _d(2026, 11, 4))
        check = [c for c in out["checks"] if c["check"].startswith("Result date passed")][0]
        self.assertEqual(check["status"], "WARN")
        self.assertEqual(check["examples"], ["HDFCBANK"])

class SplitWithRisingDayTests(unittest.TestCase):
    """2.9.43: GNRL's 10:1 split on 5 Nov (106.16 -> open 10.99, close 12.20,
    +15% on the adjusted base) was off the ratio by 15% at the close, so the
    adjuster skipped it: reaction -88.51% and a 52-week high of 114 on a
    Rs 12 stock."""

    def _frame(self, opens, highs, closes):
        import pandas as pd
        days = pd.date_range("2026-10-26", periods=len(closes), freq="B")
        return pd.DataFrame({"Date": days, "Open": opens, "High": highs, "Low": [c * 0.95 for c in closes],
                             "Close": closes, "Volume": [100] * len(closes)})

    def test_split_day_that_closes_up_is_adjusted(self):
        import pead_plus as pp
        f = self._frame([104, 105, 108, 10.99], [105, 108, 108, 12.63], [103.95, 105.76, 106.16, 12.20])
        out = pp.adjust_corporate_actions(f)
        self.assertEqual(out.attrs["corporateActions"][0]["factor"], 0.1)
        self.assertAlmostEqual(out["Close"].iloc[2], 10.616)
        self.assertAlmostEqual(out["Close"].iloc[3] / out["Close"].iloc[2] - 1, 0.1492, places=3)

    def test_gap_down_collapse_is_not_a_split(self):
        import pead_plus as pp
        # opens -30%, closes -45%: the open is nowhere near a ratio below 0.65
        f = self._frame([100, 101, 102, 71], [101, 102, 103, 72], [100, 101, 102, 56])
        self.assertEqual(pp.adjust_corporate_actions(f)["Close"].iloc[0], 100)

    def test_close_only_frame_still_works(self):
        import pead_plus as pp
        f = self._frame([None] * 4, [None] * 4, [100, 101, 102, 51])
        self.assertAlmostEqual(pp.adjust_corporate_actions(f)["Close"].iloc[0], 50)


class ReactionReplayTests(_StoreCase):
    """2.9.43: the reaction of a stock whose saved prices already cover the
    session was left empty until its next fetch: MUTHOOTFIN (filing time
    corrected 3 Nov -> 2 Nov, values revoked "recompute") and every company
    declared late by 2.9.40 (HDFCBANK-type rows, session weeks old)."""

    def _rows(self):
        out = []
        for i, (d, c) in enumerate([("28-Oct-2026", 100), ("29-Oct-2026", 101), ("30-Oct-2026", 100),
                                    ("02-Nov-2026", 104), ("03-Nov-2026", 106)]):
            out.append({"mtimestamp": d, "chOpeningPrice": c, "chTradeHighPrice": c + 1, "chTradeLowPrice": c - 1,
                        "chClosingPrice": c, "chTotTradedQty": 1000 + i, "chTotTradedVal": 1e6, "chSymbol": "AAA", "chSeries": "EQ"})
        return out

    def _event(self, tmp):
        ev = {"eventId": "INEAAA|2026-09-30", "period": {"end": "2026-09-30"},
              "security": {"nseSymbol": "AAA", "symbol": "AAA"}, "fields": {}, "fetch": {},
              "plus": {"price": {"last_session": "2026-11-03"}}}
        for k, v in (("results_released", True), ("result_date", "2026-10-31"), ("reaction_session", "2026-11-02")):
            ev["fields"][k] = {"value": v, "source": "DERIVED", "status": "OK", "rank": 10}
        ev["fields"]["result_day_return_pct"] = {"value": 6.0, "source": "NSE_PRICE", "status": "REVOKED", "rank": 105}
        folder = Path(tmp) / "nse_price" / "INEAAA_2026-09-30"
        folder.mkdir(parents=True)
        (folder / "equity_history-x.json").write_text(json.dumps(self._rows()))
        return ev

    def _run(self, ev, tmp):
        from datetime import datetime as _dt
        self.store.save(ev)
        with mock.patch.object(p, "now_ist", return_value=_dt(2026, 11, 4, 21, 0, tzinfo=p.IST)):
            n = p.replay_missing_reactions(self.store, raw_root=Path(tmp))
        return n, self.store.load(ev["eventId"])

    def test_revoked_reaction_is_measured_from_saved_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            n, ev = self._run(self._event(tmp), tmp)
        self.assertEqual(n, 1)
        self.assertEqual(self.store.value(ev, "result_day_return_pct"), 4.0)

    def test_prices_that_do_not_cover_the_session_are_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = self._event(tmp)
            ev["plus"]["price"]["last_session"] = "2026-10-30"
            ev["fields"]["reaction_session"]["value"] = "2026-11-03"
            n, ev = self._run(ev, tmp)
        self.assertEqual(n, 0)

    def test_session_not_closed_or_not_declared_never_gets_a_reaction(self):
        from datetime import datetime as _dt
        with tempfile.TemporaryDirectory() as tmp:
            ev = self._event(tmp)
            ev["fields"]["results_released"]["value"] = False
            n, ev2 = self._run(ev, tmp)
            self.assertEqual(n, 0)
            self.assertIsNone(self.store.value(ev2, "result_day_return_pct"))
            ev["fields"]["results_released"]["value"] = True
            self.store.save(ev)
            with mock.patch.object(p, "now_ist", return_value=_dt(2026, 11, 2, 11, 0, tzinfo=p.IST)):
                self.assertEqual(p.replay_missing_reactions(self.store, raw_root=Path(tmp)), 0)

    def test_impossible_reaction_from_an_unadjusted_split_is_remeasured(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = self._event(tmp)
            ev["fields"]["result_day_return_pct"] = {"value": -88.51, "source": "NSE_PRICE", "status": "OK", "rank": 105}
            rows = self._rows()
            for r in rows[3:]:
                r["chClosingPrice"] /= 10
                r["chOpeningPrice"] /= 10
                r["chTradeHighPrice"] /= 10
                r["chTradeLowPrice"] /= 10
            (Path(tmp) / "nse_price" / "INEAAA_2026-09-30" / "equity_history-x.json").write_text(json.dumps(rows))
            n, ev = self._run(ev, tmp)
        self.assertEqual(n, 1)
        self.assertEqual(self.store.value(ev, "result_day_return_pct"), 4.0)

    def test_tried_once_per_last_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = self._event(tmp)
            ev["reactionReplayAt"] = "2026-11-03"
            n, _ = self._run(ev, tmp)
        self.assertEqual(n, 0)


class StalePricesNotUntradedTests(unittest.TestCase):
    """2.9.43: UNIVCABLES (Rs 4,400 Cr) was last priced 21 Oct by rotation; its
    5 Nov reaction session was 15 days after that, which the "traded within 10
    days" guard read as an untraded scrip, so the reaction was not "due"."""

    def _ev(self, ls="2026-10-21", attempt="2026-10-22T03:02:00Z"):
        return {"eventId": "E", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": "UC"},
                "fields": {"result_date": {"value": "2026-11-02", "status": "OK"},
                           "results_released": {"value": True, "status": "OK"},
                           "revenue_cr": {"value": 10, "status": "OK"}, "pat_cr": {"value": 1, "status": "OK"},
                           "revenue_yoy_pct": {"value": 1, "status": "OK"},
                           "reaction_session": {"value": "2026-11-05", "status": "OK"}},
                "plus": {"price": {"last_session": ls}}, "fetch": {"PRICE_HISTORY": {"lastAttempt": attempt}}}

    def _group(self, ev):
        from datetime import datetime as _dt, date as _d
        now = _dt(2026, 11, 7, 12, 0, tzinfo=p.IST)
        with mock.patch.object(p, "now_ist", return_value=now):
            return p.enrichment_group(ev, _d(2026, 11, 7), _d(2026, 11, 6), set()), p._a0_subrank(ev, _d(2026, 11, 6))

    def test_not_fetched_since_the_session_is_due(self):
        self.assertEqual(self._group(self._ev()), (("A", 0), 0))

    def test_fetched_after_the_session_and_still_no_bar_is_not_due(self):
        grp, sub = self._group(self._ev(attempt="2026-11-06T18:00:00Z"))
        self.assertNotEqual(sub, 0)
        self.assertNotEqual(grp, ("A", 0))


class LateDeclaredNeverExpiresUnservedTests(unittest.TestCase):
    """2.9.43: the 3-day priority of a late declaration lapsed even when the
    event had never had a real pass (capacity), dropping it to rotation."""

    def test_no_pass_since_declaration_stays_first_after_the_window(self):
        from datetime import datetime as _dt, date as _d
        ev = {"eventId": "E", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": "GL"},
              "lateDeclaredAt": "2026-11-04T17:30:00Z",
              "fields": {"result_date": {"value": "2026-10-28", "status": "OK"},
                         "results_released": {"value": True, "status": "OK"},
                         "reaction_session": {"value": "2026-10-29", "status": "OK"}},
              "plus": {"price": {"last_session": "2026-10-30"}},
              "fetch": {"PRICE_HISTORY": {"lastAttempt": "2026-10-30T15:11:00Z"},
                        "NSE_RESULT_LISTING": {"lastAttempt": "2026-11-09T09:00:00Z"}}}
        now = _dt(2026, 11, 9, 10, 0, tzinfo=p.IST)
        with mock.patch.object(p, "now_ist", return_value=now):
            self.assertEqual(p.enrichment_group(ev, _d(2026, 11, 9), _d(2026, 11, 6), set()), ("A", 0))
        ev["fetch"]["PRICE_HISTORY"]["lastAttempt"] = "2026-11-06T09:00:00Z"
        with mock.patch.object(p, "now_ist", return_value=now):
            self.assertNotEqual(p.enrichment_group(ev, _d(2026, 11, 9), _d(2026, 11, 6), set()), ("A", 0))


class SeriesSwitchWithinAWeekTests(unittest.TestCase):
    """2.9.43: OMNI (BSE group T) stopped in NSE's EQ history on 2 Nov; a fetch
    on 6 Nov still counted as fresh (<= 7 days), so its 5 Nov reaction never
    filled. Three or more missed sessions now ask NSE for the active series."""

    def _rows(self, dates, series="EQ"):
        return [{"mtimestamp": d, "chClosingPrice": 100, "chSeries": series, "chSymbol": "OMNI"} for d in dates]

    def test_sessions_missed_counts_trading_days(self):
        from datetime import date as _d
        self.assertEqual(p.nse_sessions_missed(_d(2026, 11, 2), _d(2026, 11, 6)), 4)
        self.assertEqual(p.nse_sessions_missed(_d(2026, 11, 6), _d(2026, 11, 9)), 1)   # weekend
        self.assertEqual(p.nse_sessions_missed(_d(2026, 11, 9), _d(2026, 11, 11)), 1)  # 10 Nov holiday

    def test_series_switch_is_fetched(self):
        from datetime import date as _d
        calls = []

        class Client:
            def fetch_equity_historical_data(s, symbol, from_date, to_date, series=None):
                calls.append(series)
                if series == "be":
                    return SeriesSwitchWithinAWeekTests._rows(self, ["03-Nov-2026", "04-Nov-2026", "05-Nov-2026"], "BE")
                return SeriesSwitchWithinAWeekTests._rows(self, ["29-Oct-2026", "30-Oct-2026", "02-Nov-2026"])

            def equity_meta_info(s, symbol):
                return {"activeSeries": ["BE"]}

        nse = p.NSEAdapter.__new__(p.NSEAdapter)
        nse.client = Client()
        nse._call = lambda name, fn, **kw: (fn(), None)
        p._SERIES_CALLS["n"] = 0
        rows, _ = nse.history("OMNI", _d(2026, 1, 1), _d(2026, 11, 6), "E")
        self.assertEqual(calls, [None, "be"])
        self.assertEqual(p.nse_rows_last_date(rows), _d(2026, 11, 5))
        self.assertEqual(nse.last_series, "BE")


class DiscoveryBudgetTests(unittest.TestCase):
    """2.9.43: the 21:00 IST run of 6 Nov spent all 40 minutes in discovery and
    the overdue-filing check while NSE crawled, enriched 0 of 120 and left the
    open trades judged on the 5 Nov close. Discovery now has its own deadline."""

    def setUp(self):
        p.RUN_GUARD.reset()

    def tearDown(self):
        p.RUN_GUARD.reset()

    def test_calls_past_the_discovery_deadline_are_skipped_then_allowed_again(self):
        p.RUN_GUARD.deadline = p.RUN_GUARD.elapsed() - 1
        with self.assertRaises(p.SourceSkipped):
            p.with_retry(lambda: 1, source="NSE")
        self.assertFalse(p.RUN_GUARD.budget_hit)
        p.RUN_GUARD.deadline = None
        self.assertEqual(p.with_retry(lambda: 1, source="NSE"), 1)

    def test_discovery_keeps_the_budget_for_enrichment(self):
        self.assertLessEqual(p.OVERDUE_CUTOFF_SEC, p.RUN_BUDGET_SEC / 2)
        self.assertLess(p.DISCOVERY_BUDGET_SEC, p.OVERDUE_CUTOFF_SEC)

    def test_overdue_check_stops_at_its_cutoff(self):
        with mock.patch.object(p, "OVERDUE_CUTOFF_SEC", -1), \
                mock.patch.object(p, "nse_result_listing") as listing:
            # 2.9.105: the result date is relative to today (a fixed 20 Oct fell out of the 45-day window on 5 Dec)
            rd = (p.now_ist().date() - __import__("datetime").timedelta(days=5)).isoformat()
            ev = {"eventId": "E", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": "A"},
                  "fields": {"result_date": {"value": rd, "status": "OK"}}, "fetch": {}}
            store = mock.Mock()
            store.value.side_effect = lambda e, f: (e["fields"].get(f) or {}).get("value")
            stats = p.check_overdue_filings([ev], store, mock.Mock())
        listing.assert_not_called()
        self.assertEqual((stats["overdue"], stats["checked"]), (1, 0))


class LiveQuoteOrderTests(unittest.TestCase):
    """2.9.43: picks were cut at LIVE_QUOTE_MAX (40) in store order. With 200+
    live plans in season, open trades (2.9.12: "always quote") and A-grade
    setups could fall outside: on 6 Nov only INDHOTEL of 6 trades got a quote."""

    def _ev(self, sym, signal, mcap=1000):
        return {"eventId": sym, "security": {"nseSymbol": sym},
                "derived": {"plus": {"plan": {"signal": signal}}},
                "fields": {"market_cap_cr": {"value": mcap, "status": "OK"}}}

    def test_open_trades_then_closest_setups_first(self):
        picks = [(self._ev(f"W{i}", "WATCH", 90000), f"W{i}") for i in range(50)]
        picks += [(self._ev("NEAR", "NEAR_ENTRY", 2000), "NEAR"), (self._ev("BIG", "ENTRY_EARLY", 5000), "BIG"),
                  (self._ev("SMALL", "ENTRY_EARLY", 1000), "SMALL"), (self._ev("MINE", "NO_ENTRY", 10), "MINE")]
        out = [s for _, s in p.order_live_quotes(picks, {"MINE"})]
        self.assertEqual(out[:4], ["MINE", "BIG", "SMALL", "NEAR"])

if __name__ == "__main__":
    unittest.main()


class HoldingsWatchTests(unittest.TestCase):
    """2.9.15: news / filings / deals / pressure / global peers for open trades."""

    def test_announcement_classes(self):
        import pead_plus as pp
        cases = {
            "Bagging/Receiving of orders/contracts: order worth Rs 450 Cr from PGCIL": ("ORDER", "pos"),
            "Disclosure under SEBI (SAST) Regulations, 2011": ("INSIDER", "info"),
            "GST demand order received from the department": ("LEGAL", "neg"),
            "Credit Rating: ICRA reaffirmed AA+": ("RATING", "info"),
            "Resignation of Chief Financial Officer": ("MGMT", "neg"),
            "Creation of pledge on promoter shares": ("PLEDGE", "neg"),
            "Release of pledge": ("PLEDGE", "pos"),
            "Dividend: Board of Directors at its meeting declared an interim dividend": ("CORP", "info"),
            "Appointment of Independent Director": ("MGMT", "info"),
            "Research and development update": ("OTHER", "info"),
        }
        for text, want in cases.items():
            self.assertEqual(pp.classify_announcement(text), want, text)

    def test_filings_newest_first_routine_dropped(self):
        import pead_plus as pp
        from datetime import datetime
        rows = [
            {"filedAt": datetime(2026, 10, 10, 10), "text": "Trading Window: closure of trading window", "url": "https://x/1.pdf"},
            {"filedAt": datetime(2026, 10, 12, 18), "text": "Bagging/Receiving of orders: new deal win", "url": "https://x/2.pdf"},
            {"filedAt": datetime(2026, 10, 11, 9), "text": "Updates: Credit rating", "url": None},
            {"filedAt": None, "text": "no date", "url": None},
        ]
        out = pp.holding_filings(rows)
        self.assertEqual([f["kind"] for f in out], ["ORDER", "RATING"])

    def test_deal_rows_filter_and_parse(self):
        import pead_plus as pp
        bulk = [{"BD_DT_DATE": "14-OCT-2026", "BD_SYMBOL": "HCLTECH", "BD_CLIENT_NAME": "SOME FUND", "BD_BUY_SELL": "SELL",
                 "BD_QTY_TRD": 1200000, "BD_TP_WATP": 1330.5},
                {"BD_DT_DATE": "14-OCT-2026", "BD_SYMBOL": "OTHER", "BD_BUY_SELL": "BUY", "BD_QTY_TRD": 1}]
        short = [{"SS_DATE": "13-OCT-2026", "SS_SYMBOL": "HCLTECH", "SS_QTY": 600}]
        b = pp.parse_deal_rows(bulk, "BULK", {"HCLTECH"})
        s = pp.parse_deal_rows(short, "SHORT", {"HCLTECH"})
        self.assertEqual(b, [{"symbol": "HCLTECH", "date": "2026-10-14", "kind": "BULK", "client": "SOME FUND",
                              "side": "SELL", "qty": 1200000.0, "price": 1330.5}])
        self.assertEqual(s, [{"symbol": "HCLTECH", "date": "2026-10-13", "kind": "SHORT", "qty": 600.0}])

    def _frame(self, closes, vols):
        import pandas as pd
        n = len(closes)
        return pd.DataFrame({"Date": pd.bdate_range("2026-08-03", periods=n), "Open": closes,
                             "High": [c * 1.01 for c in closes], "Low": [c * 0.99 for c in closes],
                             "Close": closes, "Volume": vols})

    def test_selling_pressure_counts_down_days_on_rising_volume(self):
        import pead_plus as pp
        closes, vols, c = [], [], 100.0
        for i in range(40):
            if i >= 28 and i % 2 == 0:
                c *= 0.98; v = 2500          # down on heavy volume: distribution
            elif i >= 28:
                c *= 1.003; v = 800          # weak, light bounces
            else:
                c *= 1.001; v = 1000
            closes.append(round(c, 2)); vols.append(v)
        pr = pp.selling_pressure(self._frame(closes, vols))
        self.assertGreaterEqual(pr["distributionDays"], 6)
        self.assertIn(pr["label"], ("SELLING", "HEAVY_SELLING"))
        flat = pp.selling_pressure(self._frame([100 + (i % 3) * 0.01 for i in range(40)], [1000] * 40))
        self.assertEqual(flat["label"], "NEUTRAL")
        self.assertIsNone(pp.selling_pressure(self._frame([100.0] * 10, [1000] * 10)))

    def test_news_shapes_and_bad_links(self):
        import pead_plus as pp
        items = [
            {"title": "Old shape", "publisher": "Reuters", "link": "https://a.example/1", "providerPublishTime": 1760000000},
            {"id": "x", "content": {"title": "New shape", "pubDate": "2026-10-14T05:00:00Z",
                                    "provider": {"displayName": "Mint"}, "canonicalUrl": {"url": "https://b.example/2"}}},
            {"title": "Script link", "link": "javascript:alert(1)"},
            {"title": "new shape", "link": "https://dup.example"},
        ]
        out = pp.normalize_news(items)
        self.assertEqual([n["title"] for n in out], ["New shape", "Old shape"])
        self.assertEqual(out[0]["publisher"], "Mint")
        self.assertEqual(pp.normalize_news(out), out)      # merging already-normalised lists keeps them

    def test_balanced_news_one_source_cannot_crowd_out(self):
        import pead_plus as pp
        busy = [{"title": f"Accenture story {i}", "url": f"https://a/{i}", "at": f"2026-10-14T1{i}:00:00Z"} for i in range(6)]
        quiet = [{"title": "H-1B fee update", "url": "https://h/1", "at": "2026-10-10T09:00:00Z"}]
        out = pp.balanced_news([busy, quiet], 4)
        self.assertEqual(len(out), 4)
        self.assertIn("H-1B fee update", [n["title"] for n in out])
        self.assertEqual(out, sorted(out, key=lambda n: n["at"], reverse=True))

    def test_series_summary(self):
        import pead_plus as pp
        rows = [(f"2026-10-{d:02d}", v) for d, v in zip(range(5, 12), (100, 101, 102, 103, 104, 105, 99.75))]
        s = pp.summarize_series(rows)
        self.assertEqual((s["date"], s["last"], s["chg1dPct"], s["chg5dPct"]), ("2026-10-11", 99.75, -5.0, -1.24))
        self.assertIsNone(pp.summarize_series([]))

    def test_watch_view_flags(self):
        import pead_plus as pp
        from datetime import date
        v = pp.holding_watch_view(
            "HCLTECH", {"filings": [{"kind": "LEGAL", "tone": "neg", "text": "Tax demand", "at": "2026-10-14T10:00:00"}]},
            [{"symbol": "HCLTECH", "date": "2026-10-14", "kind": "BULK", "side": "SELL", "qty": 1},
             {"symbol": "TARIL", "date": "2026-10-14", "kind": "BULK", "side": "SELL", "qty": 1}],
            {"label": "SELLING", "distributionDays": 5, "sessions": 25, "lastDownOnVolume": False},
            41.2, {"ACN": {"chg1dPct": -2.0}, "CTSH": {"chg1dPct": -1.5}}, "Information Technology", date(2026, 10, 15))
        self.assertEqual(len(v["deals"]), 1)
        self.assertEqual(v["peerAvg1dPct"], -1.75)
        self.assertEqual(len(v["flags"]), 4)
        self.assertEqual([p_["ticker"] for p_ in v["peers"]], ["ACN", "CTSH"])
        quiet = pp.holding_watch_view("HCLTECH", None, [], None, None, {}, None, date(2026, 10, 15))
        self.assertEqual(quiet["flags"], [])
        self.assertIsNone(quiet["deliveryPct"])

    def test_position_views_attach_watch(self):
        import json, tempfile
        from datetime import date
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "positions.json").write_text(json.dumps({"positions": [
                {"symbol": "HCLTECH", "entryDate": "2026-10-14", "entryPrice": 1331.8, "stop": 1225.82, "status": "OPEN"}]}))
            (d / "watch.json").write_text(json.dumps({"symbols": {"HCLTECH": {"filings": [], "filingsAt": "2026-10-15T04:00:00Z"}},
                                                      "deals": [], "global": {"rows": {"ACN": {"chg1dPct": 0.5}}}}))
            item = {"symbol": "HCLTECH", "resultDayLow": 1238.2, "priceContext": {"lastClose": 1327.0},
                    "plus": {"sector": {"sector": "Information Technology", "tailwind": "POSITIVE"},
                             "sectorKey": "Information Technology", "deliveryPct": 55.0,
                             "price": {"last_session": "2026-10-14", "pressure": {"label": "NEUTRAL"}}}}
            with mock.patch.object(p, "POSITIONS_PATH", d / "positions.json"), \
                 mock.patch.object(p, "POSITIONS_STATE_PATH", d / "state.json"), \
                 mock.patch.object(p, "HOLDINGS_WATCH_PATH", d / "watch.json"):
                views = p.position_views([item], date(2026, 10, 15))
        w = views[0]["watch"]
        self.assertEqual(w["pressure"]["label"], "NEUTRAL")
        self.assertEqual(w["deliveryPct"], 55.0)
        self.assertEqual(w["peers"][0]["name"], "Accenture")


class QuoteMarketCapTests(unittest.TestCase):
    """15 Oct 2026: NSE's quote returned totalMarketCap = ffmc (free float) for
    PREMIERPOL (Rs 294.6 Cr; 10.47 Cr shares x Rs 109.2 = Rs 1,143.8 Cr),
    HCLTECH, DMART, RBLBANK, GSFC and GRANDOAK. PREMIERPOL fell below the
    Rs 1,000 Cr minimum and left Radar; HCLTECH showed Rs 1.41 lakh Cr."""

    FIX = Path(__file__).parent / "fixtures" / "nse" / "quote_PREMIERPOL_ffmc_as_mcap_2026-10-15.json"

    def test_free_float_reported_as_total_is_replaced(self):
        import json
        q = p.parse_nse_quote(json.loads(self.FIX.read_text()))
        self.assertAlmostEqual(q["market_cap_cr"], 1143.79, places=1)
        self.assertAlmostEqual(q["ffmc_cr"], 294.64, places=1)

    def test_consistent_total_is_kept(self):
        q = p.parse_nse_quote({"tradeInfo": {"totalMarketCap": 1.11e10, "ffmc": 2.8e9, "issuedSize": 104742475,
                                             "lastPrice": 106.0}})
        self.assertEqual(q["market_cap_cr"], 1110.0)

    def test_missing_issued_size_keeps_reported_value(self):
        q = p.parse_nse_quote({"tradeInfo": {"totalMarketCap": 2.946e9, "ffmc": 2.946e9}})
        self.assertEqual(q["market_cap_cr"], 294.6)

    def test_stored_value_repaired_from_saved_quote(self):
        import tempfile, shutil
        with tempfile.TemporaryDirectory() as td:
            store = p.EventStore(Path(td) / "events")
            raw = Path(td) / "quote.json"
            shutil.copy(self.FIX, raw)
            e = store.ensure_event(security={"symbol": "PREMIERPOL", "nseSymbol": "PREMIERPOL"}, period_end=date(2026, 9, 30))
            store.merge_field(e, "market_cap_cr", 294.64, source="NSE_QUOTE", raw_ref=str(raw))
            store.save(e)
            self.assertEqual(p.repair_quote_market_caps(store), 1)
            e = store.load(e["eventId"])
            self.assertAlmostEqual(store.value(e, "market_cap_cr"), 1143.79, places=1)
            self.assertEqual(p.repair_quote_market_caps(store), 0)      # idempotent
class TotalProfitOnlyFilingTests(unittest.TestCase):
    """2.9.17 (15 Oct 2026): TATATECH and MRPL's Q2 FY27 consolidated XBRL has no
    owners' PAT line, only ProfitLossForPeriod. Last year's filings carry both
    lines, so their parse picked the owners' concept and fill_comparatives_from_listing
    refused them as "another concept": revenue YoY showed, PAT YoY stayed blank.
    The year-ago filing's own ProfitLossForPeriod is the SAME concept and is now used."""

    def _parse(self, name, pe):
        blob = (Path(__file__).parent / "fixtures" / "nse" / name).read_bytes()
        return p.parse_xbrl_financials([blob], pe)

    def _listing(self):
        return [{"periodEnd": pe, "fromDate": fd, "basis": "CONSOLIDATED", "cumulative": False, "xbrlUrl": pe}
                for pe, fd in (("2026-06-30", "2026-04-01"), ("2025-09-30", "2025-07-01"), ("2025-06-30", "2025-04-01"))]

    def _fill(self, cur, docs):
        p.fill_comparatives_from_listing(cur, self._listing(), date(2026, 9, 30), "CONSOLIDATED",
                                         lambda url, pe: docs[url])

    def test_tatatech_total_profit_compared_with_total_profit(self):
        cur = self._parse("TATATECH_CONS_2026-09-30.xml", date(2026, 9, 30))
        self.assertEqual(cur["_meta"]["concepts"]["pat"], "profitlossforperiod")
        docs = {"2025-09-30": self._parse("TATATECH_CONS_2025-09-30.xml", date(2025, 9, 30)),
                "2026-06-30": self._parse("TATATECH_CONS_2026-06-30.xml", date(2026, 6, 30)),
                "2025-06-30": self._parse("TATATECH_CONS_2025-06-30.xml", date(2025, 6, 30))}
        self.assertEqual(docs["2025-09-30"]["_meta"]["concepts"]["pat"], "profitorlossattributabletoownersofparent")
        self._fill(cur, docs)
        self.assertEqual(cur["prior_year_pat_cr"], 165.5)
        self.assertEqual(cur["pat_trend"], "PROFIT_GROWTH")
        self.assertAlmostEqual(cur["pat_yoy_pct"], 3.59, places=2)
        self.assertEqual(cur["pat_qoq_trend"], "PROFIT_DECLINE")
        self.assertIsNotNone(cur.get("prev_q_pat_yoy_pct"))

    def test_mrpl_uses_year_ago_total_not_owners_line(self):
        cur = self._parse("MRPL_CONS_2026-09-30.xml", date(2026, 9, 30))
        ya = self._parse("MRPL_CONS_2025-09-30.xml", date(2025, 9, 30))
        self.assertEqual(ya["pat_cr"], 623.67)                 # owners' line
        self.assertEqual(ya["_meta"]["patTotalCr"], 627.36)    # profit for the period
        self._fill(cur, {"2025-09-30": ya})
        self.assertEqual(cur["prior_year_pat_cr"], 627.36)
        self.assertAlmostEqual(cur["pat_yoy_pct"], round((1900.76 / 627.36 - 1) * 100, 2), places=1)

    def test_owners_line_current_is_still_never_mixed(self):
        # TRF case (owner's decision pending): current owners' line vs a
        # year-ago filing with total profit only stays blank.
        concepts = {"revenue": "revenuefromoperations", "pat": "profitorlossattributabletoownersofparent"}
        cur = {"revenue_cr": 100.0, "pat_cr": 50.26, "revenue_qoq_pct": 1.0,
               "_meta": {"concepts": concepts, "patTotalCr": 49.85, "patTotalConcept": "profitlossforperiod"}}
        ya = {"revenue_cr": 90.0, "pat_cr": -6.81,
              "_meta": {"concepts": {**concepts, "pat": "profitlossforperiod"}, "patTotalCr": -6.81,
                        "patTotalConcept": "profitlossforperiod"}}
        p.fill_comparatives_from_listing(cur, self._listing()[1:2], date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: ya)
        self.assertIsNone(cur.get("prior_year_pat_cr"))

    def test_different_total_concepts_not_mixed(self):
        concepts = {"revenue": "revenuefromoperations", "pat": "profitlossforperiod"}
        cur = {"revenue_cr": 100.0, "pat_cr": 10.0, "revenue_qoq_pct": 1.0,
               "_meta": {"concepts": concepts, "patTotalCr": 10.0, "patTotalConcept": "profitlossforperiod"}}
        ya = {"revenue_cr": 90.0, "pat_cr": 8.0,
              "_meta": {"concepts": {**concepts, "pat": "profitorlossattributabletoownersofparent"},
                        "patTotalCr": 9.0, "patTotalConcept": "profitloss"}}
        p.fill_comparatives_from_listing(cur, self._listing()[1:2], date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: ya)
        self.assertIsNone(cur.get("prior_year_pat_cr"))


class OwnersEqualTotalVsTotalOnlyTests(unittest.TestCase):
    """2.9.21 (16 Oct 2026): DLF's Q2 FY27 consolidated XBRL carries an owners'
    PAT line (1,301.35 Cr) EQUAL to its profit for the period (no minority
    interest); last year's filing has only ProfitLossForPeriod (1,180.09 Cr).
    same_pat_concept refused them, so the card showed revenue YoY but no PAT
    change. When the current owners' line equals its own total, the total
    element is the same number, so it is compared with the other filing's total
    of the SAME element. TRF (owners != total) stays blank: owner's decision."""

    def _parse(self, name, pe):
        blob = (Path(__file__).parent / "fixtures" / "nse" / name).read_bytes()
        return p.parse_xbrl_financials([blob], pe)

    def test_dlf_pat_yoy_from_year_ago_total(self):
        cur = self._parse("DLF_CONS_2026-09-30.xml", date(2026, 9, 30))
        ya = self._parse("DLF_CONS_2025-09-30.xml", date(2025, 9, 30))
        self.assertEqual(cur["_meta"]["concepts"]["pat"], "profitorlossattributabletoownersofparent")
        self.assertEqual(ya["_meta"]["concepts"]["pat"], "profitlossforperiod")
        listing = [{"periodEnd": "2025-09-30", "fromDate": "2025-07-01", "basis": "CONSOLIDATED",
                    "cumulative": False, "xbrlUrl": "ya"}]
        p.fill_comparatives_from_listing(cur, listing, date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: ya)
        self.assertEqual(cur["prior_year_pat_cr"], 1180.09)
        self.assertEqual(cur["pat_trend"], "PROFIT_GROWTH")
        self.assertAlmostEqual(cur["pat_yoy_pct"], round((1301.35 / 1180.09 - 1) * 100, 2), places=1)
        self.assertEqual(cur["prior_year_revenue_cr"], 1643.04)

    def test_other_direction_owners_equal_total_in_year_ago(self):
        concepts = {"revenue": "revenuefromoperations", "pat": "profitlossforperiod"}
        cur = {"revenue_cr": 100.0, "pat_cr": 12.0, "revenue_qoq_pct": 1.0,
               "_meta": {"concepts": concepts, "patTotalCr": 12.0, "patTotalConcept": "profitlossforperiod"}}
        ya = {"revenue_cr": 90.0, "pat_cr": 10.0,
              "_meta": {"concepts": {**concepts, "pat": "profitorlossattributabletoownersofparent"},
                        "patTotalCr": 10.0, "patTotalConcept": "profitlossforperiod"}}
        listing = [{"periodEnd": "2025-09-30", "fromDate": "2025-07-01", "basis": "CONSOLIDATED",
                    "cumulative": False, "xbrlUrl": "ya"}]
        p.fill_comparatives_from_listing(cur, listing, date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: ya)
        self.assertEqual(cur["prior_year_pat_cr"], 10.0)

    def test_owners_different_from_total_still_blank(self):
        concepts = {"revenue": "revenuefromoperations", "pat": "profitorlossattributabletoownersofparent"}
        cur = {"revenue_cr": 100.0, "pat_cr": 50.26, "revenue_qoq_pct": 1.0,
               "_meta": {"concepts": concepts, "patTotalCr": 49.85, "patTotalConcept": "profitlossforperiod"}}
        ya = {"revenue_cr": 90.0, "pat_cr": -6.81,
              "_meta": {"concepts": {**concepts, "pat": "profitlossforperiod"}, "patTotalCr": -6.81,
                        "patTotalConcept": "profitlossforperiod"}}
        self.assertFalse(p.same_pat_concept(cur, ya))
        self.assertIsNone(p.comparable_pat(cur, ya))

    def test_missing_pat_change_triggers_comparative_retry(self):
        self.assertTrue(p.comparatives_missing({"revenue_yoy_pct": -23.28, "pat_cr": 1301.35}))
        self.assertTrue(p.comparatives_missing({}))
        self.assertFalse(p.comparatives_missing({"revenue_yoy_pct": 5.0, "pat_yoy_pct": 3.0}))
        self.assertFalse(p.comparatives_missing({"revenue_yoy_pct": 5.0, "pat_yoy_pct": None, "pat_trend": "TURNAROUND"}))

    def test_owners_equal_total_but_other_total_element_differs(self):
        concepts = {"revenue": "revenuefromoperations", "pat": "profitorlossattributabletoownersofparent"}
        cur = {"revenue_cr": 100.0, "pat_cr": 10.0,
               "_meta": {"concepts": concepts, "patTotalCr": 10.0, "patTotalConcept": "profitlossforperiod"}}
        ya = {"revenue_cr": 90.0, "pat_cr": 8.0,
              "_meta": {"concepts": {**concepts, "pat": "profitloss"}, "patTotalCr": 8.0, "patTotalConcept": "profitloss"}}
        self.assertIsNone(p.comparable_pat(cur, ya))


class BreakoutStrictTests(unittest.TestCase):
    """2.9.17: VIJIFIN 15 Oct (locked upper circuit, open = high = low = close
    16.34, RVOL 0.4) was ENTRY_BREAKOUT "Closed above the post-result box high"
    with the close EQUAL to the box high. Like the early entry (2.9.11), a
    breakout needs a close ABOVE the box high; at the high it is NEAR_ENTRY."""

    def _kw(self, last):
        x = {"sessions_since_reaction": 0, "reaction_close": 16.34, "ema10": 15.0, "ema21": 15.2, "ema63": 15.0}
        return dict(released=True, reaction_traded=True, quality_ok=True, x=x, last_price=last, result_return=4.95,
                    rvol=0.4, result_low=16.34, result_high=16.34, box_high=16.34)

    def test_close_at_box_high_is_near_entry(self):
        import pead_plus as pp
        plan = pp.trade_plan(**self._kw(16.34))
        self.assertEqual(plan["signal"], "NEAR_ENTRY")
        self.assertEqual(plan["entry"], 16.34)

    def test_close_above_box_high_triggers(self):
        import pead_plus as pp
        self.assertEqual(pp.trade_plan(**self._kw(16.5))["signal"], "ENTRY_BREAKOUT")


class SameDayTradeLogTests(unittest.TestCase):
    """A trade-log entry recorded today by a run whose verdict a later run on
    the same day no longer reaches (VIJIFIN's at-the-high 'breakout') is
    withdrawn, so the entry-timing scorecard does not count a trade that
    never triggered. Older entries are never touched."""

    def test_same_day_untriggered_entry_withdrawn(self):
        import pead_plus as pp
        log = {"full": {"date": "2026-10-15", "entry": 16.34, "sl": 16.18, "signal": "ENTRY_BREAKOUT",
                        "minSeen": 16.34, "last": 16.34, "returnPct": 0.0}}
        plan = {"signal": "NEAR_ENTRY", "stage": "FULL", "entry": 16.34, "sl": 16.18}
        out = pp.update_trade_log(log, plan, 16.34, date(2026, 10, 15))
        self.assertNotIn("full", out)

    def test_earlier_entry_kept(self):
        import pead_plus as pp
        log = {"full": {"date": "2026-10-14", "entry": 16.34, "sl": 16.18, "signal": "ENTRY_BREAKOUT",
                        "minSeen": 16.34, "last": 16.34, "returnPct": 0.0}}
        plan = {"signal": "NEAR_ENTRY", "stage": "FULL", "entry": 16.34, "sl": 16.18}
        out = pp.update_trade_log(log, plan, 16.0, date(2026, 10, 15))
        self.assertIn("full", out)
        self.assertEqual(out["full"]["last"], 16.0)

    def test_same_day_triggered_entry_kept(self):
        import pead_plus as pp
        log = {"full": {"date": "2026-10-15", "entry": 16.34, "sl": 16.18, "signal": "ENTRY_BREAKOUT", "minSeen": 16.5}}
        plan = {"signal": "ENTRY_BREAKOUT", "stage": "FULL", "entry": 16.34, "sl": 16.18}
        self.assertIn("full", pp.update_trade_log(log, plan, 16.5, date(2026, 10, 15)))

    def test_same_day_starter_kept_when_call_ends_and_full_triggers(self):
        import pead_plus as pp
        log = {"starter": {"date": "2026-10-15", "entry": 100.0, "sl": 95.0, "signal": "ENTRY_EARLY", "minSeen": 101.0}}
        plan = {"signal": "ENTRY_EARLY", "stage": "FULL", "entry": 100.0, "sl": 95.0}
        out = pp.update_trade_log(log, plan, 101.0, date(2026, 10, 15))
        self.assertIn("starter", out)
        self.assertIn("full", out)


class HoldingsNotesTests(unittest.TestCase):
    """2.9.18: the evening check writes master/holdings_notes.json (summary +
    impact per open trade); the page shows it on My trades."""

    def _write(self, d, data):
        import json
        (d / "notes.json").write_text(json.dumps(data))

    def test_fresh_notes_attach_and_old_ones_hide(self):
        import json, tempfile
        from datetime import date
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "positions.json").write_text(json.dumps({"positions": [
                {"symbol": "SEJALLTD", "entryDate": "2026-10-16", "entryPrice": 879.95, "stop": 838.03, "status": "OPEN"},
                {"symbol": "GROWW", "entryDate": "2026-10-16", "entryPrice": 200.8, "stop": 188.75, "status": "OPEN"}]}))
            self._write(d, {"market": {"date": "2026-10-16", "impact": "negative", "summary": "US tariffs widened."},
                            "symbols": {"sejalltd": {"date": "2026-10-16", "impact": "POSITIVE", "summary": "Order win.",
                                                     "points": [{"text": "Rs 40 Cr order", "source": "NSE", "url": "https://x/a.pdf"},
                                                                {"text": "bad link", "url": "javascript:x"}]},
                                        "GROWW": {"date": "2026-10-09", "impact": "NEGATIVE", "summary": "Old news."}}})
            with mock.patch.object(p, "POSITIONS_PATH", d / "positions.json"), \
                 mock.patch.object(p, "POSITIONS_STATE_PATH", d / "state.json"), \
                 mock.patch.object(p, "HOLDINGS_WATCH_PATH", d / "missing.json"), \
                 mock.patch.object(p, "HOLDINGS_NOTES_PATH", d / "notes.json"):
                views = {v["symbol"]: v for v in p.position_views([], date(2026, 10, 16))}
                market = p.holdings_notes(date(2026, 10, 16))["market"]
        n = views["SEJALLTD"]["notes"]
        self.assertEqual((n["impact"], n["summary"]), ("POSITIVE", "Order win."))
        self.assertEqual(n["points"][0]["url"], "https://x/a.pdf")
        self.assertIsNone(n["points"][1]["url"])           # only http(s) links
        self.assertIsNone(views["GROWW"]["notes"])          # older than 4 days
        self.assertEqual(market["impact"], "NEGATIVE")

    def test_missing_or_broken_file_is_empty(self):
        import tempfile
        from datetime import date
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "notes.json").write_text("{not json")
            with mock.patch.object(p, "HOLDINGS_NOTES_PATH", d / "notes.json"):
                self.assertEqual(p.holdings_notes(date(2026, 10, 16)), {})


class EnrichmentSlotTests(unittest.TestCase):
    """16 Oct 2026: 123 declared results > 120 slots. The declared-first sort
    gave every slot to declared companies, so upcoming ones (BPCL, results
    23 Oct) were last priced 12 Oct and never-enriched ones (LICI, TEAMLEASE)
    were never reached."""

    def _ev(self, i, released, rd, last_session=None, sector=True, attempt=None):
        from datetime import date as _d
        ev = {"eventId": f"E{i:04d}", "period": {"end": "2026-09-30"},
              "security": {"nseSymbol": f"S{i}", **({"exchangeSector": "Information Technology"} if sector else {})},
              "fields": {"result_date": {"value": rd.isoformat(), "status": "OK"},
                         "results_released": {"value": released, "status": "OK"},
                         "revenue_cr": {"value": 10.0, "status": "OK"}, "pat_cr": {"value": 1.0, "status": "OK"}},
              "fetch": {"PRICE_HISTORY": {"lastAttempt": attempt or "2026-10-16T05:00:00Z"}}}
        if last_session:
            ev["plus"] = {"price": {"last_session": last_session.isoformat()}}
        return ev

    def test_upcoming_and_never_enriched_get_slots_when_declared_exceed_cap(self):
        from datetime import date as _d, datetime as _dt
        now = _dt(2026, 10, 16, 11, 0, tzinfo=p.IST)
        today = now.date()
        declared = [self._ev(i, True, _d(2026, 10, 9), last_session=_d(2026, 10, 12)) for i in range(123)]
        upcoming = [self._ev(500 + i, False, _d(2026, 10, 23), last_session=_d(2026, 10, 9)) for i in range(5)]
        never = [self._ev(900, False, _d(2026, 11, 5), sector=False)]
        cands = declared + upcoming + never
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            old = sorted(cands, key=p._enrichment_priority)[:120]
            # The bug: the old order is all declared.
            self.assertTrue(all(e in declared for e in old))
            sel, counts = p.select_for_enrichment(cands, 120, today)
        self.assertEqual(len(sel), 120)
        for e in upcoming + never:
            self.assertIn(e, sel)
        self.assertEqual(counts["upcomingStale"], 5)
        self.assertEqual(counts["neverEnriched"], 1)
        # Unused upcoming / never-enriched slots flow back to declared work.
        self.assertEqual(sum(1 for e in sel if e in declared), 114)

    def test_settled_declared_yields_to_work_and_fresh_results_come_first(self):
        from datetime import date as _d, datetime as _dt
        now = _dt(2026, 10, 16, 11, 0, tzinfo=p.IST)
        today = now.date()
        settled = self._ev(1, True, _d(2026, 10, 1), last_session=_d(2026, 10, 15))
        fresh = self._ev(2, True, _d(2026, 10, 15), last_session=_d(2026, 10, 14))
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(settled, today), ("D", 0))
            self.assertEqual(p.enrichment_group(fresh, today), ("A", 0))
            # During market hours the last closed session is yesterday.
            self.assertEqual(p.last_completed_session(today), _d(2026, 10, 15))
            sel, _ = p.select_for_enrichment([settled, fresh], 1, today)
        self.assertEqual(sel, [fresh])

    def test_upcoming_rotation_is_least_recently_enriched_first(self):
        from datetime import date as _d, datetime as _dt
        now = _dt(2026, 10, 16, 11, 0, tzinfo=p.IST)
        a = self._ev(1, False, _d(2026, 10, 17), last_session=_d(2026, 10, 9), attempt="2026-10-16T04:00:00Z")
        b = self._ev(2, False, _d(2026, 10, 23), last_session=_d(2026, 10, 9), attempt="2026-10-12T04:00:00Z")
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]), \
                mock.patch.object(p, "ENRICH_SLOTS_DECLARED", 0), mock.patch.object(p, "ENRICH_SLOTS_UPCOMING", 1):
            sel, _ = p.select_for_enrichment([a, b], 1, now.date())
        self.assertEqual(sel, [b])


class FilingTagsAndPeerGroupTests(unittest.TestCase):
    """2.9.19: PREMIERPOL's NSE volume queries were tagged Order ("The
    Exchange, in order to ensure..."); SEJALLTD's corrigendum was a plain
    results tag; PREMIERPOL / SEJALLTD got power-grid peers and GROWW banks."""

    SPURT = ("Spurt in Volume: Significant increase in volume has been observed in Premier Polyfilm Limited. "
             "The Exchange, in order to ensure that investors have latest relevant information about the company "
             "and to inform the market place so that the interest of the investors is safeguarded, has sought "
             "clarification from the company")
    CORR = ("General Updates: Sejal Glass Limited has informed the Exchange about Corrigendum To Standalone "
            "Financial Results For Quarter and Half Year Ended September 30, 2026")

    def test_volume_query_is_not_an_order(self):
        import pead_plus as pp
        self.assertEqual(pp.classify_announcement(self.SPURT), ("QUERY", "info"))
        self.assertEqual(pp.classify_announcement("Movement in price: the Exchange sought clarification"), ("QUERY", "info"))
        # Real orders still are.
        self.assertEqual(pp.classify_announcement("Bagging/Receiving of orders/contracts: order worth Rs 450 Cr"), ("ORDER", "pos"))
        self.assertEqual(pp.classify_announcement("Receipt of purchase order from NTPC"), ("ORDER", "pos"))
        self.assertEqual(pp.classify_announcement("Company received orders in order to expand"), ("ORDER", "pos"))

    def test_corrigendum_is_flagged(self):
        import pead_plus as pp
        self.assertEqual(pp.classify_announcement(self.CORR), ("CORRECTION", "warn"))
        self.assertEqual(pp.classify_announcement("Revised Financial Results for the quarter"), ("CORRECTION", "warn"))
        self.assertEqual(pp.classify_announcement("Outcome of Board Meeting: financial results"), ("RESULT", "info"))

    def test_stored_filings_are_relabelled_in_the_view(self):
        import pead_plus as pp
        from datetime import date as _d
        watch = {"filings": [{"at": "2026-09-24T10:00:00", "kind": "ORDER", "tone": "pos", "text": self.SPURT},
                             {"at": "2026-10-15T18:55:00", "kind": "RESULT", "tone": "info", "text": self.CORR}]}
        v = pp.holding_watch_view("PREMIERPOL", watch, [], None, None, {}, "Capital Goods", _d(2026, 10, 16),
                                  industry="Plastic Products - Industrial")
        self.assertEqual([(f["kind"], f["tone"]) for f in v["filings"]], [("QUERY", "info"), ("CORRECTION", "warn")])
        self.assertIn("correction / corrigendum filed", v["flags"])
        self.assertEqual(v["peerGroup"], "Plastics & packaging")

    def test_peers_follow_the_industry(self):
        import pead_plus as pp
        names = lambda s, i: {t for t, _ in pp.global_peers_for(s, i)}
        power = {"GEV", "ETN", "HUBB"}
        self.assertFalse(power & names("Capital Goods", "Plastic Products - Industrial"))
        self.assertFalse(power & names("Capital Goods", "Glass - Industrial"))
        self.assertIn("SGO.PA", names("Capital Goods", "Glass - Industrial"))
        self.assertTrue(power <= names("Capital Goods", "Heavy Electrical Equipment"))
        self.assertTrue(power <= names("Capital Goods", "Cables - Electricals"))
        broking = names("Financial Services", "Stockbroking & Allied")
        self.assertIn("HOOD", broking)
        self.assertFalse({"HDB", "IBN"} & broking)
        # Banks keep the bank list; an unknown Capital Goods industry gets broad industrials, not power.
        self.assertIn("HDB", names("Financial Services", "Private Sector Bank"))
        self.assertFalse(power & names("Capital Goods", "Industrial Products"))
        self.assertEqual(names("Information Technology", None), names("Information Technology", "Computers - Software & Consulting"))
        self.assertEqual(pp.global_peers_for(None, None), ())
        self.assertIn("SEBI", pp.macro_queries_for("Financial Services", "Stockbroking & Allied"))


class RunupScorecardTests(unittest.TestCase):
    def test_buckets_reaction_and_drift(self):
        import pead_plus as pp
        rows = [
            {"runup20": 1.33, "reaction": 8.42, "sinceResult": 11.2, "sessions": 2, "liquid": True},   # HCLTECH: drift +2.56%
            {"runup20": -7.8, "reaction": -2.0, "sinceResult": None, "sessions": 0, "liquid": True},    # reaction only
            {"runup20": 27.9, "reaction": -5.0, "sinceResult": -9.75, "sessions": 1, "liquid": True},   # drift -5%
            {"runup20": 15.0, "reaction": 4.0, "sinceResult": 6.0, "sessions": 1, "liquid": False},     # illiquid: out
            {"runup20": None, "reaction": 4.0, "sinceResult": 6.0, "sessions": 1, "liquid": True},      # no run-up: out
            {"runup20": 10.0, "reaction": 3.0, "sinceResult": 3.0, "sessions": 3, "liquid": None},      # boundary -> warm
        ]
        r = {x["group"]: x for x in pp.runup_scorecard(rows)["rows"]}
        tight = r["0% to 10% (tight base)"]
        self.assertEqual((tight["n"], tight["nDrift"]), (1, 1))
        self.assertAlmostEqual(tight["avgDrift"], 2.56, places=2)
        cool = r["Below 0% (cool / pullback)"]
        self.assertEqual((cool["n"], cool["nDrift"], cool["avgDrift"], cool["winRate"]), (1, 0, None, None))
        self.assertAlmostEqual(r["Above 20% (extended)"]["avgDrift"], -5.0, places=2)
        warm = r["10% to 20% (warm)"]
        self.assertEqual((warm["n"], warm["avgDrift"], warm["winRate"]), (1, 0.0, 0.0))


class SectorFavourTests(unittest.TestCase):
    """2.9.20: "How to know when a sector is out of favour" (@SureshKBN)."""

    def _frame(self, closes):
        import pandas as pd
        n = len(closes)
        return pd.DataFrame({"Date": pd.bdate_range("2025-06-02", periods=n), "Open": closes, "High": closes,
                             "Low": closes, "Close": closes, "Volume": [1000] * n})

    def test_failed_breakout_and_52w_highs(self):
        import pead_plus as pp
        base = [100.0 + (i % 5) * 0.1 for i in range(180)]
        # breaks out 10 sessions ago to 120, then sinks to 110 (> 5% under the peak)
        failed = base[:170] + [120.0, 119.0, 116.0, 113.0, 112.0, 111.0, 110.5, 110.0, 110.0, 110.0]
        f = pp.favour_signals(pp._clean(self._frame(failed)))
        self.assertTrue(f["breakout_recent"])
        self.assertTrue(f["breakout_failed"])
        self.assertTrue(f["nh52_recent"])
        held = base[:170] + [120.0, 121.0, 122.0, 121.5, 122.5, 123.0, 122.0, 123.5, 124.0, 124.5]
        self.assertFalse(pp.favour_signals(pp._clean(self._frame(held)))["breakout_failed"])
        flat = pp.favour_signals(pp._clean(self._frame(base)))
        self.assertFalse(flat["breakout_recent"])
        self.assertIsNone(flat["breakout_failed"])
        short = pp.favour_signals(pp._clean(self._frame(base[:100])))
        self.assertIsNone(short["nh52_recent"])                     # < 160 sessions: unknown, not False

    def _item(self, sym, r21, r63, *, strong=None, react=None, ema_above=True, bo=None, bof=None, nhr=False, nhp=False):
        return {"symbol": sym, "resultsReleased": strong is not None,
                "priceContext": {"lastClose": 100.0, "resultDayPct": react},
                "plus": {"sectorKey": "S", "strength": strong, "liquidity": {"pass": True},
                         "price": {"last_session": "2026-10-16", "ret_21d_pct": r21, "ret_63d_pct": r63,
                                   "ema63": 90.0 if ema_above else 110.0, "breakout_recent": bo, "breakout_failed": bof,
                                   "nh52_recent": nhr, "nh52_prior": nhp}}}

    def test_out_of_favour_vs_deteriorating_vs_in_favour(self):
        import pead_plus as pp
        from datetime import date
        reg = {"ret20dPct": -1.7, "ret63dPct": -4.6}
        weak = [self._item(f"W{i}", -8, -15, strong="STRONG", react=-2, ema_above=False, bo=True, bof=True,
                           nhr=False, nhp=True) for i in range(6)]
        sectors = {"S": {"checklist": {"reported": 6, "medianRevenueYoY": 15.0, "medianProfitYoY": 25.0}}}
        pp.sector_favour(weak, sectors, reg, date(2026, 10, 16))
        f = sectors["S"]["favour"]
        self.assertEqual(f["status"], "OUT_OF_FAVOUR")
        self.assertEqual(f["fundamentals"], "ok")
        self.assertEqual({s["key"]: s["status"] for s in f["signals"]},
                         {"relative": "bad", "reaction": "bad", "breakouts": "bad", "participation": "bad", "valuation": "bad"})
        self.assertEqual(weak[0]["plus"]["favour"]["status"], "OUT_OF_FAVOUR")
        sectors = {"S": {"checklist": {"reported": 6, "medianRevenueYoY": -4.0, "medianProfitYoY": -12.0}}}
        pp.sector_favour(weak, sectors, reg, date(2026, 10, 16))
        self.assertEqual(sectors["S"]["favour"]["status"], "DETERIORATING")
        strong = [self._item(f"G{i}", 4, 6, strong="STRONG", react=5, bo=True, bof=False, nhr=True, nhp=True) for i in range(6)]
        sectors = {"S": {"checklist": {"reported": 6, "medianRevenueYoY": 15.0, "medianProfitYoY": 25.0}}}
        pp.sector_favour(strong, sectors, reg, date(2026, 10, 16))
        self.assertEqual(sectors["S"]["favour"]["status"], "IN_FAVOUR")

    def test_strong_sector_with_some_failed_breakouts_is_not_out_of_favour(self):
        # Capital Goods 16 Oct: beating the index but 11 of 16 breakouts failed -> NEUTRAL, not out of favour.
        import pead_plus as pp
        from datetime import date
        rows = [self._item(f"C{i}", 2, 6, bo=True, bof=(i < 4), ema_above=(i % 2 == 0)) for i in range(6)]
        sectors = {"S": {"checklist": {"reported": 6, "medianRevenueYoY": 30.0, "medianProfitYoY": 44.0}}}
        pp.sector_favour(rows, sectors, {"ret20dPct": -1.7, "ret63dPct": -4.6}, date(2026, 10, 16))
        self.assertEqual(sectors["S"]["favour"]["status"], "NEUTRAL")

    def test_too_little_data(self):
        import pead_plus as pp
        from datetime import date
        rows = [self._item("A", 1, 1)]
        sectors = {"S": {}}
        pp.sector_favour(rows, sectors, {}, date(2026, 10, 16))
        self.assertEqual(sectors["S"]["favour"]["status"], "NOT_ENOUGH")


class TriggeredEntryTests(unittest.TestCase):
    """16 Oct 2026: PREMIERPOL was PULLBACK_ZONE on 15 Oct (enter above 109.39);
    on 16 Oct it closed at 111.51 (owner bought at 109.49), but the card said
    WATCH "no entry pattern yet": the close was more than 3% above the 10 EMA,
    so the pullback branch never ran. HCLTECH's early entry of 13 Oct became
    RISK_TOO_WIDE "wait for a tighter base" once the price moved on."""

    def _plan(self, x, last, **kw):
        import pead_plus as pp
        args = dict(released=True, reaction_traded=True, quality_ok=True, x=x, last_price=last,
                    result_return=11.73, rvol=6.59, result_low=106.2, result_high=113.6, box_high=120.0,
                    concall={"status": "NONE_FOUND"})
        args.update(kw)
        return pp.trade_plan(**args)

    def test_breakout_day_from_pullback_zone_is_an_entry(self):
        x = {"ema10": 105.25, "ema21": 99.85, "ema63": 87.35, "sessions_since_reaction": 4, "reaction_close": 113.0,
             "prev_close": 106.13, "prev_ema10": 104.08, "prev_ema21": 98.68,
             "reclaimed_prev_high": True, "day_before_high": 109.39, "prev_session_high": 112.0}
        plan = self._plan(x, 111.51)
        self.assertEqual(plan["signal"], "ENTRY_PULLBACK")
        self.assertEqual((plan["entry"], plan["sl"]), (109.39, 105.14))
        # without the previous session in the zone it stays a watch
        x2 = dict(x, prev_close=118.0)
        self.assertEqual(self._plan(x2, 111.51)["signal"], "WATCH")

    def test_triggered_entry_is_held_not_reset(self):
        import pead_plus as pp
        from datetime import date
        log = {"full": {"date": "2026-10-13", "entry": 1326.0, "sl": 1225.82, "signal": "ENTRY_EARLY",
                        "minSeen": 1326.0, "maxSeen": 1384.8, "last": 1380.0}}
        plan = {"signal": "RISK_TOO_WIDE", "why": "Stop under the result-day low is 13.0% away", "entry": None, "sl": None,
                "stage": "FULL", "sizeFraction": 1.0}
        held = pp.hold_triggered_entry(plan, log, 1380.0, {"ema21": 1271.29, "ema63": 1259.83},
                                       {"status": "DONE"}, date(2026, 10, 16))
        self.assertEqual(held["signal"], "ENTRY_TRIGGERED")
        self.assertEqual((held["entry"], held["sl"], held["triggeredOn"], held["triggeredBy"]),
                         (1326.0, 1225.82, "2026-10-13", "ENTRY_EARLY"))
        self.assertIn("13 Oct", held["why"])
        self.assertNotIn("tighter base", held["why"])        # no contradicting "wait" text
        self.assertEqual(held["tslSwing"], 1225.82)          # +1R (1426.18) not reached yet
        # stopped trades and a fresh entry signal are left alone
        stopped = {"full": dict(log["full"], stopped=True, stoppedOn="2026-10-15")}
        self.assertEqual(pp.hold_triggered_entry(plan, stopped, 1380.0, {}, None, date(2026, 10, 16))["signal"], "RISK_TOO_WIDE")
        fresh = dict(plan, signal="ENTRY_PULLBACK", entry=1390.0, sl=1225.82)
        self.assertEqual(pp.hold_triggered_entry(fresh, log, 1395.0, {}, None, date(2026, 10, 16))["signal"], "ENTRY_PULLBACK")
        # close below the stop: not held
        self.assertEqual(pp.hold_triggered_entry(plan, log, 1220.0, {}, None, date(2026, 10, 16))["signal"], "RISK_TOO_WIDE")

    def test_fresh_pullback_zone_not_hidden_by_old_entry(self):
        # 2.9.156 (owner, 15 Dec): LENSKART triggered 12 Nov at 725.60; on 14 Dec it closed 713.00 on its
        # 21 EMA, a new pullback zone (trigger = 14 Dec high 722.70). The old entry must not hide it.
        import pead_plus as pp
        from datetime import date
        log = {"full": {"date": "2026-11-12", "entry": 725.6, "sl": 699.09, "signal": "ENTRY_PULLBACK",
                        "minSeen": 712.4, "maxSeen": 744.35, "last": 713.0}}
        zone = {"signal": "PULLBACK_ZONE", "why": "Pulled back to the 10/21 EMA while the result base holds.",
                "entry": 722.7, "sl": 699.09, "riskPct": 3.27, "stage": "FULL", "sizeFraction": 1.0}
        out = pp.hold_triggered_entry(zone, log, 713.0, {"ema21": 716.56, "ema63": 690.0}, {"status": "DONE"},
                                      date(2026, 12, 14))
        self.assertEqual((out["signal"], out["entry"], out["sl"]), ("PULLBACK_ZONE", 722.7, 699.09))
        self.assertEqual(out["earlierEntry"]["date"], "2026-11-12")
        self.assertIn("12 Nov", out["why"])
        self.assertNotIn("triggeredOn", out)
        # other waiting states still keep the earlier entry
        self.assertEqual(pp.hold_triggered_entry({"signal": "EXTENDED", "stage": "FULL"}, log, 713.0, {}, None,
                                                 date(2026, 12, 14))["signal"], "ENTRY_TRIGGERED")
        # a zone without levels is not released
        self.assertEqual(pp.hold_triggered_entry(dict(zone, entry=None), log, 713.0, {}, None,
                                                 date(2026, 12, 14))["signal"], "ENTRY_TRIGGERED")

    def test_held_trail_after_one_r_uses_best_close(self):
        import pead_plus as pp
        from datetime import date
        log = {"full": {"date": "2026-10-13", "entry": 1326.0, "sl": 1225.82, "signal": "ENTRY_EARLY",
                        "minSeen": 1326.0, "maxSeen": 1440.0, "last": 1410.0}}
        held = pp.hold_triggered_entry({"signal": "EXTENDED", "stage": "FULL"}, log, 1410.0,
                                       {"ema21": 1300.0, "ema63": 1270.0}, None, date(2026, 10, 20))
        self.assertEqual((held["tslSwing"], held["tslPosition"]), (1326.0, 1326.0))   # stop to cost after +1R

    def test_starter_held_and_trade_log_tracks_best_close(self):
        import pead_plus as pp
        from datetime import date
        log = pp.update_trade_log(None, {"signal": "ENTRY_EARLY", "stage": "STARTER", "entry": 876.0, "sl": 838.03},
                                  966.15, date(2026, 10, 15))
        log = pp.update_trade_log(log, {"signal": "NEAR_ENTRY", "stage": "STARTER"}, 870.35, date(2026, 10, 16))
        self.assertEqual(log["starter"]["maxSeen"], 966.15)
        held = pp.hold_triggered_entry({"signal": "NEAR_ENTRY", "stage": "STARTER", "entry": 876.0},
                                       log, 870.35, {}, {"status": "SCHEDULED"}, date(2026, 10, 16))
        self.assertEqual((held["signal"], held["stage"]), ("ENTRY_TRIGGERED", "STARTER"))
        self.assertIn("below the entry", held["why"])

    def test_box_still_forming_is_said(self):
        x = {"ema10": 194.17, "ema21": 192.48, "sessions_since_reaction": 1, "reaction_close": 196.0}
        plan = self._plan(x, 200.85, result_return=2.15, rvol=1.78, result_low=190.66, result_high=199.0, box_high=204.0)
        self.assertEqual(plan["signal"], "NEAR_ENTRY")
        self.assertIn("still forming", plan["why"])


class SectorIndexRsAndMarginTests(unittest.TestCase):
    """2.9.23: RS vs the stock's sector index (1W / 1M) and impossible margins."""

    def test_index_mapping(self):
        import pead_plus as pp
        self.assertEqual(pp.sector_index_for({"sectorIndex": "NIFTY IT"}, "Information Technology"), "NIFTY IT")
        self.assertEqual(pp.sector_index_for({"sectorIndex": "NIFTY 500", "industry": "Banks - Regional"}, "Financial Services"), "NIFTY BANK")
        self.assertEqual(pp.sector_index_for({}, "Fast Moving Consumer Goods"), "NIFTY FMCG")
        self.assertEqual(pp.sector_index_for(None, "Textiles"), "NIFTY 500")

    def _series(self, start, n, step):
        from datetime import date, timedelta
        d0 = date(2026, 9, 1)
        ds, cs, d = [], [], d0
        while len(ds) < n:
            if d.weekday() < 5:
                ds.append(d.isoformat()); cs.append(round(start * (1 + step) ** len(cs), 4))
            d += timedelta(days=1)
        return {"dates": ds, "closes": cs}

    def test_rs_same_dates(self):
        import pead_plus as pp
        ser = self._series(100.0, 40, 0.01)                 # index +1% a session
        d = ser["dates"]
        px = {"last_session": d[-1], "ret_5d_pct": 10.0, "ret_21d_pct": 30.0, "d5_from": d[-6], "d21_from": d[-22]}
        r = pp.rs_vs_sector_index(px, "NIFTY IT", ser)
        self.assertAlmostEqual(r["index1w"], 5.1, places=1)   # 1.01^5 - 1
        self.assertAlmostEqual(r["rs1w"], 10.0 - r["index1w"], places=2)
        self.assertAlmostEqual(r["index1m"], 23.24, places=1)
        # stock data far newer than the index series: no RS
        stale = dict(ser, dates=ser["dates"][:-10], closes=ser["closes"][:-10])
        self.assertIsNone(pp.rs_vs_sector_index(px, "NIFTY IT", stale))
        self.assertIsNone(pp.rs_vs_sector_index(px, "NIFTY IT", None))

    def test_apply_falls_back_to_nifty500(self):
        import pead_plus as pp
        ser = self._series(100.0, 40, 0.0)
        d = ser["dates"]
        it = {"plus": {"sectorKey": "Capital Goods", "identity": {"sectorIndex": None},
                       "price": {"last_session": d[-1], "ret_5d_pct": 2.0, "ret_21d_pct": 4.0, "d5_from": d[-6], "d21_from": d[-22]}}}
        sectors = {"Capital Goods": {}}
        pp.apply_sector_index_rs([it], sectors, {"NIFTY 500": ser})     # NIFTY INDIA MANUFACTURING not fetched
        self.assertEqual(it["plus"]["rsSector"]["index"], "NIFTY 500")
        self.assertEqual(it["plus"]["rsSector"]["rs1m"], 4.0)
        self.assertEqual(sectors["Capital Goods"]["index"]["name"], "NIFTY 500")

    def test_impossible_margin_is_nm(self):
        import pead_plus as pp
        self.assertEqual(pp.plausible_margin(8150.0)[0], None)          # AURUM exchange OPM
        self.assertIn("n/m", pp.plausible_margin(193.17)[1])           # DLF
        self.assertEqual(pp.plausible_margin(13.4), (13.4, None))
        self.assertEqual(pp.plausible_margin(None), (None, None))

    def test_audit_flags_published_margin_beyond_100(self):
        import pead_plus as pp
        from datetime import date
        items = [{"symbol": "AURUM", "resultsReleased": False, "plus": {"margins": {"opmTtm": 8150.0}}, "priceContext": {}}]
        a = pp.self_audit(items, {}, {}, date(2026, 10, 18))
        chk = [c for c in a["checks"] if c["check"].startswith("No implausible values")][0]
        self.assertIn("AURUM", chk.get("examples") or [])

    def test_chart_carries_volume(self):
        import pandas as pd
        import pead_plus as pp
        f = pd.DataFrame({"Date": pd.bdate_range("2026-08-03", periods=30), "Open": [10.0] * 30, "High": [10.5] * 30,
                          "Low": [9.5] * 30, "Close": [10.0] * 30, "Volume": [1000] * 29 + [5000]})
        ch = pp._chart(pp._clean(f), None)
        self.assertEqual(ch["volume"][-1], 5000)
        self.assertEqual(len(ch["volume"]), len(ch["close"]))


class SectorIndexOutageTests(unittest.TestCase):
    """2.9.24: a run-guard outage (SourceSkipped) on 19 Oct marked every sector
    index 'rejected for the day', so the evening close never loaded and RS vs
    sector stayed on 16 Oct. Only a name NSE rejects (no series at all) is
    skipped for the day; an outage is retried on the next run."""

    def _run(self, cache, history):
        from datetime import datetime
        saved = {}

        class FakeNSE:
            def __init__(self, ctx): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def index_history(self, name, start, end):
                return history(name)

        now = datetime(2026, 10, 19, 20, 30, tzinfo=p.IST)
        with mock.patch.object(p, "load_sector_indices", return_value=cache), \
             mock.patch.object(p, "sector_index_names", return_value=["NIFTY IT", "NIFTY FOO"]), \
             mock.patch.object(p, "NSEAdapter", FakeNSE), \
             mock.patch.object(p, "now_ist", return_value=now), \
             mock.patch.object(p, "json_dump_atomic", side_effect=lambda path, obj: saved.update(obj)):
            return p.refresh_sector_indices(None, None)

    def _rows(self, last_day):
        from datetime import date, timedelta
        d0 = date.fromisoformat(last_day)
        return [{"EOD_TIMESTAMP": (d0 - timedelta(days=i)).isoformat(), "EOD_CLOSE_INDEX_VAL": 100 + i} for i in range(20)], None

    def test_outage_does_not_mark_rejected(self):
        cache = {"series": {"NIFTY IT": {"dates": ["2026-10-16"], "closes": [1.0], "fetchedOn": "2026-10-19",
                                         "attemptedAt": "2026-10-19T08:00:00Z"}}, "failed": {}}

        def boom(name):
            raise p.SourceSkipped("NSE switched off for this run")
        out = self._run(cache, boom)
        self.assertNotIn("NIFTY IT", out["failed"])

    def test_old_outage_mark_on_known_series_is_retried(self):
        cache = {"series": {"NIFTY IT": {"dates": ["2026-10-16"], "closes": [1.0], "fetchedOn": "2026-10-19",
                                         "attemptedAt": "2026-10-19T08:00:00Z"}},
                 "failed": {"NIFTY IT": "2026-10-19", "NIFTY FOO": "2026-10-19"}}
        called = []

        def hist(name):
            called.append(name)
            return self._rows("2026-10-19")
        out = self._run(cache, hist)
        self.assertEqual(called, ["NIFTY IT"])            # FOO (never had a series) stays skipped today
        self.assertEqual(out["series"]["NIFTY IT"]["dates"][-1], "2026-10-19")
        self.assertNotIn("NIFTY IT", out["failed"])

    def test_outage_does_not_start_retry_clock(self):
        """2.9.29: on 21 Oct the 18:44 IST run hit the NSE run guard while
        fetching NIFTY FINANCIAL SERVICES; attemptedAt was stamped anyway, so
        the 19:39 run thought it had tried < 2 h ago and skipped it: GROWW's
        RS vs sector stayed on 19 Oct all evening. A skipped call is not an
        attempt."""
        before = "2026-10-19T08:00:00Z"
        cache = {"series": {"NIFTY IT": {"dates": ["2026-10-16"], "closes": [1.0], "fetchedOn": "2026-10-19",
                                         "attemptedAt": before}}, "failed": {}}

        def boom(name):
            raise p.SourceSkipped("NSE switched off for this run")
        out = self._run(cache, boom)
        self.assertEqual(out["series"]["NIFTY IT"].get("attemptedAt"), before)
        # and the next run (same evening) retries it
        called = []

        def hist(name):
            called.append(name)
            return self._rows("2026-10-19")
        out = self._run(out, hist)
        self.assertIn("NIFTY IT", called)
        self.assertEqual(out["series"]["NIFTY IT"]["dates"][-1], "2026-10-19")


class ExchangeHolidayTests(_StoreCase):
    """2.9.24: master/nse_holidays.json was empty, so 20 Oct 2026 (Dussehra,
    markets shut) was the reaction session of every result filed on 19 Oct;
    after 15:45 on the 20th the session would count as closed with no bar
    (reactions 'missing', every price 'behind'). Holidays now come from the
    exchange calendar; a session moved off a holiday is only relabelled
    (the first bar on or after the holiday was already the one measured)."""
    HOL = {date(2026, 9, 14), date(2026, 10, 2), date(2026, 10, 20), date(2026, 11, 10)}

    def rows(self):
        return [bse_row(500111, "2026-09-11T19:06:04.000", "Unaudited Financial Results for the quarter ended 30th June 2026")]

    def test_calendar_file_lists_dussehra(self):
        self.assertIn(date(2026, 10, 20), p.load_holidays())
        self.assertIn(date(2026, 11, 10), p.load_holidays())

    def test_republic_day_2027_is_not_a_session(self):
        """21 Dec 2026: the file ended at 25 Dec 2026, so 26 Jan 2027 (Q3 results season) counted as a trading day."""
        self.assertFalse(p.is_trading_day(date(2027, 1, 26)))
        self.assertTrue(p.is_trading_day(date(2027, 1, 27)))

    def test_reaction_session_skips_holiday(self):
        from datetime import datetime
        with mock.patch.object(p, "load_holidays", return_value=self.HOL):
            after = datetime(2026, 10, 19, 17, 39, tzinfo=p.IST)
            self.assertEqual(p.reaction_session(after, None)[0], date(2026, 10, 21))
            intraday = datetime(2026, 10, 19, 13, 47, tzinfo=p.IST)
            self.assertEqual(p.reaction_session(intraday, None), (date(2026, 10, 21), "INTRADAY"))
            with mock.patch.object(p, "now_ist", return_value=datetime(2026, 10, 20, 20, 0, tzinfo=p.IST)):
                self.assertEqual(p.last_completed_session(), date(2026, 10, 19))

    def test_holiday_relabel_keeps_measured_reaction(self):
        e = self.store.ensure_event(security={"symbol": "S500111", "bseCode": "500111"}, period_end=date(2026, 6, 30))
        for f, v in (("results_released", True), ("filing_timestamp", "2026-09-11T19:06:04+05:30"),
                     ("reaction_session", "2026-09-14"), ("result_day_return_pct", -3.85), ("result_day_low", 101.5)):
            self.store.merge_field(e, f, v, source="BSE_RESULT_ANNOUNCEMENT" if f != "reaction_session" else "DERIVED")
        e["state"] = "REACTION_READY"
        self.store.save(e)
        with mock.patch.object(p, "load_holidays", return_value=self.HOL):
            p.integrity_pass(self.store, today=date(2026, 10, 19), raw_root=self.raw)
        e = self.store.load(e["eventId"])
        self.assertEqual(self.store.value(e, "reaction_session"), "2026-09-15")
        self.assertEqual(self.store.value(e, "result_day_return_pct"), -3.85)
        self.assertEqual(self.store.value(e, "result_day_low"), 101.5)

    def test_no_live_quotes_on_a_holiday(self):
        from datetime import datetime
        with mock.patch.object(p, "load_holidays", return_value=self.HOL):
            with mock.patch.object(p, "now_ist", return_value=datetime(2026, 10, 20, 11, 0, tzinfo=p.IST)):
                self.assertFalse(p.market_open_now())
            with mock.patch.object(p, "now_ist", return_value=datetime(2026, 10, 21, 11, 0, tzinfo=p.IST)):
                self.assertTrue(p.market_open_now())


class RadarGradeTests(unittest.TestCase):
    """2.9.25: best-to-worst Radar for an owner who takes only a few trades."""

    def _it(self, **kw):
        it = {"symbol": "X", "marketCapCr": 26266.0, "priceContext": {"lastClose": 615.4, "resultDayPct": 2.89, "relativeVolume": 3.81},
              "plus": {"strength": "STRONG", "bucket": {"code": "CONFIRMATION"},
                       "plan": {"signal": "ENTRY_PULLBACK", "entry": 607.05, "sl": 584.6, "stage": "FULL", "redFlags": []},
                       "price": {"pressure": {"label": "ACCUMULATION"}}, "rsSector": {"rs1m": 4.58},
                       "favour": {"status": "OUT_OF_FAVOUR"}}}
        for k, v in kw.items():
            if k in it["plus"]:
                it["plus"][k] = v
            else:
                it[k] = v
        return it

    def test_iifl_like_setup_is_top(self):
        import pead_plus as pp
        g = pp.radar_grade(self._it())
        self.assertEqual(g["tier"], "A")
        self.assertIn("strong earnings", g["pros"])
        self.assertIn("sector out of favour", g["cons"])
        self.assertAlmostEqual(g["riskNowPct"], 5.0, places=1)       # from 615.40, not the 607 trigger

    def test_red_flags_and_small_caps_never_top(self):
        import pead_plus as pp
        flagged = self._it(plan={"signal": "PULLBACK_ZONE", "entry": 2989.9, "sl": 2806.65, "stage": "FULL",
                                 "redFlags": ["turnaround from a loss", "figures flagged for review"]})
        self.assertNotEqual(pp.radar_grade(flagged)["tier"], "A")
        small = self._it(marketCapCr=832.0)
        g = pp.radar_grade(small)
        self.assertIn(g["tier"], ("C", "D"))
        self.assertIn("below the market-cap minimum", g["cons"])

    def test_wide_stop_and_selling_rank_low(self):
        import pead_plus as pp
        wide = self._it(plan={"signal": "RISK_TOO_WIDE", "entry": None, "sl": None, "stage": "FULL", "redFlags": []},
                        price={"pressure": {"label": "SELLING"}}, strength="AVERAGE+", bucket={"code": "NO_CONFIRMATION"})
        g = pp.radar_grade(wide)
        self.assertEqual(g["tier"], "D")
        self.assertLess(g["score"], pp.radar_grade(self._it())["score"])

    def test_late_buy_after_trigger_is_not_top(self):
        import pead_plus as pp
        g = pp.radar_grade(self._it(plan={"signal": "ENTRY_TRIGGERED", "entry": 1326.0, "sl": 1225.82, "stage": "FULL", "redFlags": []},
                                    priceContext={"lastClose": 1380.0, "resultDayPct": 8.42, "relativeVolume": 7.8}))
        self.assertNotEqual(g["tier"], "A")
        self.assertIn("entry triggered earlier: buying now is late", g["cons"])


class ExactSymbolOtherCompanyTests(unittest.TestCase):
    """2.9.26 (20 Oct 2026): BSE's calendar row 509423 'SEL' (Sanathnagar
    Enterprises) was looked up on NSE; NSE lists 'SEL' exactly, but for
    Sungarner Energies (SME). pick_lookup_row took the exact symbol without
    checking the name, so the NSE:SEL event mixed Sungarner's prices / quote
    with Sanathnagar's BSE code, Realty sector, P/B, ROE and result date."""
    import json as _json
    import tempfile as _tempfile
    P = date(2026, 9, 30)
    META = {"ISIN": "INE367E01033", "PE": "138.38", "PB": "-0.89", "ROE": "-0.65", "OPM": "-", "Group": "X",
            "Sector": "Consumer Discretionary", "IndustryNew": "Realty", "IGroup": "Realty",
            "ISubGroup": "Residential, Commercial Projects"}

    def test_exact_symbol_of_another_company_is_rejected(self):
        rows = [{"symbol": "ROSSTECH", "companyName": "Rossell Techsys Limited"},
                {"symbol": "SEL", "companyName": "Sungarner Energies Limited"}]
        self.assertIsNone(p.pick_lookup_row(rows, "SEL", "Sanathnagar Enterprises Ltd"))
        self.assertEqual(p.pick_lookup_row(rows, "SEL", "Sungarner Energies Ltd")["symbol"], "SEL")
        self.assertEqual(p.pick_lookup_row(rows, "SEL")["symbol"], "SEL")          # no name: exact symbol

    def _setup(self):
        root = Path(self._tempfile.mkdtemp())
        st = p.EventStore(root / "events")
        raw = root / "raw"
        folder = raw / "bse" / "NSE_SEL_2026-09-30"
        folder.mkdir(parents=True)
        (folder / "lookup-1.json").write_text("null")                 # BSE lookup by the NSE name found nothing
        (folder / "equity_meta-1.json").write_text(self._json.dumps(self.META))
        master = p.SymbolMaster(root / "master" / "symbols.json")
        owner = st.ensure_event(security={"isin": "INE367E01033", "symbol": "SEL", "bseSymbol": "SEL",
                                          "bseCode": "509423", "name": "Sanathnagar Enterprises Ltd"}, period_end=self.P)
        st.save(owner)
        sel = st.ensure_event(security={"symbol": "SEL", "nseSymbol": "SEL", "name": "Sungarner Energies Limited"},
                              period_end=self.P)
        sec = sel["security"]
        sec.update({"bseSymbol": "SEL", "bseCode": "509423", "bseGroup": "X", "nseSeries": "SM",
                    "basicIndustry": "Other Electrical Equipment", "macroSector": "Consumer Discretionary",
                    "exchangeSector": "Realty", "industry": "Realty"})
        st.merge_field(sel, "market_cap_cr", 71.88, source="NSE_QUOTE")
        st.merge_field(sel, "last_price", 310.0, source="NSE_PRICE")
        st.merge_field(sel, "pb", -0.89, source="BSE_META")
        st.merge_field(sel, "roe_pct", -0.65, source="BSE_META")
        st.merge_field(sel, "result_date", "2026-10-21", source="BSE_RESULT_ANNOUNCEMENT")
        sel["mergedFrom"] = ["BSE:509423|2026-09-30"]
        st.save(sel)
        st.add_alias("BSE:509423|2026-09-30", owner["eventId"])
        master.data["securities"]["NSE:SEL"] = dict(sec, name="Sanathnagar Enterprises Ltd", securityKey="NSE:SEL")
        return st, raw, master, sel["eventId"], owner["eventId"]

    def test_repair_detaches_code_owned_by_another_company(self):
        st, raw, master, sel_id, owner_id = self._setup()
        fixed = p.repair_lookup_mismatches(st, master, raw)
        self.assertTrue(any(f["eventId"] == sel_id for f in fixed))
        ev = st.load(sel_id)
        sec = ev["security"]
        for k in ("bseCode", "bseSymbol", "bseGroup", "macroSector", "exchangeSector", "industry"):
            self.assertNotIn(k, sec, k)
        self.assertEqual(sec.get("basicIndustry"), "Other Electrical Equipment")   # NSE's own label kept
        self.assertEqual(sec.get("nseSymbol"), "SEL")
        self.assertIsNone(st.value(ev, "pb"))
        self.assertIsNone(st.value(ev, "roe_pct"))
        self.assertIsNone(st.value(ev, "result_date"))                # the other company's date
        self.assertEqual(st.value(ev, "market_cap_cr"), 71.88)        # own values kept
        self.assertEqual(st.value(ev, "last_price"), 310.0)
        self.assertFalse(ev.get("mergedFrom"))
        self.assertEqual(st.resolve("BSE:509423|2026-09-30"), owner_id)
        own = st.load(owner_id)
        self.assertEqual(own["security"]["bseCode"], "509423")        # owner untouched
        self.assertNotIn("bseCode", master.data["securities"]["NSE:SEL"])
        # Idempotent: a second pass changes nothing.
        self.assertFalse([f for f in p.repair_lookup_mismatches(st, master, raw) if f["eventId"] == sel_id])

    def test_shared_code_of_the_same_company_is_left_alone(self):
        st, raw, master, sel_id, owner_id = self._setup()
        ev = st.load(sel_id)
        ev["security"]["name"] = "Sanathnagar Enterprises Limited"
        st.save(ev)
        p.repair_lookup_mismatches(st, master, raw)
        self.assertEqual(st.load(sel_id)["security"].get("bseCode"), "509423")


class RsiDivergenceAndClosedTradeTests(unittest.TestCase):
    """2.9.28: PREMIERPOL was sold at 99.96 (entry 109.49, stop 105.14) on 21 Oct;
    the owner saw a weekly / monthly RSI bearish divergence before it failed."""

    def test_closed_trade_r_multiple(self):
        import pead_plus as pp
        c = pp.closed_trade_view({"symbol": "PREMIERPOL", "entryDate": "2026-10-16", "entryPrice": 109.49, "stop": 105.14,
                                  "exitDate": "2026-10-21", "exitPrice": 99.96, "status": "CLOSED"})
        self.assertEqual((c["r"], c["pnlPct"], c["days"]), (-2.19, -8.7, 5))
        s = pp.closed_summary([c, dict(c, r=1.5)])
        self.assertEqual((s["trades"], s["wins"], s["totalR"]), (2, 1, -0.69))
        self.assertIsNone(pp.closed_trade_view({"symbol": "X", "entryPrice": 10}))

    def test_rsi_wilder_bounds(self):
        import pead_plus as pp
        up = pp.rsi_series([float(i) for i in range(1, 40)])
        self.assertEqual(up[-1], 100.0)
        self.assertIsNone(up[5])
        mixed = pp.rsi_series([10, 11, 10.5, 11.5, 11, 12, 11.4, 12.4, 12, 13, 12.5, 13.5, 13, 14, 13.4, 14.4, 14.0])
        self.assertTrue(0 < mixed[-1] < 100)

    def _bars(self, closes):
        from datetime import date, timedelta
        d0 = date(2025, 1, 6)
        return [((d0 + timedelta(weeks=i)).isoformat(), c * 1.01, c * 0.99, c) for i, c in enumerate(closes)]

    def test_bearish_divergence_found(self):
        import pead_plus as pp
        # strong rally to a first high, a pullback, then a slow grind to a slightly higher high
        closes = [100 + i * 0.2 for i in range(20)]                      # base
        closes += [104 + i * 3 for i in range(8)]                          # sharp rally -> high ~125 (RSI high)
        closes += [124, 121, 118, 116, 117]                                 # pullback
        closes += [118, 119.5, 121, 122.5, 124, 125.5, 126.5]               # weaker grind to a higher high
        g = pp.rsi_divergence(self._bars(closes), "weekly")
        self.assertEqual(g["divergence"], "BEARISH", g)
        self.assertIn("lower high", g["note"])

    def test_no_divergence_on_steady_trend_and_short_history(self):
        import pead_plus as pp
        g = pp.rsi_divergence(self._bars([100 + (i % 4) for i in range(40)]), "weekly")
        self.assertIsNone(g["divergence"])
        short = pp.rsi_divergence(self._bars([100.0] * 12), "monthly")
        self.assertIsNone(short["rsi"])
        self.assertIn("Not enough monthly history", short["note"])

    def test_resample_weekly_monthly(self):
        import pead_plus as pp
        daily = [("2026-10-12", 11, 9, 10), ("2026-10-13", 12, 10, 11), ("2026-10-19", 13, 11, 12)]
        wk = pp.resample_bars(daily, "weekly")
        self.assertEqual(wk[0], ("2026-10-13", 12, 9, 11))
        self.assertEqual(len(pp.resample_bars(daily, "monthly")), 1)

    def test_divergence_raises_a_holding_flag(self):
        import pead_plus as pp
        from datetime import date
        v = pp.holding_watch_view("X", {"rsi": {"monthly": {"rsi": 66, "divergence": "BEARISH", "note": "n"}, "source": "Yahoo X.NS"}},
                                  [], None, None, {}, None, date(2026, 10, 21),
                                  rsi_weekly_local={"rsi": 58, "divergence": None, "note": "No divergence."})
        self.assertIn("monthly RSI bearish divergence", v["flags"])
        self.assertEqual(v["rsi"]["weekly"]["rsi"], 58)


class DiscontinuedOpsComparativeTests(unittest.TestCase):
    """2.9.29 (21 Oct 2026): LTTS sold its Smart World & Communication unit.
    The Q2 FY27 XBRL shows revenue from CONTINUING operations (Rs 3,040.4 Cr)
    and a discontinued-operations profit (Rs 168.6 Cr); last year's Sep-2025
    filing, read by fill_comparatives_from_listing because this document has
    no comparatives, still included the unit (Rs 2,979.5 Cr, discontinued 0).
    The card showed revenue +2.0% YoY; the company's restated growth is +12.1%.
    Revenue from a filing with discontinued operations is never compared with
    an older filing that had none (different perimeter): it stays blank.
    Profit (owners' line includes discontinued in both) is still compared;
    the Jun-2026 filing already split the unit, so QoQ stays."""

    def _parse(self, name, pe):
        blob = (Path(__file__).parent / "fixtures" / "nse" / name).read_bytes()
        return p.parse_xbrl_financials([blob], pe)

    def _listing(self):
        return [{"periodEnd": pe, "fromDate": fd, "basis": "CONSOLIDATED", "cumulative": False, "xbrlUrl": pe}
                for pe, fd in (("2026-06-30", "2026-04-01"), ("2025-09-30", "2025-07-01"), ("2025-06-30", "2025-04-01"))]

    def _docs(self):
        return {"2025-09-30": self._parse("LTTS_CONS_2025-09-30.xml", date(2025, 9, 30)),
                "2026-06-30": self._parse("LTTS_CONS_2026-06-30.xml", date(2026, 6, 30)),
                "2025-06-30": self._parse("LTTS_CONS_2025-06-30.xml", date(2025, 6, 30))}

    def test_parser_records_discontinued_operations(self):
        cur = self._parse("LTTS_CONS_2026-09-30.xml", date(2026, 9, 30))
        self.assertAlmostEqual(cur["_meta"]["discontinuedCr"], 168.6, places=1)
        ya = self._parse("LTTS_CONS_2025-09-30.xml", date(2025, 9, 30))
        self.assertEqual(ya["_meta"]["discontinuedCr"], 0)

    def test_ltts_revenue_yoy_withheld_profit_kept(self):
        cur = self._parse("LTTS_CONS_2026-09-30.xml", date(2026, 9, 30))
        p.fill_comparatives_from_listing(cur, self._listing(), date(2026, 9, 30), "CONSOLIDATED",
                                         lambda url, pe: self._docs()[url])
        self.assertIsNone(cur.get("revenue_yoy_pct"))          # was 2.04 (wrong perimeter)
        self.assertIsNone(cur.get("prior_year_revenue_cr"))
        self.assertIsNone(cur.get("ytd_revenue_yoy_pct"))       # was 2.31
        self.assertAlmostEqual(cur["pat_yoy_pct"], 66.78, places=1)   # owners' PAT both years
        self.assertAlmostEqual(cur["revenue_qoq_pct"], 3.41, places=1)  # Jun-26 already split the unit
        self.assertIsNone(cur.get("prev_q_revenue_yoy_pct"))    # Jun-26 (split) vs Jun-25 (not)
        self.assertTrue(any(i.startswith("DISCONTINUED_OPS_NOT_RESTATED") for i in cur["_meta"]["issues"]))

    def test_no_discontinued_ops_unchanged(self):
        concepts = {"revenue": "revenuefromoperations", "pat": "profitlossforperiod"}
        mk = lambda rev, pat, disc: {"revenue_cr": rev, "pat_cr": pat, "_meta": {"concepts": concepts, "discontinuedCr": disc,
                                                                            "patTotalCr": pat, "patTotalConcept": "profitlossforperiod"}}
        cur = mk(110.0, 11.0, None)
        cur["revenue_qoq_pct"] = 1.0
        p.fill_comparatives_from_listing(cur, self._listing()[1:2], date(2026, 9, 30), "CONSOLIDATED",
                                         lambda u, pe: mk(100.0, 10.0, 0))
        self.assertAlmostEqual(cur["revenue_yoy_pct"], 10.0)
        # an older filing that had discontinued ops (unit since gone) vs a current one without: comparable
        cur = mk(110.0, 11.0, 0)
        cur["revenue_qoq_pct"] = 1.0
        p.fill_comparatives_from_listing(cur, self._listing()[1:2], date(2026, 9, 30), "CONSOLIDATED",
                                         lambda u, pe: mk(100.0, 10.0, 5.0))
        self.assertAlmostEqual(cur["revenue_yoy_pct"], 10.0)


class ThemeTagTests(unittest.TestCase):
    """2.9.30: theme tags from master/themes.json (display only)."""

    def test_tags_by_symbol(self):
        import json
        import pead_plus as pp
        themes = json.loads((Path(__file__).resolve().parent.parent / "master" / "themes.json").read_text())["themes"]
        items = [{"symbol": "STLTECH", "plus": {}}, {"symbol": "syngene", "plus": {}}, {"symbol": "HCLTECH", "plus": {}}]
        self.assertEqual(pp.theme_tags(items, themes), 2)
        self.assertEqual(items[0]["plus"]["themes"], ["AI infra / OFC"])
        self.assertEqual(items[1]["plus"]["themes"], ["Pharma CDMO"])
        self.assertNotIn("themes", items[2]["plus"])
        self.assertEqual(pp.theme_tags(items, None), 0)


class ComparativeUnitErrorTests(unittest.TestCase):
    """2.9.31 (22 Oct 2026): METROBRAND's Q2 FY27 consolidated XBRL is correct
    (revenue Rs 730.27 Cr, +1.4% QoQ against the Jun-2026 filing), but its
    year-ago Sep-2025 filing was filed 100x too small (Rs 6.51 Cr revenue,
    Rs 0.68 Cr profit). fill_comparatives_from_listing took that as last year,
    the snapshot showed revenue +11,115% YoY and was REJECTED as UNIT_SUSPECT,
    so the exchange XBRL lost to the BSE table and the card had no YoY at all.
    When a comparative read from ANOTHER filing is unit-like (> 20x off) while
    the other comparative agrees with this filing, that other filing is the
    suspect one: its figures are dropped (missing, not invented, never
    rescaled) and the current filing stays VERIFIED."""

    def _parse(self, name, pe):
        blob = (Path(__file__).parent / "fixtures" / "nse" / name).read_bytes()
        return p.parse_xbrl_financials([blob], pe)

    def _listing(self):
        return [{"periodEnd": pe, "fromDate": fd, "basis": "CONSOLIDATED", "cumulative": False, "xbrlUrl": pe}
                for pe, fd in (("2026-06-30", "2026-04-01"), ("2025-09-30", "2025-07-01"), ("2025-06-30", "2025-04-01"))]

    def _docs(self):
        return {pe: self._parse(f"METROBRAND_CONS_{pe}.xml", date.fromisoformat(pe))
                for pe in ("2025-09-30", "2026-06-30", "2025-06-30")}

    def test_mis_scaled_year_ago_filing_is_dropped(self):
        cur = self._parse("METROBRAND_CONS_2026-09-30.xml", date(2026, 9, 30))
        p.fill_comparatives_from_listing(cur, self._listing(), date(2026, 9, 30), "CONSOLIDATED",
                                         lambda url, pe: self._docs()[url])
        self.assertIsNone(cur.get("revenue_yoy_pct"))          # was 11115.25
        self.assertIsNone(cur.get("prior_year_revenue_cr"))
        self.assertIsNone(cur.get("pat_yoy_pct"))
        self.assertIsNone(cur.get("pat_trend"))
        self.assertIsNone(cur.get("prior_ytd_revenue_cr"))
        self.assertIsNone(cur.get("ytd_revenue_yoy_pct"))
        self.assertIsNone(cur.get("ytd_pat_yoy_pct"))
        self.assertAlmostEqual(cur["revenue_qoq_pct"], 1.38, places=1)   # Jun-2026 filing agrees
        self.assertAlmostEqual(cur["prev_q_revenue_yoy_pct"], 14.66, places=1)
        self.assertTrue(any(i.startswith("COMPARATIVE_UNIT_SUSPECT:2025-09-30") for i in cur["_meta"]["issues"]))
        self.assertNotIn("2025-09-30", cur["_meta"].get("comparativeSources", {}))
        v = p.validate_financial_snapshot(cur, "NSE_XBRL", date(2026, 9, 30))
        self.assertEqual(v["status"], "VERIFIED")              # was REJECTED (EXTREME_REVENUE_YOY, UNIT_SUSPECT)

    def test_lone_wild_comparative_still_rejects(self):
        # Only one comparative and it is 100x off: we cannot tell which filing is wrong.
        cur = self._parse("METROBRAND_CONS_2026-09-30.xml", date(2026, 9, 30))
        p.fill_comparatives_from_listing(cur, self._listing()[1:2], date(2026, 9, 30), "CONSOLIDATED",
                                         lambda url, pe: self._docs()[url])
        self.assertAlmostEqual(cur["revenue_yoy_pct"], 11115.25, delta=1)
        self.assertEqual(p.validate_financial_snapshot(cur, "NSE_XBRL", date(2026, 9, 30))["status"], "REJECTED")

    def test_real_jump_kept(self):
        concepts = {"revenue": "revenuefromoperations", "pat": "profitlossforperiod"}
        mk = lambda rev, pat: {"revenue_cr": rev, "pat_cr": pat, "_meta": {"concepts": concepts,
                                                                          "patTotalCr": pat, "patTotalConcept": "profitlossforperiod"}}
        cur = mk(300.0, 30.0)
        docs = {"2025-09-30": mk(100.0, 10.0), "2026-06-30": mk(250.0, 25.0), "2025-06-30": mk(90.0, 9.0)}
        p.fill_comparatives_from_listing(cur, self._listing(), date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: docs[u])
        self.assertAlmostEqual(cur["revenue_yoy_pct"], 200.0)   # 3x is a real jump, not a unit error
        self.assertAlmostEqual(cur["revenue_qoq_pct"], 20.0)


class RenamedSymbolTests(unittest.TestCase):
    """2.9.32 (23 Oct 2026): ICICI Prudential Life (ISIN INE726G01019, NSE
    ICICIPRULI, BSE 540133) became ICICI Life Insurance, NSE symbol ICICILIFE.
    Discovery created a second event NSE:ICICILIFE without an ISIN (the NSE
    lookup row has none; the saved quote has isinCode INE726G01019). The two
    names differ, so the duplicate fold did not join them, the 2.9.26 repair
    took BSE 540133 away as 'another company's code' and the self-check FAILed
    'Declared results have revenue/profit' for ICICILIFE; the radar listed the
    company twice."""
    import json as _json
    import tempfile as _tempfile
    P = date(2026, 9, 30)

    def _quote(self, raw, prefix, symbol, isin, name):
        folder = raw / "nse" / f"{prefix}_2026-09-30"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "quote-1.json").write_text(self._json.dumps(
            {"metaData": {"symbol": symbol, "isinCode": isin, "companyName": name, "closePrice": 431}}))

    def _setup(self):
        root = Path(self._tempfile.mkdtemp())
        st = p.EventStore(root / "events")
        raw = root / "raw"
        old = st.ensure_event(security={"isin": "INE726G01019", "symbol": "ICICIPRULI", "nseSymbol": "ICICIPRULI",
                                        "bseSymbol": "ICICIPRULI", "bseCode": "540133",
                                        "name": "ICICI Prudential Life Insurance Company Ltd",
                                        "yahooTicker": "540133.BO"}, period_end=self.P)
        st.merge_field(old, "results_released", True, source="BSE_RESULT_ANNOUNCEMENT")
        st.merge_field(old, "market_cap_cr", 62548.3, source="NSE_QUOTE")
        st.save(old)
        new = st.ensure_event(security={"symbol": "ICICILIFE", "nseSymbol": "ICICILIFE",
                                        "name": "ICICI Life Insurance Ltd", "yahooTicker": "ICICILIFE.NS",
                                        "bseCode": "540133"}, period_end=self.P)
        st.merge_field(new, "results_released", True, source="NSE_INTEGRATED_FILING")
        st.merge_field(new, "last_price", 431.0, source="NSE_PRICE")
        st.save(new)
        self._quote(raw, "NSE_ICICILIFE", "ICICILIFE", "INE726G01019", "ICICI Life Insurance Limited")
        return st, raw, old["eventId"], new["eventId"]

    def test_renamed_symbol_folds_into_the_isin_event(self):
        st, raw, old_id, new_id = self._setup()
        master = p.SymbolMaster(Path(self._tempfile.mkdtemp()) / "symbols.json")
        stats = p.integrity_pass(st, today=date(2026, 10, 23), raw_root=raw, master=master)
        ids = [e["eventId"] for e in st.all()]
        self.assertEqual(ids, [old_id])                         # one company, one event
        self.assertEqual(st.resolve(new_id), old_id)
        ev = st.load(old_id)
        sec = ev["security"]
        self.assertEqual(sec["nseSymbol"], "ICICILIFE")         # current NSE symbol
        self.assertIn("ICICIPRULI", sec.get("formerSymbols") or [])
        self.assertEqual(sec["bseCode"], "540133")              # not stripped as another company's code
        self.assertNotIn("identityRepaired", sec)
        self.assertEqual(st.value(ev, "market_cap_cr"), 62548.3)  # verified values kept
        self.assertEqual(st.value(ev, "last_price"), 431.0)
        self.assertGreaterEqual(stats["duplicatesMerged"], 1)

    def test_earlier_wrong_code_repair_is_undone_for_a_rename(self):
        st, raw, old_id, new_id = self._setup()
        ev = st.load(new_id)
        ev["security"].pop("bseCode")
        ev["security"]["identityRepaired"] = {"wrongBseCode": "540133",
                                              "wrongBseName": "ICICI Prudential Life Insurance Company Ltd"}
        st.save(ev)
        adopted = p.adopt_quote_isins(st, raw)
        self.assertEqual([a["eventId"] for a in adopted], [new_id])
        sec = st.load(new_id)["security"]
        self.assertEqual(sec["isin"], "INE726G01019")
        self.assertNotIn("identityRepaired", sec)

    def test_quote_of_another_symbol_or_company_is_not_adopted(self):
        root = Path(self._tempfile.mkdtemp())
        st = p.EventStore(root / "events")
        raw = root / "raw"
        a = st.ensure_event(security={"symbol": "SEL", "nseSymbol": "SEL", "name": "Sanathnagar Enterprises Ltd"},
                            period_end=self.P)
        st.save(a)
        self._quote(raw, "NSE_SEL", "SEL", "INE0SUN01011", "Sungarner Energies Limited")   # other company's name
        b = st.ensure_event(security={"symbol": "ABC", "nseSymbol": "ABC", "name": "Abc Ltd"}, period_end=self.P)
        st.save(b)
        self._quote(raw, "NSE_ABC", "XYZ", "INE111A01011", "Abc Limited")                   # other symbol
        self.assertEqual(p.adopt_quote_isins(st, raw), [])
        self.assertNotIn("isin", st.load(a["eventId"])["security"])
        self.assertNotIn("isin", st.load(b["eventId"])["security"])

    def test_rebuild_accepts_price_rows_under_the_former_symbol(self):
        rows = [{"chSymbol": "ICICIPRULI", "mtimestamp": "22-Oct-2026", "chClosingPrice": 431}]
        sec = {"nseSymbol": "ICICILIFE", "formerSymbols": ["ICICIPRULI"]}
        self.assertTrue(p._payload_symbol_ok(rows, sec))
        self.assertFalse(p._payload_symbol_ok(rows, {"nseSymbol": "ICICILIFE"}))
        self.assertTrue(p._payload_symbol_ok([{"mtimestamp": "x"}], {"nseSymbol": "ICICILIFE"}))


class HeldTradeEnrichmentFirstTests(unittest.TestCase):
    """2.9.32 (23 Oct 2026): after the close, 47 results of the last two days
    (rank A0) came before the open trades (A1) in every run; ~60 declared slots
    per run and new A0 rows each hour meant GROWW / THELEELA / HCLTECH were
    never re-priced after 15:45 (last attempt 22 Oct 19:46 IST), so My trades
    judged the stops on the 22 Oct close at 20:42 IST."""

    def _ev(self, i, sym, rd, last_session):
        return {"eventId": f"E{i:04d}", "period": {"end": "2026-09-30"},
                "security": {"nseSymbol": sym, "exchangeSector": "Information Technology"},
                "fields": {"result_date": {"value": rd.isoformat(), "status": "OK"},
                           "results_released": {"value": True, "status": "OK"},
                           "revenue_cr": {"value": 10.0, "status": "OK"}, "pat_cr": {"value": 1.0, "status": "OK"}},
                "fetch": {"PRICE_HISTORY": {"lastAttempt": "2026-10-22T14:17:00Z"}},
                "plus": {"price": {"last_session": last_session.isoformat()}}}

    def test_open_trade_behind_goes_before_fresh_results(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 23, 20, 0, tzinfo=p.IST)
        today = now.date()
        fresh = [self._ev(i, f"F{i}", date(2026, 10, 22), date(2026, 10, 22)) for i in range(80)]
        held = self._ev(999, "GROWW", date(2026, 10, 14), date(2026, 10, 22))
        with mock.patch.object(p, "now_ist", return_value=now), \
                mock.patch.object(p, "open_positions", return_value=[{"symbol": "GROWW"}]):
            self.assertEqual(p.last_completed_session(today), date(2026, 10, 23))
            self.assertEqual(p.enrichment_group(held, today, held={"GROWW"})[0], "A")
            sel, _ = p.select_for_enrichment(fresh + [held], 20, today)
        self.assertEqual(sel[0], held)


class YoYMissingEnrichmentTests(unittest.TestCase):
    """2.9.33 (26 Oct 2026): DRREDDY (results 23 Oct 17:30 IST, Rs 1 lakh Cr)
    showed the BSE table (basis unknown, no YoY) for three days. Its NSE
    listing was read at 18:31 IST, before the Integrated Filing appeared, and
    the event was never enriched again: results of the last two days without
    figures (rank A0, re-tried every hour even when looked at minutes ago) and
    the prices-behind rank filled every declared slot, while a declared result
    with figures but no YoY sat in the lowest rank (A4)."""

    def _ev(self, i, sym, rd, last_session, attempt, figures=True, yoy=None):
        fields = {"result_date": {"value": rd.isoformat(), "status": "OK"},
                  "results_released": {"value": True, "status": "OK"}}
        if figures:
            fields["revenue_cr"] = {"value": 5572.6, "status": "OK"}
            fields["pat_cr"] = {"value": 695.8, "status": "OK"}
        if yoy is not None:
            fields["revenue_yoy_pct"] = {"value": yoy, "status": "OK"}
            fields["pat_yoy_pct"] = {"value": yoy, "status": "OK"}
        return {"eventId": f"E{i:04d}", "period": {"end": "2026-09-30"},
                "security": {"nseSymbol": sym, "exchangeSector": "Healthcare"},
                "fields": fields,
                "fetch": {"PRICE_HISTORY": {"lastAttempt": attempt}},
                "plus": {"price": {"last_session": last_session.isoformat()}}}

    def test_yoy_missing_is_reached_before_fresh_rows_tried_minutes_ago(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 26, 11, 0, tzinfo=p.IST)        # market hours: last closed session 23 Oct
        today = now.date()
        fresh = [self._ev(i, f"F{i}", date(2026, 10, 26), date(2026, 10, 23), "2026-10-26T05:10:00Z", figures=False)
                 for i in range(40)]
        drreddy = self._ev(999, "DRREDDY", date(2026, 10, 23), date(2026, 10, 23), "2026-10-23T15:03:04Z")
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.last_completed_session(today), date(2026, 10, 23))
            self.assertEqual(p.enrichment_group(drreddy, today), ("A", 3))
            sel, _ = p.select_for_enrichment(fresh + [drreddy], 35, today)
        self.assertIn(drreddy, sel)

    def test_fresh_row_without_figures_still_first_when_not_tried_for_2h(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 26, 11, 0, tzinfo=p.IST)
        fresh = self._ev(1, "F1", date(2026, 10, 26), date(2026, 10, 23), "2026-10-26T02:00:00Z", figures=False)
        recent = self._ev(2, "F2", date(2026, 10, 26), date(2026, 10, 23), "2026-10-26T05:10:00Z", figures=False)
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(fresh, now.date()), ("A", 0))
            self.assertEqual(p.enrichment_group(recent, now.date()), ("A", 3))

    def test_complete_result_and_old_result_unchanged(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 26, 11, 0, tzinfo=p.IST)
        done = self._ev(1, "D1", date(2026, 10, 23), date(2026, 10, 23), "2026-10-23T15:03:04Z", yoy=12.0)
        old = self._ev(2, "D2", date(2026, 10, 9), date(2026, 10, 23), "2026-10-23T15:03:04Z")   # > 10 days: no re-read
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(done, now.date()), ("A", 4))
            self.assertEqual(p.enrichment_group(old, now.date()), ("D", 0))


class ReactionDueEnrichmentTests(unittest.TestCase):
    """2.9.34 (27 Oct 2026): COFORGE (Rs 84,000 Cr) and CUBEXTUB filed after
    the close on Fri 23 Oct; their reaction session was Mon 26 Oct. Rank A0
    ("result in the last 2 days") counts calendar days, so on Monday evening
    the result was 3 days old and both rotated in rank A2 with ~315 other
    "prices behind" rows (35 declared slots per run). By Tuesday evening the
    reaction was still unmeasured (self-check FAIL) - prices last fetched
    26 Oct 09:04 IST, before the session. A closed reaction session that the
    stored prices do not yet cover now ranks A0 (when the stock traded within
    10 days of the session and was not tried in the last 2 h)."""

    def _ev(self, sym, rd, rs, last_session, attempt):
        return {"eventId": f"E-{sym}", "period": {"end": "2026-09-30"},
                "security": {"nseSymbol": sym, "exchangeSector": "Information Technology"},
                "fields": {"result_date": {"value": rd.isoformat(), "status": "OK"},
                           "results_released": {"value": True, "status": "OK"},
                           "reaction_session": {"value": rs.isoformat(), "status": "OK"},
                           "revenue_cr": {"value": 4000.0, "status": "OK"},
                           "pat_cr": {"value": 400.0, "status": "OK"},
                           "revenue_yoy_pct": {"value": 20.0, "status": "OK"},
                           "pat_yoy_pct": {"value": 20.0, "status": "OK"}},
                "fetch": {"PRICE_HISTORY": {"lastAttempt": attempt}},
                "plus": {"price": {"last_session": last_session.isoformat()}}}

    def test_friday_after_close_result_reaction_due_on_tuesday(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 27, 20, 0, tzinfo=p.IST)
        today = now.date()
        coforge = self._ev("COFORGE", date(2026, 10, 23), date(2026, 10, 26), date(2026, 10, 23),
                           "2026-10-26T03:34:01Z")
        behind = [self._ev(f"X{i}", date(2026, 10, 9), date(2026, 10, 12), date(2026, 10, 24 - (i % 3)),
                           "2026-10-20T03:00:00Z") for i in range(60)]
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(coforge, today), ("A", 0))
            sel, _ = p.select_for_enrichment(behind + [coforge], 35, today)
        self.assertIn(coforge, sel)

    def test_untraded_or_recently_tried_or_covered_not_promoted(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 27, 20, 0, tzinfo=p.IST)
        today = now.date()
        untraded = self._ev("ALSTONE", date(2026, 10, 7), date(2026, 10, 8), date(2026, 5, 25), "2026-10-26T03:34:01Z")
        tried = self._ev("CUBEXTUB", date(2026, 10, 23), date(2026, 10, 26), date(2026, 10, 23), "2026-10-27T13:30:00Z")
        covered = self._ev("DONE", date(2026, 10, 23), date(2026, 10, 26), date(2026, 10, 26), "2026-10-26T13:30:00Z")
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(untraded, today), ("A", 2))
            self.assertEqual(p.enrichment_group(tried, today), ("A", 2))
            self.assertEqual(p.enrichment_group(covered, today)[1] != 0, True)


class ReactionDueFirstInA0Tests(unittest.TestCase):
    """2.9.35 (28 Oct 2026): at 21:00 IST the reaction of 17 liquid results
    filed after the close on 27 Oct (TATACAP Rs 1.27 lakh Cr, RADICO, ACUTAAS,
    HONAUT, AWL ...) was still unmeasured. Their prices were last fetched at
    16:57 IST, before NSE posted the 28 Oct bar. Rank A0 held 117 rows, most
    of them results of 26 Oct whose reaction (27 Oct) was already measured and
    which were only "behind" by today's bar; within A0 the least recently
    enriched went first, so the 19:33 and 20:28 runs (35 declared slots) gave
    the slots to those. Within A0, a reaction that is due now goes first, then
    results without figures, then rows that only need the new bar."""

    def _ev(self, sym, rd, rs, last_session, attempt, figures=True):
        f = {"result_date": {"value": rd.isoformat(), "status": "OK"},
             "results_released": {"value": True, "status": "OK"},
             "reaction_session": {"value": rs.isoformat(), "status": "OK"}}
        if figures:
            f.update({"revenue_cr": {"value": 4000.0, "status": "OK"},
                      "pat_cr": {"value": 400.0, "status": "OK"},
                      "revenue_yoy_pct": {"value": 20.0, "status": "OK"},
                      "pat_yoy_pct": {"value": 20.0, "status": "OK"}})
        return {"eventId": f"E-{sym}", "period": {"end": "2026-09-30"},
                "security": {"nseSymbol": sym, "exchangeSector": "Financial Services"},
                "fields": f,
                "fetch": {"PRICE_HISTORY": {"lastAttempt": attempt}},
                "plus": {"price": {"last_session": last_session.isoformat()}}}

    def test_reaction_due_today_beats_rows_only_behind(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 28, 20, 28, tzinfo=p.IST)
        today = now.date()
        tatacap = self._ev("TATACAP", date(2026, 10, 27), date(2026, 10, 28), date(2026, 10, 27),
                           "2026-10-28T11:27:21Z")
        # 26 Oct results, reaction 27 Oct already in the stored prices,
        # tried earlier in the afternoon (so they sort first by recency).
        measured = [self._ev(f"M{i}", date(2026, 10, 26), date(2026, 10, 27), date(2026, 10, 27),
                             "2026-10-28T08:30:00Z") for i in range(60)]
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(tatacap, today), ("A", 0))
            self.assertEqual(p.enrichment_group(measured[0], today), ("A", 0))
            sel, _ = p.select_for_enrichment(measured + [tatacap], 35, today)
        self.assertIn(tatacap, sel)
        self.assertIs(sel[0], tatacap)

    def test_no_figures_before_rows_only_behind(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 28, 20, 28, tzinfo=p.IST)
        today = now.date()
        fresh = self._ev("TVSMOTOR", date(2026, 10, 28), date(2026, 10, 29), date(2026, 10, 27),
                         "2026-10-28T12:00:00Z", figures=False)
        measured = [self._ev(f"M{i}", date(2026, 10, 26), date(2026, 10, 27), date(2026, 10, 27),
                             "2026-10-28T08:30:00Z") for i in range(60)]
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            sel, _ = p.select_for_enrichment(measured + [fresh], 35, today)
        self.assertIs(sel[0], fresh)


class IndAs117InsurerTests(unittest.TestCase):
    """Engine 2.9.36: STARHEALTH's Q2 FY27 filing uses NSE's new Ind AS 117
    insurance taxonomy (IF_INS_COM_IND_AS): the top line is InsuranceRevenue,
    not premium earned, so revenue was never read and the card had profit only
    (self-check FAIL "Declared results have revenue/profit")."""

    FIXTURE = Path(__file__).parent / "fixtures" / "nse" / "STARHEALTH_INDAS117_2026-09-30.xml"

    def test_insurance_revenue_is_read(self):
        r = p.parse_xbrl_financials([self.FIXTURE.read_bytes()], date(2026, 9, 30))
        self.assertEqual(r["revenue_cr"], 5073.77)
        self.assertEqual(r["pat_cr"], 264.81)
        self.assertEqual(r["basis"], "STANDALONE")
        self.assertEqual(r["_meta"]["revenueDefinition"], "INSURANCE_REVENUE")
        self.assertEqual(r["_meta"]["concepts"]["revenue"], "insurancerevenue")
        self.assertEqual(r["ytd_revenue_cr"], 9930.38)
        self.assertIsNone(r.get("revenue_yoy_pct"))          # no comparatives in the document

    def test_not_compared_with_old_premium_filing(self):
        r = p.parse_xbrl_financials([self.FIXTURE.read_bytes()], date(2026, 9, 30))
        listing = [{"periodEnd": "2025-09-30", "basis": "STANDALONE", "cumulative": False, "xbrlUrl": "ya"},
                   {"periodEnd": "2026-06-30", "basis": "STANDALONE", "cumulative": False, "xbrlUrl": "pq"}]
        old = {"revenue_cr": 4500.0, "pat_cr": 100.0,
               "_meta": {"concepts": {"revenue": "premiumearned", "pat": "profitlossforperiod"}}}
        q1 = {"revenue_cr": 4856.6, "pat_cr": 549.73,
              "_meta": {"concepts": {"revenue": "insurancerevenue", "pat": "profitlossforperiod"}}}
        p.fill_comparatives_from_listing(r, listing, date(2026, 9, 30), "STANDALONE",
                                         lambda u, pe: {"ya": old, "pq": q1}[u])
        self.assertIsNone(r.get("revenue_yoy_pct"))          # premium vs insurance revenue never mixed
        self.assertAlmostEqual(r["revenue_qoq_pct"], 4.47, places=1)   # same Ind AS 117 concept


class ParserBumpReReadTests(unittest.TestCase):
    """2.9.37 (30 Oct 2026): 2.9.36 bumped XBRL_PARSER_VERSION to 11 so that
    STARHEALTH's stored Ind AS 117 filing would be re-read with the new
    InsuranceRevenue concept. The re-read only happens when the event is
    enriched, and STARHEALTH (result 27 Oct, PAT only) rotated in rank A2/A3
    behind ~300 rows: 24 h later its snapshot was still parserVersion 10 and
    the self-check still FAILed "Declared results have revenue/profit". A
    declared result with figures missing whose stored XBRL snapshot is from an
    older parser now ranks A0 (subrank 1), when not tried in the last 2 h."""

    def _ev(self, parser_version, attempt="2026-10-29T15:24:11Z"):
        return {"eventId": "INE575P01011_2026-09-30", "period": {"end": "2026-09-30"},
                "security": {"nseSymbol": "STARHEALTH", "exchangeSector": "Financial Services"},
                "fields": {"result_date": {"value": "2026-10-27", "status": "OK"},
                           "results_released": {"value": True, "status": "OK"},
                           "reaction_session": {"value": "2026-10-28", "status": "OK"},
                           "pat_cr": {"value": 264.81, "status": "OK"}},
                "financialSnapshots": {"NSE_XBRL": {"parserVersion": parser_version,
                                                    "values": {"pat_cr": 264.81}}},
                "fetch": {"PRICE_HISTORY": {"lastAttempt": attempt}},
                "plus": {"price": {"last_session": "2026-10-29"}}}

    def _behind(self, i):
        return {"eventId": f"E{i}", "period": {"end": "2026-09-30"},
                "security": {"nseSymbol": f"S{i}", "exchangeSector": "IT"},
                "fields": {"result_date": {"value": "2026-10-22", "status": "OK"},
                           "results_released": {"value": True, "status": "OK"},
                           "reaction_session": {"value": "2026-10-23", "status": "OK"},
                           "revenue_cr": {"value": 100.0, "status": "OK"},
                           "pat_cr": {"value": 10.0, "status": "OK"},
                           "revenue_yoy_pct": {"value": 5.0, "status": "OK"},
                           "pat_yoy_pct": {"value": 5.0, "status": "OK"}},
                "fetch": {"PRICE_HISTORY": {"lastAttempt": "2026-10-28T10:00:00Z"}},
                "plus": {"price": {"last_session": "2026-10-28"}}}

    def test_stale_parser_snapshot_without_figures_jumps_queue(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 30, 20, 54, tzinfo=p.IST)
        today = now.date()
        star = self._ev(p.XBRL_PARSER_VERSION - 1)
        others = [self._behind(i) for i in range(80)]
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(star, today), ("A", 0))
            sel, _ = p.select_for_enrichment(others + [star], 35, today)
        self.assertIn(star, sel)

    def test_current_parser_or_recent_try_does_not_jump(self):
        from datetime import datetime as _dt
        now = _dt(2026, 10, 30, 20, 54, tzinfo=p.IST)
        today = now.date()
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertNotEqual(p.enrichment_group(self._ev(p.XBRL_PARSER_VERSION), today), ("A", 0))
            self.assertNotEqual(p.enrichment_group(self._ev(p.XBRL_PARSER_VERSION - 1, "2026-10-30T14:30:00Z"), today), ("A", 0))


class BseRenameDuplicateTests(unittest.TestCase):
    """2.9.37 (30 Oct 2026): three companies appeared twice on the radar.
    VIRAT: BSE renamed scrip 530521 from "Virat Industries Ltd" to "Brahm
    Virat Industries Corporation Ltd"; two calendar payloads (same code, same
    URL) gave two names and the second became BSE:530521 because the names
    differ. NRBBEARING: "NRB Bearing Limited" (NSE) vs "NRB Bearings Ltd"
    (BSE) failed the name test (plural). 21STCENMGM: BSE's announcement says
    "Twentyfirst Century Management Services Ltd", the ISIN event "21st
    Century ..."; ensure_event saw a name conflict, dropped the alias and
    re-created BSE:526921 every few runs, although BSE's own lookup of 526921
    returns that ISIN. One BSE code is one company when the code is the
    event's only identity or BSE's lookup confirms it for the event's ISIN.
    A code attached to an NSE company without that confirmation (Bright Solar
    with Bright Outdoor's 543831) still never folds."""
    P = date(2026, 9, 30)

    def _store(self):
        root = Path(tempfile.mkdtemp())
        return p.EventStore(root / "events"), root / "raw"

    def test_plural_name_matches(self):
        self.assertTrue(p.same_company({"name": "NRB Bearing Limited"}, {"name": "NRB Bearings Ltd"}))
        self.assertFalse(p.same_company({"name": "Sanathnagar Enterprises Ltd"}, {"name": "Sungarner Energies Limited"}))

    def test_renamed_bse_scrip_folds(self):
        st, _ = self._store()
        a = st.ensure_event(security={"symbol": "VIRAT", "bseSymbol": "VIRAT", "bseCode": "530521",
                                      "name": "Virat Industries Ltd"}, period_end=self.P)
        st.save(a)
        b = st.ensure_event(security={"symbol": "VIRAT", "bseSymbol": "VIRAT", "bseCode": "530521",
                                      "name": "Brahm Virat Industries Corporation Ltd"}, period_end=self.P)
        st.save(b)
        p.merge_duplicate_events(st)
        self.assertEqual(len(st.all()), 1)

    def _isin_event(self, st, raw):
        folder = raw / "bse" / "BSE_526921_2026-09-30"
        folder.mkdir(parents=True)
        (folder / "lookup-1.json").write_text(json.dumps({"bse_code": "526921", "isin": "INE253B01015",
                                                          "company_name": "TWENTYFIRST CENTURY MANAGEMENT SERVICES LTD",
                                                          "symbol": "21STCENMGM"}))
        ev = st.ensure_event(security={"isin": "INE253B01015", "nseSymbol": "21STCENMGM", "symbol": "21STCENMGM",
                                       "bseSymbol": "21STCENMGM", "bseCode": "526921",
                                       "name": "21st Century Management Services Limited"}, period_end=self.P)
        ev["fetch"]["BSE_LOOKUP"] = {"status": "OK", "rawRef": "raw/bse/BSE_526921_2026-09-30/lookup-1.json"}
        st.save(ev)
        st.add_alias("BSE:526921|2026-09-30", ev["eventId"])
        st.add_alias("NSE:21STCENMGM|2026-09-30", ev["eventId"])
        return ev

    def test_confirmed_code_routes_to_isin_event(self):
        st, raw = self._store()
        with mock.patch.object(p, "RAW_DIR", raw):
            ev = self._isin_event(st, raw)
            got = st.ensure_event(security={"symbol": "21STCENMGM", "bseSymbol": "21STCENMGM", "bseCode": "526921",
                                            "name": "Twentyfirst Century Management Services Ltd"}, period_end=self.P)
        self.assertEqual(got["eventId"], ev["eventId"])
        self.assertEqual(st.aliases().get("BSE:526921|2026-09-30"), ev["eventId"])

    def test_existing_duplicate_folds_into_confirmed_isin_event(self):
        st, raw = self._store()
        with mock.patch.object(p, "RAW_DIR", raw):
            ev = self._isin_event(st, raw)
            st.aliases().pop("BSE:526921|2026-09-30")
            st.aliases().pop("NSE:21STCENMGM|2026-09-30")
            dup = st.ensure_event(security={"symbol": "21STCENMGM", "bseSymbol": "21STCENMGM", "bseCode": "526921",
                                            "name": "Twentyfirst Century Management Services Ltd"}, period_end=self.P)
            st.save(dup)
            self.assertEqual(len(st.all()), 2)
            p.merge_duplicate_events(st)
        ids = [e["eventId"] for e in st.all()]
        self.assertEqual(ids, [ev["eventId"]])

    def test_unconfirmed_code_on_nse_company_never_folds(self):
        st, raw = self._store()
        folder = raw / "bse" / "NSE_BRIGHT_2026-09-30"
        folder.mkdir(parents=True)
        (folder / "lookup-1.json").write_text(json.dumps({"bse_code": "543831", "isin": "INE0OMI01019",
                                                          "company_name": "BRIGHT OUTDOOR MEDIA LTD", "symbol": "BRIGHT"}))
        with mock.patch.object(p, "RAW_DIR", raw):
            solar = st.ensure_event(security={"symbol": "BRIGHT", "nseSymbol": "BRIGHT", "bseCode": "543831",
                                              "bseSymbol": "BRIGHT", "name": "Bright Solar Limited"}, period_end=self.P)
            solar["fetch"]["BSE_LOOKUP"] = {"status": "OK", "rawRef": "raw/bse/NSE_BRIGHT_2026-09-30/lookup-1.json"}
            st.save(solar)
            outdoor = st.ensure_event(security={"symbol": "BRIGHT", "bseSymbol": "BRIGHT", "bseCode": "543831",
                                                "name": "Bright Outdoor Media Ltd"}, period_end=self.P)
            st.save(outdoor)
            self.assertNotEqual(outdoor["eventId"], solar["eventId"])
            p.merge_duplicate_events(st)
        self.assertEqual(len(st.all()), 2)


class BseScripNameCacheTests(unittest.TestCase):
    """2 Nov 2026: discovery called getScripName once per BSE announcement
    row (1,362 rows x ~2 s), every run. The 40-minute budget was gone before
    enrichment started: 6 of 11 runs enriched 0 companies, so RELIANCE's and
    251 other 2 Nov reactions were unmeasured at 21:00 IST and the BSE calendar
    was never read."""

    def _run(self, store, rows, calendar=()):
        calls = []

        class FakeBSE:
            def __init__(self, ctx): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def result_announcements(self, a, b): return rows, "raw"
            def result_calendar(self, a, b): return list(calendar), "raw2"
            def scrip_name(self, code, event_id):
                calls.append(code)
                return f"SYM{code}", "raw3"

        class FakeNSE(FakeBSE):
            def financial_results(self, a, b): return [], "r"
            def board_meetings(self, a, b): return [], "r"

        master = mock.Mock()
        with mock.patch.object(p, "BSEAdapter", FakeBSE), mock.patch.object(p, "NSEAdapter", FakeNSE):
            stats = p.discover_events(store, master, mock.Mock())
        return calls, stats

    def _row(self, code):
        return {"SCRIP_CD": code, "NEWS_DT": "2026-10-31T18:00:00",
                "HEADLINE": "Financial results for the quarter ended September 30, 2026",
                "SLONGNAME": f"Company {code} Ltd"}

    def test_known_codes_never_call_the_exchange(self):
        with tempfile.TemporaryDirectory() as td:
            store = p.EventStore(Path(td) / "events")
            store.save({"eventId": "E1", "security": {"bseCode": "500325", "bseSymbol": "RELIANCE", "name": "Company 500325 Ltd"},
                        "period": {"end": "2026-09-30"}, "fields": {}})
            calls, stats = self._run(store, [self._row("500325")] * 3)
            self.assertEqual(calls, [])
            self.assertEqual(stats["bseFilings"], 3)

    def test_unknown_code_is_asked_once_per_run(self):
        with tempfile.TemporaryDirectory() as td:
            store = p.EventStore(Path(td) / "events")
            calls, _ = self._run(store, [self._row("111111"), self._row("111111")])
            self.assertEqual(calls, ["111111"])

    def test_lookups_are_capped_per_run(self):
        with tempfile.TemporaryDirectory() as td:
            store = p.EventStore(Path(td) / "events")
            rows = [self._row(str(100000 + i)) for i in range(p.BSE_SCRIP_NAME_BUDGET + 25)]
            calls, stats = self._run(store, rows)
            self.assertEqual(len(calls), p.BSE_SCRIP_NAME_BUDGET)
            self.assertEqual(stats["bseFilings"], len(rows))   # rows beyond the cap still recorded


class ReactionBacklogSurgeTests(unittest.TestCase):
    """2 Nov 2026: 96 liquid reactions (RELIANCE, SUNPHARMA, NTPC ...) waited
    among 254 due rows with 35 declared slots a run, least recently enriched
    first, so illiquid names took slots ahead of them."""

    def _ev(self, i, liquid=True, attempt="2026-11-02T05:00:00Z"):
        return {"eventId": f"E{i:04d}", "period": {"end": "2026-09-30"},
                "security": {"nseSymbol": f"S{i}", "exchangeSector": "Information Technology"},
                "fields": {"result_date": {"value": "2026-10-30", "status": "OK"},
                           "reaction_session": {"value": "2026-11-02", "status": "OK"},
                           "results_released": {"value": True, "status": "OK"},
                           "revenue_cr": {"value": 10.0, "status": "OK"}, "pat_cr": {"value": 1.0, "status": "OK"}},
                "plus": {"price": {"last_session": "2026-10-30"}},
                "derived": {"plus": {"liquidity": {"pass": liquid}}},
                "fetch": {"PRICE_HISTORY": {"lastAttempt": attempt}}}

    def _others(self):
        """100 upcoming rows (B) and 40 never-enriched ones (C)."""
        up = [{"eventId": f"U{i}", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": f"U{i}"},
               "fields": {"result_date": {"value": "2026-11-05", "status": "OK"}}} for i in range(100)]
        never = [{"eventId": f"N{i}", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": f"N{i}"},
                  "fields": {"result_date": {"value": "2026-12-20", "status": "OK"}}} for i in range(40)]
        return up + never

    def _select(self, cands):
        from datetime import datetime as _dt
        now = _dt(2026, 11, 2, 21, 0, tzinfo=p.IST)
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            return p.select_for_enrichment(cands, 120, now.date())

    def test_liquid_reactions_go_before_illiquid_ones(self):
        illiquid = [self._ev(i, liquid=False, attempt="2026-11-01T05:00:00Z") for i in range(40)]
        liquid = [self._ev(100 + i) for i in range(10)]
        sel, _ = self._select(illiquid + liquid)
        self.assertEqual({e["eventId"] for e in sel[:10]}, {e["eventId"] for e in liquid})

    def test_backlog_borrows_slots_and_small_queue_does_not(self):
        big = [self._ev(i) for i in range(p.ENRICH_SLOTS_DECLARED + 20)]
        upcoming = self._others()
        _, counts = self._select(big + upcoming)
        self.assertEqual(counts["selectedDeclared"], p.ENRICH_SLOTS_DECLARED + 20)
        self.assertLessEqual(counts["selectedDeclared"], p.ENRICH_SLOTS_DECLARED_SURGE)
        self.assertEqual(counts["selectedUpcoming"], p.ENRICH_SLOTS_UPCOMING)
        small = [self._ev(i) for i in range(p.ENRICH_SLOTS_DECLARED - 5)]
        _, counts = self._select(small + upcoming)
        self.assertEqual(counts["selectedDeclared"], p.ENRICH_SLOTS_DECLARED - 5)

    def test_illiquid_backlog_alone_does_not_surge(self):
        rows = [self._ev(i, liquid=False) for i in range(p.ENRICH_SLOTS_DECLARED + 40)]
        _, counts = self._select(rows + self._others())
        self.assertEqual(counts["selectedDeclared"], p.ENRICH_SLOTS_DECLARED)


class LargeCompaniesFirstInBacklogTests(unittest.TestCase):
    """2.9.42: HDFCBANK, LT, WIPRO ... (declared late on 4 Nov by 2.9.40) were
    still without figures after three runs: rank A0 sorted reaction-due rows
    first and all rows least recently enriched first, and the listing read had
    just stamped them, so ~390 smaller rows went ahead at 45 free slots a run."""

    def _ev(self, i, mcap, due=True, late=None, attempt="2026-11-03T14:00:00Z", liquid=True):
        ev = {"eventId": f"E{i:04d}", "period": {"end": "2026-09-30"},
              "security": {"nseSymbol": f"S{i}", "exchangeSector": "Information Technology"},
              "fields": {"result_date": {"value": "2026-10-17", "status": "OK"},
                         "results_released": {"value": True, "status": "OK"},
                         "market_cap_cr": {"value": mcap, "status": "OK"}},
              "plus": {"price": {"last_session": "2026-11-02" if due else "2026-11-04"}},
              "derived": {"plus": {"liquidity": {"pass": liquid}}},
              "fetch": {"PRICE_HISTORY": {"lastAttempt": attempt},
                        "NSE_RESULT_LISTING": {"lastAttempt": late or attempt}}}
        ev["fields"]["reaction_session"] = {"value": "2026-11-04" if due else "2026-10-19", "status": "OK"}
        if late:
            ev["lateDeclaredAt"] = late
        return ev

    def _select(self, cands):
        from datetime import datetime as _dt
        now = _dt(2026, 11, 5, 21, 0, tzinfo=p.IST)
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            return p.select_for_enrichment(cands, 120, now.date())

    def test_late_declared_large_company_beats_small_reaction_backlog(self):
        small = [self._ev(i, 1500) for i in range(300)]
        hdfc = self._ev(900, 1068200, due=False, late="2026-11-04T16:21:34Z", attempt="2026-10-24T09:54:25Z")
        sel, _ = self._select(small + [hdfc])
        self.assertIn(hdfc["eventId"], [e["eventId"] for e in sel[:p.ENRICH_SLOTS_DECLARED]])

    def test_large_reaction_due_goes_before_large_figures_only(self):
        big_fig = self._ev(1, 50000, due=False, late="2026-11-04T16:21:34Z")
        big_due = self._ev(2, 50000)
        sel, _ = self._select([big_fig, big_due])
        self.assertEqual([e["eventId"] for e in sel[:2]], [big_due["eventId"], big_fig["eventId"]])

    def test_unknown_or_illiquid_never_counts_as_large(self):
        unknown = self._ev(1, None)
        illiquid = self._ev(2, 50000, liquid=False)
        large = self._ev(3, 50000, attempt="2026-11-04T20:00:00Z")
        sel, _ = self._select([unknown, illiquid, large])
        self.assertEqual(sel[0]["eventId"], large["eventId"])
        self.assertEqual(sel[-1]["eventId"], illiquid["eventId"])

    def test_large_backlog_borrows_up_to_the_surge(self):
        rows = [self._ev(i, 8000) for i in range(300)]
        up = [{"eventId": f"U{i}", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": f"U{i}"},
               "fields": {"result_date": {"value": "2026-11-07", "status": "OK"}}} for i in range(100)]
        _, counts = self._select(rows + up)
        self.assertEqual(counts["selectedDeclared"], p.ENRICH_SLOTS_DECLARED_SURGE)
        self.assertEqual(counts["selectedUpcoming"], 120 - p.ENRICH_SLOTS_DECLARED_SURGE)
        self.assertGreaterEqual(p.ENRICH_SLOTS_DECLARED_SURGE, 95)


class WorkflowCheckoutTests(unittest.TestCase):
    """5 Nov 2026: a run dispatched while another was running waited in the
    queue, checked out the commit it was queued on, spent 30 minutes on the old
    event store, and its push failed on a rebase conflict with the first run's
    data: the whole run was lost."""

    def test_engine_run_starts_from_the_branch_tip(self):
        wf = (Path(__file__).resolve().parents[1] / ".github/workflows/scan.yml").read_text(encoding="utf-8")
        checkout = wf[wf.index("actions/checkout@v4"):wf.index("Set up Python")]
        self.assertIn("ref: ${{ github.ref_name }}", checkout)


class WorkflowQueuesNextRunTests(unittest.TestCase):
    """2.9.44 (12 Nov 2026): GitHub's hourly schedule fired only 2-3 runs a day
    from 6 Nov, some 6 hours late, so the page sat on 06:44 data at 13:28. A
    finished run queues the next one during the session window."""

    def test_finished_run_dispatches_the_next(self):
        wf = (Path(__file__).resolve().parents[1] / ".github/workflows/scan.yml").read_text(encoding="utf-8")
        self.assertIn("actions: write", wf)
        step = wf[wf.index("name: Queue the next run"):]
        self.assertIn("success()", step)
        self.assertIn("actions/workflows/scan.yml/dispatches", step)
        self.assertIn("inputs[mode]=run", step)
        self.assertIn("Asia/Kolkata", step)          # window in IST, not runner time
        self.assertIn("status=${st}", step)          # never stacks a second waiting run


class LivePlansOnFreshPricesTests(unittest.TestCase):
    """2.9.39 (evening check, 3 Nov 2026): 163 of 196 live Radar plans of liquid
    companies were priced on a close older than 2 Nov (JSWSTEEL, ADANIPOWER,
    IDFCFIRSTB 28 Oct; CARERATING graded A on 30 Oct), and DRREDDY / SHREECEM /
    ATUL still had no NSE filing read 11 days after the result. In peak season
    rank A0 (every result of the last 2 days, even when only the latest bar is
    due) took all the declared slots, ahead of A1 (live plans) and of the figure
    gaps, which sat BELOW ~1,000 "prices behind" rows and so were never reached."""

    NOW = (2026, 11, 3, 20, 30)

    def _ev(self, eid, rd="2026-11-02", rs="2026-11-03", last="2026-11-02", attempt="2026-11-03T10:00:00Z",
            signal=None, liquid=True, figures=True, yoy=12.0, listing=None):
        fields = {"result_date": {"value": rd, "status": "OK"}, "reaction_session": {"value": rs, "status": "OK"},
                  "results_released": {"value": True, "status": "OK"}}
        if figures:
            fields["revenue_cr"] = {"value": 10.0, "status": "OK"}
            fields["pat_cr"] = {"value": 1.0, "status": "OK"}
        if yoy is not None:
            fields["revenue_yoy_pct"] = {"value": yoy, "status": "OK"}
            fields["pat_yoy_pct"] = {"value": yoy, "status": "OK"}
        ev = {"eventId": eid, "period": {"end": "2026-09-30"},
              "security": {"nseSymbol": eid, "exchangeSector": "Metals"}, "fields": fields,
              "plus": {"price": {"last_session": last}},
              "derived": {"plus": {"liquidity": {"pass": liquid}, "plan": {"signal": signal}}},
              "fetch": {"PRICE_HISTORY": {"lastAttempt": attempt}}}
        if listing is not None:
            ev["nseResultListing"] = {"v": 2, "fetchedAt": "2026-10-23T13:01:42Z", "rows": listing}
        return ev

    def _select(self, rows, cap=120):
        from datetime import datetime as _dt
        now = _dt(*self.NOW, tzinfo=p.IST)
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            return p.select_for_enrichment(rows, cap, now.date())

    def _group(self, ev):
        from datetime import datetime as _dt
        now = _dt(*self.NOW, tzinfo=p.IST)
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            return p.enrichment_group(ev, now.date())

    def test_live_plan_before_rows_only_behind_by_the_latest_bar(self):
        # 100 results of 2 Nov whose reaction is measured: only the 3 Nov bar is
        # due. They were looked at earlier than the live plan, so the old order
        # took them first and JSWSTEEL stayed on its 28 Oct close.
        latest_bar = [self._ev(f"N{i}", last="2026-11-02", rs="2026-11-02", attempt="2026-11-03T02:00:00Z")
                      for i in range(100)]
        jsw = self._ev("JSWSTEEL", rd="2026-10-23", rs="2026-10-26", last="2026-10-28",
                       attempt="2026-11-03T06:00:00Z", signal="ENTRY_TRIGGERED")
        sel, _ = self._select(latest_bar + [jsw], cap=35)
        self.assertIn("JSWSTEEL", [e["eventId"] for e in sel])

    def test_live_result_of_the_last_two_days_counts_as_live(self):
        rows = [self._ev(f"N{i}", last="2026-11-02", rs="2026-11-02", attempt="2026-11-03T02:00:00Z") for i in range(50)]
        live = self._ev("MARICO", last="2026-11-02", rs="2026-11-02", attempt="2026-11-03T09:00:00Z", signal="NEAR_ENTRY")
        sel, _ = self._select(rows + [live], cap=35)
        self.assertEqual(sel[0]["eventId"], "MARICO")

    def test_reaction_due_still_goes_before_live_plans(self):
        live = self._ev("OLD", rd="2026-10-23", rs="2026-10-26", last="2026-10-28",
                        attempt="2026-10-28T06:00:00Z", signal="NEAR_ENTRY")
        due = self._ev("DUE", rd="2026-11-02", rs="2026-11-03", last="2026-11-02", attempt="2026-11-03T02:00:00Z")
        sel, _ = self._select([live, due])
        self.assertEqual([e["eventId"] for e in sel[:2]], ["DUE", "OLD"])

    def test_illiquid_live_plan_does_not_jump(self):
        ill = self._ev("ILL", rd="2026-10-23", rs="2026-10-26", last="2026-10-28", attempt="2026-10-28T06:00:00Z",
                       signal="NEAR_ENTRY", liquid=False)
        tradable = self._ev("TRD", rd="2026-11-02", rs="2026-11-02", last="2026-11-02", attempt="2026-11-03T10:00:00Z")
        sel, _ = self._select([ill, tradable])
        self.assertEqual(sel[0]["eventId"], "TRD")

    def test_live_backlog_surges_declared_slots(self):
        live = [self._ev(f"L{i}", rd="2026-10-23", rs="2026-10-26", last="2026-10-28",
                         attempt="2026-10-28T06:00:00Z", signal="WATCH") for i in range(60)]
        _, counts = self._select(live)
        self.assertEqual(counts["selectedDeclared"], 60)
        self.assertGreaterEqual(counts["urgentDeclared"], 60)

    def test_results_without_figures_cannot_starve_live_plans(self):
        # No-figure rows come back every 2 h, so their queue never empties.
        fresh = [self._ev(f"F{i}", rd="2026-11-03", rs="2026-11-04", last="2026-11-03", figures=False, yoy=None,
                          attempt="2026-11-03T02:00:00Z") for i in range(200)]
        live = [self._ev(f"L{i}", rd="2026-10-23", rs="2026-10-26", last="2026-10-28",
                         attempt="2026-10-28T06:00:00Z", signal="WATCH") for i in range(40)]
        ya = [{"periodEnd": "2026-06-30", "basis": "CONSOLIDATED", "xbrlUrl": "x"}]
        gaps = [self._ev(f"G{i}", rd="2026-10-23", rs="2026-10-26", last="2026-10-26", yoy=None,
                         attempt="2026-10-26T19:21:44Z", listing=ya) for i in range(10)]
        sel, counts = self._select(fresh + live + gaps, cap=p.ENRICH_SLOTS_DECLARED_SURGE)
        ids = [e["eventId"] for e in sel]
        self.assertEqual(counts["selectedDeclared"], p.ENRICH_SLOTS_DECLARED_SURGE)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sum(1 for x in ids if x.startswith("L")), p.ENRICH_RESERVE_LIVE)
        self.assertEqual(sum(1 for x in ids if x.startswith("G")), p.ENRICH_RESERVE_GAPS)
        self.assertTrue(ids[0].startswith("F"))     # processing order unchanged

    def test_figure_gap_goes_before_prices_behind(self):
        # DRREDDY: BSE table only, listing read before the NSE filing appeared.
        ya = [{"periodEnd": "2026-06-30", "basis": "CONSOLIDATED", "xbrlUrl": "x"}]
        dr = self._ev("DRREDDY", rd="2026-10-23", rs="2026-10-26", last="2026-10-26", yoy=None,
                      attempt="2026-10-26T19:21:44Z", listing=ya)
        behind = [self._ev(f"B{i}", rd="2026-10-20", rs="2026-10-21", last="2026-10-21", attempt="2026-10-22T02:00:00Z")
                  for i in range(200)]
        self.assertEqual(self._group(dr), ("A", 3))      # day 11, but the filing was never found
        sel, _ = self._select(behind + [dr], cap=35)
        self.assertEqual(sel[0]["eventId"], "DRREDDY")

    def test_figure_gap_tried_recently_stays_in_rotation(self):
        ya = [{"periodEnd": "2026-06-30", "basis": "CONSOLIDATED", "xbrlUrl": "x"}]
        dr = self._ev("DRREDDY", rd="2026-10-23", rs="2026-10-26", last="2026-10-26", yoy=None,
                      attempt="2026-11-03T14:30:00Z", listing=ya)
        self.assertEqual(self._group(dr), ("A", 2))

    def test_old_gap_with_the_filing_found_is_not_retried(self):
        found = [{"periodEnd": "2026-09-30", "basis": "CONSOLIDATED", "xbrlUrl": "x"}]
        dr = self._ev("TRF", rd="2026-10-14", rs="2026-10-15", last="2026-11-03", yoy=None,
                      attempt="2026-10-26T19:21:44Z", listing=found)
        self.assertEqual(self._group(dr), ("D", 0))

    def test_illiquid_figure_gap_stays_behind_prices(self):
        gap = self._ev("TINY", rd="2026-10-25", rs="2026-10-26", last="2026-10-30", figures=False, yoy=None,
                       attempt="2026-10-30T02:00:00Z", liquid=False)
        tradable = self._ev("TRD", rd="2026-10-25", rs="2026-10-26", last="2026-10-30", figures=False, yoy=None,
                            attempt="2026-11-01T02:00:00Z")
        self.assertEqual(self._group(gap), ("A", 2))
        sel, _ = self._select([gap, tradable])
        self.assertEqual(sel[0]["eventId"], "TRD")

    def test_self_audit_lists_live_plans_on_old_closes(self):
        import pead_plus as pp
        def it(sym, last, liquid=True, signal="NEAR_ENTRY"):
            return {"symbol": sym, "resultsReleased": True, "resultDate": "2026-10-20", "entrySignal": signal,
                    "priceContext": {}, "plus": {"price": {"last_session": last}, "plan": {"signal": signal},
                                                 "liquidity": {"pass": liquid}}}
        items = [it("JSWSTEEL", "2026-10-28"), it("MARICO", "2026-11-02"), it("ILL", "2026-10-28", liquid=False),
                 it("OUT", "2026-10-28", signal="NO_ENTRY")]
        audit = pp.self_audit(items, {}, {}, date(2026, 11, 3))
        c = next(x for x in audit["checks"] if x["check"].startswith("Live plans priced"))
        self.assertEqual((c["status"], c["examples"]), ("WARN", ["JSWSTEEL"]))


class StopAboveEntryTests(unittest.TestCase):
    """2 Nov 2026: IOC gapped up on its reaction day; the "pullback" trigger was
    the session before the result (130.15) while the stop, 1% under the
    result-day low, was 131.18: a published plan with its stop ABOVE its entry
    (riskPct -0.79). Radar graded it B. SADHNANIQ the same (2.23 / 2.32)."""

    def _plan(self, day_before_high=130.15, low=132.51):
        import pead_plus as pp
        x = {"ema10": 130.98, "ema21": 134.0, "ema63": 128.0, "sessions_since_reaction": 0,
             "reaction_close": 134.6, "reclaimed_prev_high": True, "day_before_high": day_before_high,
             "prev_session_high": 136.4, "base_broken": False}
        return pp.trade_plan(released=True, reaction_traded=True, quality_ok=True, x=x, last_price=134.6,
                             result_return=2.0, rvol=1.5, result_low=low, result_high=136.4)

    def test_stop_at_or_above_entry_publishes_no_levels(self):
        plan = self._plan()
        self.assertEqual(plan["signal"], "WATCH")
        self.assertIsNone(plan["entry"])
        self.assertIsNone(plan["sl"])
        self.assertIsNone(plan["riskPct"])

    def test_valid_pullback_keeps_its_levels(self):
        plan = self._plan(day_before_high=133.5, low=132.51)
        self.assertEqual(plan["signal"], "ENTRY_PULLBACK")
        self.assertEqual(plan["entry"], 133.5)
        self.assertLess(plan["sl"], plan["entry"])

    def test_logged_impossible_entry_is_dropped(self):
        from datetime import date as _d
        import pead_plus as pp
        log = {"full": {"date": "2026-10-29", "entry": 2.23, "sl": 2.32, "signal": "ENTRY_PULLBACK", "minSeen": 2.34}}
        out = pp.update_trade_log(log, {"signal": "WATCH"}, 2.34, _d(2026, 11, 2))
        self.assertNotIn("full", out)
        good = {"full": {"date": "2026-10-29", "entry": 3.0, "sl": 2.5, "signal": "ENTRY_PULLBACK", "minSeen": 3.0}}
        self.assertIn("full", pp.update_trade_log(good, {"signal": "WATCH"}, 3.1, _d(2026, 11, 2)))

    def test_self_audit_fails_a_stop_above_entry(self):
        from datetime import date as _d
        import pead_plus as pp
        items = [{"symbol": "X", "resultsReleased": True, "entry": 130.15, "sl": 131.18, "plus": {}, "priceContext": {}, "fundamentalSnapshot": {}}]
        audit = pp.self_audit(items, {}, {}, _d(2026, 11, 2))
        chk = [c for c in audit["checks"] if c["check"] == "Stop below entry on every published plan"]
        self.assertEqual(chk[0]["status"], "FAIL")
        self.assertEqual(chk[0]["examples"], ["X"])


class CloseOnlyResultRangeTests(unittest.TestCase):
    """2.9.44 (12 Nov 2026): BSE's price feed has closes only. A BSE-sourced
    result-day low/high were closes, so the stop sat 1% under the entry and the
    Radar graded PRINCEPIPE / AUROPHARMA / HARSHA / COSMOFIRST "A, tight risk"."""

    def _score(self, price_source, trade_log=None):
        from datetime import timedelta
        with tempfile.TemporaryDirectory() as td:
            store = p.EventStore(Path(td) / "events")
            e = store.ensure_event(security={"symbol": "RANGETEST", "nseSymbol": "RANGETEST"}, period_end=date(2026, 9, 30))
            for field, value, source in (
                ("results_released", True, "NSE_FINANCIAL_RESULTS"),
                ("result_date", p.now_ist().date().isoformat(), "NSE_FINANCIAL_RESULTS"),
                ("revenue_yoy_pct", 25, "NSE_RESULTS_COMPARISON"),
                ("pat_trend", "PROFIT_GROWTH", "DERIVED"),
                ("pat_yoy_pct", 35, "DERIVED"),
                ("pre_result_20d_pct", 4, price_source),
                ("result_day_return_pct", 5, price_source),
                ("result_day_rvol", 2, price_source),
                ("reaction_session", (p.now_ist().date() - timedelta(days=7)).isoformat(), "DERIVED"),
                ("result_day_low", 95, price_source),
                ("result_day_high", 98, price_source),
                ("post_result_hold_5d", True, price_source),
                ("box_high", 100, price_source),
                ("box_breakout", False, price_source),
                ("last_price", 99.5, price_source),
                ("market_cap_cr", 5000, "YAHOO_FUNDAMENTALS"),
                ("avg_turnover_20d_cr", 10, price_source),
                ("revenue_cr", 100, "NSE_RESULTS_COMPARISON"),
                ("pat_cr", 15, "NSE_RESULTS_COMPARISON"),
            ):
                store.merge_field(e, field, value, source=source)
            if trade_log:
                e["tradeLog"] = trade_log
            return p.score_event(store, e), p.event_to_data_row(e)

    def test_nse_range_still_gives_levels(self):
        d, row = self._score("NSE_PRICE")
        plan = d["plus"]["plan"]
        self.assertEqual((plan["entry"], plan["sl"]), (100, 94.05))
        self.assertEqual(row["resultDayLow"], 95)

    def test_close_only_range_gives_no_levels(self):
        d, row = self._score("BSE_PRICE")
        plan = d["plus"]["plan"]
        self.assertEqual(plan["signal"], "DATA_PENDING")
        self.assertIsNone(plan["entry"])
        self.assertIsNone(plan["sl"])
        self.assertIn("closing prices only", plan["why"])
        self.assertIsNone(row["resultDayLow"])     # missing stays null, never a close posing as a low

    def test_entry_logged_from_a_close_only_range_is_not_held(self):
        log = {"starter": {"date": "2026-11-05", "entry": 98.0, "sl": 97.02, "signal": "ENTRY_EARLY", "minSeen": 98.0}}
        d, _ = self._score("BSE_PRICE", trade_log=log)
        self.assertEqual(d["plus"]["plan"]["signal"], "DATA_PENDING")


class StrongHandsTests(unittest.TestCase):
    """2.9.45 (12 Nov 2026): "strong hands" checklist after a result reaction
    (owner request, from the 10-signs infographic). Display only."""

    def _hands(self, closes, vols, reaction_i):
        import pead_plus as pp
        f = pp._clean(_frame(closes, date(2026, 8, 3), vols))
        return pp.strong_hands(f, reaction_i, closes[reaction_i - 1])

    def test_strong_holds_gain_on_quiet_pullbacks(self):
        base = [100.0] * 30
        closes = base + [110, 111, 110.5, 112, 111.5, 113, 112.6, 114, 113.7, 115, 116]
        vols = [1000] * 30 + [5000, 2000, 600, 2200, 500, 2100, 550, 2300, 500, 2400, 2500]
        h = self._hands(closes, vols, 30)
        st = {c["key"]: c["status"] for c in h["checks"]}
        self.assertEqual((st["held"], st["volume"], st["ema"], st["nearHigh"], st["higherLows"]), ("ok",) * 5)
        self.assertEqual(h["label"], "STRONG")

    def test_weak_gives_the_gain_back_on_volume(self):
        closes = [100.0] * 30 + [115, 113, 110, 108, 104, 102, 101, 100, 99, 98, 97]
        vols = [1000] * 30 + [5000, 3000, 3200, 3500, 4000, 3000, 2500, 2600, 2400, 2500, 2600]
        h = self._hands(closes, vols, 30)
        st = {c["key"]: c["status"] for c in h["checks"]}
        self.assertEqual((st["held"], st["nearHigh"], st["higherLows"]), ("bad",) * 3)
        self.assertEqual(h["label"], "WEAK")

    def test_too_early_and_index_check(self):
        import pead_plus as pp
        h = self._hands([100.0] * 30 + [110, 111], [1000] * 32, 30)
        self.assertIsNone(h["label"])
        self.assertEqual(h["checks"], [])
        self.assertEqual(pp.hands_with_rs(h, {"relativePct": 3.0}), h)       # nothing to add to yet
        full = self._hands([100.0] * 30 + [110, 111, 112, 113, 114], [1000] * 35, 30)
        with_rs = pp.hands_with_rs(full, {"relativePct": -2.5})
        self.assertEqual(with_rs["checks"][-1]["status"], "bad")
        self.assertEqual(with_rs["known"], full["known"] + 1)
        self.assertEqual(pp.hands_with_rs(with_rs, {"relativePct": 1.0})["known"], with_rs["known"])   # not added twice

    def test_no_result_day_gain_is_not_counted(self):
        h = self._hands([100.0] * 30 + [99, 100, 101, 102, 103], [1000] * 35, 30)
        self.assertEqual({c["key"]: c["status"] for c in h["checks"]}["held"], "na")


class GradeMoversAndBookHalfTests(unittest.TestCase):
    """2.9.46 (owner-approved 12 Nov 2026): the Radar grade counts what
    separated movers from non-movers this quarter. (The +2R book-half rule of
    2.9.46 was replaced by the owner's 10 / 20 EMA trail in 2.9.48.)"""

    def _it(self, pc=None, price=None):
        base_pc = {"lastClose": 615.4, "resultDayPct": 6.0, "relativeVolume": 3.0}
        base_px = {"pressure": {"label": None}}
        return {"symbol": "X", "marketCapCr": 26266.0, "priceContext": {**base_pc, **(pc or {})},
                "plus": {"strength": "STRONG", "bucket": {"code": "FRESH_PEAD"},
                         "plan": {"signal": "ENTRY_PULLBACK", "entry": 607.05, "sl": 584.6, "stage": "FULL", "redFlags": []},
                         "price": {**base_px, **(price or {})}}}

    def test_movers_score_above_the_same_setup_without_them(self):
        import pead_plus as pp
        base = pp.radar_grade(self._it())
        good = pp.radar_grade(self._it(pc={"distanceFrom52wHighPct": -4.0}, price={"close_in_range_pct": 85.0}))
        self.assertEqual(good["score"], base["score"] + 12)
        self.assertIn("closed near the result-day high", good["pros"])
        self.assertIn("near its 52-week high", good["pros"])

    def test_climax_runup_and_far_from_high_score_below(self):
        import pead_plus as pp
        base = pp.radar_grade(self._it())
        bad = pp.radar_grade(self._it(pc={"distanceFrom52wHighPct": -31.0, "pre20dPct": 14.6}, price={"hv_label": "HVY"}))
        self.assertEqual(bad["score"], base["score"] - 18)
        self.assertTrue(any("climax volume" in c for c in bad["cons"]))
        self.assertTrue(any("ran up 15%" in c for c in bad["cons"]))
        self.assertTrue(any("31% below its 52-week high" in c for c in bad["cons"]))


class ComparativeCopyOfCurrentTests(unittest.TestCase):
    """2.9.47 (12 Nov 2026): TAJGVK filed its Q2 FY27 consolidated XBRL at
    14:18 IST and, 5 minutes earlier, a second XBRL labelled Sep-2025 with the
    same document (same size, same figures, only the dates moved back a year).
    listing_row takes the latest filing of a period, so the year-ago figures
    came from that copy and the card showed revenue 0.0% / profit 0.0% YoY
    (PROFIT_GROWTH) and YTD 0.0%. A comparative filing whose revenue and profit
    equal this filing's to the rupee is a copy of this document, not last
    year's quarter: it is skipped and the next filing of that period (the
    original, filed 3 Nov 2025) is read; with none, the comparison stays
    missing (issue COMPARATIVE_COPY_OF_CURRENT)."""

    FX = Path(__file__).parent / "fixtures" / "nse"

    def _parse_bytes(self, blob, pe):
        return p.parse_xbrl_financials([blob], pe)

    def _docs(self):
        copy = (self.FX / "TAJGVK_CONS_2025-09-30_refiled_copy.xml").read_bytes()
        # The original Sep-2025 filing (not stored): same layout, last year's figures.
        orig = (copy.replace(b">1668100000<", b">1520000000<").replace(b">3318100000<", b">3010000000<")
                    .replace(b">265500000<", b">231000000<").replace(b">582100000<", b">498000000<")
                    .replace(b">211700000<", b">184000000<").replace(b">464700000<", b">402000000<"))
        return {"copy": self._parse_bytes(copy, date(2025, 9, 30)), "orig": self._parse_bytes(orig, date(2025, 9, 30))}

    def _listing(self, with_original=True):
        rows = [{"periodEnd": "2025-09-30", "fromDate": "2025-07-01", "basis": "CONSOLIDATED", "cumulative": False,
                 "xbrlUrl": "copy", "filedAt": "2026-11-12T14:13:22+05:30"}]
        if with_original:
            rows.append({"periodEnd": "2025-09-30", "fromDate": "2025-07-01", "basis": "CONSOLIDATED", "cumulative": False,
                         "xbrlUrl": "orig", "filedAt": "2025-11-03T16:33:52+05:30"})
        return rows

    def _cur(self):
        return self._parse_bytes((self.FX / "TAJGVK_CONS_2026-09-30.xml").read_bytes(), date(2026, 9, 30))

    def test_copy_skipped_original_used(self):
        cur = self._cur()
        docs = self._docs()
        p.fill_comparatives_from_listing(cur, self._listing(), date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: docs[u])
        self.assertAlmostEqual(cur["prior_year_revenue_cr"], 152.0, places=1)
        self.assertAlmostEqual(cur["revenue_yoy_pct"], 9.74, places=1)      # was 0.0
        self.assertAlmostEqual(cur["pat_yoy_pct"], 15.05, places=1)          # was 0.0
        self.assertAlmostEqual(cur["ytd_revenue_yoy_pct"], 10.24, places=1)  # was 0.0
        self.assertEqual(cur["_meta"]["comparativeSources"]["2025-09-30"], "orig")
        self.assertTrue(any(i.startswith("COMPARATIVE_COPY_OF_CURRENT:2025-09-30") for i in cur["_meta"]["issues"]))

    def test_copy_only_leaves_yoy_missing(self):
        cur = self._cur()
        docs = self._docs()
        p.fill_comparatives_from_listing(cur, self._listing(False), date(2026, 9, 30), "CONSOLIDATED", lambda u, pe: docs[u])
        for k in ("revenue_yoy_pct", "pat_yoy_pct", "pat_trend", "prior_year_revenue_cr", "ytd_revenue_yoy_pct", "ytd_pat_yoy_pct"):
            self.assertIsNone(cur.get(k), k)


class KnownFilingUnreadTests(unittest.TestCase):
    """2.9.47 (12 Nov 2026): KUSUMGAR's NSE listing (read 5 Nov) holds the
    Sep-2026 XBRL, but the 6 Nov run that should have read it had NSE switched
    off by the run guard (SourceSkipped). With figures missing it then rotated
    in rank A3 behind ~110 other gaps (5 reserved slots a run) and six days
    later the self-check still FAILed "Declared results have revenue/profit".
    A declared result whose cached listing already names this quarter's XBRL,
    never read (or only skipped by an outage), is one fetch from its figures:
    rank A0 (figures not read), when not tried in the last 2 h."""

    URL = "https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_1754156_05112026080321_WEB.xml"

    def _ev(self, xbrl_fetch=None, attempt="2026-11-06T18:15:05Z"):
        fetch = {"PRICE_HISTORY": {"lastAttempt": attempt}}
        if xbrl_fetch is not None:
            fetch["NSE_XBRL"] = xbrl_fetch
        return {"eventId": "INE0ISX01025_2026-09-30", "period": {"end": "2026-09-30"},
                "security": {"nseSymbol": "KUSUMGAR", "exchangeSector": "Textiles"},
                "fields": {"result_date": {"value": "2026-11-05", "status": "OK"},
                           "results_released": {"value": True, "status": "OK"},
                           "reaction_session": {"value": "2026-11-06", "status": "OK"}},
                "nseResultListing": {"fetchedAt": "2026-11-05T18:04:09Z", "v": 2, "rows": [
                    {"periodEnd": "2026-09-30", "fromDate": "2026-07-01", "basis": "CONSOLIDATED",
                     "cumulative": False, "xbrlUrl": self.URL, "filedAt": "2026-11-05T20:00:30+05:30"}]},
                "fetch": fetch,
                "plus": {"price": {"last_session": "2026-11-06"}}}

    def _gap(self, i):
        e = ParserBumpReReadTests()._behind(i)
        e["fields"].pop("revenue_cr")
        e["fields"]["result_date"]["value"] = "2026-11-03"
        e["fetch"]["PRICE_HISTORY"]["lastAttempt"] = "2026-11-01T10:00:00Z"
        return e

    def test_skipped_xbrl_jumps_queue(self):
        from datetime import datetime as _dt
        now = _dt(2026, 11, 12, 21, 0, tzinfo=p.IST)
        ev = self._ev({"lastAttempt": "2026-11-06T18:15:01Z", "status": "FAILED",
                       "error": "SourceSkipped: NSE switched off for this run: 12 failures in a row"})
        others = [self._gap(i) for i in range(200)]
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(ev, now.date()), ("A", 0))
            self.assertEqual(p._a0_subrank(ev, p.last_completed_session(now.date())), 1)
            sel, _ = p.select_for_enrichment(others + [ev], 120, now.date())
        self.assertIn(ev, sel)

    def test_real_failure_or_recent_try_does_not_jump(self):
        from datetime import datetime as _dt
        now = _dt(2026, 11, 12, 21, 0, tzinfo=p.IST)
        rejected = self._ev({"lastAttempt": "2026-11-06T18:15:01Z", "status": "FAILED", "error": "XBRL rejected: HALF_YEAR_ONLY"})
        recent = self._ev({"lastAttempt": "2026-11-12T14:30:00Z", "status": "FAILED", "error": "SourceSkipped: x"},
                          attempt="2026-11-12T14:30:00Z")
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertNotEqual(p.enrichment_group(rejected, now.date()), ("A", 0))
            self.assertNotEqual(p.enrichment_group(recent, now.date()), ("A", 0))


class TrendStageTests(unittest.TestCase):
    """2.9.48: the owner prefers stage 2 stocks."""

    def test_stage_two_four_and_neither(self):
        import pandas as pd
        import pead_plus as pp
        up = pd.Series([100 + i * 0.5 for i in range(260)])
        down = pd.Series([300 - i * 0.5 for i in range(260)])
        flat = pd.Series([100.0 + (i % 7) for i in range(260)])
        self.assertEqual(pp.trend_stage(up)["stage"], 2)
        self.assertEqual(pp.trend_stage(down)["stage"], 4)
        self.assertIsNone(pp.trend_stage(flat)["stage"])
        self.assertEqual(pp.trend_stage(flat)["label"], "Not stage 2")
        self.assertIsNone(pp.trend_stage(up.head(150)))               # not enough history: no label

    def test_stage_moves_the_grade(self):
        import pead_plus as pp
        def it(stage):
            return {"symbol": "X", "marketCapCr": 26266.0, "priceContext": {"lastClose": 615.4, "resultDayPct": 6.0, "relativeVolume": 3.0},
                    "plus": {"strength": "STRONG", "plan": {"signal": "ENTRY_PULLBACK", "entry": 607.05, "sl": 584.6, "stage": "FULL", "redFlags": []},
                             "price": {"stage": {"stage": stage} if stage else None}}}
        base = pp.radar_grade(it(None))["score"]
        self.assertEqual(pp.radar_grade(it(2))["score"], base + 6)
        self.assertEqual(pp.radar_grade(it(4))["score"], base - 6)
        self.assertIn("stage 2 uptrend", pp.radar_grade(it(2))["pros"])


class SectorYardstickTests(unittest.TestCase):
    """2.9.50 (13 Nov 2026, owner: "all sectors showing out of favour"): the
    median stock of a sector was compared with the cap-weighted NIFTY 500
    (+8.3% in a month on a few heavyweights) while the median liquid stock was
    -3.0%, so every sector lagged. The yardstick is the median liquid stock."""

    def _items(self):
        def it(sym, sector, r21, r63):
            return {"symbol": sym, "resultsReleased": False, "priceContext": {"lastClose": 100.0},
                    "plus": {"sectorKey": sector, "liquidity": {"pass": True},
                             "price": {"last_session": "2026-11-12", "ret_21d_pct": r21, "ret_63d_pct": r63, "ema63": 90.0}}}
        lead = [it(f"L{i}", "Leaders", 2.0, 1.0) for i in range(20)]
        lag = [it(f"G{i}", "Laggards", -9.0, -12.0) for i in range(20)]
        return lead + lag

    def test_a_sector_ahead_of_the_median_stock_is_not_out_of_favour(self):
        import pead_plus as pp
        secs = {"Leaders": {}, "Laggards": {}}
        pp.sector_favour(self._items(), secs, {"ret20dPct": 8.3, "ret63dPct": 0.8}, date(2026, 11, 13))
        lead = {s["key"]: s for s in secs["Leaders"]["favour"]["signals"]}["relative"]
        lag = {s["key"]: s for s in secs["Laggards"]["favour"]["signals"]}["relative"]
        self.assertEqual(lead["status"], "ok")                 # +2.0% vs a median of -3.5%, though the index did +8.3%
        self.assertIn("the median liquid stock", lead["note"])
        self.assertEqual(lag["status"], "bad")
        self.assertNotEqual(secs["Leaders"]["favour"]["status"], "OUT_OF_FAVOUR")

    def test_small_universe_falls_back_to_the_index(self):
        import pead_plus as pp
        secs = {"Leaders": {}}
        pp.sector_favour(self._items()[:10], secs, {"ret20dPct": 8.3, "ret63dPct": 0.8}, date(2026, 11, 13))
        rel = {s["key"]: s for s in secs["Leaders"]["favour"]["signals"]}["relative"]
        self.assertIn("NIFTY 500", rel["note"])
        self.assertEqual(rel["status"], "warn")                # 1M lags the index by 6.3 points, 3M does not


class EndOfDayFilesTests(unittest.TestCase):
    """2.9.51 (13 Nov 2026): stored price histories were days old for most
    stocks (HDFCBANK 5 Nov, INFY 26 Oct on 12 Nov). The exchanges' daily files
    are laid over every stored history."""

    NSE = ("SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"
           "20MICRONS, EQ, 12-Nov-2026, 188.12, 187.60, 194.49, 186.20, 187.00, 186.95, 190.42, 90907, 173.10, 2783, 38434, 42.28\n"
           "21STCENMGM, BE, 12-Nov-2026, 56.58, 55.45, 58.39, 54.20, 55.00, 55.04, 55.97, 12850, 7.19, 129, -, -\n"
           "RELIANCE, BE, 12-Nov-2026, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 1.00, 5, 0.1, 1, -, -\n"
           "RELIANCE, EQ, 12-Nov-2026, 1335.40, 1335.40, 1342.50, 1330.90, 1339.70, 1339.70, 1336.33, 13807921, 184519.26, 186654, 7358525, 53.29\n"
           "SOMEBOND, N1, 12-Nov-2026, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 10, 1, 1, -, -\n")
    BSE = ("TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1,Rsvd2,Rsvd3,Rsvd4.\n"
           "2026-11-12,2026-11-12,CM,BSE,STK,500002,INE117A01022,ABB,A,,,,,ABB INDIA LIMITED,6989.95,7070.00,6875.15,6950.00,6950.00,6955.00,,6923.20,,,14992,104712434.00,2141,F1,1,,,,,.\n"
           "2026-11-12,2026-11-12,CM,BSE,IDX,1,,SENSEX,,,,,,SENSEX,1,2,1,2,2,1,,,,,0,0,0,F1,1,,,,,.\n")

    def test_parsers(self):
        n = p.parse_nse_bhav(self.NSE)
        self.assertEqual(set(n), {"20MICRONS", "21STCENMGM", "RELIANCE"})                 # bond series dropped
        self.assertEqual(n["RELIANCE"], [1335.4, 1342.5, 1330.9, 1339.7, 1335.4, 13807921.0])   # EQ wins over BE
        b = p.parse_bse_bhav(self.BSE)
        self.assertEqual(b, {"500002": [6989.95, 7070.0, 6875.15, 6950.0, 6955.0, 14992.0]})
        self.assertEqual(p.parse_nse_bhav("<html>blocked</html>"), {})

    def _frame(self, closes, start, *, close_only=False):
        import pandas as pd
        days = pd.bdate_range(start, periods=len(closes))
        nan = float("nan")
        return pd.DataFrame({"Date": days, "Open": [nan if close_only else c for c in closes],
                             "High": [nan if close_only else c * 1.01 for c in closes],
                             "Low": [nan if close_only else c * 0.99 for c in closes], "Close": closes,
                             "Volume": [1000.0] * len(closes)})

    def _days(self, start, rows):
        import pandas as pd
        return [{"date": d.date(), "nse": {"ABC": r}, "bse": {}} for d, r in zip(pd.bdate_range(start, periods=len(rows)), rows)]

    def test_appends_later_sessions_when_nothing_is_missing(self):
        f = self._frame([100.0, 101.0, 102.0], "2026-11-02")                 # ends Wed 4 Nov
        days = self._days("2026-11-05", [[102, 104, 101, 103, 102.0, 5000], [103, 106, 102, 105, 103.0, 6000]])
        out, info = p.overlay_eod(f, "ABC", None, days, set())
        self.assertEqual((info["appended"], len(out)), (2, 5))
        self.assertEqual(out["Close"].iloc[-1], 105)
        self.assertEqual(out["Low"].iloc[-2], 101)
        self.assertEqual(info["through"], date(2026, 11, 6))

    def test_no_append_across_a_missing_session_or_a_price_break(self):
        f = self._frame([100.0, 101.0, 102.0], "2026-11-02")
        gap = self._days("2026-11-09", [[102, 104, 101, 103, 102.0, 5000]])  # 5 and 6 Nov are not stored
        out, info = p.overlay_eod(f, "ABC", None, gap, set())
        self.assertEqual((info["appended"], len(out)), (0, 3))
        split = self._days("2026-11-05", [[51, 52, 50, 51.5, 51.0, 9000]])   # file says the previous close was 51, not 102
        out, info = p.overlay_eod(f, "ABC", None, split, set())
        self.assertEqual(info["appended"], 0)
        hol = self._days("2026-11-06", [[102, 104, 101, 103, 102.0, 5000]])
        out, info = p.overlay_eod(f, "ABC", None, hol, {date(2026, 11, 5)})  # 5 Nov was a holiday: nothing missing
        self.assertEqual(info["appended"], 1)

    def test_close_only_history_gets_its_day_range(self):
        f = self._frame([100.0, 110.0, 111.0], "2026-11-02", close_only=True)
        days = self._days("2026-11-03", [[101, 112, 100.5, 110.2, 100.0, 7000]])      # same day, closes agree within 1%
        out, info = p.overlay_eod(f, "ABC", None, days, set())
        self.assertEqual(info["filled"], 1)
        self.assertEqual((out["High"].iloc[1], out["Low"].iloc[1], out["Close"].iloc[1]), (112, 100.5, 110.0))
        self.assertIn(date(2026, 11, 3), info["ohlc"])
        other = self._days("2026-11-03", [[50, 56, 50, 55, 50.0, 7000]])              # another security's prices
        out, info = p.overlay_eod(f, "ABC", None, other, set())
        self.assertEqual(info["filled"], 0)

    def test_wanted_sessions_skip_weekends_holidays_and_today_before_evening(self):
        ist = p.IST if hasattr(p, "IST") else None
        from datetime import datetime
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Asia/Kolkata")
        morning = p.eod_wanted_sessions(datetime(2026, 11, 13, 7, 0, tzinfo=tz), {date(2026, 11, 10)}, 4)
        self.assertEqual(morning, [date(2026, 11, 6), date(2026, 11, 9), date(2026, 11, 11), date(2026, 11, 12)])
        evening = p.eod_wanted_sessions(datetime(2026, 11, 13, 18, 30, tzinfo=tz), {date(2026, 11, 10)}, 2)
        self.assertEqual(evening, [date(2026, 11, 12), date(2026, 11, 13)])

    def test_replay_order_open_trades_then_declared_by_turnover(self):
        def ev(sym, released, turnover):
            return {"security": {"symbol": sym, "nseSymbol": sym}, "fields": {"results_released": {"value": released}}, "t": turnover}
        events = [ev("SMALL", True, 2.0), ev("UPCOMING", False, 900.0), ev("BIG", True, 500.0), ev("HELD", False, 1.0)]
        order = [e["security"]["symbol"] for e in p.eod_replay_order(events, {"HELD"}, lambda e: e["t"])]
        self.assertEqual(order, ["HELD", "BIG", "SMALL", "UPCOMING"])


class StaleTradeLogTests(unittest.TestCase):
    """2.9.52: PRINCEPIPE kept "entry triggered, stop 294.82" after the daily
    files showed the real result-day low was 274.55."""

    def test_entry_logged_from_another_range_is_dropped(self):
        import pead_plus as pp
        log = {"full": {"date": "2026-11-06", "entry": 297.8, "sl": 294.82, "signal": "ENTRY_EARLY"}}
        self.assertIsNone(pp.drop_stale_trade_log(log, 274.55))

    def test_entry_on_the_real_range_is_kept(self):
        import pead_plus as pp
        log = {"starter": {"date": "2026-10-16", "entry": 879.95, "sl": 838.03, "signal": "ENTRY_EARLY"},
               "full": {"date": "2026-10-27", "entry": 882.4, "sl": 838.04, "signal": "ENTRY_PULLBACK"}}
        self.assertEqual(pp.drop_stale_trade_log(log, 846.5), log)
        self.assertEqual(pp.drop_stale_trade_log(log, None), log)          # no range known: nothing to judge by
        mixed = {**log, "full": {"date": "2026-10-27", "entry": 900.0, "sl": 891.0}}
        self.assertEqual(list(pp.drop_stale_trade_log(mixed, 846.5)), ["starter"])


class MuhuratSessionEodTests(unittest.TestCase):
    """2.9.53 (13 Nov 2026): NSE traded a Muhurat session on Sunday 8 Nov 2026
    and its own history has that bar, but the daily files were only fetched
    for weekdays. A history ending 6 Nov met the 9 Nov file, whose previous
    close is the Muhurat close (THERMAX 2,746.3 -> 2,839.8, +3.4%), failed the
    2% continuity check and stayed on 6 Nov (33 liquid declared results)."""

    def _frame(self, closes, start):
        import pandas as pd
        days = pd.bdate_range(start, periods=len(closes))
        return pd.DataFrame({"Date": days, "Open": closes, "High": [c * 1.01 for c in closes],
                             "Low": [c * 0.99 for c in closes], "Close": closes, "Volume": [1000.0] * len(closes)})

    def test_wanted_sessions_include_a_special_weekend_session(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Asia/Kolkata")
        got = p.eod_wanted_sessions(datetime(2026, 11, 13, 18, 30, tzinfo=tz), {date(2026, 11, 10)}, 5,
                                    special={date(2026, 11, 8), date(2025, 10, 21)})
        self.assertEqual(got, [date(2026, 11, 6), date(2026, 11, 8), date(2026, 11, 9), date(2026, 11, 11),
                               date(2026, 11, 12), date(2026, 11, 13)])
        # without special sessions nothing changes
        self.assertEqual(p.eod_wanted_sessions(datetime(2026, 11, 13, 18, 30, tzinfo=tz), {date(2026, 11, 10)}, 2),
                         [date(2026, 11, 12), date(2026, 11, 13)])

    def test_history_ending_before_muhurat_appends_through_it(self):
        f = self._frame([3282.3, 3319.7, 2746.3], "2026-11-04")              # Wed 4 -> Fri 6 Nov
        days = [{"date": date(2026, 11, 8), "nse": {"THERMAX": [2760.0, 2850.0, 2755.0, 2839.8, 2746.3, 90000.0]}, "bse": {}},
                {"date": date(2026, 11, 9), "nse": {"THERMAX": [2839.8, 2842.0, 2723.2, 2785.9, 2839.8, 399928.0]}, "bse": {}}]
        out, info = p.overlay_eod(f, "THERMAX", None, days, {date(2026, 11, 10)})
        self.assertEqual(info["appended"], 2)
        self.assertEqual(out["Close"].iloc[-1], 2785.9)
        # without the Muhurat file the continuity check still refuses (no silent hole)
        out, info = p.overlay_eod(f, "THERMAX", None, days[1:], {date(2026, 11, 10)})
        self.assertEqual(info["appended"], 0)

    def test_special_sessions_are_read_and_do_not_become_trading_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nse_holidays.json"
            path.write_text(json.dumps({"holidays": ["2026-11-10"], "specialSessions": ["2026-11-08"]}), encoding="utf-8")
            with mock.patch.object(p, "MASTER_DIR", Path(tmp)):
                self.assertEqual(p.load_special_sessions(), {date(2026, 11, 8)})
                self.assertFalse(p.is_trading_day(date(2026, 11, 8)))       # reaction sessions unchanged

    def test_replay_signature_changes_when_a_special_day_is_added(self):
        a = [{"date": date(2026, 11, 12)}, {"date": date(2026, 11, 13)}]
        b = [{"date": date(2026, 11, 8)}] + a
        self.assertNotEqual(p.eod_signature(a), p.eod_signature(b))
        self.assertEqual(p.eod_signature(a), "2026-11-13")                    # unchanged form for normal days


class PageCopyTests(unittest.TestCase):
    """2.9.54 (17 Nov 2026, owner: "Webpage not working"): intelligence.json
    reached 53 MB. The page loads a slim two-part copy instead."""

    def test_split_and_slim_without_changing_values(self):
        import pead_plus as pp
        def it(sym, liquid):
            return {"symbol": sym, "resultsReleased": True, "resultReality": {"x": 1},
                    "priceContext": {"lastClose": 10.0, "trail": [{"price": 10.0}] * 50},
                    "plus": {"liquidity": {"pass": liquid}, "chart": {"close": [1, 2]}, "hands": {"label": "STRONG"},
                             "plan": {"signal": "WATCH"}, "price": {"stage": {"stage": 2}, "ema10": 9.5, "atr14": 0.3, "pressure": {"a": 1}}}}
        intel = {"generatedAt": "2026-11-17T14:26:42Z", "version": "v", "positions": [{"symbol": "HELD"}],
                 "items": [it("LIQ", True), it("ILLIQ", False), it("HELD", False)]}
        main, more = pp.page_payload(intel)
        self.assertEqual([i["symbol"] for i in main["items"]], ["LIQ", "HELD"])           # held stays whole even if illiquid
        self.assertEqual([i["symbol"] for i in more["items"]], ["ILLIQ"])
        self.assertEqual((main["moreFile"], main["moreCount"], main["allCount"]), ("page-more.json", 1, 3))
        self.assertEqual(more["generatedAt"], intel["generatedAt"])
        liq, ill = main["items"][0], more["items"][0]
        self.assertEqual(liq["plus"]["price"], {"stage": {"stage": 2}, "ema10": 9.5})        # only fields the page reads
        self.assertEqual(liq["plus"]["chart"], {"close": [1, 2]})
        self.assertNotIn("trail", liq["priceContext"])
        self.assertEqual(liq["priceContext"]["lastClose"], 10.0)
        self.assertTrue(ill["plus"]["slim"])
        self.assertNotIn("chart", ill["plus"]); self.assertNotIn("hands", ill["plus"]); self.assertNotIn("resultReality", ill)
        self.assertEqual(ill["plus"]["plan"], {"signal": "WATCH"})
        self.assertIn("chart", main["items"][1]["plus"])
        self.assertIn("trail", intel["items"][0]["priceContext"])                           # the full file is untouched
        self.assertIn("atr14", intel["items"][0]["plus"]["price"])


class SkippedXbrlWithBseFiguresTests(unittest.TestCase):
    """2.9.55 (18 Nov 2026): the 5 Nov 17:01 IST run had NSE switched off by the
    run guard while reading LTF, JSL, SCHAEFFLER, SONACOMS, SUZLON, HDBFS,
    SUPREMEIND, 360ONE, JKCEMENT, KEI ... (Rs 37,000-60,000 Cr each). Their NSE
    listings already named the Sep-2026 XBRL, but the BSE table had been read,
    so figures were present (basis unknown, no YoY) and 2.9.47's jump needed
    figures MISSING; the daily files kept prices current, so they sat in group D
    and the exchange XBRL was never read again (13 days, source precedence
    broken). A known, never-read XBRL counts as figures not read when no XBRL
    snapshot exists at all."""

    def _ev(self, snaps=None):
        ev = KnownFilingUnreadTests()._ev({"lastAttempt": "2026-11-05T17:01:20Z", "status": "FAILED",
                                          "error": "SourceSkipped: NSE switched off for this run: 12 failures in a row"},
                                         attempt="2026-11-05T17:01:24Z")
        ev["security"]["nseSymbol"] = "LTF"
        ev["fields"]["result_date"]["value"] = "2026-10-15"
        ev["fields"]["reaction_session"]["value"] = "2026-10-16"
        ev["fields"]["revenue_cr"] = {"value": 4600.0, "source": "BSE_RESULTS_SNAPSHOT", "status": "OK"}
        ev["fields"]["pat_cr"] = {"value": 780.0, "source": "BSE_RESULTS_SNAPSHOT", "status": "OK"}
        ev["financialSnapshots"] = snaps if snaps is not None else {"BSE_RESULTS_SNAPSHOT": {"values": {"pat_cr": 780.0}}}
        ev["plus"]["price"]["last_session"] = "2026-11-18"
        return ev

    def test_bse_figures_do_not_hide_an_unread_xbrl(self):
        from datetime import datetime as _dt
        now = _dt(2026, 11, 18, 21, 0, tzinfo=p.IST)
        ev = self._ev()
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertEqual(p.enrichment_group(ev, now.date()), ("A", 0))
            self.assertEqual(p._a0_subrank(ev, p.last_completed_session(now.date())), 1)

    def test_existing_xbrl_snapshot_or_recent_try_does_not_jump(self):
        from datetime import datetime as _dt
        now = _dt(2026, 11, 18, 21, 0, tzinfo=p.IST)
        with_xbrl = self._ev({"NSE_XBRL": {"documentUrl": "https://nsearchives.nseindia.com/other.xml",
                                           "validation": {"status": "VERIFIED"}, "parserVersion": p.XBRL_PARSER_VERSION}})
        recent = self._ev()
        recent["fetch"]["PRICE_HISTORY"]["lastAttempt"] = "2026-11-18T14:30:00Z"
        with mock.patch.object(p, "now_ist", return_value=now), mock.patch.object(p, "open_positions", return_value=[]):
            self.assertNotEqual(p.enrichment_group(with_xbrl, now.date()), ("A", 0))
            self.assertNotEqual(p.enrichment_group(recent, now.date()), ("A", 0))


class RenamedInsideHistoryTests(unittest.TestCase):
    """2.9.55 (18 Nov 2026): NSE renamed GANESHHOUC -> GANESHHOU (and INFIBEAM
    -> CCAVENUE, TATAMOTORS -> TMPV ...) inside the 12-month window, so a saved
    history's OLDEST row still carries the old symbol. _payload_symbol read
    rows[0], rejected the stock's own NSE prices as another company's, and the
    daily files could not extend them: GANESHHOU (Rs 5,468 Cr) was priced on
    the 2 Nov close on 18 Nov, CCAVENUE on 9 Nov. The symbol of the newest row
    is the one the payload belongs to."""

    def _rows(self, newest_first=False):
        rows = [{"chSymbol": "GANESHHOUC", "chSeries": "EQ", "mtimestamp": "08-Sep-2025", "chClosingPrice": 600.0},
                {"chSymbol": "GANESHHOUC", "chSeries": "EQ", "mtimestamp": "09-Sep-2025", "chClosingPrice": 601.0},
                {"chSymbol": "GANESHHOU", "chSeries": "EQ", "mtimestamp": "01-Oct-2025", "chClosingPrice": 650.0},
                {"chSymbol": "GANESHHOU", "chSeries": "EQ", "mtimestamp": "02-Nov-2026", "chClosingPrice": 655.7}]
        return list(reversed(rows)) if newest_first else rows

    def test_newest_row_names_the_payload(self):
        sec = {"nseSymbol": "GANESHHOU"}
        self.assertTrue(p._payload_symbol_ok({"data": self._rows()}, sec))
        self.assertTrue(p._payload_symbol_ok(self._rows(newest_first=True), sec))

    def test_another_company_still_rejected(self):
        rows = [dict(r, chSymbol="GUJALKALI") for r in self._rows()]
        self.assertFalse(p._payload_symbol_ok({"data": rows}, {"nseSymbol": "ALKALI"}))
        # a former symbol on every row is still accepted (ICICIPRULI, 2.9.32)
        rows = [dict(r, chSymbol="ICICIPRULI") for r in self._rows()]
        self.assertTrue(p._payload_symbol_ok({"data": rows}, {"nseSymbol": "ICICILIFE", "formerSymbols": ["ICICIPRULI"]}))

    def test_replay_rev_retries_stocks_stamped_before_the_fix(self):
        from datetime import date as _d
        ev = {"eventId": "X_2026-09-30", "plus": {"eodTried": "2026-11-18", "price": {"last_session": "2026-11-02"}}}
        done = {"eventId": "Y_2026-09-30", "plus": {"eodTried": "2026-11-18", "eodRev": p.EOD_REPLAY_REV,
                                                     "price": {"last_session": "2026-11-02"}}}
        store = mock.Mock()
        store.all.return_value = [ev, done]
        store.value.return_value = None
        days = [{"date": _d(2026, 11, 18), "nse": {}, "bse": {}}]
        with mock.patch.object(p, "load_eod", return_value=days), \
                mock.patch.object(p, "dashboard_activity", return_value=True), \
                mock.patch.object(p, "close_only_range", return_value=False), \
                mock.patch.object(p, "rebuild_plus_from_raw", return_value=True) as rb:
            out = p.replay_eod(store, budget_seconds=60)
        self.assertEqual(out["rebuilt"], 1)
        self.assertIs(rb.call_args[0][1], ev)
        self.assertEqual(ev["plus"]["eodRev"], p.EOD_REPLAY_REV)


class ExitSignalRememberedTests(unittest.TestCase):
    """2.9.56 (evening check, 20 Nov 2026): SEJALLTD (+1R reached, stop at
    cost 884.13) closed 877.95 on 19 Nov: My trades said EXIT. On 20 Nov it
    closed 922.95 and the card went back to TRAILING with no word about the
    exit signal of the day before, while the trade is still OPEN. The exit
    signal is now remembered (like halfHit) and named on later notes. The
    status itself still follows today's close (no rule change)."""
    POS = {"symbol": "SEJALLTD", "entryDate": "2026-10-16", "entryPrice": 884.13, "stop": 838.03}

    def item(self, close, session, e10=None, e20=None):
        return {"symbol": "SEJALLTD", "resultDayLow": 846.5, "priceContext": {"lastClose": close},
                "plus": {"price": {"ema10": e10, "ema20": e20, "last_session": session}}}

    def test_exit_signal_is_remembered_after_a_bounce(self):
        import pead_plus as pp
        st = {"oneRHit": True, "peakClose": 951.95, "halfHit": True}
        v, st = pp.position_view(self.POS, self.item(877.95, "2026-11-19", e10=895.0, e20=871.0), st, date(2026, 11, 19))
        self.assertEqual(v["status"], "EXIT")
        self.assertEqual(st["exitHit"], {"date": "2026-11-19", "close": 877.95, "level": 884.13, "what": "cost"})
        v, st = pp.position_view(self.POS, self.item(922.95, "2026-11-20", e10=893.86, e20=871.0), st, date(2026, 11, 20))
        self.assertEqual(v["status"], "TRAILING")                          # today's close decides the status
        self.assertEqual(v["exitHit"]["date"], "2026-11-19")
        self.assertIn("exit was due on 19 nov", v["note"].lower())
        self.assertIn("877.95", v["note"])
        # the latest signal is the one shown (an older one the owner already held through is replaced)
        v, st = pp.position_view(self.POS, self.item(880.0, "2026-11-23", e10=893.0, e20=872.0), st, date(2026, 11, 23))
        self.assertEqual(st["exitHit"]["date"], "2026-11-23")

    def test_no_exit_no_note(self):
        import pead_plus as pp
        v, st = pp.position_view(self.POS, self.item(922.95, "2026-11-20", e10=893.86, e20=871.0),
                                 {"oneRHit": True, "peakClose": 951.95}, date(2026, 11, 20))
        self.assertNotIn("exitHit", st)
        self.assertIsNone(v.get("exitHit"))
        self.assertNotIn("exit was due", v["note"].lower())

    def test_close_before_entry_date_is_not_an_exit(self):
        import pead_plus as pp
        v, st = pp.position_view(self.POS, self.item(830.0, "2026-10-15"), None, date(2026, 10, 16))
        self.assertNotIn("exitHit", st)


class RepositoryGrowthTests(unittest.TestCase):
    """2.9.57 (23 Nov 2026): the repository reached 7.8 GB. Every run fetched
    ~46 one-year price histories again and kept every copy, though the daily
    end-of-day files already keep stored histories current."""

    def test_prune_keeps_the_newest_and_referenced_histories(self):
        import pandas as pd
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "raw"
            folder = root / "nse_price" / "INE000X01011_2026-09-30"
            folder.mkdir(parents=True)
            def hist(last_day):
                days = pd.bdate_range(end=last_day, periods=30)
                return [{"chSymbol": "ABC", "chSeries": "EQ", "mtimestamp": d.strftime("%d-%b-%Y"), "chOpeningPrice": 10,
                         "chTradeHighPrice": 11, "chTradeLowPrice": 9, "chClosingPrice": 10, "chTotTradedQty": 100}
                        for d in days]          # saved NSE histories are plain lists of day records
            for name, day in (("equity_history-a.json", "2026-11-10"), ("equity_history-b.json", "2026-11-20"),
                              ("equity_history-c.json", "2026-11-05"), ("equity_history-d.json", "2026-11-12")):
                (folder / name).write_text(json.dumps(hist(day)))
            frame = p.nse_history_to_frame(json.loads((folder / "equity_history-b.json").read_text()))
            self.assertFalse(frame is None or frame.empty, "test payload must parse")
            store = p.EventStore(Path(td) / "events")
            e = store.ensure_event(security={"symbol": "ABC", "nseSymbol": "ABC"}, period_end=date(2026, 9, 30))
            ref = str(Path("raw") / "nse_price" / "INE000X01011_2026-09-30" / "equity_history-c.json")
            store.merge_field(e, "result_day_low", 9.0, source="NSE_PRICE", raw_ref=ref)
            store.save(e)
            out = p.prune_price_raw(store, raw_root=root)
            left = sorted(f.name for f in folder.glob("*.json"))
            self.assertEqual(left, ["equity_history-b.json", "equity_history-c.json"])   # newest + the one a value points at
            self.assertEqual(out["deleted"], 2)

    def test_no_refetch_while_the_daily_files_keep_it_current(self):
        from unittest import mock
        day = {"date": p.now_ist().date() - timedelta(days=1), "nse": {}, "bse": {}}
        e = {"plus": {"price": {"last_session": day["date"].isoformat()}}, "fields": {}}
        old_result = p.now_ist().date() - timedelta(days=20)
        with mock.patch.object(p, "load_eod", return_value=[day]):
            self.assertTrue(p.eod_keeps_current(e, released=True, result_date=old_result, age_hours=30))
            self.assertFalse(p.eod_keeps_current(e, released=True, result_date=old_result, age_hours=24 * 8))     # weekly full refresh
            self.assertFalse(p.eod_keeps_current(e, released=True, result_date=p.now_ist().date(), age_hours=30))  # fresh result: hourly
            stale = {"plus": {"price": {"last_session": (day["date"] - timedelta(days=3)).isoformat()}}, "fields": {}}
            self.assertFalse(p.eod_keeps_current(stale, released=True, result_date=old_result, age_hours=30))
        with mock.patch.object(p, "load_eod", return_value=[]):
            self.assertFalse(p.eod_keeps_current(e, released=True, result_date=old_result, age_hours=30))

    def test_engine_checkout_is_shallow(self):
        wf = (Path(__file__).resolve().parents[1] / ".github/workflows/scan.yml").read_text(encoding="utf-8")
        checkout = wf[wf.index("actions/checkout@v4"):wf.index("Set up Python")]
        self.assertIn("fetch-depth: 1", checkout)


class TimeStopTests(unittest.TestCase):
    """2.9.58 (owner-approved 23 Nov 2026): advisory time stop. Never moves the
    stop and never says sell."""

    POS = {"symbol": "ABC", "entryDate": "2026-10-26", "entryPrice": 100.0, "stop": 92.0}

    def item(self, close, session):
        return {"symbol": "ABC", "resultDayLow": 93.0, "priceContext": {"lastClose": close},
                "plus": {"price": {"ema10": 99.0, "ema20": 98.0, "last_session": session}}}

    def test_flag_after_fifteen_sessions_under_half_r(self):
        import pead_plus as pp
        self.assertEqual(pp.sessions_held("2026-10-26", "2026-11-16"), 15)
        v, _ = pp.position_view(self.POS, self.item(102.0, "2026-11-16"), None, date(2026, 11, 16))
        self.assertTrue(v["timeStop"])
        self.assertEqual((v["status"], v["swingStop"]), ("HOLD", 92.0))          # status and stop unchanged
        self.assertIn("Not a sell signal", v["note"])

    def test_no_flag_early_or_when_working(self):
        import pead_plus as pp
        v, _ = pp.position_view(self.POS, self.item(102.0, "2026-11-13"), None, date(2026, 11, 13))
        self.assertFalse(v["timeStop"])                                          # 14 sessions
        v, _ = pp.position_view(self.POS, self.item(105.0, "2026-11-16"), None, date(2026, 11, 16))
        self.assertFalse(v["timeStop"])                                          # +0.63R: working
        v, st = pp.position_view(self.POS, self.item(109.0, "2026-11-05"), None, date(2026, 11, 5))
        v, _ = pp.position_view(self.POS, self.item(102.0, "2026-11-16"), st, date(2026, 11, 16))
        self.assertFalse(v["timeStop"])                                          # reached +1R earlier


class UpstoxLiveTests(unittest.TestCase):
    """2.9.59 (23 Nov 2026): live prices from the owner's read-only Upstox token."""

    def test_parse_ltp_by_isin(self):
        payload = {"status": "success", "data": {
            "NSE_EQ:INDHOTEL": {"last_price": 909.4, "instrument_token": "NSE_EQ|INE053A01029", "ltq": 1, "volume": 1538677, "cp": 912.0},
            "NSE_EQ:RELIANCE": {"last_price": 1355.9, "instrument_token": "NSE_EQ|INE002A01018", "volume": 6982875, "cp": 1377.5},
            "NSE_EQ:DEAD": {"last_price": 0, "instrument_token": "NSE_EQ|INE000000000"},
            "BAD": "x"}}
        out = p.parse_upstox_ltp(payload)
        self.assertEqual(out["INE053A01029"], {"price": 909.4, "prevClose": 912.0, "volume": 1538677.0})
        self.assertEqual(set(out), {"INE053A01029", "INE002A01018"})          # zero price left out
        self.assertEqual(p.parse_upstox_ltp({"status": "error"}), {})

    def test_no_token_no_call(self):
        from unittest import mock
        import os
        with mock.patch.dict(os.environ, {"UPSTOX_TOKEN": ""}), mock.patch.object(p.requests, "get") as get:
            self.assertEqual(p.upstox_ltp([("INDHOTEL", "INE053A01029")]), {})
            get.assert_not_called()

    def test_symbol_beats_an_out_of_date_isin(self):
        keys = {"symbol": {"BHAGERIA": "NSE_EQ|INE354C01027"}, "isin": {"INE053A01029": "NSE_EQ|INE053A01029"}}
        self.assertEqual(p.upstox_key_for("BHAGERIA", "INE354C01019", keys), "NSE_EQ|INE354C01027")
        self.assertEqual(p.upstox_key_for("NEWSYM", "INE053A01029", keys), "NSE_EQ|INE053A01029")
        self.assertEqual(p.upstox_key_for("NOPE", "INE999X01010", keys), "NSE_EQ|INE999X01010")
        self.assertIsNone(p.upstox_key_for("NOPE", "", keys))

    def test_batches_and_results_keyed_by_symbol(self):
        from unittest import mock
        stocks = [(f"S{n}", f"INE{n:06d}01011") for n in range(450)]
        def fake(url, params, headers, timeout):
            r = mock.Mock(status_code=200)
            r.json.return_value = {"data": {k: {"last_price": 10.0, "instrument_token": k, "cp": 9.0}
                                            for k in params["instrument_key"].split(",")}}
            return r
        with mock.patch.object(p, "upstox_instrument_keys", return_value={"symbol": {}, "isin": {}}), \
             mock.patch.object(p.requests, "get", side_effect=fake) as get:
            out = p.upstox_ltp(stocks, token="t")
        self.assertEqual(get.call_count, 3)                                       # 200 per request
        self.assertEqual(len(out), 450)
        self.assertEqual(out["S7"]["price"], 10.0)
        bad = mock.Mock(status_code=401)
        with mock.patch.object(p, "upstox_instrument_keys", return_value={}), mock.patch.object(p.requests, "get", return_value=bad):
            with self.assertRaises(PermissionError):
                p.upstox_ltp(stocks[:3], token="t")

    def test_token_reaches_only_the_engine_and_live_steps(self):
        wf = (Path(__file__).resolve().parents[1] / ".github/workflows/scan.yml").read_text(encoding="utf-8")
        self.assertEqual(wf.count("secrets.UPSTOX_TOKEN"), 1)
        live = (Path(__file__).resolve().parents[1] / ".github/workflows/live.yml").read_text(encoding="utf-8")
        self.assertIn("secrets.UPSTOX_TOKEN", live)
        self.assertNotIn("echo $UPSTOX_TOKEN", live + wf)


class PhoneAlertTests(unittest.TestCase):
    """2.9.60 (23 Nov 2026): instant phone alerts from the live job (ntfy)."""

    PAGE = {"positions": [
        {"symbol": "AAA", "entryPrice": 100.0, "initialStop": 92.0, "oneR": 108.0, "oneRHit": True, "halfStop": 110.0, "restStop": 104.0},
        {"symbol": "BBB", "entryPrice": 100.0, "initialStop": 92.0, "oneR": 108.0, "oneRHit": False}],
        "items": [
            {"symbol": "CCC", "plus": {"liquidity": {"pass": True}, "grade": {"tier": "A", "score": 80},
                                       "plan": {"signal": "NEAR_ENTRY", "entry": 50.0, "sl": 47.0}, "price": {}}},
            {"symbol": "DDD", "plus": {"liquidity": {"pass": True}, "grade": {"tier": "B", "score": 60},
                                       "plan": {"signal": "NEAR_ENTRY", "entry": 50.0, "sl": 47.0}, "price": {}}},
            {"symbol": "EEE", "plus": {"liquidity": {"pass": True}, "grade": {"tier": "A", "score": 75},
                                       "plan": {"signal": "ENTRY_EARLY", "entry": 50.0, "sl": 47.0}, "price": {}}}]}

    def keys(self, prices):
        import live_prices as lp
        return [k for k, *_ in lp.alerts_for(self.PAGE, {s: {"price": v} for s, v in prices.items()})]

    def test_trade_alerts_follow_the_exit_rule(self):
        self.assertEqual(self.keys({"AAA": 108.0}), ["AAA:half"])          # under the 10 EMA, above the 20 EMA
        self.assertEqual(self.keys({"AAA": 103.0}), ["AAA:rest"])          # under the 20 EMA / cost
        self.assertEqual(self.keys({"AAA": 112.0}), [])
        self.assertEqual(self.keys({"BBB": 91.0}), ["BBB:stop"])           # before +1R only the stop counts
        self.assertEqual(self.keys({"BBB": 108.5}), ["BBB:1r"])

    def test_entry_alerts_only_for_a_or_stage_two_b_and_not_chased(self):
        self.assertEqual(self.keys({"CCC": 50.5, "DDD": 50.5}), ["CCC:entry"])   # B without Stage 2 is left out
        self.assertEqual(self.keys({"CCC": 52.0}), [])                            # 4% above the trigger: do not chase
        self.assertEqual(self.keys({"CCC": 49.0}), [])

    def test_once_a_day_and_capped(self):
        from unittest import mock
        import live_prices as lp
        found = [("AAA:half", "t", "b", "default"), ("CCC:entry", "t", "b", "default"), ("EEE:entry", "t", "b", "default")]
        ok = mock.Mock(status_code=200)
        with mock.patch("requests.post", return_value=ok) as post:
            sent = lp.send_alerts(found, {"AAA:half"}, "topic")
            self.assertEqual(sent, ["CCC:entry", "EEE:entry"])                       # AAA:half already sent today
            with mock.patch.object(lp, "MAX_ENTRY_ALERTS", 1):
                self.assertEqual(lp.send_alerts(found, set(), "topic"), ["AAA:half", "CCC:entry"])
            self.assertEqual(lp.send_alerts(found, set(), None), [])                 # no topic: nothing sent

    def test_darvas_alerts_not_blocked_by_entry_alerts(self):
        """2.9.91: 2 Dec, five PEAD entry alerts by 11:14 used the shared cap and 4 Darvas setups at 3:15 were never sent."""
        from unittest import mock
        import live_prices as lp
        sent_today = {f"S{i}:entry" for i in range(5)}
        found = [("NEW:entry", "t", "b", "default"), ("ICICIBANK:darvas", "t", "b", "default"), ("ETERNAL:darvas", "t", "b", "default")]
        with mock.patch("requests.post", return_value=mock.Mock(status_code=200)):
            self.assertEqual(lp.send_alerts(found, sent_today, "topic"), ["ICICIBANK:darvas", "ETERNAL:darvas"])
            with mock.patch.object(lp, "MAX_DARVAS_ALERTS", 1):
                self.assertEqual(lp.send_alerts(found, set(), "topic"), ["NEW:entry", "ICICIBANK:darvas"])

    def test_time_limit_starts_the_next_live_job(self):
        from unittest import mock
        import live_prices as lp
        with mock.patch.dict("os.environ", {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "x", "GITHUB_REF_NAME": "main"}):
            with mock.patch("requests.post", return_value=mock.Mock(status_code=204)) as post:
                self.assertTrue(lp.start_next_live_job())
                self.assertIn("/actions/workflows/live.yml/dispatches", post.call_args[0][0])
        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": ""}, clear=False):
            self.assertFalse(lp.start_next_live_job())


class TradeJournalTests(unittest.TestCase):
    """2.9.61 (23 Nov 2026): trade journal stats and mistake tags."""

    def journal(self, raw, state=None, last=None, views=None):
        import pead_plus
        return pead_plus.trade_journal(raw, state or {}, last or {}, views or [])

    def test_stats_and_sold_early(self):
        raw = [{"symbol": "WIN", "status": "CLOSED", "entryDate": "2026-10-01", "entryPrice": 100, "stop": 90,
                "exitDate": "2026-10-05", "exitPrice": 105},
               {"symbol": "LOSS", "status": "CLOSED", "entryDate": "2026-10-01", "entryPrice": 100, "stop": 90,
                "exitDate": "2026-10-03", "exitPrice": 90}]
        j = self.journal(raw, last={"WIN": 115})
        s = j["stats"]
        self.assertEqual((s["trades"], s["wins"], s["losses"]), (2, 1, 1))
        self.assertAlmostEqual(s["expectancyR"], -0.25)
        m = [x for x in j["mistakes"] if x["symbol"] == "WIN"][0]
        self.assertEqual(m["code"], "SOLD_EARLY")
        self.assertAlmostEqual(m["costR"], 1.0)          # (115 - 105) / 10
        self.assertEqual(m["riskPerShare"], 10)
        self.assertFalse([x for x in j["mistakes"] if x["symbol"] == "LOSS"])   # exit at the stop is the rule

    def test_exit_below_stop_and_late_exit(self):
        raw = [{"symbol": "GAP", "status": "CLOSED", "entryDate": "2026-10-01", "entryPrice": 100, "stop": 90,
                "exitDate": "2026-10-06", "exitPrice": 85}]
        state = {"GAP|2026-10-01": {"exitHit": {"date": "2026-10-04", "close": 89}}}
        codes = {m["code"]: m for m in self.journal(raw, state)["mistakes"]}
        self.assertAlmostEqual(codes["EXIT_BELOW_STOP"]["costR"], 0.5)
        self.assertAlmostEqual(codes["HELD_AFTER_SIGNAL"]["costR"], 0.4)   # (89 - 85) / 10

    def test_open_trade_held_after_signal_and_early_buy(self):
        raw = [{"symbol": "OPN", "status": "OPEN", "entryDate": "2026-11-01", "entryPrice": 100, "stop": 90,
                "entryTiming": "before-confirmation"}]
        state = {"OPN|2026-11-01": {"exitHit": {"date": "2026-11-20", "close": 98}}}
        j = self.journal(raw, state, views=[{"symbol": "OPN", "last": 95, "status": "HOLD"}])
        codes = {m["code"]: m for m in j["mistakes"]}
        self.assertIsNone(codes["BOUGHT_EARLY"]["costR"])
        self.assertAlmostEqual(codes["HELD_AFTER_SIGNAL"]["costR"], 0.3)
        self.assertTrue(codes["HELD_AFTER_SIGNAL"]["open"])
        self.assertEqual(j["stats"]["trades"], 0)

    def test_no_quantities_in_journal(self):
        raw = [{"symbol": "Q", "status": "CLOSED", "entryDate": "2026-10-01", "entryPrice": 100, "stop": 90,
                "exitDate": "2026-10-05", "exitPrice": 95, "qty": 50}]
        self.assertNotIn("qty", json.dumps(self.journal(raw)))


class BacktestTests(unittest.TestCase):
    """2.9.62 (23 Nov 2026): logged entries replayed through the owner's exit rule."""

    D = [f"2026-10-{d:02d}" for d in range(1, 31)]

    def sim(self, closes, entry=100.0, sl=90.0, on="2026-10-21"):
        import pead_plus
        pad = [100.0] * (len(self.D) - len(closes))
        return pead_plus.simulate_exit_rule(self.D, pad + closes, on, entry, sl)

    def test_stop_before_one_r(self):
        r = self.sim([100, 95, 89, 120, 120, 120, 120, 120, 120, 120])
        self.assertEqual((r["how"], r["exitOn"], r["r"], r["open"]), ("STOP", "2026-10-23", -1.1, False))

    def test_one_r_then_cost_exit(self):
        r = self.sim([100, 111, 112, 99.5, 120, 120, 120, 120, 120, 120])
        self.assertTrue(r["oneR"])
        self.assertIn(r["how"], ("COST", "EMA20"))
        self.assertFalse(r["open"])

    def test_open_trade_marked_to_last_close(self):
        r = self.sim([100, 102, 104, 106, 108, 109, 109, 108, 109, 109])
        self.assertTrue(r["open"])
        self.assertAlmostEqual(r["r"], 0.9)

    def test_no_dates_no_trade(self):
        import pead_plus
        ev = {"symbol": "X", "plus": {"tradeLog": {"full": {"date": "2026-10-21", "entry": 100, "sl": 90, "signal": "ENTRY_PULLBACK"}},
                                      "chart": {"from": "2026-10-01", "close": [100.0] * 5}}}
        self.assertEqual(pead_plus.backtest_trades([ev]), [])
        self.assertIsNone(pead_plus.backtest_rules([]))

    def test_summary_rows(self):
        import pead_plus
        trades = [{"signal": "ENTRY_PULLBACK", "liquid": True, "r": 2.0, "open": False, "oneR": True, "stopOnlyR": 1.0},
                  {"signal": "ENTRY_BREAKOUT", "liquid": False, "r": -1.0, "open": False, "oneR": False, "stopOnlyR": -1.0}]
        rows = {r["group"]: r for r in pead_plus.backtest_rules(trades)["rows"]}
        self.assertEqual(rows["All logged entries"]["profitFactor"], 2.0)
        self.assertEqual(rows["Liquid only"]["n"], 1)
        self.assertIn("Pullback entry", rows)


class RsRatingTests(unittest.TestCase):
    """2.9.63 (23 Nov 2026): RS rating 1-99 and sector rotation."""

    def item(self, sym, r63, r126, sector="A", liquid=True, r5=1.0, r21=2.0):
        return {"symbol": sym, "sector": sector, "plus": {"liquidity": {"pass": liquid}, "sectorKey": sector,
                "price": {"ret_63d_pct": r63, "ret_126d_pct": r126, "ret_5d_pct": r5, "ret_21d_pct": r21}}}

    def test_rank_and_missing(self):
        import pead_plus
        items = [self.item("LOW", -10, -20), self.item("MID", 5, 5), self.item("TOP", 30, 40), self.item("NONE", None, 10)]
        self.assertEqual(pead_plus.rs_ratings(items), 3)
        r = {i["symbol"]: i["plus"]["rsRating"] for i in items}
        self.assertEqual((r["LOW"], r["TOP"]), (1, 99))
        self.assertTrue(1 < r["MID"] < 99)
        self.assertIsNone(r["NONE"])                       # missing stays missing

    def test_recent_quarter_weighs_double(self):
        import pead_plus
        items = [self.item("RECENT", 20, 0), self.item("OLD", 0, 30), self.item("X", -5, -5)]
        pead_plus.rs_ratings(items)
        r = {i["symbol"]: i["plus"]["rsRating"] for i in items}
        self.assertGreater(r["RECENT"], r["OLD"])          # 40 vs 30

    def test_sector_heat_liquid_and_size(self):
        import pead_plus
        items = [self.item(f"A{i}", i, i) for i in range(3)] + [self.item("B1", 1, 1, "B"), self.item("B2", 1, 1, "B"),
                 self.item("B3", 1, 1, "B", liquid=False)]
        pead_plus.rs_ratings(items)
        rows = pead_plus.sector_heat(items)
        self.assertEqual([r["sector"] for r in rows], ["A"])   # B has only 2 liquid stocks
        self.assertEqual(rows[0]["m3"], 1)


class SmartMoneyTests(unittest.TestCase):
    """2.9.64 (23 Nov 2026): delivery % and bulk / block deals."""

    BHAV = ("SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, "
            "TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n"
            "AAA, EQ, 20-Nov-2026, 10, 10, 11, 9, 10.5, 10.5, 10.2, 1000, 1, 10, 600, 60.00\n"
            "AAA, BE, 20-Nov-2026, 10, 10, 11, 9, 10.5, 10.5, 10.2, 50, 1, 10, -, -\n"
            "BBB, EQ, 20-Nov-2026, 10, 10, 11, 9, 10.5, 10.5, 10.2, 1000, 1, 10, -, -\n")

    def test_parse_delivery(self):
        self.assertEqual(p.parse_nse_deliv(self.BHAV), {"AAA": 60.0})       # missing stays missing
        self.assertEqual(p.parse_nse_deliv("SYMBOL,SERIES\nAAA,EQ\n"), {})

    def test_high_delivery_and_deals(self):
        import pead_plus
        deliv = {f"2026-10-{d:02d}": {"AAA": 40.0} for d in (10, 13, 14, 15)}
        deliv["2026-10-16"] = {"AAA": 72.0}
        sm = pead_plus.smart_money("AAA", "2026-10-16", deliv,
                                   [{"symbol": "AAA", "date": "2026-10-17", "kind": "BULK", "side": "BUY", "qty": 50000, "price": 10}])
        self.assertEqual((sm["reactionDelivPct"], sm["usualDelivPct"], sm["highDelivery"], sm["label"]), (72.0, 40.0, True, "BUYING"))
        sell = pead_plus.smart_money("AAA", "2026-10-16", deliv,
                                     [{"symbol": "AAA", "date": "2026-10-17", "kind": "BLOCK", "side": "SELL", "qty": 9, "price": 10}])
        self.assertEqual(sell["label"], "SELLING")

    def test_nothing_known_is_none(self):
        import pead_plus
        self.assertIsNone(pead_plus.smart_money("ZZZ", "2026-10-16", {"2026-10-16": {"AAA": 50.0}}, []))
        few = pead_plus.smart_money("AAA", "2026-10-16", {"2026-10-16": {"AAA": 90.0}}, [])
        self.assertIsNone(few["usualDelivPct"])                               # under 3 sessions: no "usual"
        self.assertFalse(few["highDelivery"])

    def test_deals_for_every_stock(self):
        import pead_plus
        rows = [{"BD_SYMBOL": "AAA", "BD_DT_DATE": "17-Nov-2026", "BD_CLIENT_NAME": "X", "BD_BUY_SELL": "BUY", "BD_QTY_TRD": 5, "BD_TP_WATP": 1}]
        self.assertEqual(len(pead_plus.parse_deal_rows(rows, "BULK", None)), 1)
        self.assertEqual(pead_plus.parse_deal_rows(rows, "BULK", {"BBB"}), [])


class ConcallVerdictTests(unittest.TestCase):
    """2.9.66 (23 Nov 2026): concall verdicts from master/concall_notes.json."""

    def test_this_quarter_only(self):
        import pead_plus
        note = {"date": "2026-11-19", "verdict": "POSITIVE", "summary": "Guided 20% growth", "points": ["a"] * 8}
        v = pead_plus.concall_verdict(note, "2026-11-14")
        self.assertEqual((v["verdict"], len(v["points"])), ("POSITIVE", 5))
        self.assertIsNone(pead_plus.concall_verdict(note, "2026-11-20"))          # an older call
        self.assertIsNone(pead_plus.concall_verdict({**note, "verdict": "GREAT"}, "2026-11-14"))
        self.assertIsNone(pead_plus.concall_verdict(None, "2026-11-14"))


class PartialExitTests(unittest.TestCase):
    """2.9.68 (23 Nov 2026): a partial sale (no quantity) reaches the page."""

    def test_partial_exit_passes_through(self):
        import pead_plus
        from datetime import date
        pos = {"symbol": "X", "entryDate": "2026-10-01", "entryPrice": 100, "stop": 90, "status": "OPEN",
               "partialExits": [{"date": "2026-11-23", "price": 120, "fraction": 0.43, "qty": 5}]}
        view, _ = pead_plus.position_view(pos, None, None, date(2026, 11, 23))
        self.assertEqual(view["partialExits"][0]["fraction"], 0.43)
        self.assertNotIn("qty", view["partialExits"][0])            # quantities never leave the phone


class RegimeAlertTests(unittest.TestCase):
    """2.9.69 (23 Nov 2026): push when the market turns risk-off or back."""

    def test_only_changes_touching_risk_off(self):
        import pead_plus
        off = {"label": "RISK-OFF", "note": "Index below 50 & 200 DMA.", "ret20dPct": -4.2, "index": "NIFTY 500"}
        self.assertEqual(pead_plus.regime_alert("RISK-ON", off)[0], "Market turned risk-off")
        self.assertIn("-4.2%", pead_plus.regime_alert("MIXED", off)[1])
        self.assertEqual(pead_plus.regime_alert("RISK-OFF", {"label": "MIXED"})[0], "Market back to mixed")
        self.assertIsNone(pead_plus.regime_alert("RISK-ON", {"label": "MIXED"}))
        self.assertIsNone(pead_plus.regime_alert(None, off))              # first run: remember, do not push
        self.assertIsNone(pead_plus.regime_alert("RISK-OFF", off))


class ShadowPortfolioTests(unittest.TestCase):
    """2.9.71 (23 Nov 2026): entries kept with the grade they had that day."""

    def item(self, tier="A", day="2026-11-23"):
        dates = [f"2026-11-{d:02d}" for d in range(1, 26)]
        from datetime import date as _d
        d0 = _d(2026, 11, 1)
        return {"symbol": "AAA", "plus": {"grade": {"tier": tier, "score": 80}, "liquidity": {"pass": True},
                "tradeLog": {"full": {"date": day, "entry": 100, "sl": 95, "signal": "ENTRY_PULLBACK"}},
                "chart": {"from": "2026-11-01", "days": [(_d.fromisoformat(x) - d0).days for x in dates],
                          "close": [100.0] * 22 + [101.0, 103.0, 106.0]}}}

    def test_grade_frozen_at_entry(self):
        import pead_plus
        from datetime import date
        log = {}
        self.assertEqual(pead_plus.shadow_update(log, [self.item("A")], date(2026, 11, 23)), 1)
        self.assertEqual(pead_plus.shadow_update(log, [self.item("C")], date(2026, 11, 23)), 0)   # later grade ignored
        self.assertEqual(log["AAA|2026-11-23"]["tier"], "A")
        self.assertEqual(pead_plus.shadow_update({}, [self.item("A", "2026-11-20")], date(2026, 11, 23)), 0)  # no back-dating

    def test_view(self):
        import pead_plus
        from datetime import date
        log = {}
        pead_plus.shadow_update(log, [self.item()], date(2026, 11, 23))
        v = pead_plus.shadow_view(log, [self.item()])
        self.assertEqual((v["logged"], v["measured"], v["rows"][0]["group"]), (1, 1, "Grade A at entry"))
        self.assertAlmostEqual(v["trades"][0]["r"], 1.2)                 # (106 - 100) / 5, still open


class InsiderTradeTests(unittest.TestCase):
    """2.9.72 (23 Nov 2026): promoter / director trades and pledges from NSE PIT."""

    ROWS = [{"symbol": "AAA", "personCategory": "Promoter Group", "acqMode": "Market Purchase", "tdpTransactionType": "Buy",
             "acqName": "X Holdings", "secAcq": "50000", "secVal": "2500000", "acqtoDt": "19-Nov-2026", "afterAcqSharesPer": "52.1"},
            {"symbol": "AAA", "personCategory": "Employees/Designated Employees", "acqMode": "ESOP", "tdpTransactionType": "Buy"},
            {"symbol": "BBB", "personCategory": "Promoters", "acqMode": "Pledge Creation", "tdpTransactionType": "Pledge Creation", "acqtoDt": "20-Nov-2026"},
            {"symbol": "CCC", "personCategory": "Director", "acqMode": "Market Sale", "tdpTransactionType": "Sell", "secVal": "900000",
             "intimDt": "21-Nov-2026 18:02"},
            {"symbol": "DDD", "personCategory": "Promoters", "acqMode": "Inter-se-Transfer", "tdpTransactionType": "Sell", "acqtoDt": "21-Nov-2026"}]

    def test_parse(self):
        import pead_plus
        r = {d["symbol"]: d for d in pead_plus.parse_insider_rows(self.ROWS)}
        self.assertEqual(set(r), {"AAA", "BBB", "CCC"})                  # ESOP and inter-se transfer left out
        self.assertEqual((r["AAA"]["kind"], r["AAA"]["date"], r["AAA"]["value"]), ("BUY", "2026-11-19", 2500000.0))
        self.assertEqual((r["BBB"]["kind"], r["CCC"]["kind"], r["CCC"]["date"]), ("PLEDGE", "SELL", "2026-11-21"))

    def test_view(self):
        import pead_plus
        rows = pead_plus.parse_insider_rows(self.ROWS)
        self.assertEqual(pead_plus.insider_view([d for d in rows if d["symbol"] == "AAA"])["label"], "BUYING")
        self.assertTrue(pead_plus.insider_view([d for d in rows if d["symbol"] == "BBB"])["pledge"])
        self.assertIsNone(pead_plus.insider_view([]))


    XML = ('<xbrli:xbrl><in-bse-co:Symbol contextRef="MainI">AAA</in-bse-co:Symbol>'
           '<in-bse-co:TypeOfInstrument contextRef="Disclosure1">Equity</in-bse-co:TypeOfInstrument>'
           '<in-bse-co:CategoryOfPerson contextRef="Disclosure1">Promoter Group</in-bse-co:CategoryOfPerson>'
           '<in-bse-co:NameOfThePerson contextRef="Disclosure1">X Holdings</in-bse-co:NameOfThePerson>'
           '<in-bse-co:SecuritiesAcquiredOrDisposedNumberOfSecurity contextRef="Disclosure1" unitRef="shares" decimals="INF">33500'
           '</in-bse-co:SecuritiesAcquiredOrDisposedNumberOfSecurity>'
           '<in-bse-co:SecuritiesAcquiredOrDisposedValueOfSecurity contextRef="Disclosure1" unitRef="INR" decimals="0">4929500'
           '</in-bse-co:SecuritiesAcquiredOrDisposedValueOfSecurity>'
           '<in-bse-co:SecuritiesAcquiredOrDisposedTransactionType contextRef="Disclosure1">Buy</in-bse-co:SecuritiesAcquiredOrDisposedTransactionType>'
           '<in-bse-co:DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyToDate contextRef="Disclosure1">2026-11-20'
           '</in-bse-co:DateOfAllotmentAdviceOrAcquisitionOfSharesOrSaleOfSharesSpecifyToDate>'
           '<in-bse-co:ModeOfAcquisitionOrDisposal contextRef="Disclosure1">Market Purchase</in-bse-co:ModeOfAcquisitionOrDisposal>'
           '<in-bse-co:TypeOfInstrument contextRef="Disclosure2">Equity</in-bse-co:TypeOfInstrument>'
           '<in-bse-co:CategoryOfPerson contextRef="Disclosure2">Promoter Group</in-bse-co:CategoryOfPerson>'
           '<in-bse-co:ModeOfAcquisitionOrDisposal contextRef="Disclosure2">Gift</in-bse-co:ModeOfAcquisitionOrDisposal>'
           '<in-bse-co:SecuritiesAcquiredOrDisposedTransactionType contextRef="Disclosure2">Buy</in-bse-co:SecuritiesAcquiredOrDisposedTransactionType>'
           '<in-bse-co:DateOfIntimationToCompany contextRef="Disclosure2">2026-11-21</in-bse-co:DateOfIntimationToCompany>'
           '</xbrli:xbrl>')

    def test_xbrl_filing(self):
        """2.9.80: NSE's XBRL insider filings (since May 2026) read like the old rows."""
        import pead_plus
        raw = pead_plus.parse_insider_xbrl(self.XML)
        self.assertEqual(len(raw), 2)
        rows = pead_plus.parse_insider_rows(raw)                         # the gift is left out
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["symbol"], r["kind"], r["date"], r["value"], r["person"]),
                         ("AAA", "BUY", "2026-11-20", 4929500.0, "X Holdings"))
        self.assertIsNone(r["afterPct"])
        self.assertEqual(pead_plus.parse_insider_xbrl(""), [])


class PeerReadThroughTests(unittest.TestCase):
    """2.9.73 (23 Nov 2026): industry peers' results for a company still to report."""

    def it(self, sym, released, react=None, strength=None, ind="Cables"):
        return {"symbol": sym, "industry": ind, "resultsReleased": released, "priceContext": {"resultDayPct": react},
                "plus": {"strength": strength}}

    def test_labels(self):
        import pead_plus
        items = [self.it("A", True, 5, "STRONG"), self.it("B", True, 3, "STRONG"), self.it("C", True, -1, "WEAK"),
                 self.it("UP", False), self.it("LONE", False, ind="Ships"), self.it("S1", True, 4, "STRONG", "Ships")]
        self.assertEqual(pead_plus.peer_readthrough(items), 1)
        rt = items[3]["plus"]["readThrough"]
        self.assertEqual((rt["reported"], rt["strong"], rt["medianReaction"], rt["label"]), (3, 2, 3, "STRONG"))
        self.assertEqual(rt["peers"][0]["symbol"], "A")
        self.assertIsNone(items[4]["plus"]["readThrough"])                # one reporter is not a read-through
        self.assertNotIn("readThrough", items[0]["plus"])                 # reported companies get none


class TelegramBotTests(unittest.TestCase):
    """2.9.74 (23 Nov 2026): Telegram buttons record trades (no quantities)."""

    def doc(self):
        return {"positions": [{"symbol": "GROWW", "entryDate": "2026-10-16", "entryPrice": 200.8, "stop": 188.75, "status": "OPEN"}]}

    def test_buttons(self):
        import telegram_bot as tg
        kb = tg.buttons_for("GROWW:half")[0]
        self.assertEqual([b["text"] for b in kb], ["Open card", "Sold half", "Sold all"])
        self.assertTrue(kb[0]["url"].endswith("#t-GROWW"))
        self.assertEqual([b["text"] for b in tg.buttons_for("DIVISLAB:entry")[0]], ["Open card", "I bought"])
        self.assertEqual(tg.buttons_for("hello"), [])

    def test_sold_half_then_fill_then_all(self):
        import telegram_bot as tg
        from datetime import date
        d, today = self.doc(), date(2026, 11, 24)
        self.assertIn("half sold", tg.apply_action(d, "sold|GROWW|half", 216.8, today))
        self.assertIn("already", tg.apply_action(d, "sold|GROWW|half", 216.9, today))    # a second tap is ignored
        self.assertEqual(d["positions"][0]["partialExits"][0]["fraction"], 0.5)
        self.assertTrue(tg.apply_fill(d, "groww", 216.73, today)[1])
        self.assertEqual(d["positions"][0]["partialExits"][0]["price"], 216.73)
        tg.apply_action(d, "sold|GROWW|all", 214.0, today)
        self.assertEqual((d["positions"][0]["status"], d["positions"][0]["exitPrice"]), ("CLOSED", 214.0))
        self.assertIn("no open trade", tg.apply_action(d, "sold|GROWW|all", 214.0, today))
        self.assertNotIn("qty", json.dumps(d))

    def test_bought_needs_price_and_stop(self):
        import telegram_bot as tg
        from datetime import date
        d = self.doc()
        self.assertIn("no live price", tg.apply_action(d, "bought|DIVISLAB", None, date(2026, 11, 24), {"sl": 10960.29}))
        self.assertIn("Recorded", tg.apply_action(d, "bought|DIVISLAB", 11249.0, date(2026, 11, 24), {"sl": 10960.29}))
        self.assertEqual(d["positions"][-1]["stop"], 10960.29)
        self.assertIn("already", tg.apply_action(d, "bought|DIVISLAB", 11249.0, date(2026, 11, 24), {"sl": 10960.29}))

    def test_not_configured_does_nothing(self):
        import os
        import telegram_bot as tg
        old = {k: os.environ.pop(k, None) for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")}
        try:
            self.assertFalse(tg.configured())
            self.assertFalse(tg.send("t", "b", "X:half"))
            self.assertFalse(tg.poll())
        finally:
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v


class EarningsQualityTests(unittest.TestCase):
    """2.9.76 (23 Nov 2026): earnings quality from the result XBRL."""

    DOC = b"""<?xml version="1.0"?><xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:c="http://x">
    <xbrli:context id="OneD"><xbrli:period><xbrli:startDate>2026-07-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>
    <xbrli:context id="H1"><xbrli:period><xbrli:startDate>2026-04-01</xbrli:startDate><xbrli:endDate>2026-09-30</xbrli:endDate></xbrli:period></xbrli:context>
    <xbrli:context id="PYQ"><xbrli:period><xbrli:startDate>2025-07-01</xbrli:startDate><xbrli:endDate>2025-09-30</xbrli:endDate></xbrli:period></xbrli:context>
    <xbrli:context id="NowI"><xbrli:period><xbrli:instant>2026-09-30</xbrli:instant></xbrli:period></xbrli:context>
    <xbrli:context id="MarI"><xbrli:period><xbrli:instant>2026-03-31</xbrli:instant></xbrli:period></xbrli:context>
    <c:NatureOfReportStandaloneConsolidated contextRef="OneD">Consolidated</c:NatureOfReportStandaloneConsolidated>
    <c:ProfitBeforeTax contextRef="OneD" unitRef="INR">1000000000</c:ProfitBeforeTax>
    <c:ProfitBeforeTax contextRef="PYQ" unitRef="INR">500000000</c:ProfitBeforeTax>
    <c:OtherIncome contextRef="OneD" unitRef="INR">400000000</c:OtherIncome>
    <c:ExceptionalItemsBeforeTax contextRef="OneD" unitRef="INR">0</c:ExceptionalItemsBeforeTax>
    <c:ProfitLoss contextRef="H1" unitRef="INR">1500000000</c:ProfitLoss>
    <c:CashFlowsFromUsedInOperatingActivities contextRef="H1" unitRef="INR">-200000000</c:CashFlowsFromUsedInOperatingActivities>
    <c:TradeReceivablesCurrent contextRef="NowI" unitRef="INR">900000000</c:TradeReceivablesCurrent>
    <c:TradeReceivablesCurrent contextRef="MarI" unitRef="INR">500000000</c:TradeReceivablesCurrent>
    </xbrli:xbrl>"""

    def test_facts_pick_the_right_periods(self):
        import pead_plus
        from datetime import date
        f = pead_plus.xbrl_quality_facts(self.DOC, date(2026, 9, 30))
        self.assertEqual((f["pbt"], f["otherIncome"], f["patH1"], f["cfoH1"]), (100.0, 40.0, 150.0, -20.0))
        self.assertEqual((f["recvNow"], f["recvMar"], f["basis"]), (90.0, 50.0, "CONSOLIDATED"))
        self.assertIsNone(pead_plus.xbrl_quality_facts(self.DOC, date(2026, 6, 30))["pbt"])   # another quarter: nothing

    def test_flags(self):
        import pead_plus
        from datetime import date
        q = pead_plus.earnings_quality(pead_plus.xbrl_quality_facts(self.DOC, date(2026, 9, 30)), 10)
        self.assertEqual(q["label"], "WEAK")
        self.assertEqual(len(q["flags"]), 3)                  # other income 40%, negative cash, receivables +80%
        self.assertNotIn("oneOffPct", q)                      # zero one-offs: nothing to say
        clean = pead_plus.earnings_quality({"pbt": 100, "otherIncome": 5, "exceptional": 0}, 10)
        self.assertEqual((clean["label"], clean["flags"]), ("CLEAN", []))
        self.assertIsNone(pead_plus.earnings_quality({"pbt": -5, "otherIncome": 5}, 10))   # a loss: not judged


class PretradeAndCloseTests(unittest.TestCase):
    """2.9.77 (23 Nov 2026): rule check on entry alerts; summary after the close."""

    def page(self, n_open=2, regime="RISK-ON"):
        pos = [{"symbol": f"H{i}", "sector": "Hotels" if i == 0 else f"S{i}", "entryPrice": 100, "initialStop": 90, "oneR": 110,
                "oneRHit": i == 0, "halfStop": 120, "restStop": 112, "last": 125} for i in range(n_open)]
        return {"positions": pos, "regime": {"label": regime}}

    def item(self, sector="Pharma", tier="A"):
        return {"symbol": "NEW", "plus": {"sectorKey": sector, "grade": {"tier": tier}, "liquidity": {"pass": True},
                                          "plan": {"entry": 100, "sl": 95}}}

    def test_pretrade(self):
        import live_prices as lp
        from datetime import datetime
        at = datetime(2026, 11, 24, 15, 20, tzinfo=lp.IST)
        self.assertEqual(lp.pretrade_problems(self.page(), self.item(), 101.0, at), [])
        bad = lp.pretrade_problems(self.page(6, "RISK-OFF"), self.item("Hotels", "C"), 104.0, datetime(2026, 11, 24, 11, 0, tzinfo=lp.IST))
        text = " | ".join(bad)
        for part in ("6 trades already open", "already holding H0 in Hotels", "grade C", "4.0% above the trigger",
                     "risk-off", "outside 3:15-3:25"):
            self.assertIn(part, text)

    def test_close_summary(self):
        import live_prices as lp
        page = self.page(3)
        prices = {"H0": {"price": 111.0}, "H1": {"price": 89.0}, "H2": {"price": 100.0}}
        title, body = lp.close_summary(page, prices)
        self.assertEqual(title, "Close check: 2 actions")
        self.assertIn("SELL REST: H0", body)                 # past +1R, below the 20 EMA / cost 112
        self.assertIn("EXIT: H1", body)                      # under the 90 stop
        self.assertIn("Hold: H2", body)
        page["positions"][0]["partialExits"] = [{"fraction": 0.5}]
        self.assertIn("Hold: H0", lp.close_summary(page, {"H0": {"price": 115.0}})[1])


class DarvasRadarTests(unittest.TestCase):
    """2.9.78 (23 Nov 2026): the owner's 4% screen and 10 EMA rules on the engine's own prices."""

    def series(self, n=60):
        # a steady uptrend (Stage 2), a red day, then a +5% day at a 20-day high on more volume
        c = [100 + i * 0.5 for i in range(n - 2)]
        o = [x - 0.2 for x in c]
        h = [x + 0.6 for x in c]
        l = [x - 0.8 for x in c]
        v = [200000.0] * (n - 2)
        last = c[-1]
        o += [last + 0.3, last - 0.2]; c += [last - 0.1, (last - 0.1) * 1.05]
        h += [last + 0.5, c[-1] + 0.2]; l += [last - 0.6, last - 0.3]; v += [150000.0, 400000.0]
        return o, h, l, c, v

    def test_screen_hits_the_breakout_day(self):
        import pead_plus
        o, h, l, c, v = self.series()
        self.assertTrue(pead_plus.darvas_hit(o, h, l, c, v, len(c) - 1))
        self.assertFalse(pead_plus.darvas_hit(o, h, l, c, v, len(c) - 2))        # the red day itself
        v2 = v[:-1] + [100000.0]
        self.assertFalse(pead_plus.darvas_hit(o, h, l, c, v2, len(c) - 1))       # volume not above 1 lakh / yesterday

    def test_radar_row_and_signals(self):
        import pead_plus
        o, h, l, c, v = self.series()
        dates = [f"d{i:03d}" for i in range(len(c))]
        row = pead_plus.darvas_radar({"symbol": "AAA", "sector": "Pharma"}, dates, o, h, l, c, v)
        self.assertEqual(row["hits"], [dates[-1]])
        self.assertEqual(row["signal"], "BREAKOUT")                               # low tagged the zone, closed above the prior high, now >2% over the 10 EMA
        rows = pead_plus.darvas_finish([dict(row, signal="REVERSAL", riskPct=4.0)], {"Pharma": {"label": "WEAK"}})
        self.assertIsNone(rows[0]["entry"])                                       # weak sector: no entry
        rows = pead_plus.darvas_finish([dict(row, signal="REVERSAL", riskPct=4.0)], {"Pharma": {"label": "POSITIVE"}})
        self.assertEqual(rows[0]["entry"], row["pdh"])

    def test_failed_below_20_ema(self):
        import pead_plus
        c = [100 + i for i in range(40)] + [100.0]
        sig = pead_plus.darvas_signal(c, [x + 1 for x in c], [x - 1 for x in c], c, len(c) - 1)
        self.assertEqual(sig["signal"], "FAILED")

    def test_darvas_position_exits_on_the_10_ema(self):
        import pead_plus
        from datetime import date
        pos = {"symbol": "D", "entryDate": "2026-11-10", "entryPrice": 100, "stop": 95, "status": "OPEN", "strategy": "DARVAS"}
        item = {"symbol": "D", "priceContext": {"lastClose": 101.0}, "plus": {"price": {"last_session": "2026-11-20", "ema10": 102.0, "ema20": 99.0}}}
        # 2.9.89 rules v2: the 10 EMA trail applies once a close reached +0.5R (102.5); before that the stop holds
        view, _ = pead_plus.position_view(pos, item, {}, date(2026, 11, 20))
        self.assertEqual((view["strategy"], view["status"], view["trailStop"]), ("DARVAS", "HOLD", 95.0))
        view, _ = pead_plus.position_view(pos, item, {"peakClose": 103.0}, date(2026, 11, 20))
        self.assertEqual((view["strategy"], view["status"], view["trailStop"]), ("DARVAS", "EXIT", 102.0))

    def test_journal_by_strategy(self):
        import pead_plus
        raw = [{"symbol": "P", "status": "CLOSED", "entryDate": "2026-10-01", "entryPrice": 100, "stop": 90, "exitDate": "2026-10-09", "exitPrice": 120},
               {"symbol": "D", "status": "CLOSED", "strategy": "DARVAS", "entryDate": "2026-10-01", "entryPrice": 100, "stop": 95, "exitDate": "2026-10-05", "exitPrice": 95}]
        j = pead_plus.trade_journal(raw, {}, {}, [])
        self.assertEqual(set(j["byStrategy"]), {"PEAD", "DARVAS"})
        self.assertEqual(j["byStrategy"]["DARVAS"]["losses"], 1)

    def test_live_darvas_alert_and_button(self):
        import live_prices as lp
        import telegram_bot as tg
        from datetime import date
        page = {"positions": [], "items": [], "darvas": {"rows": [{"symbol": "AAA", "entry": 100.0, "stop": 96.0, "trail": 97.0, "sectorRs": "POSITIVE"}]}}
        keys = [a[0] for a in lp.alerts_for(page, {"AAA": {"price": 101.0}})]
        self.assertEqual(keys, ["AAA:darvas"])
        self.assertEqual(lp.alerts_for(page, {"AAA": {"price": 104.0}}), [])     # more than 3% above: no chase
        self.assertEqual(tg.buttons_for("AAA:darvas")[0][-1]["callback_data"], "bought|AAA|darvas")
        d = {"positions": []}
        tg.apply_action(d, "bought|AAA|darvas", 101.0, date(2026, 11, 25), {"sl": 96.0})
        self.assertEqual((d["positions"][0]["strategy"], d["positions"][0]["stop"]), ("DARVAS", 96.0))


class DarvasSessionTests(unittest.TestCase):
    """2.9.79 (23 Nov 2026): each screener hit keeps that day's close, move and volume."""

    def test_hit_days(self):
        import pead_plus
        t = DarvasRadarTests("test_screen_hits_the_breakout_day")
        o, h, l, c, v = t.series()
        dates = [f"d{i:03d}" for i in range(len(c))]
        row = pead_plus.darvas_radar({"symbol": "AAA"}, dates, o, h, l, c, v)
        hd = row["hitDays"][0]
        self.assertEqual(hd["date"], dates[-1])
        self.assertAlmostEqual(hd["changePct"], 5.0, places=1)
        self.assertAlmostEqual(hd["volX"], 400000 / 150000, places=2)


class NseLibraryPinTests(unittest.TestCase):
    """2.9.83 (27 Nov 2026): httpx 0.29 was released; scan.yml installed
    "httpx[http2]" (latest) next to "nse[server]". nse 5.2 needs httpx~=0.28.1 and
    has no "server" extra, so pip backtracked to nse 1.1.0 (2023), which has no
    financial_results / lookup / board_meetings. From 26 Nov 22:16 IST every NSE
    call failed (NSE_PRICE 0 ok / 417 failed, NSE_INDEX 0 / 56, nseUpcoming 0)
    and the self-check only showed a WARN about NSE being 'switched off'."""

    def test_workflow_pins_a_compatible_nse_and_httpx(self):
        import re
        wf = (Path(__file__).resolve().parents[1] / ".github/workflows/scan.yml").read_text(encoding="utf-8")
        line = next(l for l in wf.splitlines() if "pip install" in l and "nse" in l)
        self.assertNotIn("nse[server]", line)
        self.assertRegex(line, r'"nse(\[http2\])?(~=|==|>=)5\.')
        m = re.search(r'"httpx\[http2\]([^"]*)"', line)
        self.assertTrue(m and m.group(1).startswith(("~=0.28", "==0.28", "<0.29")), line)

    def test_library_check_names_missing_methods(self):
        class Old:          # nse 1.1.0
            def announcements(self): ...
            def exit(self): ...
        chk = p.nse_library_check(Old, version="1.1.0")
        self.assertFalse(chk["ok"])
        self.assertIn("financial_results", chk["missing"])
        self.assertIn("lookup", chk["missing"])

        class New:
            pass
        for m in p.NSE_REQUIRED_METHODS:
            setattr(New, m, lambda self: None)
        self.assertTrue(p.nse_library_check(New, version="5.2.0")["ok"])
        self.assertFalse(p.nse_library_check(None, version=None)["ok"])

    def test_self_audit_fails_a_broken_nse_library(self):
        import pead_plus
        health = {"installCheck": {"ok": True, "nseLibrary": {"ok": False, "version": "1.1.0",
                                                              "missing": ["financial_results", "lookup"]}}}
        out = pead_plus.self_audit([], {"asOf": "2026-11-27"}, health, date(2026, 11, 27))
        chk = next(c for c in out["checks"] if c["check"].startswith("NSE library"))
        self.assertEqual(chk["status"], "FAIL")
        self.assertIn("1.1.0", chk["examples"][0])
        health["installCheck"]["nseLibrary"] = {"ok": True, "version": "5.2.0", "missing": []}
        out = pead_plus.self_audit([], {"asOf": "2026-11-27"}, health, date(2026, 11, 27))
        self.assertEqual(next(c for c in out["checks"] if c["check"].startswith("NSE library"))["status"], "OK")


class WholeLiveQuarterTests(unittest.TestCase):
    """2.9.86: the live quarter's declared results stay on the page until the quarter rolls."""

    def _ev(self, sym, rdate, end="2026-09-30"):
        return {"period": {"end": end, "quarter": "Q2 FY27"},
                "security": {"symbol": sym, "nseSymbol": sym},
                "fields": {"result_date": {"value": rdate, "status": "OK"}}}

    def test_live_quarter_kept_previous_archived(self):
        with mock.patch.object(p, "held_symbols", return_value=set()):
            self.assertTrue(p.dashboard_activity(self._ev("TCS", "2026-10-08"), date(2026, 12, 20)))
            self.assertFalse(p.dashboard_activity(self._ev("TCS", "2026-07-10", end="2026-06-30"), date(2026, 11, 30)))
            # once Q3 is the live quarter (Jan), the Q2 results leave together
            self.assertFalse(p.dashboard_activity(self._ev("TCS", "2026-10-08"), date(2027, 1, 20)))


class HeldTradeStaysOnDashboardTests(unittest.TestCase):
    """2.9.84: on 30 Nov GROWW (result 14 Oct) and THELEELA (14 Oct) passed the
    45-day dashboard window, dropped out of intelligence.json and My trades showed
    'No price for this stock yet' for two open trades (INDHOTEL would follow on 6 Dec)."""

    def _ev(self, sym, rdate, end="2026-09-30"):
        return {"period": {"end": end, "quarter": "Q2 FY27"},
                "security": {"symbol": sym, "nseSymbol": sym},
                "fields": {"result_date": {"value": rdate, "status": "OK"}}}

    def test_open_trade_kept_past_the_window(self):
        today = date(2026, 11, 30)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "positions.json"
            path.write_text(json.dumps({"positions": [
                {"symbol": "GROWW", "status": "OPEN"},
                {"symbol": "HCLTECH", "status": "CLOSED"}]}), encoding="utf-8")
            with mock.patch.object(p, "POSITIONS_PATH", path):
                self.assertTrue(p.dashboard_activity(self._ev("GROWW", "2026-10-14"), today))
                # 2.9.86: with the whole live quarter kept, any old live-quarter result stays too;
                # without it (KEEP_WHOLE_LIVE_QUARTER off) a closed trade / other old result leaves
                self.assertTrue(p.dashboard_activity(self._ev("TCS", "2026-10-08"), today))
                with mock.patch.object(p, "KEEP_WHOLE_LIVE_QUARTER", False):
                    self.assertTrue(p.dashboard_activity(self._ev("GROWW", "2026-10-14"), today))
                    self.assertFalse(p.dashboard_activity(self._ev("HCLTECH", "2026-10-12"), today))
                    self.assertFalse(p.dashboard_activity(self._ev("TCS", "2026-10-08"), today))
                # a held stock's previous-quarter event stays archived
                self.assertFalse(p.dashboard_activity(self._ev("GROWW", "2026-08-01", end="2026-06-30"), today))
                # within the window nothing changes
                self.assertTrue(p.dashboard_activity(self._ev("TCS", "2026-11-10"), today))


class SurveillanceTests(unittest.TestCase):
    """2.9.87: NSE ASM / GSM / ESM lists and price bands (owner: "surveillance and circuit-limit check")."""
    ASM = {"longterm": {"data": [{"symbol": "AAA", "asmSurvIndicator": "Stage I", "survCode": "LTASM - I (13)"},
                                 {"symbol": "CCC", "asmSurvIndicator": "Stage II", "survCode": "LTASM - II (14)"}]},
           "shortterm": {"data": []}}
    GSM = [{"symbol": "BBB", "survCode": "IBC I & GSM 0 (58)", "survDesc": "ASM IBC Stage I and GSM Stage 0"}]
    ESM = [{"symbol": "EEE", "esmSurvIndicator": "Stage II", "survCode": "ESM - II (35)"}]
    CSV = ("Symbol,Series,Security Name,Band,Remarks\nAAA,EQ,A,5,-\nFFF,EQ,F,2,-\nGGG,EQ,G,20,-\n"
           "HHH,EQ,H,No Band,-\nIII,BE,I,10,-\n")

    def test_parse_and_levels(self):
        import pead_plus
        m = pead_plus.parse_surveillance(self.ASM, self.GSM, self.ESM, self.CSV)
        self.assertNotIn("GGG", m)                                       # 20% band: nothing notable
        self.assertNotIn("HHH", m)
        lv = {k: (pead_plus.surveillance_view(v) or {}).get("level") for k, v in m.items()}
        self.assertEqual(lv, {"AAA": "WARN", "CCC": "BLOCK", "BBB": "BLOCK", "EEE": "BLOCK", "FFF": "BLOCK", "III": "WARN"})
        self.assertEqual(m["BBB"]["gsmStage"], 0)
        self.assertIn("5% price band", pead_plus.surveillance_view(m["AAA"])["tags"])
        self.assertIsNone(pead_plus.surveillance_view(None))

    def test_map_from_file_merges_parts(self):
        import pead_plus
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "surveillance.json"
            path.write_text(json.dumps({"parts": {
                "band": {"symbols": pead_plus.parse_surveillance(sec_list=self.CSV)},
                "asm": {"symbols": pead_plus.parse_surveillance(asm=self.ASM)}}}), encoding="utf-8")
            with mock.patch.object(p, "SURVEILLANCE_PATH", path):
                p._SURV_MEMO.clear()
                v = p.surveillance_for("AAA")
                self.assertEqual(v["level"], "WARN")
                self.assertEqual(set(v["tags"]), {"Long-term ASM stage 1", "5% price band"})
                self.assertIsNone(p.surveillance_for("ZZZ"))
            p._SURV_MEMO.clear()

    def test_pretrade_names_it(self):
        import live_prices as lp
        it = {"symbol": "AAA", "plus": {"plan": {"entry": 100, "sl": 95}, "grade": {"tier": "A"}, "liquidity": {"pass": True},
                                        "surveillance": {"level": "WARN", "tags": ["5% price band"]}}}
        from datetime import datetime as _d
        out = lp.pretrade_problems({"positions": []}, it, 101, _d(2026, 12, 1, 15, 20, tzinfo=lp.IST))
        self.assertIn("exchange caution: 5% price band", out)


class SystemHealthAlertTests(unittest.TestCase):
    """2.9.87: phone messages when the system breaks, after 2 runs in a row; one 'fixed' message."""

    def test_problems(self):
        import pead_plus
        from datetime import date as _d
        h = {"installCheck": {"ok": True, "nseLibrary": {"ok": False, "version": "1.1.0", "missing": ["financial_results"]}},
             "sources": {"NSE_PRICE": {"ok": 0, "failed": 417}, "YAHOO_PRICE": {"ok": 1, "failed": 45}, "NSE": {"ok": 90, "failed": 10}}}
        out = pead_plus.system_problems(h, {"asOf": "2026-11-27"}, _d(2026, 11, 27))
        self.assertEqual(set(out), {"nselib", "source:NSE_PRICE"})          # Yahoo is a fallback; NSE at 90% is fine
        self.assertIn("index", pead_plus.system_problems({}, {"asOf": "2026-11-10"}, _d(2026, 11, 27)))

    def test_confirm_then_fixed(self):
        import pead_plus
        msgs, st = pead_plus.health_alert_step({}, {"nselib": "NSE broken."}, "2026-11-26T16:46:00Z")
        self.assertEqual(msgs, [])                                       # one run: could be a blip
        msgs, st = pead_plus.health_alert_step(st, {"nselib": "NSE broken."}, "2026-11-26T17:10:00Z")
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0][0], "PEAD system problem")
        msgs, st = pead_plus.health_alert_step(st, {"nselib": "NSE broken."}, "2026-11-26T17:40:00Z")
        self.assertEqual(msgs, [])                                       # not repeated
        msgs, st = pead_plus.health_alert_step(st, {}, "2026-11-27T09:00:00Z")
        self.assertEqual([m[0] for m in msgs], ["PEAD system fixed"])
        self.assertEqual(st, {})

    def test_scan_transition(self):
        import health_watch as hw
        self.assertEqual(hw.transition("failure", "success", ["Run persistent event engine"])[0], "PEAD scan failed")
        self.assertIsNone(hw.transition("failure", "failure", []))      # still failing: no repeat
        self.assertEqual(hw.transition("success", "failure", [])[0], "PEAD scan working again")
        self.assertIsNone(hw.transition("success", "success", []))

    def test_live_job_health(self):
        import live_prices as lp
        from datetime import datetime as _d
        now = _d(2026, 12, 1, 11, 0, tzinfo=lp.IST)
        old = {"generatedAt": "2026-12-01T02:00:00Z"}                    # 07:30 IST: 3.5 hours old
        keys = [k for k, *_ in lp.health_messages(now, old, 0)]
        self.assertEqual(keys, ["health:page"])
        fresh = {"generatedAt": "2026-12-01T05:10:00Z"}
        self.assertEqual(lp.health_messages(now, fresh, 2), [])
        self.assertEqual([k for k, *_ in lp.health_messages(now, fresh, 3, "Timeout")], ["health:prices"])
        import telegram_bot as tg
        self.assertEqual(tg.buttons_for("health:page"), [])


class HoldingRiskTests(unittest.TestCase):
    """2.9.87: next result date of a held stock and surveillance on a holding."""

    def test_sessions_and_view(self):
        import pead_plus
        from datetime import date as _d
        self.assertEqual(p.trading_sessions_between(_d(2026, 12, 4), _d(2026, 12, 7)), 1)   # Fri -> Mon
        v = pead_plus.next_result_view("2027-01-14", _d(2027, 1, 7), 5)
        self.assertTrue(v["warn"])
        self.assertFalse(pead_plus.next_result_view("2027-01-14", _d(2027, 1, 1), 9)["warn"])
        self.assertIsNone(pead_plus.next_result_view("2026-10-14", _d(2027, 1, 1), 0))

    def test_messages_once_and_last_reminder(self):
        pos = [{"symbol": "GROWW", "initialStop": 180, "nextResult": {"date": "2027-01-14", "sessions": 5, "warn": True},
                "surveillance": {"level": "WARN", "tags": ["5% price band"], "text": "Exchange caution: 5% price band."}},
               {"symbol": "DCI", "nextResult": {"date": "2027-02-10", "sessions": 30, "warn": False}}]
        out, keep = p.holding_risk_messages(pos, [])
        self.assertEqual([k for k, *_ in out], ["GROWW:surv:5% price band", "GROWW:result:2027-01-14"])
        out2, keep2 = p.holding_risk_messages(pos, keep)
        self.assertEqual(out2, [])                                        # sent once
        pos[0]["nextResult"]["sessions"] = 1
        out3, _ = p.holding_risk_messages(pos, keep2)
        self.assertEqual([k for k, *_ in out3], ["GROWW:result:2027-01-14:last"])

    def test_held_next_results_from_store(self):
        from datetime import date as _d
        evs = [{"security": {"nseSymbol": "GROWW"}, "f": {"results_released": False, "result_date": "2027-01-14"}},
               {"security": {"nseSymbol": "GROWW"}, "f": {"results_released": True, "result_date": "2026-10-14"}},
               {"security": {"nseSymbol": "TCS"}, "f": {"results_released": False, "result_date": "2027-01-09"}}]

        class FakeStore:
            def all(self):
                return evs

            def value(self, e, k):
                return e["f"].get(k)
        with mock.patch.object(p, "held_symbols", return_value=frozenset({"GROWW"})):
            out = p.held_next_results(FakeStore(), _d(2026, 12, 1))
        self.assertEqual(list(out), ["GROWW"])
        self.assertEqual(out["GROWW"]["date"], "2027-01-14")


class DarvasTrackRecordTests(unittest.TestCase):
    """2.9.88: the owner's Darvas rules replayed on daily bars, and the safety checks."""

    def _bars(self, n=80):
        c = [100.0] * n
        return [f"2026-08-{i:03d}" for i in range(n)], [100.0] * n, [101.0] * n, [99.0] * n, c[:], [200000.0] * n

    def test_entry_trail_exit_and_chase(self):
        import pead_plus as pp
        dates, o, h, l, c, v = self._bars()
        sig = {"signal": "REVERSAL", "sma200": 90.0, "riskPct": 3.0, "pdh": 101.0, "stop": 98.0}
        # hit on 40, reversal on 42; 43 trades above 101 (open 100.5 -> fill 101); rises, then closes under the 10 EMA on 50
        h[43], c[43] = 103.0, 102.5
        for i in range(44, 50):
            c[i] = c[i - 1] + 1.5
            h[i] = c[i] + 0.5
        c[50] = 98.5
        with mock.patch.object(pp, "darvas_hit", side_effect=lambda o_, h_, l_, c_, v_, i: i == 40), \
                mock.patch.object(pp, "darvas_signal", side_effect=lambda o_, h_, l_, c_, i: sig if i == 42 else {"signal": "WATCH"}):
            t = pp.darvas_backtest_stock("X", dates, o, h, l, c, v)
        self.assertEqual(len(t), 1)
        self.assertEqual((t[0]["entryDate"], t[0]["entry"], t[0]["exitDate"]), (dates[43], 101.0, dates[50]))
        self.assertAlmostEqual(t[0]["r"], (98.5 - 101) / 3, places=2)
        # a gap above the high by more than 3% is not chased
        o2 = o[:]
        o2[43] = 104.5
        with mock.patch.object(pp, "darvas_hit", side_effect=lambda o_, h_, l_, c_, v_, i: i == 40), \
                mock.patch.object(pp, "darvas_signal", side_effect=lambda o_, h_, l_, c_, i: sig if i == 42 else {"signal": "WATCH"}):
            h2 = h[:]
            h2[43] = 105
            self.assertEqual(pp.darvas_backtest_stock("X", dates, o2, h2, l, c, v), [])

    def test_summary(self):
        import pead_plus as pp
        tr = [{"symbol": "A", "entryDate": "2026-08-02", "exitDate": "2026-08-10", "r": 2.0, "sessions": 6},
              {"symbol": "B", "entryDate": "2026-08-04", "exitDate": "2026-08-12", "r": -1.0, "sessions": 2},
              {"symbol": "C", "entryDate": "2026-09-01", "exitDate": "2026-09-03", "r": -0.5, "sessions": 2},
              {"symbol": "D", "entryDate": "2026-11-20", "exitDate": None, "r": 0.4, "sessions": 3, "open": True}]
        s = pp.darvas_backtest_summary(tr)
        self.assertEqual((s["trades"], s["winRate"], s["worstStreak"], s["openCount"]), (3, 33.33, 2, 1))
        self.assertEqual(s["profitFactor"], 1.33)
        self.assertEqual(s["avgR"], 0.17)
        self.assertEqual([m["month"] for m in s["byMonth"]], ["2026-08", "2026-09"])

    def test_safety(self):
        import pead_plus as pp
        import live_prices as lp
        r = {"symbol": "X", "sector": "Healthcare", "stop": 95, "sectorRs": "POSITIVE",
             "surveillance": {"level": "BLOCK", "tags": ["GSM stage 0"]}, "nextResult": {"date": "2027-01-14", "sessions": 3}}
        self.assertEqual(len(pp.darvas_no_entry(r)), 2)
        self.assertEqual(pp.darvas_no_entry({"nextResult": {"date": "2027-01-14", "sessions": 9}}), [])
        page = {"positions": [{"symbol": "LALPATHLAB", "sector": "Healthcare"}], "regime": {"label": "RISK-OFF"}}
        out = lp.darvas_problems(page, {**r, "surveillance": {"level": "WARN", "tags": ["5% price band"]}}, 100)
        self.assertTrue(any("LALPATHLAB" in x for x in out))
        self.assertTrue(any("risk-off" in x for x in out))
        self.assertTrue(any("5% price band" in x for x in out))
        self.assertTrue(any("results on 2027-01-14" in x for x in out))


class DarvasRulesV2Tests(unittest.TestCase):
    """2.9.89 (owner: "Keep the best version"): Darvas rules v2."""

    def test_setup(self):
        import pead_plus as pp
        ok = pp.darvas_v2_setup(100, 99, 95, 90, 110, 99, 102.5, 100.5, 101.5, True, True)
        self.assertTrue(ok["ok"], ok["why"])
        self.assertEqual(ok["stop"], 98.01)                               # 20 EMA -1% is under the day's low
        far = pp.darvas_v2_setup(100, 99, 95, 90, 130, 99, 102.5, 100.5, 101.5, True, True)
        self.assertIn("more than 15% below the 52-week high", far["why"])
        mk = pp.darvas_v2_setup(100, 99, 95, 90, 110, 99, 102.5, 100.5, 101.5, True, False)
        self.assertIn("NIFTY 500 below its 50 EMA", mk["why"])
        hi = pp.darvas_v2_setup(100, 99, 95, 90, 110, 99, 104, 101, 103.5, True, True)
        self.assertFalse(hi["ok"])                                        # 3.5% above the 10 EMA
        st = {"ema10": 100.0, "ema20": 99.0, "sum49": 95.0 * 49, "sma200": 90.0, "hi250": 110.0, "hitWindow": True}
        live = pp.darvas_live_setup(st, 99, 102.5, 100.5, 101.5, True)
        self.assertTrue(live["ok"], live["why"])
        self.assertAlmostEqual(live["ema10"], 100.27, places=2)
        self.assertAlmostEqual(live["halfTarget"], 101.5 + 2 * (101.5 - live["stop"]), places=1)

    def test_backtest_half_and_trail(self):
        import pead_plus as pp
        n = 80
        dates = [f"2026-08-{i:03d}" for i in range(n)]
        c = [100.0] * n
        o, h, l, v = c[:], [101.0] * n, [99.0] * n, [200000.0] * n
        # setup on 40 (entry 100, stop 96 -> R = 4); 41-44 rise to 110 (high 109 reaches +2R = 108); 45 closes under the 10 EMA
        for i, x in zip(range(41, 45), (102, 104, 107, 110)):
            c[i], h[i] = x, x + 1
        c[45] = 101.0
        c[39] = 100.3                                                     # the hit day itself is not the setup
        mk = {d: True for d in dates}
        with mock.patch.object(pp, "darvas_hit", side_effect=lambda o_, h_, l_, c_, v_, i: i == 39), \
                mock.patch.object(pp, "darvas_v2_setup", side_effect=lambda *a: {"ok": a[8] == 100.0 and a[6] == 101.0 and a[7] == 99.0 and len(a) and True, "stop": 96.0}):
            t = [x for x in pp.darvas_backtest_v2("X", dates, o, h, l, c, v, mk) if not x.get("open")]
        self.assertEqual(t[0]["entryDate"], dates[40])
        self.assertTrue(t[0]["halfAt2R"])
        self.assertEqual(t[0]["exitDate"], dates[45])
        cost = pp.DARVAS_COST_PCT / 100 * 100 / 4
        self.assertAlmostEqual(t[0]["r"], round(0.5 * 2 + 0.5 * (101 - 100) / 4 - cost, 2), places=2)

    def test_position_view(self):
        import pead_plus as pp
        from datetime import date as _d
        pos = {"symbol": "X", "entryDate": "2026-12-01", "entryPrice": 100.0, "stop": 96.0, "strategy": "DARVAS"}
        it = {"priceContext": {"lastClose": 101.0}, "plus": {"price": {"ema10": 99.0, "ema20": 97.0, "last_session": "2026-12-02"}}}
        v, st = pp.position_view(pos, it, {}, _d(2026, 12, 2))
        self.assertEqual((v["trailStop"], v["trailArmed"], v["halfTarget"]), (96.0, False, 108.0))
        self.assertIn("Sell half at +2R", v["note"])
        it["priceContext"]["lastClose"] = 103.0                            # +0.75R close: the 10 EMA trail starts
        it["plus"]["price"]["ema10"] = 101.0
        v, st = pp.position_view(pos, it, st, _d(2026, 12, 3))
        self.assertEqual((v["trailStop"], v["trailArmed"]), (101.0, True))

    def test_live_alert(self):
        import live_prices as lp
        page = {"positions": [], "darvas": {"market": {"ema50": 22000.0, "ok": True}, "rows": [
            {"symbol": "X", "sector": "Auto", "live": {"ema10": 100.0, "ema20": 99.0, "sum49": 95.0 * 49, "sma200": 90.0,
                                                    "hi250": 110.0, "hitWindow": True}}]}}
        ohlc = {"X": {"price": 101.5, "open": 99.0, "high": 102.5, "low": 100.5}, "IDX": {"price": 22500.0}}
        alerts, setups = lp.darvas_live_alerts(page, ohlc, "IDX")
        self.assertEqual([k for k, *_ in alerts], ["X:darvas"])
        self.assertIn("X", setups)
        ohlc["IDX"]["price"] = 21000.0                                    # market under its 50 EMA: no buy
        self.assertEqual(lp.darvas_live_alerts(page, ohlc, "IDX")[0], [])
        page["darvas"]["rows"][0]["noEntry"] = ["results on 2027-01-14 (3 sessions away)"]
        ohlc["IDX"]["price"] = 22500.0
        self.assertEqual(lp.darvas_live_alerts(page, ohlc, "IDX")[0], [])


class EdgeScoreTests(unittest.TestCase):
    """2.9.90: PEAD edge score (display only)."""

    def test_score(self):
        import pead_plus as pp
        e = pp.edge_score(6.0, 2.0, 1.8, 100, 95)
        self.assertEqual((e["score"], e["known"]), (3, 3))
        e = pp.edge_score(1.0, 2.0, 16.6, 1819.4, 1679.04)               # AUROPHARMA-like: lags, 16.6x, 7.7%
        self.assertEqual((e["score"], e["known"]), (0, 3))
        e = pp.edge_score(None, 2.0, 2.0, None, None)
        self.assertEqual((e["score"], e["known"]), (1, 1))
        self.assertIsNone(pp.edge_score(None, None, None, None, None))

    def test_ret_on_and_backtest_rows(self):
        import pead_plus as pp
        dates = [f"2026-10-{i:02d}" for i in range(1, 31)]
        closes = [100.0 + i for i in range(30)]
        self.assertEqual(pp.ret_on(dates, closes, "2026-10-25"), round((124 / 103 - 1) * 100, 2))
        self.assertIsNone(pp.ret_on(dates, closes, "2026-10-05"))
        tr = [{"signal": "ENTRY_PULLBACK", "liquid": True, "r": 2.0, "open": False, "oneR": True, "stopOnlyR": 1.0, "edge": 3},
              {"signal": "ENTRY_PULLBACK", "liquid": True, "r": -1.0, "open": False, "oneR": False, "stopOnlyR": -1.0, "edge": 0}]
        rows = {r["group"]: r for r in pp.backtest_rules(tr)["rows"]}
        self.assertEqual(rows["Edge score 3 of 3"]["avgR"], 2.0)
        self.assertEqual(rows["Edge score 0 of 3"]["n"], 1)

    def test_alert_text(self):
        import live_prices as lp
        it = {"symbol": "AAA", "plus": {"plan": {"signal": "ENTRY_PULLBACK", "entry": 100.0, "sl": 95.0},
                                        "grade": {"tier": "A", "score": 90}, "liquidity": {"pass": True},
                                        "edge": pp_edge()}}
        out = lp.alerts_for({"positions": [], "items": [it]}, {"AAA": {"price": 101.0}})
        self.assertIn("edge 2/6", out[0][1])                  # 2.9.103: out of 5; 2.9.105: out of 6 (52-week high)
        self.assertIn("Edge 2/6 (beats the NIFTY 500, risk 6% or less)", out[0][2])


def pp_edge():
    import pead_plus as pp
    return pp.edge_score(5.0, 1.0, 4.2, 100.0, 95.0)


class DarvasThreePmListTests(unittest.TestCase):
    """2.9.92 (owner, 2 Dec: "3:15 to 3:30 is short, give me a buyable list at 3 pm with buy-above levels")."""
    state = {"ema10": 100.0, "ema20": 97.0, "sum49": 49 * 95.0, "sma200": 80.0, "hi250": 105.0, "hitWindow": True}

    def test_zone_is_where_the_close_would_pass(self):
        import pead_plus as pp
        z = pp.darvas_buy_zone(self.state, 101.0, 102.0, 99.5, 101.0, True)
        self.assertIsNotNone(z)
        self.assertTrue(z["inZone"] and z["touched"])
        self.assertLessEqual(z["low"], 101.0); self.assertGreaterEqual(z["high"], 101.0)
        self.assertLessEqual(z["high"], 100.0 * 1.04)
        for p in (z["low"], z["high"]):          # both ends pass the real rule
            s = pp.darvas_live_setup(self.state, 101.0, max(102.0, p), min(99.5, p), p, True)
            self.assertTrue(s["ok"], (p, s["why"]))
        self.assertFalse(pp.darvas_live_setup(self.state, 101.0, 104.5, 99.5, 104.5, True)["ok"])   # above the zone fails

    def test_no_zone_when_market_is_off(self):
        import pead_plus as pp
        self.assertIsNone(pp.darvas_buy_zone(self.state, 101.0, 102.0, 99.5, 101.0, False))

    def test_list_message(self):
        import live_prices as lp
        page = {"darvas": {"market": {"ok": True}, "rows": [{"symbol": "AAA", "live": self.state}]}, "positions": []}
        msg, rows = lp.darvas_list_message(page, {"AAA": {"open": 101.0, "high": 102.0, "low": 99.5, "price": 101.0}}, "IDX")
        self.assertEqual(msg[0], "darvaslist"); self.assertIn("AAA", msg[2]); self.assertIn("IN ZONE", msg[2])
        self.assertEqual(len(rows), 1)
        msg2, rows2 = lp.darvas_list_message({"darvas": {"market": {"ok": False}, "rows": page["darvas"]["rows"]}, "positions": []},
                                             {"AAA": {"open": 101.0, "high": 102.0, "low": 99.5, "price": 101.0}}, "IDX")
        self.assertIn("no buys", msg2[1]); self.assertEqual(rows2, [])


class MissingEntryLevelsTests(unittest.TestCase):
    """2.9.93 (owner, 2 Dec: "so many stocks have no buying rate"): 104 stocks above Rs 1,000 Cr sat on DATA_PENDING."""

    def _frame(self, start, closes, close_only):
        import pandas as pd
        nan = float("nan")
        d = pd.bdate_range(start, periods=len(closes))
        return pd.DataFrame({"Date": d, "Open": [nan if close_only else c for c in closes],
                             "High": [nan if close_only else c * 1.02 for c in closes],
                             "Low": [nan if close_only else c * 0.97 for c in closes], "Close": closes, "Volume": [1000.0] * len(closes)})

    def test_nse_history_extended_by_eod_beats_newer_bse_close_only(self):
        """RADICO: BSE history ended later than NSE's, BSE won, and its result-day close differed >1% from NSE's,
        so no real range was laid on: entry and stop stayed hidden for a month."""
        import tempfile, pathlib, pandas as pd
        from unittest import mock
        nse = self._frame("2026-10-01", [100.0 + i for i in range(30)], False)        # ends 11 Nov
        bse = self._frame("2026-10-01", [100.5 + i for i in range(35)], True)          # ends 18 Nov, closes only
        bse.loc[bse["Date"] == pd.Timestamp("2026-10-15"), "Close"] = 120.0            # one BSE close far off NSE's
        last = nse["Date"].iloc[-1]
        eod = [{"date": d.date(), "nse": {"ABC": [129.0 + k, 131.0 + k, 127.0 + k, 130.0 + k, 129.0 + k, 500.0]}, "bse": {}}
               for k, d in enumerate(pd.bdate_range(last + pd.Timedelta(days=1), periods=7))]
        tmp = pathlib.Path(tempfile.mkdtemp())
        for kind in ("nse_price", "bse_price"):
            (tmp / kind / "INE000X01011_2026-09-30").mkdir(parents=True)
            (tmp / kind / "INE000X01011_2026-09-30" / "h.json").write_text("[]")
        seen = {}
        class Store:
            def value(self, ev, k): return ((ev.get("fields") or {}).get(k) or {}).get("value")
            def merge_field(self, ev, k, v, **kw): ev["fields"][k] = {"value": v, "source": kw.get("source")}
            def force_field(self, ev, k, v, **kw): ev["fields"][k] = {"value": v, "source": kw.get("source")}
        ev = {"eventId": "INE000X01011|2026-09-30", "security": {"symbol": "ABC", "nseSymbol": "ABC", "isin": "INE000X01011", "bseCode": "500001"},
              "fields": {"results_released": {"value": True}, "reaction_session": {"value": "2026-10-15"},
                         "result_date": {"value": "2026-10-14"}, "result_day_low": {"value": 120.0, "source": "BSE_PRICE"}}}
        with mock.patch.object(p, "nse_history_to_frame", return_value=nse), mock.patch.object(p, "bse_history_to_frame", return_value=bse), \
                mock.patch.object(p, "load_eod", return_value=eod), mock.patch.object(p, "load_holidays", return_value=set()), \
                mock.patch.object(p, "_payload_symbol_ok", return_value=True), \
                mock.patch.object(p.pead_plus, "extended_features", side_effect=lambda fr, *a, **k: seen.setdefault("frame", fr) is not None and {"x": 1}), \
                mock.patch.object(p, "previous_quarter_reaction", return_value=None), mock.patch.object(p, "previous_quarter_window_start", return_value=None), \
                mock.patch.object(p, "drop_stale_pre_result", return_value=None):
            self.assertTrue(p.rebuild_plus_from_raw(Store(), ev, raw_root=tmp))
        self.assertEqual(ev["plus"]["priceSource"], "NSE_PRICE")
        self.assertFalse(seen["frame"]["High"].isna().any())                            # real ranges throughout
        self.assertEqual(seen["frame"]["Date"].iloc[-1], pd.bdate_range(last + pd.Timedelta(days=1), periods=7)[-1])
        self.assertFalse(p.close_only_range(ev))

    def test_half_year_only_document_switches_to_the_other_basis(self):
        """ARVIND / AARTIIND / DEEPAKFERT: the consolidated Q2 file held only Apr-Sep figures."""
        from unittest import mock
        from datetime import date
        listing = [{"periodEnd": "2026-09-30", "fromDate": "2026-07-01", "basis": "CONSOLIDATED", "cumulative": False, "xbrlUrl": "C.xml", "filedAt": "2"},
                   {"periodEnd": "2026-09-30", "fromDate": "2026-07-01", "basis": "STANDALONE", "cumulative": False, "xbrlUrl": "S.xml", "filedAt": "1"}]
        ev = {"eventId": "E|2026-09-30", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": "ABC"},
              "filings": [{"xbrlUrl": "C.xml", "periodEnd": "2026-09-30", "basis": "CONSOLIDATED"}],
              "fields": {"results_released": {"value": True}, "result_date": {"value": "2026-10-28"}}}
        fetched = []
        def fp(self, url, eid, pe, src):
            fetched.append(url)
            if url == "C.xml":
                return {"_meta": {"issues": ["NO_QUARTER_CONTEXT_FOR_PERIOD", "HALF_YEAR_ONLY"]}}, None
            return {"revenue_cr": 100.0, "pat_cr": 10.0, "basis": "STANDALONE", "_meta": {"issues": []}}, None
        class Store:
            def value(self, e, k): return ((e.get("fields") or {}).get(k) or {}).get("value")
            def record_fetch(self, *a, **k): pass
        with mock.patch.object(p, "nse_result_listing", return_value=listing), mock.patch.object(p.XBRLParser, "fetch_parse", fp), \
                mock.patch.object(p, "fill_comparatives_from_listing", side_effect=lambda parsed, *a, **k: parsed), \
                mock.patch.object(p, "store_financial_snapshot", side_effect=lambda e, s, parsed, **k: {"validation": {"status": "VERIFIED" if parsed.get("revenue_cr") else "REJECTED", "issues": []}}), \
                mock.patch.object(p, "_has_snapshot", return_value=True):
            p.enrich_financials(ev, Store(), None)
            self.assertEqual(fetched, ["C.xml"]); self.assertEqual(ev["xbrlNoQuarter"], ["C.xml"])
            p.enrich_financials(ev, Store(), None)                                       # next run reads the standalone quarter
            self.assertEqual(fetched, ["C.xml", "S.xml"])


class PageAuditDec2Tests(unittest.TestCase):
    """2.9.94: page audit, 2 Dec 2026 (owner: "go through every thing; it should not repeat")."""

    def _doc(self, owners, total, ytd=None):
        return {"pat_cr": owners, "ytd_pat_cr": ytd, "revenue_cr": 100.0,
                "_meta": {"concepts": {"pat": "profitorlossattributabletoownersofparent", "revenue": "revenuefromoperations"},
                          "patTotalCr": total, "patTotalConcept": "profitlossforperiod",
                          "exact": {"pat_cr": owners, "ytd_pat_cr": ytd}}}

    def test_year_ago_owners_line_error_uses_that_filings_total(self):
        """CGPOWER: Sep-2025 owners' line 18.24 Cr vs its total 284.44 Cr (reported Rs 284 Cr): PAT YoY +2,159% instead of +45%."""
        cur, ly = self._doc(412.04, 409.09, 725.05), self._doc(18.24, 284.44, 44.62)
        self.assertTrue(p.owners_line_suspect(cur, ly))
        self.assertEqual(p.comparable_pat(cur, ly), 284.44)
        self.assertIsNone(p.comparable_pat(cur, ly, "ytd_pat_cr"))
        ok = self._doc(300.0, 301.0, 600.0)                       # a normal year-ago filing is read as before
        self.assertFalse(p.owners_line_suspect(cur, ok))
        self.assertEqual(p.comparable_pat(cur, ok), 300.0)
        minority = self._doc(60.0, 100.0)                          # real minority interest this year: no override
        self.assertFalse(p.owners_line_suspect(minority, ly))

    def test_closed_trade_r_counts_the_part_sold_earlier(self):
        """GROWW: 43% sold at 216.73, the rest at 225.48: +1.74R, not +2.05R from the last sale only."""
        import pead_plus as pp
        v = pp.closed_trade_view({"symbol": "GROWW", "entryPrice": 200.8, "stop": 188.75, "exitPrice": 225.48,
                                  "entryDate": "2026-10-16", "exitDate": "2026-12-01",
                                  "partialExits": [{"date": "2026-11-23", "price": 216.73, "fraction": 0.43}]})
        self.assertEqual((v["r"], v["avgExit"]), (1.74, 221.72))
        v = pp.closed_trade_view({"symbol": "X", "entryPrice": 100, "stop": 90, "exitPrice": 110, "entryDate": "2026-11-01", "exitDate": "2026-11-05"})
        self.assertEqual((v["r"], v["avgExit"]), (1.0, None))

    def test_grade_never_good_when_the_plan_rules_the_stock_out(self):
        """SANATHAN / EIMCOELECO: base broken (NO_ENTRY) but graded B "Good: wait for the trigger"."""
        import pead_plus as pp
        item = {"marketCapCr": 5000, "priceContext": {"resultDayPct": 6.0, "relativeVolume": 3.9, "distanceFrom52wHighPct": -3, "lastClose": 100},
                "plus": {"strength": "STRONG", "bucket": {"code": "CONFIRMATION"}, "price": {"stage": {"stage": 2}, "pressure": {"label": "ACCUMULATION"}},
                         "rsSector": {"rs1m": 5.6}, "favour": {"status": "IN_FAVOUR"},
                         "plan": {"signal": "NO_ENTRY", "why": "Price closed below the result-day low: the post-result base is broken."}}}
        g = pp.radar_grade(item)
        self.assertEqual(g["tier"], "D"); self.assertTrue(g["cons"][0].startswith("no entry: Price closed below"))
        item["plus"]["plan"] = {"signal": "DATA_PENDING", "why": "x"}
        self.assertIn(pp.radar_grade(item)["tier"], ("C", "D"))


class ScorecardDataMismatchTests(unittest.TestCase):
    """2.9.94: MELSTAR logged at 4.25 on 22 Oct; its stored chart starts 4 Nov at 346.50 (another price series).
    The scorecard showed +10,667R for one trade and 'All logged entries +37.21R a trade'."""

    def test_backtest_skips_a_series_that_does_not_match_the_entry(self):
        import pead_plus as pp
        dates = ["2026-11-04", "2026-11-05", "2026-11-06"]
        self.assertIsNone(pp.simulate_exit_rule(dates, [346.5, 363.8, 382.0], "2026-10-22", 4.25, 4.21))
        self.assertIsNone(pp.simulate_exit_rule(dates, [346.5, 363.8, 382.0], "2026-11-04", 4.25, 4.21))
        self.assertIsNotNone(pp.simulate_exit_rule(dates, [100.0, 101.0, 103.0], "2026-11-04", 100.5, 95.0))

    def test_trade_log_marks_a_5x_jump_and_timing_table_skips_it(self):
        import pead_plus as pp
        from datetime import date
        log = {"full": {"date": "2026-10-22", "entry": 4.25, "sl": 4.21, "signal": "ENTRY_BREAKOUT", "minSeen": 4.32}}
        log = pp.update_trade_log(log, {"signal": "WATCH"}, 421.45, date(2026, 12, 2))
        self.assertTrue(log["full"]["dataMismatch"])
        ok = pp.update_trade_log({"full": {"date": "2026-11-02", "entry": 100, "sl": 95, "signal": "ENTRY_PULLBACK", "minSeen": 100}},
                                 {"signal": "WATCH"}, 112, date(2026, 12, 2))
        self.assertNotIn("dataMismatch", ok["full"])


class GradeChaseLimitTests(unittest.TestCase):
    def test_far_above_the_trigger_is_not_good(self):
        """ARIS: trigger 152.76, live 205.30 (34% above): graded B 'Good: wait for the trigger'."""
        import pead_plus as pp
        item = {"marketCapCr": 5000, "priceContext": {"resultDayPct": 3.1, "relativeVolume": 1.4, "distanceFrom52wHighPct": 0, "lastClose": 205.3},
                "plus": {"strength": "STRONG", "bucket": {"code": "CONFIRMATION"}, "price": {"stage": {"stage": 2}, "close_in_range_pct": 90},
                         "plan": {"signal": "ENTRY_BREAKOUT", "entry": 152.76, "sl": 139.8}}}
        g = pp.radar_grade(item, last_price=205.3)
        self.assertEqual(g["tier"], "C"); self.assertIn("above the trigger", g["cons"][0])
        g2 = pp.radar_grade(item, last_price=155.0)                        # 1.5% above: unchanged by the limit
        self.assertNotIn("above the trigger", " ".join(g2["cons"]))


class YoyRereadSchedulingTests(unittest.TestCase):
    """2.9.95: the 2.9.93 YoY fixes never ran: daily EOD files keep prices current, so AARTIIND / UDS / NIVABUPA
    sat in enrichment group D and enrich_financials was never called for them."""

    def _ev(self, **kw):
        ev = {"eventId": "E|2026-09-30", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": "ABC", "symbol": "ABC"},
              "fields": {"results_released": {"value": True, "status": "OK"}, "result_date": {"value": "2026-10-30", "status": "OK"},
                         "revenue_cr": {"value": 100.0, "status": "OK"}, "pat_cr": {"value": 10.0, "status": "OK"}},
              "nseResultListing": {"rows": [
                  {"periodEnd": "2026-09-30", "fromDate": "2026-07-01", "basis": "CONSOLIDATED", "cumulative": False, "xbrlUrl": "C.xml"},
                  {"periodEnd": "2026-09-30", "fromDate": "2026-07-01", "basis": "STANDALONE", "cumulative": False, "xbrlUrl": "S.xml"},
                  {"periodEnd": "2025-09-30", "fromDate": "2025-07-01", "basis": "CONSOLIDATED", "cumulative": False, "xbrlUrl": "LY.xml"}]},
              "fetch": {"NSE_XBRL": {"lastAttempt": "2026-11-05T10:00:00Z"}},
              "financialSnapshots": {"NSE_XBRL": {"documentUrl": "C.xml", "basis": "CONSOLIDATED", "validation": {"status": "VERIFIED", "issues": []}, "values": {}}}}
        ev.update(kw)
        return ev

    def test_due_when_last_years_filing_is_listed(self):
        self.assertTrue(p._yoy_reread_due(self._ev()))

    def test_due_for_the_other_basis_after_a_half_year_only_read(self):
        ev = self._ev()
        ev["financialSnapshots"]["NSE_XBRL"]["validation"] = {"status": "REJECTED", "issues": ["NO_QUARTER_CONTEXT_FOR_PERIOD"]}
        self.assertTrue(p._yoy_reread_due(ev))
        ev["xbrlNoQuarter"] = ["S.xml"]                                     # both bases tried: nothing new to read
        self.assertFalse(p._yoy_reread_due(ev))

    def test_not_due_after_three_tries_or_when_yoy_is_there(self):
        self.assertFalse(p._yoy_reread_due(self._ev(yoyRereads=3)))
        ev = self._ev(); ev["fields"]["revenue_yoy_pct"] = {"value": 12.0, "status": "OK"}; ev["fields"]["pat_yoy_pct"] = {"value": 9.0, "status": "OK"}
        self.assertFalse(p._yoy_reread_due(ev))


class XbrlHostVariantTests(unittest.TestCase):
    """2.9.96: NSE lists XBRL files under nsearchives.nseindia.in while the stored filing / snapshot
    carries nsearchives.nseindia.com. After a half-year-only consolidated read (PATANJALI, DEEPAKFERT,
    TVSHLTD, J&KBANK) the 'other-basis' pick took the same consolidated file under the other host
    and spent a daily re-read on it; the standalone quarterly filing was never read."""

    COM = "https://nsearchives.nseindia.com/corporate/xbrl/INTEGRATED_FILING_INDAS_1758229_14112026020925_WEB.xml"
    IN_C = "https://nsearchives.nseindia.in/corporate/xbrl/INTEGRATED_FILING_INDAS_1758229_14112026020925_WEB.xml"
    IN_S = "https://nsearchives.nseindia.in/corporate/xbrl/INTEGRATED_FILING_INDAS_1758226_14112026020725_WEB.xml"

    def _rows(self):
        return [{"periodEnd": "2026-09-30", "fromDate": "2026-07-01", "basis": "CONSOLIDATED", "cumulative": False, "xbrlUrl": self.IN_C},
                {"periodEnd": "2026-09-30", "fromDate": "2026-07-01", "basis": "STANDALONE", "cumulative": False, "xbrlUrl": self.IN_S}]

    def test_other_basis_pick_skips_the_same_file_on_another_host(self):
        from datetime import date as _d
        alt = p.other_quarterly_filing(self._rows(), _d(2026, 9, 30), {self.COM})
        self.assertEqual(alt["xbrlUrl"], self.IN_S)

    def test_reread_not_due_when_only_host_variants_are_left(self):
        ev = {"eventId": "E|2026-09-30", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": "ABC"},
              "fields": {"results_released": {"value": True, "status": "OK"}},
              "nseResultListing": {"rows": self._rows()[:1]},
              "fetch": {"NSE_XBRL": {"lastAttempt": "2026-11-05T10:00:00Z"}},
              "financialSnapshots": {"NSE_XBRL": {"documentUrl": self.COM, "basis": "CONSOLIDATED",
                                                  "validation": {"status": "REJECTED", "issues": ["NO_QUARTER_CONTEXT_FOR_PERIOD"]}, "values": {}}}}
        self.assertFalse(p._yoy_reread_due(ev))
        ev["nseResultListing"]["rows"] = self._rows()
        self.assertTrue(p._yoy_reread_due(ev))


class AfterCloseUpdateTests(unittest.TestCase):
    """2.9.96 (owner, 2 Dec: "Radar won't update after market hours till 8-9 pm; Darvas is confusing; the
    4 stocks you told me are not on the page")."""
    state = {"ema10": 100.0, "ema20": 97.0, "sum49": 49 * 95.0, "sma200": 80.0, "hi250": 105.0, "hitWindow": True}

    def test_next_session_zone_passes_the_rule_at_both_ends(self):
        import pead_plus as pp
        z = pp.darvas_next_zone(self.state, True)
        self.assertTrue(z["ok"]); self.assertLess(z["low"], z["high"])
        for px in (z["low"], z["high"]):
            e10 = 100 + 2 / 11 * (px - 100)
            self.assertTrue(pp.darvas_live_setup(self.state, px, px, min(px, e10), px, True)["ok"], px)
        self.assertLessEqual(z["riskPct"], 5.0)
        self.assertGreaterEqual(z["touch"], z["low"])

    def test_next_session_zone_says_why_not(self):
        import pead_plus as pp
        z = pp.darvas_next_zone(dict(self.state, ema20=90.0), True)          # 20 EMA 10% under: risk over 5% anywhere
        self.assertFalse(z["ok"]); self.assertTrue(any("risk" in w for w in z["why"]))
        self.assertIn("NIFTY 500 below its 50 EMA", pp.darvas_next_zone(self.state, False)["why"])

    def test_eod_rows_from_upstox_quotes(self):
        import live_prices as lp
        rows = lp.eod_rows({"AAA": {"open": 10, "high": 11, "low": 9.5, "price": 10.8, "volume": 1000},
                            "BAD": {"open": 10, "high": 9, "low": 9.5, "price": 10.8, "volume": 1},
                            "NIL": {"open": None, "high": 11, "low": 9, "price": 10}}, {"AAA": {"prevClose": 9.9}})
        self.assertEqual(rows, {"AAA": [10, 11, 9.5, 10.8, 9.9, 1000]})

    def test_provisional_file_is_kept_then_replaced_by_the_exchange_file(self):
        import tempfile, pathlib, json
        from datetime import datetime
        from unittest import mock
        tmp = pathlib.Path(tempfile.mkdtemp())
        day = "2026-12-02"
        (tmp / f"{day}.json").write_text(json.dumps({"date": day, "nse": {"AAA": [1, 2, 1, 2, 1, 5]}, "bse": {}, "bseTries": 0, "provisional": "UPSTOX"}))
        now = datetime(2026, 12, 2, 16, 0, tzinfo=p.IST)
        with mock.patch.object(p, "EOD_DIR", tmp), mock.patch.object(p, "load_holidays", return_value=set()), \
                mock.patch.object(p, "load_special_sessions", return_value=set()), mock.patch.object(p, "_eod_get", side_effect=Exception("offline")):
            p.refresh_eod(now)                                                       # before 18:00: kept, not deleted
            self.assertTrue((tmp / f"{day}.json").exists())
            p._EOD_CACHE.clear()
            days = p.load_eod(tmp)
            self.assertTrue(days[-1]["provisional"]); self.assertEqual(p.eod_signature(days), day + "p")
        bhav = "SYMBOL,SERIES,PREV_CLOSE,OPEN_PRICE,HIGH_PRICE,LOW_PRICE,CLOSE_PRICE,TTL_TRD_QNTY,DELIV_PER\n" + "\n".join(
            f"S{i},EQ,10,10,11,9,10.5,100,50" for i in range(1200))
        with mock.patch.object(p, "EOD_DIR", tmp), mock.patch.object(p, "load_holidays", return_value=set()), \
                mock.patch.object(p, "load_special_sessions", return_value=set()), \
                mock.patch.object(p, "_eod_get", side_effect=lambda u: bhav if "nsearchives" in u else ""), \
                mock.patch.object(p, "EOD_SESSIONS", 1), mock.patch.object(p.time, "sleep"):
            p.refresh_eod(datetime(2026, 12, 2, 19, 0, tzinfo=p.IST))
        stored = json.loads((tmp / f"{day}.json").read_text())
        self.assertNotIn("provisional", stored); self.assertEqual(len(stored["nse"]), 1200)
        p._EOD_CACHE.clear()
        self.assertEqual(p.eod_signature(p.load_eod(tmp)), day)

    def test_close_snapshot_keeps_the_darvas_results(self):
        import live_prices as lp
        from datetime import datetime
        snap = lp.snapshot({"AAA": "INE1"}, {"AAA": {"price": 10, "prevClose": 9, "volume": 1}}, datetime(2026, 12, 2, 15, 31, tzinfo=lp.IST),
                           {"close"}, {"ETERNAL": {"stop": 359.5, "price": 371.7, "halfTarget": 396.1}}, [{"symbol": "ETERNAL", "low": 370, "high": 378}])
        self.assertIn("ETERNAL", snap["darvasSetups"]["setups"]); self.assertEqual(snap["darvasList"]["rows"][0]["symbol"], "ETERNAL")


class LiveJobOpenTests(unittest.TestCase):
    def test_early_job_waits_for_the_open(self):
        """3 Dec: a live job started 9:02 stopped ("market closed"); nothing ran from 9:15 to 9:25."""
        import live_prices as lp
        from datetime import datetime
        from unittest import mock
        with mock.patch.object(lp.p, "is_trading_day", return_value=True):
            self.assertAlmostEqual(lp.seconds_to_open(datetime(2026, 12, 3, 9, 2, 0, tzinfo=lp.IST)), 13 * 60 + 5)
            self.assertAlmostEqual(lp.seconds_to_open(datetime(2026, 12, 3, 8, 36, tzinfo=lp.IST)), 39 * 60 + 5)   # 2.9.101
            self.assertIsNone(lp.seconds_to_open(datetime(2026, 12, 3, 7, 55, tzinfo=lp.IST)))     # before 8:00: stop as before
            self.assertIsNone(lp.seconds_to_open(datetime(2026, 12, 3, 9, 15, tzinfo=lp.IST)))     # open: no wait
        with mock.patch.object(lp.p, "is_trading_day", return_value=False):
            self.assertIsNone(lp.seconds_to_open(datetime(2026, 12, 5, 9, 2, tzinfo=lp.IST)))      # holiday


class IntradayOrbTests(unittest.TestCase):
    """2.9.98 (owner, 3 Dec: "Can we add this to our webpage?"): the intraday stocks-in-play breakout."""

    @staticmethod
    def flat(px, n=75):
        return {i: [px, px, px, px, 1000.0] for i in range(n)}

    def test_choose_ranks_by_share_of_a_normal_day(self):
        import intraday_orb as io_
        first = {"AAA": [100, 103, 99, 102, 500.0], "BBB": [50, 51, 47, 48, 900.0], "CCC": [10, 10.5, 9.5, 10, 50.0],
                 "DDD": [20, 21, 19, 20.5, 10.0]}
        avg = {"AAA": 1000.0, "BBB": 1000.0, "CCC": 100.0, "DDD": 1000.0}
        picks = io_.choose(first, avg, {"AAA": "K1"})
        self.assertEqual([p["symbol"] for p in picks], ["BBB", "AAA", "CCC"])        # 90%, 50%, 50% (name order on a tie)
        b, a, c = picks
        self.assertEqual((b["side"], b["level"], b["stop"]), ("SELL", 47, 51))           # red: short below the low
        self.assertEqual((a["side"], a["level"], a["stop"], a["key"]), ("BUY", 103, 99, "K1"))
        self.assertIsNone(c["side"])                                                     # no body: no trade
        self.assertAlmostEqual(a["riskPct"], 3.88, places=2)

    def test_long_fills_at_the_level_then_closes_at_315(self):
        import intraday_orb as io_
        pick = {"side": "BUY", "level": 103.0, "stop": 99.0}
        c = self.flat(102.0)
        c[3] = [102.0, 104.0, 101.5, 103.8, 1.0]                     # breaks 103 at 9:30
        for i in range(4, 75):
            c[i] = [105.0, 105.5, 104.5, 105.0, 1.0]
        st = io_.track(pick, c, 75)
        self.assertEqual((st["state"], st["entry"], st["entryAt"], st["exit"], st["exitAt"]), ("CLOSED", 103.0, "9:30", 105.0, "15:15"))
        self.assertAlmostEqual(st["r"], 0.5, places=2)
        mid = io_.track(pick, {i: v for i, v in c.items() if i <= 20}, 20)
        self.assertEqual(mid["state"], "OPEN"); self.assertEqual(mid["last"], 105.0)

    def test_stop_after_entry_and_gap_through_the_stop(self):
        import intraday_orb as io_
        pick = {"side": "BUY", "level": 103.0, "stop": 99.0}
        c = self.flat(102.0, 30)
        c[2] = [102.0, 103.5, 101.8, 103.2, 1.0]
        c[5] = [98.0, 98.5, 97.0, 97.5, 1.0]                         # opens under the stop: filled at the open
        st = io_.track(pick, c, 30)
        self.assertEqual((st["state"], st["exit"], st["exitAt"]), ("STOPPED", 98.0, "9:40"))      # the 9:40-9:45 candle
        self.assertLess(st["r"], -1.0)

    def test_entry_candle_path(self):
        import intraday_orb as io_
        pick = {"side": "BUY", "level": 103.0, "stop": 99.0}
        green = self.flat(102.0, 30); green[1] = [102.0, 103.5, 98.5, 103.2, 1.0]   # low came before the break
        self.assertEqual(io_.track(pick, green, 30)["state"], "OPEN")
        red = self.flat(100.0, 30); red[1] = [102.0, 103.5, 98.5, 100.0, 1.0]       # high first, then the low: stopped
        self.assertEqual(io_.track(pick, red, 30)["state"], "STOPPED")

    def test_short_and_the_1015_cancel(self):
        import intraday_orb as io_
        pick = {"side": "SELL", "level": 47.0, "stop": 51.0}
        c = self.flat(48.0, 40)
        self.assertEqual(io_.track(pick, {i: c[i] for i in range(8)}, 8)["state"], "WAITING")
        self.assertEqual(io_.track(pick, c, 40)["state"], "NOT_TRIGGERED")
        c[13] = [47.5, 47.6, 46.0, 46.2, 1.0]                        # breaks after 10:15: too late
        self.assertEqual(io_.track(pick, c, 40)["state"], "NOT_TRIGGERED")
        c[6] = [47.5, 47.6, 46.5, 46.8, 1.0]                         # 9:45 break: short at 47
        st = io_.track(pick, c, 40)
        self.assertEqual((st["state"], st["entry"], st["entryAt"]), ("OPEN", 47.0, "9:45"))
        self.assertAlmostEqual(st["pnlPct"], -2.13, places=2)                         # back at 48: a short loses
        self.assertEqual(st["last"], 48.0)
        self.assertEqual(io_.track({"side": None}, c, 40)["state"], "SKIP")

    def test_parse_candles_and_clock(self):
        import intraday_orb as io_
        payload = {"data": {"candles": [["2026-12-03T09:20:00+05:30", 10, 11, 9.5, 10.5, 100, 0],
                                         ["2026-12-03T09:15:00+05:30", 10, 10.2, 9.8, 10, 300, 0],
                                         ["2026-12-02T15:25:00+05:30", 9, 9, 9, 9, 1, 0],
                                         ["2026-12-03T09:25:00+05:30", 10, 9, 9.5, 10, 1, 0]]}}   # high under the open: dropped
        c = io_.parse_candles(payload)
        self.assertEqual(sorted(c), [0, 1]); self.assertEqual(c[0][4], 300.0)
        self.assertEqual(io_.clock(0), "9:15"); self.assertEqual(io_.clock(71, end=True), "15:15")
        from datetime import datetime
        self.assertEqual(io_.done_bars(datetime(2026, 12, 3, 9, 20, 10)), 0)
        self.assertEqual(io_.done_bars(datetime(2026, 12, 3, 9, 20, 40)), 1)
        self.assertGreater(io_.done_bars(datetime(2026, 12, 3, 15, 16)), io_.EXIT_BAR)

    def test_average_volume_uses_past_sessions_only(self):
        import intraday_orb as io_, tempfile, json
        from datetime import date
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            for i in range(1, 23):
                d = f"2026-11-{i:02d}"
                Path(td, d + ".json").write_text(json.dumps({"date": d, "nse": {"AAA": [1, 1, 1, 1, 1, 100.0 * i], "NEW": [1, 1, 1, 1, 1, 5.0] if i > 20 else None}}))
            Path(td, "2026-12-03.json").write_text(json.dumps({"nse": {"AAA": [1, 1, 1, 1, 1, 10 ** 9]}}))   # today: ignored
            av = io_.avg_volumes(Path(td), date(2026, 12, 3))
        self.assertAlmostEqual(av["AAA"], sum(100.0 * i for i in range(3, 23)) / 20)
        self.assertNotIn("NEW", av)                                                     # 2 sessions only

    def test_log_once_when_final(self):
        import intraday_orb as io_, tempfile
        from pathlib import Path
        st = {"date": "2026-12-03", "picks": [
            {"symbol": "AAA", "side": "BUY", "level": 103, "stop": 99, "riskPct": 3.9, "share": 0.5, "status": {"state": "OPEN"}},
            {"symbol": "BBB", "side": None, "status": {"state": "SKIP"}}]}
        with tempfile.TemporaryDirectory() as td:
            path = Path(td, "log.json")
            self.assertFalse(io_.append_day(st, path))                                  # still open
            st["picks"][0]["status"] = {"state": "CLOSED", "entry": 103, "exit": 105, "pnlPct": 1.94, "r": 0.5}
            self.assertTrue(io_.append_day(st, path))
            self.assertFalse(io_.append_day(st, path))                                  # once a day
            sm = io_.summary(io_.load_log(path))
        self.assertEqual((sm["trades"], sm["wins"], sm["totalR"], sm["days"], sm["since"]), (1, 1, 0.5, 1, "2026-12-03"))
        self.assertEqual(len(sm["rows"]), 2)

    def test_live_job_picks_at_920_and_alerts_once(self):
        import live_prices as lp
        from datetime import datetime
        from unittest import mock
        first = {"AAA": [100, 103, 99, 102, 500.0], "BBB": [50, 51, 47, 48, 900.0], "CCC": [10, 10.6, 9.5, 10.4, 60.0]}
        avg = {"AAA": 1000.0, "BBB": 1000.0, "CCC": 100.0}
        lp._INTRA.clear()
        with mock.patch.object(lp.p, "is_trading_day", return_value=True):
            self.assertAlmostEqual(lp.intraday_due(datetime(2026, 12, 3, 9, 18, 40, tzinfo=lp.IST)), 90)
            self.assertEqual(lp.intraday_due(datetime(2026, 12, 3, 9, 25, tzinfo=lp.IST)), 60.0)      # missed: retry
            self.assertIsNone(lp.intraday_due(datetime(2026, 12, 3, 11, 0, tzinfo=lp.IST)))
        with mock.patch.object(lp.p, "upstox_instrument_keys", return_value={"fno": {"AAA": "KA", "BBB": "KB", "CCC": "KC"}}), \
                mock.patch.object(lp.io_, "first_candles", return_value=first), \
                mock.patch.object(lp.io_, "avg_volumes", return_value=avg), \
                mock.patch.object(lp.io_, "fetch_candles", return_value=self.flat(50.0, 2)):
            self.assertEqual(lp.intraday_step(datetime(2026, 12, 3, 9, 19, 50, tzinfo=lp.IST), "tok"), [])   # candle not done
            with mock.patch.object(lp.io_, "ALERTS", True):                              # 2.9.100: alerts off by default
                out = lp.intraday_step(datetime(2026, 12, 3, 9, 20, 15, tzinfo=lp.IST), "tok")
            self.assertEqual(len(out), 1); self.assertEqual(out[0][0], "intraday:picks")
            self.assertIn("BBB: SELL below ₹47.00, stop ₹51.00", out[0][2])
            self.assertEqual([p["symbol"] for p in lp._INTRA["picks"]], ["BBB", "CCC", "AAA"])   # 90%, 60%, 50%
            self.assertEqual(lp.intraday_step(datetime(2026, 12, 3, 9, 25, 10, tzinfo=lp.IST), "tok"), [])   # no repeat
            with mock.patch.object(lp.p, "is_trading_day", return_value=True):
                self.assertIsNone(lp.intraday_due(datetime(2026, 12, 3, 9, 25, tzinfo=lp.IST)))         # picked
            snap = lp.snapshot({}, {}, datetime(2026, 12, 3, 9, 25, tzinfo=lp.IST))
            self.assertEqual(snap["intraday"]["date"], "2026-12-03")
        lp._INTRA.clear()
        with mock.patch.object(lp.p, "upstox_instrument_keys", return_value={"fno": {"AAA": "KA", "BBB": "KB", "CCC": "KC"}}), \
                mock.patch.object(lp.io_, "first_candles", return_value={"AAA": first["AAA"]}):
            self.assertEqual(lp.intraday_step(datetime(2026, 12, 3, 9, 20, 15, tzinfo=lp.IST), "tok"), [])    # 1 of 3: retry
            self.assertIn("retrying", lp._INTRA["error"])
        lp._INTRA.clear()

    def test_page_has_the_intraday_tab(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        js, html = (root / "intelligence.js").read_text(encoding="utf-8"), (root / "index.html").read_text(encoding="utf-8")
        self.assertIn("['intraday', 'Intraday']", js)                    # 2.9.114: a Records sub-tab
        self.assertIn("intraday: viewIntraday", js)
        self.assertIn("function viewIntraday()", js)


class IntradaySectorTests(unittest.TestCase):
    """2.9.99 (owner, 3 Dec: "does the sector play a role?"): half size when the sector moves against at 9:20."""

    def test_sector_view(self):
        import intraday_orb as io_
        first = {"AAA": [100, 103, 99, 102, 500.0], "P1": [10, 10.2, 9.9, 10.10, 1.0], "P2": [20, 20.4, 19.8, 20.20, 1.0],
                 "Q1": [50, 50, 49, 49.0, 1.0]}
        prev = {"AAA": 100.0, "P1": 10.0, "P2": 20.0, "Q1": 50.0}
        sectors = {"AAA": "Autos", "P1": "Autos", "P2": "Autos", "Q1": "Banks"}
        v = io_.sector_view("AAA", "BUY", first, prev, sectors)                          # peers +1%: same way
        self.assertEqual((v["sectorWay"], v["size"], v["sectorPeers"], v["sectorMovePct"]), ("SAME", "FULL", 2, 1.0))
        self.assertEqual(io_.sector_view("AAA", "SELL", first, prev, sectors)["size"], "HALF")   # short into a rising sector
        flat = dict(first, P1=[10, 10.1, 9.9, 10.01, 1.0], P2=[20, 20.1, 19.9, 19.99, 1.0])
        self.assertEqual(io_.sector_view("AAA", "SELL", flat, prev, sectors)["sectorWay"], "FLAT")   # within 0.15%
        lone = io_.sector_view("Q1", "SELL", first, prev, sectors)
        self.assertEqual((lone["sectorWay"], lone["size"]), (None, "FULL"))              # no peer: full size
        picks = io_.choose(first, {"AAA": 1000.0, "P1": 0.5, "P2": 10.0, "Q1": 1000.0}, prev=prev, sectors=sectors, top=1)   # P1: 2x a day
        self.assertEqual(picks[0]["symbol"], "P1"); self.assertIn("sectorWay", picks[0])

    def test_alert_and_record_use_the_size(self):
        import intraday_orb as io_, tempfile
        from pathlib import Path
        pk = {"symbol": "CROMPTON", "side": "SELL", "level": 194.09, "stop": 205.99, "riskPct": 6.13, "share": 0.79,
              "sector": "Consumer Durables", "sectorMovePct": 1.08, "sectorWay": "AGAINST", "size": "HALF"}
        self.assertIn("AGAINST, HALF size", io_.alert([pk])[2])
        st = {"date": "2026-12-04", "picks": [dict(pk, status={"state": "CLOSED", "entry": 194.09, "exit": 190.0, "pnlPct": 2.1, "r": 0.4}),
                                              {"symbol": "B", "side": "BUY", "level": 10, "stop": 9, "size": "FULL",
                                               "status": {"state": "STOPPED", "entry": 10, "exit": 9, "pnlPct": -10, "r": -1.0}}]}
        with tempfile.TemporaryDirectory() as td:
            path = Path(td, "log.json")
            self.assertTrue(io_.append_day(st, path))
            sm = io_.summary(io_.load_log(path))
        self.assertAlmostEqual(sm["totalR"], 0.5 * 0.4 - 1.0)                            # the half-size trade counts half
        self.assertEqual(next(r for r in sm["rows"] if r["symbol"] == "CROMPTON")["size"], "HALF")

    def test_prev_closes_from_the_last_file_before_today(self):
        import intraday_orb as io_, tempfile, json
        from datetime import date
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            Path(td, "2026-12-01.json").write_text(json.dumps({"nse": {"AAA": [1, 1, 1, 90, 1, 1]}}))
            Path(td, "2026-12-02.json").write_text(json.dumps({"nse": {"AAA": [1, 1, 1, 95, 1, 1]}}))
            Path(td, "2026-12-03.json").write_text(json.dumps({"nse": {"AAA": [1, 1, 1, 99, 1, 1]}}))   # today: not used
            self.assertEqual(io_.prev_closes(Path(td), date(2026, 12, 3)), {"AAA": 95.0})


class IntradayAlertsOffTests(unittest.TestCase):
    """2.9.100 (owner, 3 Dec: "No need for intraday signals for now"): picks and paper tracking, no phone alert."""

    def test_no_alert_but_picks_still_made(self):
        import live_prices as lp
        from datetime import datetime
        from unittest import mock
        self.assertFalse(lp.io_.ALERTS)
        first = {"AAA": [100, 103, 99, 102, 500.0], "BBB": [50, 51, 47, 48, 900.0], "CCC": [10, 10.6, 9.5, 10.4, 60.0]}
        lp._INTRA.clear()
        with mock.patch.object(lp.p, "upstox_instrument_keys", return_value={"fno": {"AAA": "KA", "BBB": "KB", "CCC": "KC"}}), \
                mock.patch.object(lp.io_, "first_candles", return_value=first), \
                mock.patch.object(lp.io_, "avg_volumes", return_value={"AAA": 1000.0, "BBB": 1000.0, "CCC": 100.0}), \
                mock.patch.object(lp.io_, "fetch_candles", return_value={0: [50, 51, 47, 48, 900.0]}):
            self.assertEqual(lp.intraday_step(datetime(2026, 12, 4, 9, 20, 15, tzinfo=lp.IST), "tok"), [])
            self.assertEqual(len(lp._INTRA["picks"]), 3)
        lp._INTRA.clear()


class LiveJobMorningStartTests(unittest.TestCase):
    """2.9.101 (4 Dec): the live job started at 9:25 two days running; the scan now starts it when it begins."""

    def test_scan_starts_the_live_job_early_and_live_has_two_schedules(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        scan = (root / ".github/workflows/scan.yml").read_text(encoding="utf-8")
        live = (root / ".github/workflows/live.yml").read_text(encoding="utf-8")
        start = scan.index("Start the live price job (market days)")
        self.assertLess(start, scan.index("Run persistent event engine"))         # before the long engine run
        self.assertIn('-ge 480', scan[start:start + 1500])                          # from 8:00 IST
        self.assertIn('cron: "20 3 * * 1-5"', live)
        self.assertIn('cron: "43 3 * * 1-5"', live)


class IndexArchiveFallbackTests(unittest.TestCase):
    """2.9.101 (4 Dec): NSE's website answered 403 from 3 Dec 16:50; NIFTY 500 closes now also come from the archive."""

    SAMPLE = ('Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%)\n'
              'Nifty 50,03-12-2026,25700.10,25750.00,25480.20,25522.25,-150.0,-0.58\n'
              '"Nifty 500","03-12-2026","24100.00","24150.50","23890.10","23912.45","-141.85","-0.59"\n')

    def test_parse(self):
        import pead_v2 as p
        self.assertEqual(p.parse_index_close(self.SAMPLE), 23912.45)
        self.assertEqual(p.parse_index_close(self.SAMPLE, "Nifty 50"), 25522.25)
        self.assertIsNone(p.parse_index_close("garbage"))
        self.assertIsNone(p.parse_index_close(self.SAMPLE, "Nifty Bank"))

    def test_fill_adds_missing_sessions_in_order(self):
        import pead_v2 as p
        from datetime import datetime, date, timedelta
        from unittest import mock
        start = date(2026, 9, 1)
        dates = [(start + timedelta(days=i)).isoformat() for i in range(93)]          # to 2 Dec
        self.assertEqual(dates[-1], "2026-12-02")
        cache = {"index": "NIFTY 500", "dates": dates, "closes": [24000.0] * 93}
        got = []
        def fake_get(url):
            got.append(url)
            return self.SAMPLE
        with mock.patch.object(p, "_eod_get", side_effect=fake_get), mock.patch.object(p, "json_dump_atomic"), \
                mock.patch.object(p, "is_trading_day", side_effect=lambda d: d.weekday() < 5):
            early = p.fill_index_from_archive(dict(cache), now=datetime(2026, 12, 3, 16, 0, tzinfo=p.IST))
            self.assertEqual(early["dates"][-1], "2026-12-02")                           # today's file is not out yet
            self.assertEqual(got, [])
            late = p.fill_index_from_archive(dict(cache), now=datetime(2026, 12, 4, 9, 30, tzinfo=p.IST))
        self.assertEqual(late["dates"][-1], "2026-12-03")                               # yesterday added, today not yet
        self.assertEqual(late["closes"][-1], 23912.45)
        self.assertEqual(late["archiveFilled"], ["2026-12-03"])
        self.assertEqual(got, ["https://nsearchives.nseindia.com/content/indices/ind_close_all_03122026.csv"])
        with mock.patch.object(p, "_eod_get", side_effect=RuntimeError("404")), mock.patch.object(p, "json_dump_atomic"), \
                mock.patch.object(p, "is_trading_day", side_effect=lambda d: d.weekday() < 5):
            same = p.fill_index_from_archive(dict(cache), now=datetime(2026, 12, 4, 19, 0, tzinfo=p.IST))
        self.assertEqual(same["dates"][-1], "2026-12-02")                                # failures keep the cache


class IndustryMoversTests(unittest.TestCase):
    """2.9.102 (owner, 4 Dec): industries by their stocks' median 1-week move, with leaders (display only)."""

    def test_rank_and_leaders(self):
        import pead_plus as pp
        from datetime import date, timedelta
        syms = {"D1": ("Aerospace & Defense", 1.20), "D2": ("Aerospace & Defense", 1.10), "D3": ("Aerospace & Defense", 1.05),
                "B1": ("Banks", 0.97), "B2": ("Banks", 0.99), "B3": ("Banks", 1.00), "X1": ("Tiny", 1.5), "X2": ("Tiny", 1.5),
                "IL": ("Aerospace & Defense", 2.0)}
        items = [{"symbol": s, "industry": ind, "sector": "Capital Goods" if ind != "Banks" else "Financial Services",
                  "marketCapCr": 5000, "plus": {"liquidity": {"pass": s != "IL"}}} for s, (ind, _) in syms.items()]
        start = date(2026, 11, 1)
        days = []
        for i in range(25):
            nse = {}
            for s, (_, end) in syms.items():
                c = 100.0 if i < 19 else 100.0 * (1 + (end - 1) * (i - 18) / 6)       # moves in the last 6 sessions
                nse[s] = [c, c, c, c, c, 1000]
            days.append({"date": start + timedelta(days=i), "nse": nse})
        m = pp.industry_movers(items, days)
        self.assertEqual(m["industries"], 2)                                            # Tiny has 2 stocks; IL is illiquid
        top = m["top"][0]
        self.assertEqual((top["industry"], top["stocks"], top["up"]), ("Aerospace & Defense", 3, 3))
        self.assertEqual([x["symbol"] for x in top["leaders"]], ["D1", "D2", "D3"])
        self.assertGreater(top["w1"], 0); self.assertLess(m["top"][-1]["w1"], 0)
        self.assertIsNone(pp.industry_movers(items, days[:10]))                         # not enough history
        self.assertIn("industryMovers", open(__import__("pathlib").Path(pp.__file__).with_name("pead_v2.py")).read())


class FamousTraderAdditionsTests(unittest.TestCase):
    """2.9.103 (owner, 4 Dec): RS half size, Edge out of 5 (trend template, growth vs last quarter), gap-up paper test."""

    def test_trend_template(self):
        import pead_plus as pp
        self.assertTrue(pp.trend_template({"stage": 2}, 100, 120, 70))                 # 43% over the low, 17% under the high
        self.assertFalse(pp.trend_template({"stage": 2}, 100, 140, 70))                # 29% under the high
        self.assertFalse(pp.trend_template({"stage": 2}, 100, 110, 80))                # only 25% over the low
        self.assertFalse(pp.trend_template({"stage": None}, 100, 110, 50))             # not Stage 2
        self.assertIsNone(pp.trend_template(None, 100, 110, 50))

    def test_edge_five_checks_and_the_logged_three(self):
        import pead_plus as pp
        e = pp.edge_score(10, 5, 2.0, 100, 95, stage2=True, rev_qoq=3.0, pat_qoq=5.0)
        self.assertEqual((e["score"], e["known"], e["of"]), (5, 5, 6))                  # 2.9.105: out of 6, 52w high unknown
        e = pp.edge_score(10, 5, 2.0, 100, 95, stage2=False, rev_qoq=3.0, pat_qoq=-1.0)
        self.assertEqual((e["score"], e["known"]), (3, 5))
        old = pp.edge_score(10, 5, 2.0, 100, 95)                                       # how logged entries are stamped
        self.assertEqual((old["score"], old["known"], old["of"]), (3, 3, 6))

    def test_rs_size_halves_under_50_only(self):
        import pead_plus as pp
        items = [{"symbol": "A", "plus": {"rsRating": 42, "plan": {"entry": 100, "sl": 95, "sizeFraction": 1.0},
                                          "tradeLog": {"full": {"date": "2026-12-04", "entry": 100}}}},
                 {"symbol": "B", "plus": {"rsRating": 50, "plan": {"entry": 100, "sl": 95, "sizeFraction": 1.0}}},
                 {"symbol": "C", "plus": {"rsRating": 30, "plan": {"entry": 100, "sl": 95, "sizeFraction": 1 / 3}}},
                 {"symbol": "D", "plus": {"rsRating": None, "plan": {"entry": 100, "sl": 95, "sizeFraction": 1.0}}},
                 {"symbol": "E", "plus": {"rsRating": 20, "plan": {"signal": "NO_ENTRY"}}}]
        self.assertEqual(pp.rs_size(items, "2026-12-04"), 2)
        self.assertEqual(pp.rs_size(items, "2026-12-04"), 0)                          # once
        p = {i["symbol"]: i["plus"]["plan"] for i in items}
        self.assertEqual((p["A"]["sizeFraction"], p["A"]["rsHalf"]), (0.5, True))
        self.assertEqual((p["B"]["sizeFraction"], p["B"]["rsHalf"]), (1.0, False))
        self.assertAlmostEqual(p["C"]["sizeFraction"], 0.17, places=2)                 # starter 1/3, halved
        self.assertFalse(p["D"]["rsHalf"])                                              # no rating: full size
        self.assertNotIn("rsHalf", p["E"])
        self.assertEqual(items[0]["plus"]["tradeLog"]["full"]["rs"], 42)

    def test_gap_up_paper_record(self):
        import pead_plus as pp
        from datetime import date, timedelta
        def stock(sym, gap, rvol, cir, o, c, low, closes):
            return {"symbol": sym, "reactionSession": "2026-11-02", "marketCapCr": 5000, "resultDayLow": low,
                    "priceContext": {"relativeVolume": rvol},
                    "plus": {"strength": "STRONG", "rsRating": 80, "liquidity": {"pass": True},
                             "price": {"gap_pct": gap, "close_in_range_pct": cir, "reaction_open": o, "reaction_close": c},
                             "chart": {"from": "2026-11-02", "days": list(range(len(closes))), "close": closes}}}
        win = stock("WIN", 8.0, 5.0, 80, 104, 108, 103, [108, 110, 115, 121, 125, 130, 128, 126, 115])
        lose = stock("LOSE", 6.0, 4.0, 70, 104, 106, 102, [106, 104, 100, 98])
        skip = [stock("SMALLGAP", 3.0, 5.0, 80, 104, 108, 103, [108]), stock("LOWVOL", 8.0, 2.0, 80, 104, 108, 103, [108]),
                stock("LOWHALF", 8.0, 5.0, 30, 104, 108, 103, [108]), stock("WIDE", 8.0, 5.0, 80, 104, 108, 90, [108])]
        log = {}
        changed, view = pp.ep_refresh(log, [win, lose] + skip, "2026-12-04")
        self.assertTrue(changed)
        rows = {r["symbol"]: r for r in view["rows"]}
        self.assertEqual(sorted(rows), ["LOSE", "WIN"])
        self.assertTrue(rows["WIN"]["replayed"])                                        # found after the day
        self.assertAlmostEqual(rows["WIN"]["stop"], 101.97, places=2)
        self.assertTrue(rows["LOSE"]["closed"]); self.assertLess(rows["LOSE"]["r"], -1)
        # 2.9.105: WIN closed at 130 (+3.6R) so the trail widened to the 20 / 50 EMA: the drop to 115 sells half
        # (below the 20 EMA) and the rest stays open above the 50 EMA (before 2.9.105 it was all out under the 20 EMA)
        self.assertFalse(rows["WIN"].get("closed")); self.assertGreater(rows["WIN"]["r"], 1)
        self.assertEqual(view["summary"]["trades"], 2)
        again, _ = pp.ep_refresh(log, [win, lose], "2026-12-05")
        self.assertFalse(again)                                                         # closed rows are frozen

    def test_entry_alert_says_half_size_and_edge_out_of_5(self):
        import live_prices as lp
        page = {"positions": [], "items": [{"symbol": "AAA", "plus": {"liquidity": {"pass": True}, "grade": {"tier": "A", "score": 80},
                "plan": {"signal": "ENTRY_EARLY", "entry": 100.0, "sl": 95.0, "rsHalf": True, "rsRating": 42},
                "edge": {"score": 4, "known": 5, "of": 5, "checks": [{"key": "rs", "ok": True}, {"key": "vol", "ok": True},
                         {"key": "risk", "ok": True}, {"key": "stage2", "ok": True}, {"key": "accel", "ok": False}]}, "price": {}}}]}
        out = lp.alerts_for(page, {"AAA": {"price": 101.0}})
        self.assertEqual(out[0][0], "AAA:entry")
        self.assertIn("edge 4/5", out[0][1])
        self.assertIn("Stage 2 trend", out[0][2]); self.assertIn("HALF SIZE: RS 42", out[0][2])


class ProvisionalCloseReplacedTests(unittest.TestCase):
    """2.9.104 (evening check, 4 Dec 2026): THELEELA's price analytics were
    rebuilt by a price fetch at 15:48 IST, when today's end-of-day file was the
    provisional Upstox one (close = last trade 694.00). The exchange file came
    at 18:14 (close 690.60) but replay_eod skipped the stock: its history
    already reached 4 Dec and the fetch had rebuilt plus without the eodProv
    stamp. My trades judged the evening on 694.00 (357 stocks the same). A
    history that covers day D but was built before 18:00 IST on D is now
    rebuilt once the exchange's file for D is in."""

    def _run(self, events, provisional=False):
        from datetime import date as _d
        store = mock.Mock()
        store.all.return_value = events
        store.value.return_value = None
        days = [{"date": _d(2026, 12, 4), "nse": {}, "bse": {}, "provisional": "UPSTOX" if provisional else None}]
        with mock.patch.object(p, "load_eod", return_value=days), \
                mock.patch.object(p, "dashboard_activity", return_value=True), \
                mock.patch.object(p, "close_only_range", return_value=False), \
                mock.patch.object(p, "rebuild_plus_from_raw", return_value=True) as rb:
            p.replay_eod(store, budget_seconds=60)
        return [c[0][1] for c in rb.call_args_list]

    def test_history_built_before_the_exchange_file_is_rebuilt(self):
        early = {"eventId": "THELEELA", "plus": {"computedAt": "2026-12-04T10:18:32Z", "price": {"last_session": "2026-12-04", "ema50": 1.0, "rs_scores": [], "rsl": None, "adr20": None}}}
        late = {"eventId": "OK", "plus": {"computedAt": "2026-12-04T13:00:00Z", "price": {"last_session": "2026-12-04", "ema50": 1.0, "rs_scores": [], "rsl": None, "adr20": None}}}
        self.assertEqual(self._run([early, late]), [early])

    def test_not_rebuilt_while_the_file_is_still_provisional(self):
        early = {"eventId": "THELEELA", "plus": {"computedAt": "2026-12-04T10:18:32Z", "price": {"last_session": "2026-12-04", "ema50": 1.0, "rs_scores": [], "rsl": None, "adr20": None}}}
        self.assertEqual(self._run([early], provisional=True), [])

    def test_rebuilt_once_only(self):
        early = {"eventId": "THELEELA", "plus": {"computedAt": "2026-12-04T10:18:32Z", "price": {"last_session": "2026-12-04", "ema50": 1.0, "rs_scores": [], "rsl": None, "adr20": None}}}
        self.assertEqual(len(self._run([early])), 1)
        # rebuild_plus_from_raw is mocked (plus not replaced): the stamp stops a second try
        self.assertEqual(self._run([early]), [])


class BseFrameVolumeBasisTests(unittest.TestCase):
    """2.9.104 (evening check, 4 Dec 2026): LALPATHLAB's history is BSE's
    (about 12,000 shares a day); overlay_eod appended 4 Dec from the NSE row
    (659,565 shares), so My trades flagged "last session fell on 29.05x
    volume" and selling pressure. All five open trades had the same 10-50x jump.
    A BSE history is extended with BSE rows only (same volume basis); a day
    with no BSE row (the 15:36 Upstox provisional file has NSE rows only) ends
    the extension instead of mixing exchanges."""

    def _frame(self):
        import pandas as pd
        d = pd.bdate_range("2026-12-01", periods=3)
        return pd.DataFrame({"Date": d, "Open": [2000.0] * 3, "High": [2010.0] * 3, "Low": [1990.0] * 3,
                             "Close": [1991.05, 1993.8, 1993.8], "Volume": [12000.0, 11000.0, 11867.0]})

    def test_bse_history_takes_bse_rows(self):
        from datetime import date as _d
        days = [{"date": _d(2026, 12, 4), "nse": {"LALPATHLAB": [2004.0, 2022.0, 1981.2, 1991.0, 1992.9, 659565.0]},
                 "bse": {"539524": [1996.05, 2021.35, 1980.1, 1990.0, 1993.8, 13783.0]}}]
        out, info = p.overlay_eod(self._frame(), "LALPATHLAB", "539524", days, set(), prefer="bse")
        self.assertEqual(info["appended"], 1)
        self.assertEqual(out["Volume"].iloc[-1], 13783.0)
        self.assertEqual(out["Close"].iloc[-1], 1990.0)

    def test_nse_only_day_is_not_appended_to_a_bse_history(self):
        from datetime import date as _d
        days = [{"date": _d(2026, 12, 4), "provisional": "UPSTOX",
                 "nse": {"LALPATHLAB": [2004.0, 2022.0, 1981.2, 1989.0, 1992.9, 659565.0]}, "bse": {}}]
        out, info = p.overlay_eod(self._frame(), "LALPATHLAB", "539524", days, set(), prefer="bse")
        self.assertEqual((info["appended"], len(out)), (0, 3))

    def test_nse_history_unchanged(self):
        from datetime import date as _d
        days = [{"date": _d(2026, 12, 4), "nse": {"LALPATHLAB": [2004.0, 2022.0, 1981.2, 1991.0, 1993.8, 659565.0]},
                 "bse": {"539524": [1996.05, 2021.35, 1980.1, 1990.0, 1993.8, 13783.0]}}]
        out, info = p.overlay_eod(self._frame(), "LALPATHLAB", "539524", days, set())
        self.assertEqual(out["Volume"].iloc[-1], 659565.0)

    def test_stored_bse_history_with_old_rev_is_rebuilt_once(self):
        from datetime import date as _d
        ev = {"eventId": "LALPATHLAB", "plus": {"priceSource": "BSE_PRICE", "eodRev": "2.9.67",
                                               "computedAt": "2026-12-04T14:00:00Z", "price": {"last_session": "2026-12-04", "ema50": 1.0, "rs_scores": [], "rsl": None, "adr20": None}}}
        nse = {"eventId": "N", "plus": {"priceSource": "NSE_PRICE", "eodRev": "2.9.67",
                                        "computedAt": "2026-12-04T14:00:00Z", "price": {"last_session": "2026-12-04", "ema50": 1.0, "rs_scores": [], "rsl": None, "adr20": None}}}
        store = mock.Mock(); store.all.return_value = [ev, nse]; store.value.return_value = None
        days = [{"date": _d(2026, 12, 4), "nse": {}, "bse": {}}]
        with mock.patch.object(p, "load_eod", return_value=days), \
                mock.patch.object(p, "dashboard_activity", return_value=True), \
                mock.patch.object(p, "close_only_range", return_value=False), \
                mock.patch.object(p, "rebuild_plus_from_raw", return_value=True) as rb:
            p.replay_eod(store, budget_seconds=60)
            p.replay_eod(store, budget_seconds=60)
        self.assertEqual([c[0][1] for c in rb.call_args_list], [ev])


class EightYearAdditionsTests(unittest.TestCase):
    """2.9.105 (owner, 5 Dec: "go for 1 2 and 3"): the 52-week-high edge check, the +3R wide trail on the
    PEAD exit, and the paper tests of the earlier entries (8-year backtest 2019-26, true result days)."""

    # --- 1. sixth edge check -------------------------------------------------
    def test_near_high_and_the_sixth_edge_check(self):
        import pead_plus as pp
        self.assertEqual(pp.near_high(95, 100), {"ok": True, "pct": 5.0})
        self.assertEqual(pp.near_high(89, 100)["ok"], False)
        self.assertEqual(pp.near_high(101, 100), {"ok": True, "pct": 0.0})         # a new high
        self.assertIsNone(pp.near_high(None, 100)); self.assertIsNone(pp.near_high(95, None))
        e = pp.edge_score(10, 5, 2.0, 100, 95, stage2=True, rev_qoq=3.0, pat_qoq=5.0, near=pp.near_high(95, 100))
        self.assertEqual((e["score"], e["known"], e["of"]), (6, 6, 6))
        self.assertEqual(e["checks"][-1]["key"], "nearHigh")
        e = pp.edge_score(10, 5, 2.0, 100, 95, stage2=True, rev_qoq=3.0, pat_qoq=5.0, near=pp.near_high(80, 100))
        self.assertEqual((e["score"], e["known"]), (5, 6))
        self.assertIn("20.0% below the 52-week high", e["checks"][-1]["text"])
        src = open(__import__("pathlib").Path(pp.__file__).with_name("pead_v2.py")).read()
        self.assertIn('near=pead_plus.near_high(store.value(event, "last_price")', src)
        self.assertIn('"high_52w_hl"', open(pp.__file__).read())

    # --- 3. +3R wide trail -----------------------------------------------------
    POS = {"symbol": "WIN", "entryDate": "2026-11-02", "entryPrice": 100.0, "stop": 95.0}

    def item(self, close, e10, e20, e50, session):
        return {"symbol": "WIN", "resultDayLow": 96.0, "priceContext": {"lastClose": close},
                "plus": {"price": {"ema10": e10, "ema20": e20, "ema50": e50, "last_session": session}}}

    def test_open_trade_trail_widens_at_3r(self):
        import pead_plus as pp
        v, st = pp.position_view(self.POS, self.item(107.0, 104.0, 102.0, 99.0, "2026-11-10"), None, date(2026, 11, 10))
        self.assertEqual((v["status"], v["halfLine"], v["restLine"], v["threeR"]), ("TRAILING", "10 EMA", "20 EMA", 115.0))
        self.assertIn("At +3R (115.00) the trail widens", v["note"])
        v, st = pp.position_view(self.POS, self.item(116.0, 113.0, 110.0, 104.0, "2026-11-20"), st, date(2026, 11, 20))
        self.assertTrue(v["threeRHit"]); self.assertTrue(v["wideTrail"])
        self.assertEqual((v["halfStop"], v["restStop"], v["halfLine"], v["restLine"]), (110.0, 104.0, "20 EMA", "50 EMA"))
        # back under the 10 EMA but above the 20 EMA: before 2.9.105 this sold half; now it holds
        v, st = pp.position_view(self.POS, self.item(111.0, 113.5, 110.2, 104.5, "2026-11-23"), st, date(2026, 11, 23))
        self.assertEqual(v["status"], "TRAILING")
        v, st = pp.position_view(self.POS, self.item(109.0, 112.0, 110.0, 104.6, "2026-11-24"), st, date(2026, 11, 24))
        self.assertEqual(v["status"], "SELL_HALF"); self.assertIn("below the 20 EMA 110.00", v["note"])
        v, st = pp.position_view(self.POS, self.item(104.0, 110.0, 108.0, 104.7, "2026-11-25"), st, date(2026, 11, 25))
        self.assertEqual(v["status"], "EXIT"); self.assertIn("the 50 EMA", v["note"])
        # no 50 EMA known: the trail stays on the 10 / 20 EMA rather than guessing
        v2, _ = pp.position_view(self.POS, self.item(116.0, 113.0, 110.0, None, "2026-11-20"), {"oneRHit": True, "peakClose": 116.0},
                                 date(2026, 11, 20))
        self.assertFalse(v2["wideTrail"]); self.assertEqual(v2["halfLine"], "10 EMA")

    def test_simulated_exit_rule_uses_the_wide_trail(self):
        import pead_plus as pp
        from datetime import date as d_, timedelta as td
        pad = [100.0] * 60
        path = [100, 104, 108, 112, 117, 121, 124, 120, 118, 119, 121]        # +3R at 115, then a dip under the 10 EMA
        closes = pad + [float(x) for x in path]
        dates = [(d_(2026, 8, 1) + td(days=i)).isoformat() for i in range(len(closes))]
        sim = pp.simulate_exit_rule(dates, closes, dates[60], 100.0, 95.0)
        self.assertTrue(sim["open"]); self.assertIsNone(sim["exitOn"])            # the 20 / 50 EMA lines are far below
        self.assertGreater(sim["r"], 3)
        drop = closes + [100.5]                                                    # back to cost: all out
        sim = pp.simulate_exit_rule(dates + ["2026-10-12"], drop, dates[60], 100.0, 95.0)
        self.assertFalse(sim["open"]); self.assertEqual(sim["how"], "EMA50")

    def test_live_alerts_name_the_lines(self):
        import live_prices as lp
        pos = {"symbol": "WIN", "entryPrice": 100.0, "initialStop": 95.0, "oneR": 105.0, "oneRHit": True,
               "halfStop": 110.0, "restStop": 104.0, "halfLine": "20 EMA", "restLine": "50 EMA"}
        out = lp.alerts_for({"positions": [pos], "items": []}, {"WIN": {"price": 108.0}})
        self.assertIn("below its 20 EMA 110", out[0][1].replace(",", "").replace("₹", ""))
        title, body = lp.close_summary({"positions": [pos]}, {"WIN": {"price": 103.0}})
        self.assertIn("(50 EMA / cost)", body)
        self.assertEqual(lp._lines({}), ("10 EMA", "20 EMA / cost"))

    # --- 2. paper tests ---------------------------------------------------------
    @staticmethod
    def bars(n=240, react_at=None, react_pct=5.0, far=False):
        """A steady uptrend; optionally a result reaction at index react_at."""
        dates = [(date(2025, 12, 1) + __import__("datetime").timedelta(days=i)).isoformat() for i in range(n)]
        c = [100 + i * 0.2 for i in range(n)]
        if far:
            c = [200 - i * 0.25 for i in range(n)]                                    # 25%+ under its 52-week high
        o, h, l, v = [x - 0.2 for x in c], [x + 0.8 for x in c], [x - 0.8 for x in c], [500000.0] * n
        if react_at is not None:
            r = react_at
            c[r] = c[r - 1] * (1 + react_pct / 100); o[r] = c[r - 1] * 1.01; h[r] = c[r] * 1.005; l[r] = c[r - 1] * 1.002
            v[r] = 3000000.0
            for k in range(r + 1, n):
                c[k] = c[r] + (k - r) * 0.3; o[k], h[k], l[k] = c[k] - 0.2, c[k] + 0.8, c[k] - 0.8
        return dates, o, h, l, c, v

    def test_early_pead_entries(self):
        import pead_plus as pp
        d, o, h, l, c, v = self.bars(react_at=230)
        sig = pp.early_pead_signals("ABC", d, o, h, l, c, v, d[230])
        self.assertEqual([s_["kind"] for s_ in sig], ["PEAD_DAY0", "PEAD_DAY1"])
        s0 = sig[0]
        self.assertEqual((s0["date"], s0["entry"]), (d[230], round(c[230], 2)))
        self.assertLessEqual(s0["stop"], round(l[230] * 0.99, 2))
        self.assertLessEqual(s0["riskPct"], 10)
        self.assertEqual(sig[1]["date"], d[231])
        self.assertEqual(pp.early_pead_signals("ABC", d, o, h, l, c, v, "2030-01-01"), [])      # session not traded yet
        d2, o2, h2, l2, c2, v2 = self.bars(react_at=230, react_pct=1.0)
        self.assertEqual(pp.early_pead_signals("ABC", d2, o2, h2, l2, c2, v2, d2[230]), [])     # under +2%
        d3, o3, h3, l3, c3, v3 = self.bars(react_at=230, far=True)
        self.assertEqual(pp.early_pead_signals("ABC", d3, o3, h3, l3, c3, v3, d3[230]), [])     # 25% under the 52-week high

    def test_early_darvas_entry_and_exit(self):
        import pead_plus as pp
        d, o, h, l, c, v = self.bars(n=260)
        i = 245                                            # red day, then a 4% day at a 20-day high on more volume
        o[i - 1], c[i - 1] = c[i - 2] + 0.3, c[i - 2]
        h[i - 1], l[i - 1] = o[i - 1] + 0.2, c[i - 1] - 0.4
        c[i] = c[i - 1] * 1.045; o[i] = c[i - 1] * 1.005; h[i] = c[i] * 1.004; l[i] = c[i - 1] * 0.998; v[i] = 900000.0
        for k in range(i + 1, 260):
            c[k] = c[i] + (k - i) * 0.25; o[k], h[k], l[k] = c[k] - 0.2, c[k] + 0.6, c[k] - 0.6
        mk = {x: True for x in d}
        sig = pp.early_darvas_signals("DV", d, o, h, l, c, v, mk, since=d[0])
        self.assertEqual([(s_["kind"], s_["date"]) for s_ in sig], [("DV_4PCT", d[i])])
        self.assertLessEqual(sig[0]["riskPct"], 6)
        self.assertEqual(pp.early_darvas_signals("DV", d, o, h, l, c, v, {}, since=d[0]), [])  # market weak
        sim = pp.darvas_exit_sim(d, h, c, d[i], sig[0]["entry"], sig[0]["stop"])
        self.assertTrue(sim["open"])
        c2 = c[:] + [sig[0]["stop"] - 1]; h2 = h[:] + [c2[-1] + 1]
        sim = pp.darvas_exit_sim(d + ["2026-09-01"], h2, c2, d[i], sig[0]["entry"], sig[0]["stop"])
        self.assertFalse(sim["open"])

    def test_early_refresh_logs_replays_and_freezes(self):
        import pead_plus as pp
        d, o, h, l, c, v = self.bars(react_at=230)
        d = [(date(2026, 3, 1) + __import__("datetime").timedelta(days=k)).isoformat() for k in range(len(c))]
        bars = (d, o, h, l, c, v)
        sig = pp.early_pead_signals("ABC", d, o, h, l, c, v, d[230])
        self.assertTrue(all(s_["date"] >= pp.EARLY_SINCE for s_ in sig))
        log = {}
        changed, view = pp.early_refresh(log, sig, {"ABC": bars}, "2026-12-05")
        self.assertTrue(changed)
        g = view["kinds"]["PEAD_DAY0"]
        self.assertEqual((g["trades"], g["live"]), (1, 0))                                     # replayed back-fill
        self.assertTrue(g["rows"][0]["replayed"]); self.assertIsNotNone(g["rows"][0]["r"])
        again, _ = pp.early_refresh(log, sig, {"ABC": bars}, "2026-12-05")
        self.assertFalse(again)                                                                 # nothing new, same bars
        # one open Darvas paper trade per stock: a second 4% day while the first is open is skipped
        dv = [{"symbol": "DV", "kind": "DV_4PCT", "date": "2026-11-02", "entry": 100.0, "stop": 95.0, "riskPct": 5.0},
              {"symbol": "DV", "kind": "DV_4PCT", "date": "2026-11-05", "entry": 104.0, "stop": 99.0, "riskPct": 4.8}]
        log2 = {}
        pp.early_refresh(log2, dv, {}, "2026-11-05")
        self.assertEqual([r["date"] for r in log2["rows"]], ["2026-11-02"])

    def test_engine_and_page_wiring(self):
        import pead_plus as pp
        root = __import__("pathlib").Path(pp.__file__).parent
        src = (root / "pead_v2.py").read_text()
        self.assertIn("pead_plus.early_refresh(early_log, early_sigs, early_bars", src)
        self.assertIn('"earlyPaper": (darvas or {}).get("earlyPaper")', src)
        self.assertRegex(src, r'DARVAS_REV = "2\.9\.1\d\d"')      # 2.9.105 or later re-runs the scan
        js = (root / "intelligence.js").read_text()
        self.assertIn("${earlyPaper(['PEAD_DAY0', 'PEAD_DAY1'])}", js)
        self.assertIn("${earlyPaper(['DV_4PCT'])}", js)


class HalfRejudgeTests(unittest.TestCase):
    """2.9.105: THELEELA's 3 Dec half signal (10 EMA) came after its 2 Dec close at +3R; under the wide trail the
    half line was the 20 EMA, which it held, so the signal is cleared once (with the reason kept)."""

    def plus(self, closes):
        return {"chart": {"from": "2026-10-22", "days": list(range(len(closes))), "close": closes}}

    def test_cleared_when_past_3r_and_above_the_20_ema(self):
        import pead_plus as pp
        closes = [600.0] * 5 + [620, 650, 680, 700, 717.45, 690.0]               # +3R = 697.96 reached before the signal
        pos = {"symbol": "THELEELA", "entryDate": "2026-10-22", "entryPrice": 604.51, "stop": 573.36}
        sig_day = (date(2026, 10, 22) + __import__("datetime").timedelta(days=10)).isoformat()
        st = {"halfHit": True, "halfHitAt": {"date": sig_day, "close": 690.0, "level": 695.6}}
        out = pp.rejudge_half(pos, st, self.plus(closes))
        self.assertFalse(out["halfHit"]); self.assertNotIn("halfHitAt", out)
        self.assertEqual(out["halfRejudgedFrom"]["close"], 690.0)
        self.assertEqual(out["halfJudgedOn"], sig_day)
        self.assertEqual(pp.rejudge_half(pos, {**st, "halfJudgedOn": sig_day}, self.plus(closes))["halfHit"], True)   # once a date
        # 2.9.108: the signal re-given the next day (stored prices without a 50 EMA) is judged too
        nxt = (date(2026, 10, 22) + __import__("datetime").timedelta(days=11)).isoformat()
        st2 = {"halfHit": True, "halfJudgedOn": sig_day, "halfHitAt": {"date": nxt, "close": 690.6, "level": 694.7}}
        self.assertFalse(pp.rejudge_half(pos, st2, self.plus(closes + [690.6]))["halfHit"])

    def test_ema50_from_the_chart(self):
        import pead_plus as pp
        self.assertIsNone(pp.ema50_from_chart(self.plus([100.0] * 40)))
        self.assertAlmostEqual(pp.ema50_from_chart(self.plus([100.0] * 70)), 100.0)
        self.assertIn('px_["ema50"], px_["ema50Source"] = e50_, "chart"', open(__import__("pathlib").Path(pp.__file__).with_name("pead_v2.py")).read())

    def test_kept_when_not_past_3r_or_sold(self):
        import pead_plus as pp
        closes = [600.0] * 5 + [620, 640, 650, 660, 670, 640.0]                  # never at +3R
        pos = {"symbol": "X", "entryDate": "2026-10-22", "entryPrice": 604.51, "stop": 573.36}
        sig_day = (date(2026, 10, 22) + __import__("datetime").timedelta(days=10)).isoformat()
        st = {"halfHit": True, "halfHitAt": {"date": sig_day, "close": 640.0, "level": 650.0}}
        self.assertTrue(pp.rejudge_half(pos, st, self.plus(closes))["halfHit"])
        sold = {**pos, "partialExits": [{"date": sig_day, "fraction": 0.5}]}
        self.assertTrue(pp.rejudge_half(sold, st, self.plus([600.0] * 5 + [620, 650, 680, 700, 717.45, 690.0]))["halfHit"])
        self.assertIn("pead_plus.rejudge_half(p_, state.get(key)", open(__import__("pathlib").Path(pp.__file__).with_name("pead_v2.py")).read())


class Ema50RebuildTests(unittest.TestCase):
    """2.9.107: price features stored before 2.9.105 have no 50 EMA, so the +3R wide trail stayed on the 10 / 20 EMA
    (THELEELA, 5 Dec, a Saturday: no new prices, no rebuild). The end-of-day replay rebuilds such stocks once."""

    def test_stock_without_ema50_is_rebuilt(self):
        import pead_v2 as p
        day = {"date": date(2026, 12, 4), "nse": {"A": [1, 1, 1, 1, 1, 1]}, "bse": {}, "provisional": False}
        ev_old = {"eventId": "OLD", "plus": {"price": {"last_session": "2026-12-04", "ema20": 1.0}, "eodRev": "2.9.104"}}
        ev_new = {"eventId": "NEW", "plus": {"price": {"last_session": "2026-12-04", "ema20": 1.0, "ema50": 1.0, "rs_scores": [], "rsl": None, "adr20": None},
                                             "eodRev": p.EOD_REPLAY_REV}}
        store = mock.Mock()
        store.all.return_value = [ev_old, ev_new]
        with mock.patch.object(p, "load_eod", return_value=[day]), \
                mock.patch.object(p, "dashboard_activity", return_value=True), \
                mock.patch.object(p, "close_only_range", return_value=False), \
                mock.patch.object(p, "_built_before_official", return_value=False), \
                mock.patch.object(p, "rebuild_plus_from_raw", return_value=True) as rb:
            p.replay_eod(store, budget_seconds=60)
        self.assertEqual([c.args[1]["eventId"] for c in rb.call_args_list], ["OLD"])


class GaugeBoardTests(unittest.TestCase):
    """2.9.109 (owner, 5 Dec: "yes to all"): market gauge, today's buy board, regime sizing."""

    @staticmethod
    def _acc(above, with50=100, liquid=120, days=10):
        acc = {}
        for k in range(days):
            acc[f"2026-11-{20 + k:02d}"] = {"liquid": liquid, "up4": 10, "dn4": 4, "above50": above, "hi": 3, "lo": 1, "with50": with50}
        return acc

    def _index(self, last):
        closes = [100.0] * 220 + [last]
        dates = [f"d{i:03d}" for i in range(220)] + ["2026-11-29"]
        return dates, closes

    def test_gauge_regimes(self):
        import pead_plus as pp
        d, c = self._index(110.0)
        g = pp.market_gauge(self._acc(60), d, c)
        self.assertEqual((g["regime"], g["riskFactor"], g["maxTrades"], g["newTrades"]), ("BULL", 1.5, 8, True))
        self.assertEqual(g["ratio10"], 2.5)
        g = pp.market_gauge(self._acc(50), d, c)
        self.assertEqual((g["regime"], g["riskFactor"], g["maxTrades"]), ("MIXED", 0.75, 5))
        self.assertTrue(any("55%" in x for x in g["toBull"]))
        d, c = self._index(90.0)
        g = pp.market_gauge(self._acc(70), d, c)
        self.assertEqual((g["regime"], g["riskFactor"], g["newTrades"]), ("BEAR", 0.0, False))
        self.assertIsNone(pp.market_gauge({}, d, c))
        self.assertIsNone(pp.market_gauge(self._acc(60), d[:150], c[:150]))       # under 200 index closes

    def test_breadth_add_counts(self):
        import pead_plus as pp
        n = 260
        c = [100.0] * (n - 1) + [105.0]
        v = [1_000_000.0] * (n - 1) + [2_000_000.0]
        h, l, o = [x * 1.01 for x in c], [x * 0.99 for x in c], list(c)
        dates = [f"2026-{i:04d}" for i in range(n)]
        acc = pp.breadth_acc()
        pp.breadth_add(acc, dates, o, h, l, c, v)
        last = acc[dates[-1]]
        self.assertEqual((last["liquid"], last["up4"], last["above50"], last["with50"], last["hi"]), (1, 1, 1, 1, 1))
        acc2 = pp.breadth_acc()
        pp.breadth_add(acc2, dates, o, h, l, c, [10.0] * n)                        # Rs 0.001 Cr turnover: not liquid
        self.assertEqual(acc2, {})

    def test_regime_size_sets_factor_only(self):
        import pead_plus as pp
        items = [{"plus": {"plan": {"entry": 100, "sl": 92, "sizeFraction": 0.5}}}, {"plus": {"plan": {"entry": None}}}]
        self.assertEqual(pp.regime_size(items, {"regime": "MIXED"}), 1)
        pl = items[0]["plus"]["plan"]
        self.assertEqual((pl["regime"], pl["regimeFactor"], pl["regimeBlock"], pl["sizeFraction"]), ("MIXED", 0.5, False, 0.5))
        pp.regime_size(items, {"regime": "BEAR"})
        self.assertTrue(pl["regimeBlock"])
        pp.regime_size(items, {"regime": "BULL"})
        self.assertEqual((pl["regimeFactor"], pl["regimeBlock"]), (1.5, False))
        self.assertNotIn("regime", items[1]["plus"]["plan"])
        self.assertEqual(pp.regime_size(items, None), 0)

    def test_gauge_alert(self):
        import pead_plus as pp
        g = {"regime": "BULL", "above50Pct": 57, "index": {"aboveSma200": True, "aboveEma50": True}}
        self.assertIsNone(pp.gauge_alert(None, g))
        self.assertIsNone(pp.gauge_alert("BULL", g))
        t, body, prio = pp.gauge_alert("MIXED", g)
        self.assertIn("Mixed -> Bull", t)
        self.assertIn("1.5%", body)
        self.assertEqual(pp.gauge_alert("MIXED", {**g, "regime": "BEAR"})[2], "high")

    def _bars(self, n=230, react=None):
        c = [100.0 + i * 0.2 for i in range(n)]
        o = list(c)
        h = [x * 1.01 for x in c]
        l = [x * 0.99 for x in c]
        v = [500_000.0] * n
        dates = [f"2026-{i:05d}" for i in range(n)]
        return dates, o, h, l, c, v

    def test_d2_candidate_and_live(self):
        import pead_plus as pp
        dates, o, h, l, c, v = self._bars()
        c[-1] = c[-2] * 1.05
        h[-1], l[-1] = c[-1] * 1.005, c[-2] * 1.01
        cand = pp.d2_candidate("X", dates, o, h, l, c, v, dates[-1])
        self.assertIsNotNone(cand)
        self.assertEqual(cand["reactionClose"], round(c[-1], 2))
        self.assertIsNone(pp.d2_candidate("X", dates, o, h, l, c, v, dates[-2]))     # not today's reaction
        self.assertIsNone(pp.d2_live(cand, cand["reactionClose"] - 0.5))            # below the result-day close
        x = pp.d2_live(cand, cand["reactionClose"] + 1)
        self.assertLessEqual(x["stop"], cand["stopBase"])
        self.assertLessEqual(x["stop"], x["price"] - cand["atr"] + 1e-6)
        c2 = list(c); c2[-1] = c2[-2] * 1.01                                         # +1%: under the 2% reaction
        self.assertIsNone(pp.d2_candidate("X", dates, o, h, l, c2, v, dates[-1]))

    def test_dv4_state_and_live_match_darvas_hit(self):
        import pead_plus as pp
        dates, o, h, l, c, v = self._bars()
        o[-1] = c[-1] + 0.5                                                          # today red
        st = pp.dv4_state("X", dates, o, h, l, c, v)
        self.assertIsNotNone(st)
        price = c[-1] * 1.05
        q = {"open": c[-1], "high": price * 1.002, "low": c[-1] * 0.999, "price": price, "volume": 900_000}
        x = pp.dv4_live(st, q, True)
        self.assertIsNotNone(x)
        # the same day appended to the bars passes darvas_hit (rules 1-7)
        o2, h2, l2, c2, v2 = o + [q["open"]], h + [q["high"]], l + [q["low"]], c + [price], v + [q["volume"]]
        self.assertTrue(pp.darvas_hit(o2, h2, l2, c2, v2, len(c2) - 1))
        self.assertAlmostEqual(x["stop"], round(min(q["low"] * 0.995, price - pp._tr_mean(h2, l2, c2, len(c2) - 1)), 2), places=1)
        self.assertIsNone(pp.dv4_live(st, q, False))                                 # NIFTY 500 under its 50 EMA
        self.assertIsNone(pp.dv4_live(st, {**q, "volume": 400_000}, True))           # volume not above yesterday
        self.assertIsNone(pp.dv4_live(st, {**q, "price": c[-1] * 1.03, "high": c[-1] * 1.031}, True))   # only +3%
        o[-1] = c[-1] - 0.5                                                          # today green: no state
        self.assertIsNone(pp.dv4_state("X", dates, o, h, l, c, v))

    def test_peg_live(self):
        import pead_plus as pp
        q = {"open": 106.0, "price": 110.0, "high": 111.0, "low": 105.0, "volume": 3_500_000}
        x = pp.peg_live(q, 100.0, 1_000_000)
        self.assertEqual((x["gapPct"], x["stop"]), (6.0, 103.95))
        self.assertIsNone(pp.peg_live({**q, "open": 104.0}, 100.0, 1_000_000))       # gap under 5%
        self.assertIsNone(pp.peg_live({**q, "volume": 2_000_000}, 100.0, 1_000_000))  # under 3x volume
        self.assertIsNone(pp.peg_live({**q, "price": 107.0}, 100.0, 1_000_000))      # lower half of the range
        self.assertIsNone(pp.peg_live(q, None, 1_000_000))

    def _page(self, regime="MIXED", asof="2026-12-04", positions=None):
        import pead_plus as pp
        dates, o, h, l, c, v = self._bars()
        o[-1] = c[-1] + 0.5
        st = pp.dv4_state("DVX", dates, o, h, l, c, v)
        return {"market": {"regime": regime, "label": {"BULL": "Bull", "MIXED": "Mixed", "BEAR": "Bear"}[regime],
                           "riskFactor": {"BULL": 1.5, "MIXED": 0.75, "BEAR": 0.0}[regime], "maxTrades": 8 if regime == "BULL" else 5},
                "darvas": {"market": {"ok": True, "ema50": None}},
                "buyBoard": {"asOf": asof, "d2": [], "dv4": [{**st, "sector": "Tech"}], "vol50": {"PEGX": 1_000_000}},
                "items": [{"symbol": "PEGX", "reactionSession": "2026-12-05", "plus": {"sectorKey": "Banks"}}],
                "positions": positions or []}, c[-1]

    def test_board_rows_and_alerts(self):
        import live_prices as lp
        page, last = self._page()
        price = last * 1.05
        ohlc = {"DVX": {"open": last, "high": price * 1.002, "low": last * 0.999, "price": price, "volume": 900_000},
                "PEGX": {"open": 106.0, "price": 110.0, "high": 111.0, "low": 105.0, "volume": 3_500_000}}
        prices = {"PEGX": {"price": 110.0, "prevClose": 100.0}}
        self.assertEqual(lp.board_symbols(page, "2026-12-05"), ["DVX", "PEGX"])
        rows = lp.board_rows(page, ohlc, prices, "IDX", "2026-12-05")
        self.assertEqual([r["kind"] for r in rows], ["peg", "dv4"])                   # the stronger setup first
        self.assertEqual(rows[0]["problems"], [])
        al = lp.board_alerts(page, rows)
        self.assertEqual([a[0] for a in al], ["PEGX:peg", "DVX:dv4"])
        self.assertIn("risk 0.75% of capital", al[0][2])
        self.assertIn("Rule check: passes", al[0][2])
        self.assertEqual(lp.board_rows(page, ohlc, prices, "IDX", "2026-12-04"), [])   # board made today = next session's
        bear, _ = self._page("BEAR")
        rows_b = lp.board_rows(bear, ohlc, prices, "IDX", "2026-12-05")
        self.assertTrue(all("bear market (gauge): no new trades" in r["problems"] for r in rows_b))
        self.assertEqual(lp.board_alerts(bear, rows_b), [])                           # no buy alerts in a bear market
        full, _ = self._page(positions=[{"symbol": f"S{i}", "sector": "Banks"} for i in range(5)])
        r_full = lp.board_rows(full, ohlc, prices, "IDX", "2026-12-05")
        self.assertTrue(any("5 trades already open (limit 5)" in x for x in r_full[0]["problems"]))
        self.assertTrue(any("in Banks" in x for x in r_full[0]["problems"]))
        bull, _ = self._page("BULL", positions=[{"symbol": f"S{i}"} for i in range(5)])
        self.assertFalse(any("already open" in x for r in lp.board_rows(bull, ohlc, prices, "IDX", "2026-12-05") for x in r["problems"]))

    def test_board_alert_limit_and_buttons(self):
        import live_prices as lp
        import telegram_bot as tg
        sent = {f"S{i}:dv4" for i in range(lp.MAX_BOARD_ALERTS)}
        with mock.patch.object(tg, "send", return_value=True), mock.patch.object(tg, "configured", return_value=True):
            self.assertEqual(lp.send_alerts([("NEW:peg", "t", "b", "high"), ("X:entry", "t", "b", "default")], sent, None), ["X:entry"])
        self.assertEqual(tg.buttons_for("ABC:d2")[0][-1]["callback_data"], "bought|ABC|d2")
        self.assertIn("#today", tg.buttons_for("ABC:peg")[0][0]["url"])
        doc = {"positions": []}
        msg = tg.apply_action(doc, "bought|ABC|dv4", 100.0, date(2026, 12, 5), {"sl": 95.0})
        self.assertIn("Recorded", msg)
        self.assertEqual((doc["positions"][0]["strategy"], doc["positions"][0]["entryKind"]), ("DARVAS", "DV4"))
        doc = {"positions": []}
        tg.apply_action(doc, "bought|ABC|peg", 100.0, date(2026, 12, 5), {"sl": 95.0})
        self.assertNotIn("strategy", doc["positions"][0])

    def test_waiting_entry_alerts_follow_the_regime(self):
        import live_prices as lp
        it = {"symbol": "W", "plus": {"plan": {"signal": "ENTRY_PULLBACK", "entry": 100.0, "sl": 95.0, "regimeFactor": 0.5},
                                      "grade": {"tier": "A", "score": 80}, "liquidity": {"pass": True}}}
        page = {"items": [it], "positions": [], "market": {"regime": "MIXED", "label": "Mixed", "riskFactor": 0.75, "maxTrades": 5}}
        out = lp.alerts_for(page, {"W": {"price": 100.5}})
        self.assertIn("MIXED MARKET: half size", out[0][2])
        it["plus"]["plan"]["regimeBlock"] = True
        self.assertEqual(lp.alerts_for(page, {"W": {"price": 100.5}}), [])
        self.assertEqual(lp.regime_problems({"market": {"regime": "BEAR"}}), ["bear market (gauge): no new trades"])
        self.assertEqual(lp.regime_problems({"regime": {"label": "RISK-OFF"}}), ["market is risk-off: half size at most"])
        self.assertEqual(lp.max_trades({"market": {"maxTrades": 8}}), 8)

    def test_engine_and_page_wiring(self):
        import pead_plus as pp
        root = __import__("pathlib").Path(pp.__file__).parent
        src = (root / "pead_v2.py").read_text()
        self.assertIn('"market": (darvas or {}).get("gauge")', src)
        self.assertIn('"buyBoard": (darvas or {}).get("buyBoard")', src)
        self.assertIn("pead_plus.regime_size(items", src)
        self.assertIn("notify_gauge_change(intel_payload.get(\"market\"))", src)
        js = (root / "intelligence.js").read_text()
        self.assertIn("today: viewToday", js)
        html = (root / "index.html").read_text()
        self.assertIn('data-top="today"', html)                         # 2.9.114: the four top tabs
        self.assertEqual(html, (root / "intelligence.html").read_text())


class GradeAtEntryTests(unittest.TestCase):
    """2.9.110 (owner, 5 Dec): the grade a stock had when its entry triggered, next to today's grade."""

    def test_first_trigger_of_this_result(self):
        import pead_plus as pp
        log = {"CUPID|2026-11-26": {"symbol": "CUPID", "date": "2026-11-26", "entry": 370.0, "sl": 340.0, "tier": "A", "score": 77, "signal": "ENTRY_PULLBACK"},
               "CUPID|2026-11-28": {"symbol": "CUPID", "date": "2026-11-28", "entry": 380.0, "sl": 350.0, "tier": "B", "score": 60},
               "CUPID|2026-08-10": {"symbol": "CUPID", "date": "2026-08-10", "entry": 300.0, "sl": 280.0, "tier": "D", "score": 30},
               "OLD|2026-11-24": {"symbol": "OLD", "date": "2026-11-24", "entry": 100.0, "sl": 95.0, "tier": "A", "score": 80}}
        items = [{"symbol": "CUPID", "reactionSession": "2026-11-20", "priceContext": {"lastClose": 439.9}, "plus": {"grade": {"tier": "C"}}},
                 {"symbol": "OLD", "reactionSession": "2026-12-01", "priceContext": {"lastClose": 110}, "plus": {"gradeAtEntry": {"tier": "A"}}},
                 {"symbol": "NONE", "reactionSession": "", "plus": {}}]
        self.assertEqual(pp.grade_at_entry(log, items), 1)
        g = items[0]["plus"]["gradeAtEntry"]
        self.assertEqual((g["date"], g["tier"], g["entry"], g["times"], g["sincePct"]), ("2026-11-26", "A", 370.0, 2, 18.89))
        self.assertNotIn("gradeAtEntry", items[1]["plus"])              # an entry before this result's reaction day: none
        self.assertNotIn("gradeAtEntry", items[2]["plus"])

    def test_wired_into_engine_and_page(self):
        import pead_plus as pp
        root = __import__("pathlib").Path(pp.__file__).parent
        self.assertIn("pead_plus.grade_at_entry(slog, items)", (root / "pead_v2.py").read_text())
        js = (root / "intelligence.js").read_text()
        self.assertIn("gradeWas(it, last, false)", js)
        self.assertIn("gradeWas(it, last, true)", js)


class PageAuditFixTests(unittest.TestCase):
    """2.9.111 (owner, 5 Dec: "go through my web page properly and fix any problem")."""

    def _audit(self, **extra):
        import pead_plus as pp
        it = {"symbol": "X", "resultsReleased": True, "resultDate": "2026-11-05", "reactionSession": "2026-11-06",
              "fundamentalSnapshot": {}, "priceContext": {}, "plus": {"liquidity": {"pass": True}, "price": {"last_session": "2026-12-04"}}}
        it.update(extra)
        a = pp.self_audit([it], {"asOf": "2026-12-04"}, {}, date(2026, 12, 5))
        return {c["check"]: c["status"] for c in a["checks"]}

    def test_microcaps_without_market_cap_warn_not_fail(self):
        k_fail, k_warn = "Declared results have revenue/profit (filed 2+ days ago)", "Illiquid or unpriced results not parsed (2+ days)"
        st = self._audit(marketCapCr=None, avgTurnover20dCr=2.3)          # TITANBIO: BSE-only, Rs 2.3 Cr a day
        self.assertEqual((st[k_fail], st[k_warn]), ("OK", "WARN"))
        st = self._audit(marketCapCr=640, avgTurnover20dCr=12)            # under the Rs 1,000 Cr rule
        self.assertEqual((st[k_fail], st[k_warn]), ("OK", "WARN"))
        st = self._audit(marketCapCr=None, avgTurnover20dCr=40)           # big trader, market cap feed failed: still red
        self.assertEqual(st[k_fail], "FAIL")
        st = self._audit(marketCapCr=92000, avgTurnover20dCr=None)
        self.assertEqual(st[k_fail], "FAIL")

    def test_pending_bucket_says_why(self):
        import pead_plus as pp
        b = pp.classify_bucket(released=True, q2_strength=None, setup=None, sustained=None, has_figures=True)
        self.assertEqual(b["code"], "PENDING")
        self.assertIn("year-ago quarter is missing", b["why"])
        b = pp.classify_bucket(released=True, q2_strength=None, setup=None, sustained=None, has_figures=False)
        self.assertEqual(b["why"], "Q2 numbers not verified yet.")

    def test_page_fixes_wired(self):
        import pead_plus as pp
        root = __import__("pathlib").Path(pp.__file__).parent
        js = (root / "intelligence.js").read_text()
        self.assertIn("('DCBA'.indexOf(g.tier) + 1) * 1000 + g.score", js)          # Screener grade sort: tier first
        self.assertIn("if (S.liquid) list = list.filter(liquidOk);                       // 2.9.111", js)
        self.assertIn("lim = num(g.maxTrades) ?? 5", js)                             # heat uses the gauge's limit
        self.assertIn("has_figures=store.value(event, \"revenue_cr\") is not None", (root / "pead_v2.py").read_text())
        self.assertIn(".mkt #regime{white-space:normal", (root / "index.html").read_text())

    def test_tab_counts_not_cut_by_a_comment(self):
        import pead_plus as pp
        js = (__import__("pathlib").Path(pp.__file__).parent / "intelligence.js").read_text()
        # 2.9.114: the counts label the sub-tabs (S.cnt), one key a line, so a // comment cannot hide the rest
        block = js[js.index("    S.cnt = {"):js.index("    };", js.index("    S.cnt = {"))]
        for k in ("setups:", "radar:", "darvas:", "watch:", "sectors:", "intraday:"):
            line = next(l for l in block.splitlines() if l.strip().startswith(k))
            self.assertNotIn("//", line)
        self.assertIn("setC('c-trades'", js)

    def test_quality_line_does_not_repeat_a_warning(self):
        import pead_plus as pp
        js = (__import__("pathlib").Path(pp.__file__).parent / "intelligence.js").read_text()
        self.assertIn("!fl.includes('other income')", js)        # "Other income is 66% ... other income 66% ..." twice


class EvidenceSwapRecordTests(unittest.TestCase):
    """2.9.112 (owner, 5 Dec: "go for whichever you want, but should help")."""

    @staticmethod
    def _bars(n=260, up=True):
        c = [100.0 + (i * 0.3 if up else -i * 0.15) for i in range(n)]
        h = [x * 1.01 for x in c]
        dates = [f"2026-{i:05d}" for i in range(n)]
        return dates, h, c

    def test_evidence_parts_scores(self):
        import pead_plus as pp
        d, h, c = self._bars()
        e = pp.evidence_parts(d, h, c, len(c) - 1, 85, 70)
        self.assertEqual(e["score"], 3)                                       # near high, Stage 2, RS 80+
        d, h, c = self._bars(up=False)
        e = pp.evidence_parts(d, h, c, len(c) - 1, 30, 10)
        self.assertEqual(e["score"], -4)                                      # 25%+ below, RS < 50, falling, weak industry
        self.assertIsNone(pp.evidence_parts(d, h, c, 40, 50, 50))             # too little history

    def test_apply_evidence_caps_grade_and_blocks_weak_waiting_entries(self):
        import pead_plus as pp
        def item(sym, tier):
            return {"symbol": sym, "reactionSession": "2026-11-20",
                    "plus": {"grade": {"tier": tier, "score": 80, "cons": []}, "plan": {"entry": 100, "sl": 92}}}
        items = [item("A1", "A"), item("A2", "A"), item("A3", "A"), item("B1", "B"), item("X", "A")]
        ev = {"A1": {"score": 3, "asOf": "2026-11-20", "checks": []}, "A2": {"score": 1, "asOf": "2026-11-20", "checks": []},
              "A3": {"score": -2, "asOf": "2026-11-20", "checks": []}, "B1": {"score": -1, "asOf": "2026-11-20", "checks": []},
              "X": {"score": 3, "asOf": "2026-08-10", "checks": []}}             # last quarter's: not this result
        out = pp.apply_evidence(items, ev)
        self.assertEqual([i["plus"]["grade"]["tier"] for i in items], ["A", "B", "C", "C", "A"])
        self.assertEqual(items[1]["plus"]["grade"]["evidenceCap"], "A")
        self.assertEqual([i["plus"]["plan"].get("evidenceBlock") for i in items], [False, True, True, True, None])
        self.assertNotIn("evidence", items[4]["plus"])
        self.assertEqual(out["capped"], 3)

    def test_industry_ranks(self):
        import pead_plus as pp
        items = []
        for ind, r in (("Sugar", 30), ("Banks", 5), ("IT", -10)):
            for k in range(3):
                items.append({"industry": ind, "plus": {"liquidity": {"pass": True}, "price": {"ret_63d_pct": r, "ret_126d_pct": r}}})
        rk = pp.industry_ranks(items)
        self.assertEqual((rk["IT"], rk["Banks"], rk["Sugar"]), (0.0, 50.0, 100.0))

    def test_swap_candidate(self):
        import pead_plus as pp
        pos = [{"symbol": "OLD", "entryPrice": 100, "initialStop": 90, "sessionsHeld": 14, "lastClose": 101},
               {"symbol": "WIN", "entryPrice": 100, "initialStop": 90, "sessionsHeld": 20, "lastClose": 130},
               {"symbol": "NEW", "entryPrice": 100, "initialStop": 90, "sessionsHeld": 3, "lastClose": 95}]
        self.assertEqual(pp.swap_candidate(pos)["symbol"], "OLD")
        self.assertEqual(pp.swap_candidate(pos, {"OLD": {"price": 112}}), None)   # live +1.2R: keep
        self.assertIsNone(pp.swap_candidate(pos[1:]))

    def test_board_log_merge_and_replay(self):
        import pead_plus as pp
        board = {"date": "2026-12-07", "regime": "MIXED", "log": {
            "ABC:dv4": {"symbol": "ABC", "kind": "dv4", "first": "15:08", "buyAt": "15:15", "buyPrice": 100.0, "buyStop": 96.0, "alerted": True},
            "XYZ:peg": {"symbol": "XYZ", "kind": "peg", "first": "15:08"}}}          # gone before 3:15: not a buy
        log = {"rows": []}
        self.assertEqual(pp.board_log_merge(log, board), 1)
        self.assertEqual(pp.board_log_merge(log, board), 0)                      # no duplicates
        dates = ["2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09"]
        bars = {"ABC": (dates, [None] * 4, [99, 101, 104, 109], [97, 98, 99, 104], [98, 100.0, 103, 108], [1] * 4)}
        v = pp.board_log_refresh(log, bars)
        self.assertEqual(v["all"]["trades"], 1)
        self.assertIsNotNone(log["rows"][0]["r"])
        self.assertEqual(v["kinds"]["dv4"]["trades"], 1)

    def test_add_rule_exits(self):
        import pead_plus as pp
        from datetime import date as _d, timedelta as _td
        d0 = _d(2026, 10, 1)
        days = list(range(0, 40))
        closes = [100 + k * 0.1 for k in range(20)] + [90] * 20                  # falls under the stop on day 20
        it = {"symbol": "ABC", "plus": {"chart": {"from": d0.isoformat(), "days": days, "close": closes}}}
        rows = [{"symbol": "ABC", "entryDate": (d0 + _td(days=2)).isoformat(), "entryPrice": 100.2, "stop": 95.0, "r": 0.5}]
        tot = pp.add_rule_exits(rows, [it])
        self.assertIn("rule", rows[0])
        self.assertLess(rows[0]["rule"]["r"], 0)
        self.assertEqual(tot["trades"], 1)
        self.assertIsNone(pp.add_rule_exits([{"symbol": "NONE", "entryDate": "2026-10-03", "entryPrice": 1, "stop": 0.5}], [it]))

    def test_live_limit_swap_and_board_order(self):
        import live_prices as lp
        page = {"market": {"regime": "MIXED", "maxTrades": 2},
                "positions": [{"symbol": "OLD", "entryPrice": 100, "initialStop": 90, "sessionsHeld": 12, "lastClose": 102},
                              {"symbol": "WIN", "entryPrice": 100, "initialStop": 90, "sessionsHeld": 30, "lastClose": 140}]}
        msg = lp.limit_problem(page)
        self.assertTrue(msg and "sell OLD first" in msg[0])
        page["positions"][0]["sessionsHeld"] = 4
        self.assertIn("none to swap", lp.limit_problem(page)[0])
        board = {}
        from datetime import datetime as _dt
        lp.board_log_step(board, [{"symbol": "A", "kind": "dv4", "price": 10.0, "stop": 9.5, "evidence": None, "held": False}],
                          _dt(2026, 12, 7, 15, 10), "MIXED")
        self.assertNotIn("buyPrice", board["log"]["A:dv4"])
        lp.board_log_step(board, [{"symbol": "A", "kind": "dv4", "price": 10.2, "stop": 9.6, "evidence": None, "held": False}],
                          _dt(2026, 12, 7, 15, 16), "MIXED")
        self.assertEqual((board["log"]["A:dv4"]["buyPrice"], board["log"]["A:dv4"]["buyAt"]), (10.2, "15:16"))

    def test_empty_listing_is_asked_again(self):
        import pead_v2 as v
        ev = {"security": {"nseSymbol": "MCX"}, "nseResultListing": {"fetchedAt": "2026-11-12T16:45:26Z", "v": 2, "rows": []},
              "fields": {"revenue_cr": {"value": 765.6, "status": "OK", "source": "BSE_RESULTS_SNAPSHOT"}}}
        with mock.patch.object(v, "_known_illiquid", return_value=False):
            self.assertTrue(v._listing_empty_due(ev))
            ev["emptyListingRereads"] = 3
            self.assertFalse(v._listing_empty_due(ev))

    def test_page_wiring(self):
        import pead_plus as pp
        root = __import__("pathlib").Path(pp.__file__).parent
        js = (root / "intelligence.js").read_text()
        for x in ("evTag(P(it).evidence)", "plan.evidenceBlock", "boardRecord()", "Swap candidate", "S.data.exitsVsRule"):
            self.assertIn(x, js)
        src = (root / "pead_v2.py").read_text()
        for x in ("pead_plus.apply_evidence(items", '"boardLog": (darvas or {}).get("boardLog")', "pead_plus.add_rule_exits(_closed_, items)"):
            self.assertIn(x, src)


class WeakHandsTests(unittest.TestCase):
    """2.9.113 (owner, 5 Dec: "do what is better"): weak hands = waiting entry watch only, no A."""

    def test_weak_hands_block_and_cap(self):
        import pead_plus as pp
        def item(label, tier):
            return {"plus": {"hands": {"label": label}, "grade": {"tier": tier, "cons": []}, "plan": {"entry": 100, "sl": 92}}}
        items = [item("WEAK", "A"), item("MIXED", "A"), item("STRONG", "B"), item(None, "A"), {"plus": {"hands": {"label": "WEAK"}}}]
        self.assertEqual(pp.apply_hands(items), 1)
        self.assertEqual([i["plus"].get("grade", {}).get("tier") for i in items], ["B", "A", "B", "A", None])
        self.assertEqual([i["plus"].get("plan", {}).get("handsBlock") for i in items], [True, False, False, False, None])
        self.assertEqual(items[0]["plus"]["grade"]["handsCap"], "A")

    def test_alerts_skip_and_page_wired(self):
        import live_prices as lp
        it = {"symbol": "W", "plus": {"plan": {"signal": "ENTRY_PULLBACK", "entry": 100.0, "sl": 95.0, "handsBlock": True},
                                      "grade": {"tier": "B", "score": 70}, "liquidity": {"pass": True}}}
        self.assertEqual(lp.alerts_for({"items": [it], "positions": []}, {"W": {"price": 100.5}}), [])
        import pead_plus as pp
        root = __import__("pathlib").Path(pp.__file__).parent
        js = (root / "intelligence.js").read_text()
        self.assertIn("'Not weak hands'", js)
        self.assertIn("plan.handsBlock", js)
        self.assertIn("pead_plus.apply_hands(items)", (root / "pead_v2.py").read_text())


class MondayPageHealthTests(unittest.TestCase):
    """Monitoring 7 Dec: Monday 9:15 'PEAD page not updating' was a false alarm (page from Saturday's evening scan)."""

    def test_no_alarm_in_the_first_90_minutes_for_a_page_from_before_the_open(self):
        import live_prices as lp
        from datetime import datetime as _d
        sat = {"generatedAt": "2026-12-05T15:48:37Z"}                       # Saturday 21:18 IST
        self.assertEqual(lp.health_messages(_d(2026, 12, 7, 9, 15, tzinfo=lp.IST), sat, 0), [])
        self.assertEqual(lp.health_messages(_d(2026, 12, 7, 10, 40, tzinfo=lp.IST), sat, 0), [])
        self.assertEqual([k for k, *_ in lp.health_messages(_d(2026, 12, 7, 10, 50, tzinfo=lp.IST), sat, 0)], ["health:page"])
        today = {"generatedAt": "2026-12-07T04:00:00Z"}                     # 09:30 IST, then nothing
        self.assertEqual([k for k, *_ in lp.health_messages(_d(2026, 12, 7, 11, 5, tzinfo=lp.IST), today, 0)], ["health:page"])


class FourTabsVerdictTests(unittest.TestCase):
    """2.9.114 (owner, 7 Dec: "the webpage has so many confusions, so many things"): four tabs (Today, My trades,
    Stocks, Records), every older view kept as a sub-tab, and one verdict a stock with the phone alert's rules."""

    @staticmethod
    def _src():
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        return root, (root / "intelligence.js").read_text(encoding="utf-8"), (root / "index.html").read_text(encoding="utf-8")

    def test_four_tabs_and_every_old_view_kept(self):
        import re
        root, js, html = self._src()
        self.assertEqual(re.findall(r'data-top="(\w+)"', html), ["today", "trades", "stocks", "records"])
        self.assertNotIn('data-tab="', html)
        self.assertIn('id="subtabs"', html)
        self.assertEqual(html, (root / "intelligence.html").read_text(encoding="utf-8"))
        view_map = js[js.index("$('view').innerHTML = {"):]
        view_map = view_map[:view_map.index("}")]
        for k in ("today", "record", "screen", "setups", "radar", "trades", "darvas", "intraday", "watch", "sectors", "score", "health"):
            self.assertIn(f"{k}: view", view_map)
        subs = js[js.index("const SUBS = {"):js.index("const TOP_OF")]
        for k in ("screen", "radar", "setups", "darvas", "record", "score", "intraday", "watch", "sectors", "health"):
            self.assertIn(f"['{k}',", subs)
        self.assertIn("if (TOP_OF[hashTab]) S.tab = hashTab;", js)        # #today, #darvas, #intraday links from alerts
        self.assertIn("a[href^=\"#t-\"]", js)                          # a trade on Today opens My trades

    def test_buy_uses_the_alert_rules(self):
        import re
        import live_prices as lp
        _, js, _ = self._src()
        sig = set(re.findall(r"'(\w+)'", js[js.index("const BUY_SIG = new Set(["):js.index("]);", js.index("const BUY_SIG"))]))
        self.assertEqual(sig, set(lp.ENTRY_SIGNALS))
        body = js[js.index("  function verdict(it) {"):js.index("  const vPill")]
        self.assertIn("above > 3", body)
        self.assertEqual(lp.MAX_ABOVE_TRIGGER_PCT, 3.0)
        self.assertIn("risk > 10", body)
        self.assertEqual(lp.MAX_RISK_PCT, 10.0)
        self.assertIn("g.tier === 'B' && px(it).stage?.stage === 2", body)  # A, or B in Stage 2 (the alert's test)

    def test_verdict_cases(self):
        import json, shutil, subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        _, js, _ = self._src()
        src = js[js.index("  const BUY_SIG = new Set("):js.index("  const vPill")]
        sig_map = js[js.index("  const SIGNAL = {"):js.index("  const sig = it =>")]
        harness = """
const num = v => (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) ? null : Number(v);
const inr = v => 'Rs' + v; const dt = v => String(v); const evNum = x => `${x > 0 ? '+' : ''}${x}`;
const P = it => it.plus || {}; const px = it => P(it).price || {}; const liquidOk = it => P(it).liquidity?.pass !== false;
const HELD = new Set(['HELD']); const heldPos = it => HELD.has(it.symbol) ? { entryDate: '2026-12-01' } : null;
""" + sig_map + """
const sig = it => SIGNAL[it.plus?.plan?.signal || it.entrySignal] || ['?', 'pending'];
""" + src + """
const mk = (o) => ({ symbol: o.sym || 'X', priceContext: { lastClose: o.last ?? 102 },
  plus: { liquidity: { pass: true }, price: { stage: { stage: o.stage ?? 2 }, base_broken: !!o.broken },
          evidence: o.ev === null ? undefined : { score: o.ev ?? 2 }, grade: { tier: o.tier || 'A', score: 80, cons: ['c1'] },
          plan: Object.assign({ signal: o.signal || 'ENTRY_BREAKOUT', entry: 100, sl: 95 }, o.plan || {}) } });
const cases = {
  buy: mk({}), under: mk({ last: 98 }), past: mk({ last: 104 }), risk: mk({ plan: { sl: 80 } }),
  ev1: mk({ ev: 1, plan: { evidenceBlock: true } }), evneg: mk({ ev: -1 }), late: mk({ signal: 'ENTRY_TRIGGERED' }),
  hands: mk({ plan: { handsBlock: true } }), bear: mk({ plan: { regimeBlock: true } }), bNoStage2: mk({ tier: 'B', stage: 1 }),
  bStage2: mk({ tier: 'B' }), d: mk({ tier: 'D' }), broken: mk({ broken: true }), held: mk({ sym: 'HELD' }), watchBase: mk({ signal: 'WATCH', plan: { entry: null, sl: null } }),
};
const out = {}; for (const [k, it] of Object.entries(cases)) out[k] = verdict(it).slice(0, 1).concat(verdict(it)[2]);
console.log(JSON.stringify(out));
"""
        r = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        want = {"buy": ["Buy", "buy"], "under": ["Watch", "under"], "past": ["Watch", "past"], "risk": ["Watch", "risk"],
                "ev1": ["Avoid", "ev"], "evneg": ["Avoid", "ev"], "late": ["Avoid", "late"], "hands": ["Avoid", "hands"],
                "bear": ["Avoid", "bear"], "bNoStage2": ["Watch", "grade"], "bStage2": ["Buy", "buy"], "d": ["Avoid", "d"],
                "broken": ["Avoid", "broken"], "held": ["Held", "held"], "watchBase": ["Watch", "wait"]}
        self.assertEqual(got, want)

    def test_page_fixes_in_the_rule_check(self):
        _, js, _ = self._src()
        block = js[js.index("  function pretradeBlock(it) {"):js.index("  function card(it) {")]
        self.assertIn("num(p.live?.price)", block)                        # live.price (live.last was never set)
        self.assertIn("pos.length < maxT", block)                         # the gauge's limit, not a fixed 5
        self.assertNotIn("pos.length < 5", block)


class FastOpenRiskAppTests(unittest.TestCase):
    """2.9.115 (owner, 7 Dec): faster opening (the saved copy first), "if every stop hits" on My trades and Today,
    installable as an app. Display only."""

    @staticmethod
    def _src():
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        return root, (root / "intelligence.js").read_text(encoding="utf-8"), (root / "index.html").read_text(encoding="utf-8")

    def test_app_files(self):
        import json
        root, js, html = self._src()
        m = json.loads((root / "manifest.webmanifest").read_text(encoding="utf-8"))
        self.assertEqual((m["display"], m["start_url"], m["scope"]), ("standalone", "./", "./"))
        for ic in m["icons"]:
            self.assertTrue((root / ic["src"]).exists(), ic["src"])
        self.assertTrue(any(ic.get("purpose") == "maskable" for ic in m["icons"]))
        self.assertIn('<link rel="manifest" href="manifest.webmanifest">', html)
        self.assertIn('rel="apple-touch-icon" href="apple-touch-icon.png"', html)
        self.assertTrue((root / "apple-touch-icon.png").exists())
        sw = (root / "sw.js").read_text(encoding="utf-8")
        self.assertIn("u.pathname.endsWith('.json')) return;", sw)          # data never served from the app cache
        self.assertIn("e.respondWith(fetch(req)", sw)                         # network first
        self.assertIn("navigator.serviceWorker.register('sw.js')", js)
        self.assertEqual(html, (root / "intelligence.html").read_text(encoding="utf-8"))

    def test_saved_copy_first_then_fresh(self):
        _, js, _ = self._src()
        self.assertIn("caches.open(DATA_CACHE).then(c => c.match('page.json'))", js)
        self.assertIn("c.put('page.json', c2)", js)
        self.assertIn("if (!d || freshIn || S.data || !Array.isArray(d.items)) return;", js)   # fresh data always wins
        self.assertIn("S.data = d; S.saved = null;", js)
        self.assertIn("(S.saved ? '' : installBanner())", js)
        self.assertIn("document.addEventListener('visibilitychange'", js)       # an installed app refreshes on return
        self.assertIn("if (!first && S.data && !S.saved && d.generatedAt === S.data.generatedAt) return;", js)
        self.assertIn("Showing the copy saved on this phone", js)
        self.assertIn(".catch(err => { loading = false; return savedP.then(() => {", js)   # offline waits for the saved copy

    def test_stop_now_and_risk(self):
        import json, shutil, subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        _, js, _ = self._src()
        src = js[js.index("  const stopNow = p =>"):js.index("  const rupee = v =>")]
        harness = """
const num = v => (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) ? null : Number(v);
const Q = { A: 100, B: 10, C: 50 }; const qtyOf = s => Q[s] ?? null;
""" + src + """
const list = [
  { symbol: 'A', strategy: 'DARVAS', entryPrice: 100, initialStop: 90, swingStop: 90, trailStop: 95, last: 110 },
  { symbol: 'B', strategy: 'PEAD', entryPrice: 200, initialStop: 180, swingStop: 180, last: 190, oneRHit: false },
  { symbol: 'C', strategy: 'PEAD', entryPrice: 50, initialStop: 45, swingStop: 45, restStop: 52, last: 60, oneRHit: true },
  { symbol: 'D', strategy: 'PEAD', entryPrice: 10, initialStop: 9, swingStop: 9, last: 9.5 } ];
console.log(JSON.stringify({ stops: list.map(stopNow), r: riskNow(list) }));
"""
        r = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertEqual(got["stops"], [95, 180, 52, 9])
        o = got["r"]
        self.assertAlmostEqual(o["lose"], 100 * 15 + 10 * 10 + 50 * 8)          # today's price down to each stop
        self.assertAlmostEqual(o["end"], 100 * -5 + 10 * -20 + 50 * 2)          # stop minus buy price
        self.assertEqual(o["missing"], ["D"])
        self.assertAlmostEqual(o["rAt"], 15 / 10 + 10 / 20 + 8 / 5 + 0.5 / 1)

    def test_cap_is_per_trade(self):
        _, js, _ = self._src()
        block = js[js.index("  function tradesRisk(list) {"):js.index("  // 2.9.15: filings, deals, selling pressure")]
        self.assertNotIn("no new PEAD trades", block)                         # it compared ALL trades with one trade's cap
        self.assertIn("x.q * num(x.p.last) > cap * capPct / 100", block)
        self.assertIn("segBar + riskLine(list)", js)
        self.assertNotIn("${riskLine(pos, true)}", js)   # 2.9.173: the banner on every tab has it


class BuyWindowUiTests(unittest.TestCase):
    """2.9.116 (owner, 8 Dec, after outside feedback): price-time bar with a refresh button on Today (amber when the
    prices are older than 6 minutes in 3:05-3:25 pm), capital settings behind a gear, a data-health dot, and the 9:20
    intraday picks labelled as a separate paper test. Display only."""

    @staticmethod
    def _src():
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        return root, (root / "intelligence.js").read_text(encoding="utf-8"), (root / "index.html").read_text(encoding="utf-8")

    def test_price_bar_and_refresh(self):
        _, js, _ = self._src()
        self.assertIn("const win = tradingDay && hm >= 905 && hm <= 925, stale = win && (ageM === null || ageM > 6);", js)  # istHM = minutes
        self.assertIn("return pxbar + glance + tipBox() + (todo ? trades : '') + `<div class=\"td-cols\"><div class=\"td-main\">${segBar}${body}</div><aside class=\"td-side\">${todo ? '' : trades}</aside></div>` + more;", js)   # 2.9.118 order
        self.assertIn("loadFresh(false, true); pullLive(false, true)", js)
        self.assertIn("cache: bust ? 'reload' : 'no-cache'", js)                # the button skips every cache

    def test_gear_dot_and_intraday_note(self):
        root, js, html = self._src()
        self.assertIn('id="gear"', html)
        self.assertIn('id="hdot"', html)
        self.assertIn("S.tab === 'setups' || S.gear", js)
        self.assertIn("$('hdot').addEventListener('click', () => go('health'));", js)
        self.assertIn("hd.className = 'hdot ' + (st === 'FAIL' ? 'bad' : '');", js)  # only a failure turns it red
        self.assertIn("Separate paper test, not your swing rules.", js)
        self.assertEqual(html, (root / "intelligence.html").read_text(encoding="utf-8"))


class MobilePolishTests(unittest.TestCase):
    """2.9.117 (owner, 8 Dec): mobile polish, no logic change."""

    def test_polish(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        js = (root / "intelligence.js").read_text(encoding="utf-8"); html = (root / "index.html").read_text(encoding="utf-8")
        self.assertEqual(js.count("act ${/^Hold/.test(a[0]) ? '' : a[1]}"), 3)   # Hold is plain on Today, My trades and (2.9.157) the trade card
        self.assertIn(".appbar{position:static", html)                            # only the tab bar stays pinned
        self.assertIn(".tabs.top4{position:sticky;top:0", html)
        self.assertIn(".bl-sym{white-space:nowrap;text-overflow:ellipsis", html)   # DYNAMATECH no longer breaks mid-word
        self.assertIn('class="wrow"', js)                                         # Watch list: one row a stock
        self.assertEqual(html, (root / "intelligence.html").read_text(encoding="utf-8"))


class BuyListTests(unittest.TestCase):
    """2.9.118 (owner, 8 Dec: "one section where things ready for buying, near entry, watching"): one Buy list on Today."""

    def test_buy_list(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        js = (root / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("Ready to buy, 3:15-3:25 pm", js)
        self.assertIn("grp(2, 'v-watch', `Near entry, ${when}`", js)
        self.assertIn("grp(3, 'v-held', 'Watching'", js)
        self.assertIn("(gap <= 2 ? nearL : watchL)", js)                       # Darvas: in the zone or within 2%
        self.assertIn("(gap <= 3 ? nearL : watchL)", js)                       # PEAD: within 3% under the trigger
        self.assertIn("return pxbar + glance + tipBox() + (todo ? trades : '') + `<div class=\"td-cols\"><div class=\"td-main\">${segBar}${body}</div><aside class=\"td-side\">${todo ? '' : trades}</aside></div>` + more;", js)


class BuyListPeadTests(unittest.TestCase):
    """2.9.119 (owner, 8 Dec: "not just Darvas, PEAD too"): PEAD setups that ran past the buy zone are on the Buy list,
    and each group shows PEAD and Darvas separately so PEAD is never pushed off by Darvas rows."""

    def test_pead_in_buy_list(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("wRow(it.symbol, 'PEAD pullback', `Buy zone", js)
        self.assertIn("if (e === null || sl === null || !l || l <= e * 1.03) return;", js)
        self.assertIn("['PEAD', 'Darvas'].map(k =>", js)


class NewsWatchlistTests(unittest.TestCase):
    """2.9.120 (owner, 8 Dec: "he goes through all the news ... kindly tell me what can we do"): exchange business news
    on the page, and the owner's own watchlist zones with phone alerts. Neither is a rule signal."""

    def test_catalyst_kind(self):
        import pead_plus as pp
        self.assertEqual(pp.catalyst_kind("Bagging/Receiving of orders/contracts - Order from NHAI worth Rs 450 Cr"), "ORDER")
        self.assertEqual(pp.catalyst_kind("Investor Presentation for Investor Day 2026 with FY29 guidance"), "GUIDANCE")
        self.assertEqual(pp.catalyst_kind("Commissioning of new capacity at Gujarat plant"), "EXPANSION")
        self.assertEqual(pp.catalyst_kind("Acquisition of 51% stake in XYZ Ltd"), "DEAL")
        self.assertEqual(pp.catalyst_kind("Credit Rating - CARE upgrades rating to AA"), "RATING")
        for routine in ("Analysts/Institutional Investor Meet/Con. Call Updates", "Closure of Trading Window",
                        "Financial Results for the quarter ended September 30, 2026", "Credit Rating - CRISIL reaffirms; outlook stable"):
            self.assertIsNone(pp.catalyst_kind(routine), routine)

    def test_merge_and_view(self):
        import pead_plus as pp
        from datetime import date
        old = [{"id": "1", "at": "2026-11-25T10:00", "isin": "INE1", "kind": "ORDER", "text": "old"},
               {"id": "2", "at": "2026-12-07T10:00", "isin": "INE1", "kind": "ORDER", "text": "keep"}]
        new = [{"id": "2", "at": "2026-12-07T10:00", "isin": "INE1", "kind": "ORDER", "text": "keep"},
               {"id": "3", "at": "2026-12-08T11:00", "isin": "INE2", "kind": "DEAL", "text": "new"}]
        rows = pp.catalyst_merge(old, new, date(2026, 12, 8))
        self.assertEqual([r["id"] for r in rows], ["3", "2"])                 # 7 days kept, duplicates once, newest first
        view = pp.catalyst_view(rows, {"INE2": "ABC"})
        self.assertEqual([(v["symbol"], v["kind"]) for v in view], [("ABC", "DEAL")])   # only stocks on the page

    def test_catalyst_scan_with_a_mocked_exchange(self):
        import json, tempfile
        from pathlib import Path
        from unittest import mock
        import pead_v2 as pv
        from datetime import datetime, timedelta, timezone
        d0 = (datetime.now(timezone(timedelta(hours=5, minutes=30))) - timedelta(days=1)).date().isoformat()   # 2.9.157: was a fixed 8 Dec date that aged out of the scan window
        rows = [{"NEWSID": "n1", "SCRIP_CD": "500001", "NEWSSUB": "Bagging of order worth Rs 300 Cr", "HEADLINE": "",
                 "NEWS_DT": f"{d0}T11:05:00", "ATTACHMENTNAME": "a.pdf", "SLONGNAME": "ABC Ltd"},
                {"NEWSID": "n2", "SCRIP_CD": "500001", "NEWSSUB": "Closure of Trading Window", "NEWS_DT": f"{d0}T11:06:00"}]

        class FakeBse:
            def __init__(self, ctx): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def all_announcements(self, a, b, seen, max_pages=25): return rows, "ref"

        class FakeStore:
            def all(self): return [{"security": {"bseCode": "500001", "isin": "INE000A01001"}}]

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "catalysts.json"
            with mock.patch.object(pv, "CATALYST_PATH", path), mock.patch.object(pv, "BSEAdapter", FakeBse):
                out = pv.catalyst_scan(FakeStore(), None)
                again = pv.catalyst_scan(FakeStore(), None)                 # read ids are not added twice
            doc = json.loads(path.read_text())
        self.assertEqual(out["new"], 1)
        self.assertEqual(again["new"], 0)
        self.assertEqual([(r["isin"], r["kind"]) for r in doc["rows"]], [("INE000A01001", "ORDER")])
        self.assertTrue(doc["rows"][0]["url"].endswith("/a.pdf"))

    def test_watch_commands_and_zone_alert(self):
        import json, tempfile
        from datetime import date
        from pathlib import Path
        from unittest import mock
        import telegram_bot as tg
        import live_prices as lp
        with tempfile.TemporaryDirectory() as tmp:
            wl = Path(tmp) / "watchlist.json"
            with mock.patch.object(tg, "WATCHLIST", wl):
                r, ch = tg.watch_command(["/watch", "paragmilk", "300", "290", "support", "zone"], date(2026, 12, 8))
                self.assertTrue(ch)
                self.assertEqual(json.loads(wl.read_text())["rows"][0] | {}, {"symbol": "PARAGMILK", "low": 290.0, "high": 300.0, "note": "support zone", "added": "2026-12-08"})
                self.assertIn("PARAGMILK", tg.watch_command(["/watchlist"], date(2026, 12, 8))[0])
                self.assertEqual(lp.zone_alerts({"PARAGMILK": {"price": 305.0}}), [])
                al = lp.zone_alerts({"PARAGMILK": {"price": 296.5}})
                self.assertEqual(al[0][0], "PARAGMILK:zone")
                self.assertIn("not a rule signal", al[0][2])
                self.assertFalse(tg.watch_command(["/watch", "X", "abc", "1"], date(2026, 12, 8))[1])
                self.assertTrue(tg.watch_command(["/unwatch", "PARAGMILK"], date(2026, 12, 8))[1])
                self.assertEqual(json.loads(wl.read_text())["rows"], [])

    def test_page_and_workflow(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        js = (root / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("['news', 'News']", js)
        self.assertIn("news: viewNews", js)
        self.assertIn("seg === 'news' ? `<section class=\"td-sec\">${policyCard(false)}${newsGrp}${driverGroup()}</section>`", js)
        self.assertIn("News is information, not a buy signal.", js)
        wf = (root / ".github/workflows/live.yml").read_text(encoding="utf-8")
        self.assertIn("master/watchlist.json", wf)
        self.assertIn("page-more.json", wf)
        self.assertIn('"master/watchlist.json"', (root / "live_prices.py").read_text(encoding="utf-8"))


class ReactingNewsTests(unittest.TestCase):
    """2.9.121 (owner, 8 Dec: "give such stocks only"): only news the market is acting on, by default."""

    def test_reacting_filter(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("const REACT_PCT = 3, REACT_VOL = 1.5;", js)
        self.assertIn("ch >= REACT_PCT && (vx === null || vx >= REACT_VOL)", js)
        self.assertIn("const cats = reactingNews();", js)                      # Today shows the reacting ones only
        self.assertIn("<details class=\"td\"><summary>All business news, last 7 days", js)


class DriversTests(unittest.TestCase):
    """2.9.122: global drivers (gold, silver, copper, crude, DXY, rupee...) kept daily; links are measured."""

    def test_driver_moves_and_refresh(self):
        import json, tempfile
        from pathlib import Path
        from unittest import mock
        import pead_plus as pp, pead_v2 as pv
        mv = pp.driver_moves({"GC=F": [["2026-12-01", 100], ["2026-12-02", 102]], "SI=F": [["2026-12-02", 1]]}, dict(pp.DRIVERS))
        self.assertEqual([(m["name"], m["chgPct"]) for m in mv], [("Gold", 2.0)])    # one close only: left out
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "drivers.json"
            with mock.patch.object(pv, "DRIVERS_PATH", path), mock.patch.object(pv, "yf", None):
                self.assertEqual(pv.refresh_drivers(), {})                       # no yfinance: nothing written, no error
            self.assertFalse(path.exists())


class DriversPageTests(unittest.TestCase):
    """2.9.123: global drivers on Today and Stocks -> Global, measured links only."""

    def test_page(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("['drivers', 'Global']", js)
        self.assertIn("drivers: viewDrivers", js)
        self.assertIn("${newsGrp}${driverGroup()}", js)
        self.assertIn("Measured, not assumed, and not a buy signal.", js)


class CatalystCategoryTests(unittest.TestCase):
    """2.9.124: BSE returns nothing for an all-category announcement request; read per category."""

    def test_reads_each_category(self):
        import pead_v2 as pv
        calls = []

        class Client:
            def announcements(self, page_no, from_date, to_date, category="-1"):
                calls.append((category, page_no))
                return {"Table": [{"NEWSID": f"{category}-{page_no}"}]} if page_no == 1 else {"Table": []}

        class Ctx:
            class raw:
                @staticmethod
                def save(*a): return "ref"
            class log:
                @staticmethod
                def write(**k): pass

        a = pv.BSEAdapter(Ctx()); a.client = Client()
        rows, _ = a.all_announcements(None, None, set())
        self.assertEqual(sorted({c for c, _ in calls}), ["Company Update", "Corp. Action"])
        self.assertEqual(len(rows), 2)


class FillVsSignalTests(unittest.TestCase):
    """2.9.125 (owner, 9 Dec): fill vs signal price on My trades, display only."""

    def test_signal_recorded_and_shown(self):
        from datetime import date
        from pathlib import Path
        import telegram_bot as tg
        doc = {"positions": []}
        tg.apply_action(doc, "bought|ABC|dv4", 100.0, date(2026, 12, 9), {"sl": 95.0})
        self.assertEqual(doc["positions"][0]["signalPrice"], 100.0)
        tg.apply_fill(doc, "ABC", 100.4, date(2026, 12, 9))
        self.assertEqual((doc["positions"][0]["entryPrice"], doc["positions"][0]["signalPrice"]), (100.4, 100.0))
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("if (seg === 'risk') return segBar + riskLine(list) + tradesRisk(list) + heatBlock(list) + slipLine(list) + globalBlock();", js)
        self.assertIn('"signalPrice": _num(pos.get("signalPrice"))', (Path(__file__).resolve().parents[1] / "pead_plus.py").read_text(encoding="utf-8"))


class SectorStocksTests(unittest.TestCase):
    """2.9.126 (owner, 9 Dec: "sectors, I can't go through stocks, kindly add them")."""

    def test_sector_and_industry_lists(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("${sectorStocks(r.sector, S.open.has('secall:' + r.sector))}</td></tr>` : ''}`).join('')}", js)   # rotation rows open
        self.assertIn("segBar + industryMovers() + heatMap() + industryTable()", js)
        self.assertIn('data-act="open-stock"', js)
        self.assertIn("return ['No setup now', 'v-avoid'];", js)                         # not "Avoid" for strong stocks


class PatternColumnTests(unittest.TestCase):
    """2.9.127 (owner, 9 Dec: show Humble / Ziddi / Darvas / PEAD patterns in the sector lists)."""

    def test_pattern_state_needs_history(self):
        import pead_plus
        self.assertEqual(pead_plus.pattern_state(["2026-01-01"] * 50, [1.0] * 50, [1.0] * 50, [1.0] * 50, [1.0] * 50), [])

    def test_pattern_state_shape_on_a_trend(self):
        import math
        import pead_plus
        n = 320
        c = [100 * (1.004 ** i) * (1 + 0.03 * math.sin(i / 4)) for i in range(n)]
        h = [x * 1.01 for x in c]
        l = [x * 0.99 for x in c]
        d = [f"d{i:04d}" for i in range(n)]
        out = pead_plus.pattern_state(d, c, h, l, c)
        self.assertIsInstance(out, list)
        for r in out:
            self.assertIn(r["pattern"], ("Humble", "Ziddi"))
            self.assertIn(r["state"], ("today", "recent", "forming"))
            self.assertLess(r["stop"], r["trigger"])
            self.assertLessEqual(r["riskPct"], pead_plus.PATTERN_MAX_RISK_PCT)

    def test_engine_and_page_wiring(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        eng = (root / "pead_v2.py").read_text(encoding="utf-8")
        self.assertIn('"patterns": patterns', eng)
        self.assertIn("pead_plus.pattern_state(*bars)", eng)
        js = (root / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("${patternCell(it)}", js)
        self.assertIn("function patternTags(it)", js)
        self.assertIn("data-act=\"patf\"", js)
        self.assertIn("not in your Buy list", js)


class RsBadgeTests(unittest.TestCase):
    """2.9.128 (owner, 9 Dec: mark RS 90+ Darvas stocks vividly, drop nothing)."""

    def test_badges_everywhere_darvas_shows(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        js = (root / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("v >= 90 ? 2 : v >= 85 ? 1 : 0", js)
        self.assertIn("${resBadge(x.sym)}${rsBadge(x.sym)}<span class=\"dv-px n\">", js)          # ready to buy (2.9.173: industry and range behind More) (2.9.150: RS on every row; 2.9.154: industry rank, no Heating tag)
        self.assertIn("${/^Darvas/.test(kind) ? rsBadge(sym, true) : ''}</div>", js)        # near entry / watching
        self.assertIn("rsLevel(b.w.r.symbol) - rsLevel(a.w.r.symbol)", js)             # Darvas tab: strongest first
        self.assertIn("<b class=\"dv-name\">${esc(r.symbol)}</b>${rsBadge(r.symbol, true)}", js)
        self.assertNotIn("rsLevel(x.symbol) >= ", js)                                  # nothing filtered out
        html = (root / "index.html").read_text(encoding="utf-8")
        self.assertIn(".tag.rs90{", html)
        self.assertIn(".tag.rs85{", html)


class DarvasStoryTests(unittest.TestCase):
    """2.9.129 (owner, 9 Dec: "clumsy ... when did the breakout happen ... make it a 10 EMA reversal")."""

    def test_story_cards(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("function dvLive(r, dv)", js)
        self.assertIn("['Breakout', x.hit ? dt(x.hit.date) : ''], ['Pullback to the 10 EMA', ''], ['10 EMA reversal', '3:15 pm']", js)
        self.assertIn("label: 'In the buy zone: reversal possible'", js)
        self.assertIn("RS needs 6 months of prices", js)                             # why some stocks have no RS
        self.assertIn("const x = dvLive(r, dv); if (x.key === 'fail' || x.key === 'off') return;", js)


class PatternBoardTests(unittest.TestCase):
    """2.9.130 (owner, 9 Dec: "tell me where exactly they are"): all Humble / Ziddi stocks at the top of Sectors."""

    def test_board(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertNotIn("${patternBoard()}", js)   # 2.9.139: Humble & Ziddi list removed (owner)
        self.assertIn("data-act=\"patboard-all\"", js)
        self.assertIn("S.open.add('patboard')", js)


class RawLiveTests(unittest.TestCase):
    """2.9.131 (owner, 9 Dec 3:08 pm: prices 21 minutes old): live.json also read straight from the repository."""

    def test_raw_live(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("https://raw.githubusercontent.com/rajpurohitchethan-ai/pead-scanner/main/live.json", js)
        self.assertIn("Promise.allSettled([rawLive(), getJson('live.json', bust)])", js)
        self.assertIn("gap = hm >= 895 && hm <= 930 ? 2 : 5", js)


class SectorPatternChipsTests(unittest.TestCase):
    """2.9.132 (owner, 9 Dec: "sectors: Darvas 4%, PEAD has no sense; give pattern options")."""

    def test_chips_and_plain_words(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("const PAT_KINDS = ['PEAD', 'Darvas pullback', 'Darvas breakout'];", js)
        self.assertIn("S.patF = pf_.dataset.v; render();", js)
        self.assertIn("Not a buy yet: wait for the pullback to the 10 EMA.", js)
        self.assertIn("even in trending sectors with RS 90+", js)


class IndustryHeatTests(unittest.TestCase):
    """2.9.133 (owner, 9 Dec: industries heating up when a leader jumps or locks in its upper circuit)."""

    def _bars(self, n=40, jump_at=None, chg=0.12, volx=4.0, at_high=False):
        d = [f"2026-11-{i:02d}" if i < 31 else f"2026-12-{i - 30:02d}" for i in range(1, n + 1)]
        c, v = [100.0], [1000.0]
        for i in range(1, n):
            c.append(c[-1] * (1 + (chg if i == jump_at else 0.001)))
            v.append(1000.0 * (volx if i == jump_at else 1))
        h = [x if (at_high and i == jump_at) else x * 1.01 for i, x in enumerate(c)]
        l = [x * 0.99 for x in c]
        return d, c[:], h, l, c, v

    def test_spark_and_industry(self):
        import pead_plus as pp
        a = pp.heat_stock_state(*self._bars(jump_at=38))
        self.assertEqual(len(a["sparks"]), 1)
        self.assertFalse(a["sparks"][0]["circuit"])
        b = pp.heat_stock_state(*self._bars(jump_at=38, chg=0.05, at_high=True))
        self.assertTrue(b["sparks"][0]["circuit"])                     # 5% upper-circuit lock on 3x volume
        q = pp.heat_stock_state(*self._bars(jump_at=38, chg=0.05))
        self.assertEqual(q["sparks"], [])                              # 5% without closing at the high: no spark
        quiet = pp.heat_stock_state(*self._bars())
        H = pp.industry_heat({"A": a, "B": quiet, "C": quiet}, {"A": "Cyber", "B": "Cyber", "C": "Other"})
        self.assertEqual([h["industry"] for h in H], ["Cyber"])
        self.assertEqual({p["symbol"] for p in H[0]["peers"]}, {"A", "B"})
        ch, log = pp.heat_log_merge([], H, {"B": 92})
        self.assertTrue(ch)
        self.assertEqual(log[0]["peers"], [{"symbol": "B", "dist10": quiet["dist10"], "close": quiet["close"], "rs": 92}])
        self.assertFalse(pp.heat_log_merge(log, H, {})[0])            # logged once

    def test_page_wiring(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        js = (root / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("const hot = heatCard(false);", js)
        self.assertIn("if (seg === 'hot') return segBar + heatCard(true);", js)
        self.assertIn("const it = indTag(sym), ft = factTags(sym);", js)   # 2.9.173: industry rank behind More
        self.assertIn("Watch, not a buy.", js)
        eng = (root / "pead_v2.py").read_text(encoding="utf-8")
        self.assertIn('"industryHeat": pead_plus.industry_heat(ih_states, ih_ind)', eng)
        self.assertIn('HEAT_LOG_PATH = Path("master/heat_log.json")', eng)


class HeatDarvasOnlyTests(unittest.TestCase):
    """2.9.134 (owner, 10 Dec: "consider the Darvas 4% rule only")."""

    def test_only_darvas_peers(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("x.kind === 'Darvas pullback' || (x.kind === 'Darvas breakout' && x.c !== 'bad')", js)
        self.assertIn("Heating industries: Darvas stocks to watch", js)
        self.assertIn("if (!p.spark && r && r.watch && !L.some(x => x.p.symbol === p.symbol)) L.push({ p, h, r });", js)


class FilingTextTests(unittest.TestCase):
    """2.9.135: filing PDFs of open trades saved as text for the news checks."""

    def _pdf(self, text):
        # minimal one-page PDF with a text layer
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
                b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
                b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
                b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
        out, offs = b"%PDF-1.4\n", []
        for i, o in enumerate(objs, 1):
            offs.append(len(out))
            out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
        x = len(out)
        out += f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode()
        out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offs)
        out += f"trailer << /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF".encode()
        return out

    def test_saves_text_retries_and_prunes(self):
        import tempfile, pead_v2 as pv
        from pathlib import Path
        from datetime import datetime
        tmp = Path(tempfile.mkdtemp())
        old_dir, old_master = pv.FILING_TEXT_DIR, pv.MASTER_DIR
        pv.MASTER_DIR, pv.FILING_TEXT_DIR = tmp / "master", tmp / "master" / "filing_text"
        try:
            (pv.FILING_TEXT_DIR / "SOLD").mkdir(parents=True)
            (pv.FILING_TEXT_DIR / "SOLD" / "x.txt").write_text("old")
            good = "https://nsearchives.nseindia.in/corporate/DYN_Cyber_Incident.pdf"
            bad = "https://nsearchives.nseindia.in/corporate/DYN_Other.pdf"
            cache = {"symbols": {"DYN": {"filings": [
                {"at": "2026-12-09T22:37:23+05:30", "kind": "OTHER", "text": "Cyber incident", "url": good},
                {"at": "2026-12-08T10:00:00+05:30", "kind": "ORDER", "text": "Order", "url": bad},
                {"at": "2026-12-08T10:00:00+05:30", "kind": "ORDER", "text": "No file", "url": "https://x/corporate/null"}]}}}
            calls = []
            def fetch(url):
                calls.append(url)
                if url == bad:
                    raise ConnectionError("blocked")
                return self._pdf("Ransomware attack on certain IT assets; operations continue without disruption.")
            now = datetime(2026, 12, 10, 8, 0, tzinfo=pv.IST)
            st = pv.refresh_filing_texts(cache, {"DYN"}, fetch=fetch, now=now)
            self.assertEqual((st["saved"], st["failed"]), (1, 1))
            self.assertFalse((pv.FILING_TEXT_DIR / "SOLD").exists())          # no longer held
            f0 = cache["symbols"]["DYN"]["filings"][0]
            self.assertEqual(f0["textStatus"], "OK")
            body = (tmp / f0["textFile"]).read_text()
            self.assertIn("Ransomware attack", body)
            self.assertIn("Source: " + good, body)
            # filings list rebuilt by the next watch refresh: the index restores the marks, no re-download
            cache["symbols"]["DYN"]["filings"] = [dict(r) for r in cache["symbols"]["DYN"]["filings"]]
            for r in cache["symbols"]["DYN"]["filings"]:
                r.pop("textStatus", None); r.pop("textFile", None)
            calls.clear()
            pv.refresh_filing_texts(cache, {"DYN"}, fetch=fetch, now=now)
            self.assertEqual(calls, [bad])                                     # only the failed one retried
            self.assertEqual(cache["symbols"]["DYN"]["filings"][0]["textStatus"], "OK")
            for _ in range(3):
                pv.refresh_filing_texts(cache, {"DYN"}, fetch=fetch, now=now)
            self.assertEqual(cache["symbols"]["DYN"]["texts"]["DYN_Other.txt"]["tries"], pv.FILING_TEXT_MAX_TRIES)
            # 45 days later the text is removed
            later = datetime(2027, 2, 1, 8, 0, tzinfo=pv.IST)
            cache["symbols"]["DYN"]["filings"] = []
            pv.refresh_filing_texts(cache, {"DYN"}, fetch=fetch, now=later)
            self.assertEqual(cache["symbols"]["DYN"]["texts"], {})
            self.assertFalse((tmp / f0["textFile"]).exists())
        finally:
            pv.FILING_TEXT_DIR, pv.MASTER_DIR = old_dir, old_master

    def test_doc_name_and_hosts(self):
        import pead_v2 as pv
        self.assertEqual(pv.filing_doc_name("https://nsearchives.nseindia.in/corporate/A B(1).pdf"), "A_B_1_.txt")
        self.assertIsNone(pv.filing_doc_name("https://nsearchives.nseindia.in/corporate/null"))
        self.assertEqual(pv._filing_url_variants("https://nsearchives.nseindia.in/c/x.pdf")[1],
                         "https://nsearchives.nseindia.com/c/x.pdf")
        self.assertEqual(pv.pdf_to_text(b"%PDF-1.4 garbage"), "")


class DarvasZone25Tests(unittest.TestCase):
    """2.9.135 (owner, 10 Dec 2026: change the 10 EMA zone from 2% to 2.5%)."""

    def test_zone(self):
        import pead_plus as pp
        self.assertEqual(pp.DARVAS_ZONE_PCT, 2.5)
        # a close 2.3% above the 10 EMA, touched, upper half, risk inside 5%: allowed now (was refused at 2%)
        r = pp.darvas_v2_setup(100.0, 99.0, 95.0, 90.0, 110.0, 101.0, 102.6, 100.5, 102.3, True, True)
        self.assertTrue(r["ok"], r)
        r = pp.darvas_v2_setup(100.0, 99.0, 95.0, 90.0, 110.0, 101.0, 103.2, 100.5, 103.0, True, True)
        self.assertFalse(r["ok"])
        self.assertIn("3.0% above the 10 EMA (max 2.5%)", r["why"])


class PolicyNewsTests(unittest.TestCase):
    """2.9.136 (owner, 10 Dec: read policy news and point at the industries it moves; light version)."""

    def test_match_parse_merge(self):
        import pead_plus as pp
        self.assertEqual(pp.policy_match("EU Council authorises signature of the India-EU free trade agreement"), ["trade"])
        self.assertEqual(pp.policy_match("DAC approves capital acquisition proposals for the armed forces"), ["defence"])
        self.assertEqual(pp.policy_match("Defence Minister attends Navy Day celebrations"), [])
        self.assertEqual(pp.policy_match("RBI keeps repo rate unchanged"), ["rates"])
        x = ("<rss><channel><item><title>Govt imposes anti-dumping duty on steel</title><link>http://a</link>"
             "<pubDate>Wed, 09 Dec 2026 10:00:00 +0530</pubDate></item><item><title>Sports meet</title></item></channel></rss>")
        r = pp.policy_parse_rss(x, "PIB")
        self.assertEqual(len(r), 2)
        m = pp.policy_merge([], r, "2026-12-10")
        self.assertEqual([(y["title"], y["themes"]) for y in m], [("Govt imposes anti-dumping duty on steel", ["dumping"])])
        self.assertEqual(pp.policy_merge(m, r, "2026-12-10"), m)               # no duplicates
        self.assertEqual(pp.policy_merge(m, [], "2027-01-05"), [])            # older than 21 days drops
        self.assertEqual(pp.policy_parse_rss("not xml", "X"), [])
        ch, log = pp.policy_log_merge([], m, {"dumping": [{"symbol": "A", "rs": 95}]})
        self.assertTrue(ch)
        self.assertEqual(log[0]["stocks"], [{"symbol": "A", "rs": 95}])
        self.assertFalse(pp.policy_log_merge(log, m, {})[0])
        self.assertEqual([e["date"] for e in pp.events_view("2026-12-10")][:1], ["2026-12-16"])

    def test_wiring(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        eng = (root / "pead_v2.py").read_text(encoding="utf-8")
        self.assertIn('"policy": policy,', eng)
        self.assertIn("policy_scan()", eng)
        js = (root / "intelligence.js").read_text(encoding="utf-8")
        self.assertIn("${policyCard(false)}${newsGrp}", js)
        self.assertIn("if (seg === 'policy') return segBar + policyCard(true);", js)
        self.assertIn("Where to look, not a buy", js)


class DashboardCleanupTests(unittest.TestCase):
    """2.9.138 (owner, 11 Dec): cleaner page; sports trade headlines are not policy news."""
    def test_sports_trade_deal_is_not_policy(self):
        import pead_plus as pp
        self.assertEqual(pp.policy_match("DC-RR Jaiswal trade deal 'unlikely' to go through, Rahul offered captaincy"), [])
        self.assertIn("trade", pp.policy_match("EU Council clears India trade deal for signing on December 16"))
        rows = pp.policy_merge([], [{"title": "IPL trade deal: Jaiswal to DC", "date": "2026-12-10", "themes": ["trade"]}], "2026-12-11")
        self.assertEqual(rows, [])

    def test_page_has_glance_and_hints(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        js = (root / "intelligence.js").read_text(encoding="utf-8")
        html = (root / "index.html").read_text(encoding="utf-8")
        self.assertIn('class="glance"', js)
        self.assertIn("function hint(", js)
        self.assertIn("td-cols", js)
        self.assertIn("function segs(key, list, def)", js)                 # 2.9.139: section pills
        self.assertIn("segs('today', [['buy', 'Buy list'", js)
        self.assertIn("segs('trades', [['open', 'Open trades'", js)
        self.assertIn("RSMAP_N !== nIt", js)                               # RS map rebuilt when page-more arrives
        self.assertIn(".glance{", html)
        self.assertIn("details.hint", html)


class ScreenerLookTests(unittest.TestCase):
    """2.9.141 (owner, 13 Dec): ScreeningMantis-style look; display only, no rule reads it."""
    def test_look_and_content(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        js = (root / "intelligence.js").read_text(encoding="utf-8")
        html = (root / "index.html").read_text(encoding="utf-8")
        self.assertEqual(html, (root / "intelligence.html").read_text(encoding="utf-8"))
        self.assertIn('id="istrip"', html)                                 # market strip under the bar
        self.assertIn("--brand:#0F5E45", html)
        self.assertIn(".tabs.top4 .tab[aria-selected=\"true\"]{background:var(--brand)", html)
        self.assertIn(".scr tr.scr-grp th{top:auto", html)                 # group band does not stick over the column heads
        self.assertIn("$('istrip').innerHTML", js)
        self.assertIn("class=\"mh\"", js)                                  # market-health tiles
        self.assertIn("<thead>${scrGroups(cols)}<tr>", js)                  # 2.9.149: core columns by default
        self.assertIn("<b class=\"mv ${cls(it.priceContext?.resultDayPct)}\">", js)
        self.assertIn('<a href="#record" data-go="record">Gauge details and the rules</a>', js)


class TrendAndStripTests(unittest.TestCase):
    """2.9.142 (owner, 13 Dec: "start with all three"): EMA-distance chips, RS history and the broad
    indices in the market strip. Display only: rsRating and every rule stay as they were."""

    def frame(self, n=200):
        import numpy as np
        import pandas as pd
        c = np.linspace(100, 200, n)
        return pd.DataFrame({"Date": pd.date_range("2026-01-01", periods=n, freq="B"), "Open": c, "High": c + 1,
                             "Low": c - 1, "Close": c, "Volume": [1000] * n})

    def test_rs_scores_from_the_frame(self):
        import pead_plus
        x = pead_plus.extended_features(self.frame(), None, released=False)
        sc = x["rs_scores"]
        self.assertEqual(len(sc), pead_plus.RS_HIST_POINTS)                 # 200 sessions cover 8 weeks back
        self.assertAlmostEqual(sc[0], 2 * x["ret_63d_pct"] + x["ret_126d_pct"], places=1)
        self.assertEqual(len(pead_plus.extended_features(self.frame(140), None, released=False)["rs_scores"]), 3)
        self.assertIn("ema50", pead_plus.PAGE_PRICE_KEEP)
        self.assertNotIn("rs_scores", pead_plus.PAGE_PRICE_KEEP)            # the page gets the ranks, not the scores

    def item(self, sym, now, past):
        return {"symbol": sym, "plus": {"price": {"ret_63d_pct": now, "ret_126d_pct": now,
                                                  "rs_scores": [3 * now] + [past] * (pead_plus_points() - 1)}}}

    def test_history_ranks_each_week_and_keeps_today(self):
        import pead_plus
        items = [self.item("RISER", 30, -10), self.item("FALLER", -10, 30), self.item("MID", 5, 5)]
        pead_plus.rs_ratings(items)
        h = {i["symbol"]: i["plus"]["rsHist"] for i in items}
        self.assertEqual(len(h["RISER"]), pead_plus.RS_HIST_POINTS)
        self.assertEqual(h["RISER"][0], 1)                                   # weakest eight weeks ago
        self.assertEqual(h["RISER"][-1], items[0]["plus"]["rsRating"])      # ends on today's rating
        self.assertEqual(h["FALLER"][0], 99)

    def test_too_few_scores_gives_no_history(self):
        import pead_plus
        items = [self.item("A", 1, 1), self.item("B", 2, 2)] + [
            {"symbol": f"N{i}", "plus": {"price": {"ret_63d_pct": i, "ret_126d_pct": i}}} for i in range(10)]
        pead_plus.rs_ratings(items)
        self.assertTrue(all(i["plus"].get("rsHist") is None for i in items))   # 2 of 12 rebuilt: wait
        self.assertIsNotNone(items[0]["plus"]["rsRating"])                  # the rating itself is untouched

    def test_index_strip(self):
        import pead_plus
        s = {"NIFTY 50": {"dates": [f"d{i:02d}" for i in range(30)], "closes": [100 + i for i in range(30)]},
             "NIFTY MIDCAP 150": {"dates": ["a", "b"], "closes": [1, 2]}}
        out = pead_plus.index_strip(s, ("NIFTY 50", "NIFTY MIDCAP 150", "NIFTY SMALLCAP 250"))
        self.assertEqual([r["name"] for r in out], ["NIFTY 50"])           # short or missing series left out
        self.assertEqual(out[0]["last"], 129)
        self.assertAlmostEqual(out[0]["chg1dPct"], 0.78, places=2)

    def test_strip_indices_fetched_first(self):
        import pead_v2
        self.assertEqual(pead_v2.STRIP_INDICES, ("NIFTY 50", "NIFTY MIDCAP 150", "NIFTY SMALLCAP 250"))

        class Store:
            def all(self):
                return []
        self.assertEqual(pead_v2.sector_index_names(Store()), list(pead_v2.STRIP_INDICES))

    def test_page_strings(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        js = (root / "intelligence.js").read_text(encoding="utf-8")
        html = (root / "index.html").read_text(encoding="utf-8")
        self.assertEqual(html, (root / "intelligence.html").read_text(encoding="utf-8"))
        self.assertIn("${trendBlock(it)}", js)
        self.assertIn("['rs4w', 'RS change 4 wk', rs4w]", js)
        self.assertIn("['rsup', 'RS rising',", js)
        self.assertIn("(r.strip || [])", js)
        self.assertIn(".emc{", html)
        self.assertIn(".rs-spark polyline{", html)


def pead_plus_points():
    import pead_plus
    return pead_plus.RS_HIST_POINTS


class RsHistoryRebuildTests(unittest.TestCase):
    """2.9.142: stored price features without rs_scores are rebuilt once by the end-of-day replay."""

    def test_stock_without_rs_scores_is_rebuilt(self):
        import pead_v2 as p
        day = {"date": date(2026, 12, 11), "nse": {"A": [1, 1, 1, 1, 1, 1]}, "bse": {}, "provisional": False}
        old = {"eventId": "OLD", "plus": {"price": {"last_session": "2026-12-11", "ema50": 1.0}, "eodRev": p.EOD_REPLAY_REV}}
        new = {"eventId": "NEW", "plus": {"price": {"last_session": "2026-12-11", "ema50": 1.0, "rs_scores": [1.0], "rsl": None, "adr20": None},
                                          "eodRev": p.EOD_REPLAY_REV}}
        store = mock.Mock()
        store.all.return_value = [old, new]
        with mock.patch.object(p, "load_eod", return_value=[day]), \
                mock.patch.object(p, "dashboard_activity", return_value=True), \
                mock.patch.object(p, "close_only_range", return_value=False), \
                mock.patch.object(p, "_built_before_official", return_value=False), \
                mock.patch.object(p, "rebuild_plus_from_raw", return_value=True) as rb:
            p.replay_eod(store, budget_seconds=60)
        self.assertEqual([c.args[1]["eventId"] for c in rb.call_args_list], ["OLD"])

class TradeChartTests(unittest.TestCase):
    """2.9.146 (owner, 13 Dec: "why can't I see chart"): My trades and Darvas watch cards draw a chart."""

    def js(self):
        return (Path(__file__).resolve().parent.parent / "intelligence.js").read_text()

    def test_trade_card_draws_its_own_chart(self):
        s = self.js()
        view = s[s.index("function viewTrades()"):s.index("function signalOf(")]
        self.assertIn("${tradeChart(p)}", view)
        self.assertIn("function tradeChart(p)", s)
        self.assertIn("stopNow(p)", s[s.index("function tradeChart(p)"):s.index("function tradeChart(p)") + 800])

    def test_darvas_watch_card_has_chart_toggle(self):
        s = self.js()
        card = s[s.index("function dvCard("):s.index("const RS_NOTE")]
        self.assertIn("dvChart(r, z)", card)
        self.assertIn('class="dvc"', card)

    def test_plain_chart_unchanged_without_override(self):
        s = self.js()
        self.assertIn("function chart(it, h = 120, ov = null, big = false)", s)
        self.assertIn("const plan = ov || P(it).plan || {};", s)


class ChartActionSectorTests(unittest.TestCase):
    """2.9.147 (owner, 13 Dec: "All three"): full-size chart with 10/20/50 EMA, the "Needs a look" strip and line
    distances, and the sector board (RS 4w, sectors held). Display only."""

    def js(self):
        return (Path(__file__).resolve().parent.parent / "intelligence.js").read_text()

    def test_chart_seed_rebuilds_exact_emas(self):
        import pandas as pd
        import pead_plus as pp
        n = 140
        closes = [100 + (i % 9) * 1.7 + i * 0.3 for i in range(n)]
        f = pd.DataFrame({"Date": pd.bdate_range("2026-05-04", periods=n), "Open": closes, "High": [c + 1 for c in closes],
                          "Low": [c - 1 for c in closes], "Close": closes, "Volume": [1000] * n})
        cf = pp._clean(f)
        ch = pp._chart(cf, None)
        self.assertEqual(set(ch["emaSeed"]), {"10", "20", "50"})
        for span in (10, 20, 50):
            a, e = 2 / (span + 1), ch["emaSeed"][str(span)]
            for c in ch["close"][1:]:
                e = a * c + (1 - a) * e
            want = cf["Close"].ewm(span=span, adjust=False).mean().iloc[-1]
            self.assertAlmostEqual(e, want, delta=0.05)

    def test_short_history_still_seeds(self):
        import pandas as pd
        import pead_plus as pp
        f = pd.DataFrame({"Date": pd.bdate_range("2026-08-03", periods=30), "Open": [10.0] * 30, "High": [10.5] * 30,
                          "Low": [9.5] * 30, "Close": [10.0] * 30, "Volume": [1000] * 30})
        ch = pp._chart(pp._clean(f), None)
        self.assertEqual(ch["emaSeed"]["50"], 10.0)

    def test_small_chart_opens_big_chart(self):
        s = self.js()
        self.assertIn('data-act="big-chart"', s)
        self.assertIn("function openBig(sym, ovRaw)", s)
        self.assertIn("openBig(bc.dataset.sym, bc.dataset.ov)", s)
        big = s[s.index("function chart(it, h = 120, ov = null, big = false)"):s.index("function openBig(")]
        self.assertIn("emaLine(closes, n, (c.emaSeed || {})[n])", big)

    def test_action_strip_and_gaps(self):
        s = self.js()
        self.assertIn("function lineGaps(p)", s)
        self.assertIn("actionStrip()", s[s.index("function render()"):s.index("function go(tab")])
        self.assertEqual(s.count("gapText(lineGaps(p))"), 2)        # My trades and Today
        strip = s[s.index("function actionStrip()"):s.index("function tradeAction(p)")]
        self.assertIn("['today', 'trades'].includes(S.tab)", strip)

    def test_sector_board(self):
        s = self.js()
        heat = s[s.index("function heatMap()"):s.index("function industryMovers()")]
        self.assertIn("RS 4w", heat)
        self.assertIn("heldSectors()", heat)
        self.assertIn('class="sboard"', heat)

    def test_trade_card_shows_rs_history(self):
        s = self.js()
        view = s[s.index("function viewTrades()"):s.index("function signalOf(")]
        self.assertIn("trendBlock(it)", view)


class PageReview154Tests(unittest.TestCase):
    """2.9.154 (owner, 15 Dec: "Build both"): display fixes from the 15 Dec page review; no rule changed."""

    def js(self):
        from pathlib import Path
        return (Path(__file__).resolve().parents[1] / "intelligence.js").read_text(encoding="utf-8")

    def test_industry_rank_replaces_heating_tag(self):
        js = self.js()
        self.assertIn("function indRank(sym)", js)
        self.assertIn("Industry ${r.rank} of ${r.n}", js)
        self.assertNotIn("heatTag(x.sym)", js)
        self.assertNotIn("heatTag(r.symbol)", js)
        self.assertNotIn("+ heatTag(sym)", js)

    def test_sector_tables_sort_by_stage2_share(self):
        js = self.js()
        self.assertIn("const sorted = rows.slice().sort((a, b) => small(a) - small(b) || s2p(b) - s2p(a)", js)   # 2.9.163: under 5 stocks last
        self.assertIn("${sorted.map(r => {", js)
        self.assertIn(".sort((a, b) => b.s2 / b.n - a.s2 / a.n || (b.rs ?? 0) - (a.rs ?? 0));", js)

    def test_darvas_wording(self):
        js = self.js()
        self.assertIn("`only at ${w(z.low)}`", js)
        self.assertNotIn("the today's zone", js)
        self.assertNotIn("Closed inside the ${sw === 'today' ? \"today's\"", js)
        self.assertIn("riskTxt(num(z.riskPct), 5)", js)   # 2.9.173: risk in the levels line
        self.assertIn("% at this price)", js)

    def test_my_trades_old_news_and_result_day_low(self):
        js = self.js()
        self.assertIn("function freshNote(n)", js)
        self.assertIn("${freshNote(p.notes) ? noteBlock(p.notes) : ''}", js)
        self.assertIn("p.strategy !== 'DARVAS' && num(p.resultDayLow) !== null", js)

    def test_screener_default_filters(self):
        js = self.js()
        self.assertIn("'{\"stage2\":true,\"rs80\":true,\"e50\":true}'", js)
        self.assertIn("store.set('scr2', JSON.stringify(st", js)
        self.assertNotIn("store.set('scr', ", js)


class ShareConsolidationTests(unittest.TestCase):
    """2.9.155 (evening check, 15 Dec): CCAVENUE's 10:1 consolidation (13.83 on 12 Oct -> open 135.65, close 130.05 on
    19 Oct) was read as a price rise: run-up +788%, RS rating 98, Stage 2 on a stock in a Stage 4 downtrend."""

    def _frame(self, opens, lows, closes):
        import pandas as pd
        days = pd.date_range("2026-10-08", periods=len(closes), freq="B")
        return pd.DataFrame({"Date": days, "Open": opens, "High": [c * 1.05 for c in closes], "Low": lows,
                             "Close": closes, "Volume": [1000.0] * len(closes)})

    def test_consolidation_scales_the_old_prices_up(self):
        import pead_plus as pp
        out = pp.adjust_corporate_actions(self._frame([15, 14.9, 14, 135.65], [14.8, 14.7, 13.8, 122.42], [15.02, 14.9, 13.83, 130.05]))
        self.assertEqual(out.attrs["corporateActions"][0]["factor"], 10.0)
        self.assertAlmostEqual(out["Close"].iloc[2], 138.3)
        self.assertAlmostEqual(out["Volume"].iloc[2], 100.0)
        self.assertAlmostEqual(out["Close"].iloc[3], 130.05)

    def test_other_jumps_are_left_alone(self):
        import pead_plus as pp
        for o, l, c in ((418.7, 418.7, 454.05), (1600.0, 1500.0, 2305.0), (285.0, 284.0, 2846.0)):   # +60%, 8x, touched the old price
            out = pp.adjust_corporate_actions(self._frame([280, 281, 284, o], [279, 280, 283, l], [281, 282, 284.6, c]))
            self.assertEqual(out["Close"].iloc[0], 281)

    def test_stored_chart_with_the_step_is_rebuilt(self):
        import pead_v2 as v
        self.assertTrue(v._unadjusted_consolidation({"chart": {"close": [14.9, 13.83, 130.05, 123.66]}}))
        self.assertFalse(v._unadjusted_consolidation({"chart": {"close": [149.0, 138.3, 130.05, None]}}))
        self.assertFalse(v._unadjusted_consolidation({}))
        src = Path(v.__file__).read_text(encoding="utf-8")
        body = src[src.index("def replay_eod("):]
        self.assertLess(body.index("_unadjusted_consolidation(plus)"), body.index('plus.get("eodTried") == signature'))


class OffRulePhoneAlertTests(unittest.TestCase):
    """2.9.155: phone messages for an off-rule trade use the exit the owner set (the lines My trades has shown since
    2.9.149), not the PEAD stop / +1R plan (CMLL, bought 14 Dec)."""

    def pos(self, **kw):
        return {"symbol": "CMLL", "setup": "Off-rule by the owner's choice", "strategy": "PEAD", "entryPrice": 596.23,
                "initialStop": 547.24, "oneR": 645.22, "oneRHit": False, "ema10": 573.06, "ema20": 559.44, "last": 594.2, **kw}

    def test_lines(self):
        import live_prices as lp
        act = lambda price, **kw: lp.off_rule_action(self.pos(**kw), price)[0]
        self.assertEqual([act(x) for x in (594.2, 570.0, 555.0, 540.0)], ["HOLD", "HALF", "ALL", "EXIT"])
        part = [{"fraction": 0.5}]
        self.assertEqual([act(x, partialExits=part) for x in (570.0, 555.0)], ["HOLD", "REST"])
        self.assertIn("no data yet", lp.off_rule_action(self.pos(ema10=None, ema20=None), 594.2)[1])
        self.assertIsNone(lp.off_rule_action(self.pos(setup="PEAD pullback entry"), 570.0))
        self.assertIsNone(lp.off_rule_action(self.pos(strategy="DARVAS"), 570.0))

    def test_messages(self):
        import live_prices as lp
        page = {"positions": [self.pos()], "items": []}
        self.assertIn("SELL HALF: CMLL", lp.close_summary(page, {"CMLL": {"price": 570.0}})[1])
        self.assertIn("Hold: CMLL", lp.close_summary(page, {"CMLL": {"price": 650.0}})[1])     # no PEAD +1R step
        got = lp.alerts_for(page, {"CMLL": {"price": 570.0}})
        self.assertEqual(got[0][0], "CMLL:half")
        self.assertIn("your own exit says sell half", got[0][2])
        self.assertEqual(lp.alerts_for(page, {"CMLL": {"price": 594.2}}), [])


class ScanChainRobustTests(unittest.TestCase):
    """2.9.155: on 15 Dec one empty GitHub answer while queuing the next run marked a good scan as failed (phone
    message) and stopped the chain; the 14:50 live price check ran 21 hours late."""

    def test_queue_step_retries_and_starts_the_watchdog(self):
        y = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "scan.yml").read_text(encoding="utf-8")
        step = y[y.index("- name: Queue the next run"):y.index("- name: Tell the owner when the scan breaks")]
        self.assertIn("for i in 1 2 3 4; do", step)
        self.assertIn("Could not queue the next run after 4 tries", step)
        self.assertIn("live_watchdog.yml/dispatches", step)

    def test_runs_are_counted_from_the_list(self):
        # GitHub's total_count said 4-7 runs were active while it listed none: the next scan was not queued
        y = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "scan.yml").read_text(encoding="utf-8")
        self.assertNotIn("'.total_count'", y)
        self.assertEqual(y.count("--jq '.workflow_runs | length'"), 4)


class StopWordingTests(unittest.TestCase):
    """2.9.155: "1% under the result-day low" only when the stop really is that (CMLL: stop 547.24, low 516.00)."""

    def test_note(self):
        import pead_plus as pp
        src = Path(pp.__file__).read_text(encoding="utf-8")
        self.assertIn("if low and abs(stop0 / (low * 0.99) - 1) <= 0.005 else", src)


class HalfYearRefiledTests(unittest.TestCase):
    """2.9.159: KRISHNADEF's Q2 FY27 XBRL held half-year figures only; the company refiled both files with the
    quarter on 16 Dec; nothing in the scheduler asks for such a refiling. 45 others (PATANJALI, TVSHLTD,
    MOIL ...) sat in group D with a listing 1-6 weeks old, so a corrected filing would never be seen."""

    def _ev(self, listing_days=10, asked_days=10, issues=("HALF_YEAR_ONLY", "NO_QUARTER_CONTEXT_FOR_PERIOD")):
        from datetime import timedelta as _td
        now = p.now_ist()
        ago = lambda n: (now - _td(days=n)).isoformat()
        f = lambda x: {"value": x, "status": "OK"}
        return {"eventId": "E|2026-09-30", "period": {"end": "2026-09-30"},
                "security": {"nseSymbol": "ABC", "symbol": "ABC", "sector": "FMCG"},
                "fields": {"results_released": f(True), "result_date": f((now - _td(days=40)).date().isoformat()),
                           "revenue_cr": f(100.0), "pat_cr": f(10.0), "sector": f("FMCG")},
                "plus": {"price": {"last_session": now.date().isoformat()}},
                "xbrlNoQuarter": ["https://x/C.xml", "https://x/S.xml"], "yoyRereads": 2,
                "nseResultListing": {"v": 2, "fetchedAt": ago(listing_days), "rows": [
                    {"periodEnd": "2026-09-30", "basis": "CONSOLIDATED", "cumulative": False, "xbrlUrl": "https://x/C.xml"},
                    {"periodEnd": "2026-09-30", "basis": "STANDALONE", "cumulative": False, "xbrlUrl": "https://x/S.xml"}]},
                "fetch": {"NSE_RESULT_LISTING": {"lastAttempt": ago(asked_days)}, "NSE_XBRL": {"lastAttempt": ago(listing_days)}},
                "financialSnapshots": {"NSE_XBRL": {"documentUrl": "https://x/S.xml",
                                                    "validation": {"status": "REJECTED", "issues": list(issues)}}}}

    def test_listing_is_asked_again_weekly(self):
        self.assertFalse(p._yoy_reread_due(self._ev()))                       # nothing new in the cached listing
        self.assertTrue(p._half_year_refile_due(self._ev()))
        self.assertEqual(p.enrichment_group(self._ev()), ("A", 3))
        self.assertFalse(p._half_year_refile_due(self._ev(listing_days=3, asked_days=3)))

    def test_no_loop_and_only_half_year_documents(self):
        self.assertFalse(p._half_year_refile_due(self._ev(asked_days=0)))     # a failed ask waits a day
        self.assertFalse(p._half_year_refile_due(self._ev(issues=())))        # a quarterly filing was read
        ev = self._ev(); ev["security"] = {"bseCode": "500001"}
        self.assertFalse(p._half_year_refile_due(ev))


class QuarterHoldsHalfYearTests(unittest.TestCase):
    """2.9.160: MTARTECH's refiled Q2 FY27 XBRL (12 Dec 2026) has the April-September figures in the quarter's
    context: revenue 767.49 Cr = the year to date, PAT 110.06 Cr = the year to date, though April-June alone was
    360.7 Cr. The card showed revenue +466% and profit +2,298%."""
    from datetime import date as _d
    Q2, Q1 = _d(2026, 9, 30), _d(2026, 6, 30)

    def _v(self, **kw):
        v = {"revenue_cr": 767.49, "ytd_revenue_cr": 767.49, "pat_cr": 110.06, "ytd_pat_cr": 110.06,
             "revenue_qoq_pct": 112.76, "pat_qoq_pct": 117.92, "revenue_yoy_pct": 466.02}
        v.update(kw)
        return v

    def test_half_year_in_the_quarter_column_is_withheld(self):
        r = p.validate_financial_snapshot(self._v(), "NSE_XBRL", self.Q2)
        self.assertEqual(r["status"], "REJECTED")
        self.assertIn("QUARTER_EQUALS_YTD", r["issues"])

    def test_real_cases_are_kept(self):
        ok = lambda v, pe: "QUARTER_EQUALS_YTD" not in p.validate_financial_snapshot(v, "NSE_XBRL", pe)["issues"]
        self.assertTrue(ok(self._v(), self.Q1))                                       # April-June: the same by definition
        self.assertTrue(ok(self._v(revenue_qoq_pct=None), self.Q2))                   # no revenue in April-June (JKSHAH)
        self.assertTrue(ok(self._v(revenue_qoq_pct=-28.74), self.Q2))                 # below last quarter: not a half-year (HILINFRA)
        self.assertTrue(ok(self._v(revenue_cr=406.8, pat_cr=59.5), self.Q2))

    def test_a_corrected_filing_is_looked_for(self):
        ev = HalfYearRefiledTests()._ev(issues=("QUARTER_EQUALS_YTD",))
        self.assertTrue(p._half_year_refile_due(ev))


class CutOffEodFileTests(unittest.TestCase):
    """2.9.161 (evening check, 17 Dec 2026): NSE's end-of-day file fetched at
    18:08 IST was cut off at HEALTHCARE (1,252 stocks, normally about 3,450).
    "1,000+ stocks" let it through as the official file, so every stock from
    HEALTHX to Z got BSE's row on its NSE history: JYOTICNC's volume 33,364
    against a usual 5 lakh (0.06x), 787 liquid stocks the same. The 4% screen,
    breadth and the buy board read those volumes."""

    HEAD = ("SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, "
            "TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER\n")

    def _csv(self, n):
        return self.HEAD + "".join(f"S{i:04d}, EQ, 17-Dec-2026, 100, 100, 102, 99, 101, 101, 100, 5000, 5, 10, 2500, 50\n" for i in range(n))

    def _run(self, today, served):
        """Nine full stored days, `today` as the stored 17 Dec file, NSE serving `served` stocks."""
        import tempfile
        from datetime import datetime
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = datetime(2026, 12, 17, 20, 30, tzinfo=p.IST)
            row = [100.0, 102.0, 99.0, 101.0, 100.0, 5000.0]
            wanted = p.eod_wanted_sessions(now, set(), 10)
            for d in wanted[:-1]:
                (root / f"{d}.json").write_text(json.dumps({"date": str(d), "nse": {f"S{i:04d}": row for i in range(3450)},
                                                           "bse": {"1": row}, "deliv": {"S0001": 50.0}}))
            if today is not None:
                (root / f"{wanted[-1]}.json").write_text(json.dumps({"date": str(wanted[-1]), "bse": {"1": row}, **today}))
            with mock.patch.object(p, "EOD_DIR", root), mock.patch.object(p, "EOD_SESSIONS", 10), \
                    mock.patch.object(p, "eod_wanted_sessions", return_value=wanted), \
                    mock.patch.object(p.time, "sleep"), \
                    mock.patch.object(p, "_eod_get", return_value=self._csv(served)) as get:
                stats = p.refresh_eod(now)
                health = p.eod_file_health(root)
            f = root / f"{wanted[-1]}.json"
            p._EOD_CACHE.clear()
            return stats, json.loads(f.read_text()) if f.exists() else None, get.call_count, health

    def _rows(self, n):
        return {f"S{i:04d}": [100.0, 102.0, 99.0, 101.0, 100.0, 5000.0] for i in range(n)}

    def test_cut_off_file_is_not_stored_and_the_provisional_close_stays(self):
        stats, day, _, health = self._run({"nse": self._rows(1500), "provisional": "UPSTOX"}, 1252)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual((day["provisional"], len(day["nse"])), ("UPSTOX", 1500))
        self.assertTrue(health["ok"])                                   # provisional is labelled as such, not a cut-off file

    def test_stored_cut_off_file_is_replaced_and_stamped(self):
        _, day, calls, health = self._run({"nse": self._rows(1252), "deliv": {"S0001": 50.0}}, 3450)
        self.assertEqual((len(day["nse"]), calls), (3450, 1))
        self.assertTrue(day["repairedAt"])
        self.assertTrue(health["ok"])

    def test_stored_cut_off_file_is_kept_when_the_exchange_still_serves_it(self):
        _, day, _, health = self._run({"nse": self._rows(1252), "deliv": {"S0001": 50.0}}, 1252)
        self.assertEqual(len(day["nse"]), 1252)
        self.assertNotIn("repairedAt", day)
        self.assertFalse(health["ok"])                                  # the self-check names it

    def test_full_file_is_not_fetched_again(self):
        _, day, calls, _ = self._run({"nse": self._rows(3400), "deliv": {"S0001": 50.0}}, 3450)
        self.assertEqual((len(day["nse"]), calls), (3400, 0))

    def test_histories_built_on_the_cut_off_file_are_rebuilt_once(self):
        from datetime import date as _d
        def ev(at):
            return {"eventId": at, "plus": {"computedAt": at, "eodTried": "2026-12-17", "eodRev": p.EOD_REPLAY_REV,
                                            "price": {"last_session": "2026-12-17", "ema50": 1.0, "rs_scores": [], "rsl": None, "adr20": None}}}
        before, after = ev("2026-12-17T13:30:00Z"), ev("2026-12-17T17:30:00Z")
        days = [{"date": _d(2026, 12, 17), "nse": {}, "bse": {}, "provisional": False, "repairedAt": "2026-12-17T22:00:00+05:30"}]
        store = mock.Mock()
        store.all.return_value, store.value.return_value = [before, after], None
        with mock.patch.object(p, "load_eod", return_value=days), mock.patch.object(p, "dashboard_activity", return_value=True), \
                mock.patch.object(p, "close_only_range", return_value=False), \
                mock.patch.object(p, "rebuild_plus_from_raw", return_value=True) as rb:
            p.replay_eod(store, budget_seconds=60)
            self.assertEqual([c[0][1] for c in rb.call_args_list], [before])
            p.replay_eod(store, budget_seconds=60)
            self.assertEqual(rb.call_count, 1)

    def test_self_check_fails_on_a_cut_off_file(self):
        import pead_plus as pp
        from datetime import date as _d
        def status(eod):
            a = pp.self_audit([], {"asOf": "2026-12-17"}, {"eodFile": eod}, _d(2026, 12, 17))
            return next(c["status"] for c in a["checks"] if c["check"].startswith("End-of-day file"))
        self.assertEqual(status({"date": "2026-12-17", "nse": 1252, "typical": 3451, "ok": False}), "FAIL")
        self.assertEqual(status({"date": "2026-12-17", "nse": 3450, "typical": 3451, "ok": True}), "OK")


class HistoryLeavesEodWindowTests(unittest.TestCase):
    """2.9.162 (evening check, 17 Dec 2026): saved NSE histories are extended by
    the daily files only while no session is missing between their last bar and
    the first stored day. The window rolls (30 sessions): on 17 Dec it dropped
    3 Nov and every history ending 2 Nov froze there. PHOENIXLTD (result
    reaction 2 Nov) then looked as if its reaction day were today and went on
    tomorrow's buy board as a day-2 entry. About 700 liquid stocks would have
    frozen over the next two weeks."""

    def _days(self, n=30, start="2026-11-04"):
        import pandas as pd
        return [{"date": d.date(), "nse": {"ABC": [1] * 6}, "bse": {}, "provisional": False} for d in pd.bdate_range(start, periods=n)]

    def _ev(self, fetched, **kw):
        return {"eventId": "ABC|2026-09-30", "period": {"end": "2026-09-30"}, "security": {"nseSymbol": "ABC", "symbol": "ABC", "sector": "IT"},
                "fields": {"results_released": {"value": True, "status": "OK"}, "result_date": {"value": "2026-10-20", "status": "OK"},
                           "revenue_cr": {"value": 1.0, "status": "OK"}, "pat_cr": {"value": 1.0, "status": "OK"},
                           "revenue_yoy_pct": {"value": 1.0, "status": "OK"}, "pat_yoy_pct": {"value": 1.0, "status": "OK"},
                           "avg_turnover_20d_cr": {"value": 50.0, "status": "OK"}, "last_price": {"value": 500.0, "status": "OK"}},
                "plus": {"price": {"last_session": "2026-12-15"}},
                "fetch": {"PRICE_HISTORY": {"lastSuccess": fetched, "lastAttempt": fetched}}, **kw}

    def test_due_before_the_history_falls_out_of_the_window(self):
        with mock.patch.object(p, "load_eod", return_value=self._days()):
            self.assertTrue(p._history_leaves_window(self._ev("2026-11-05T10:00:00Z")))
            self.assertTrue(p._history_leaves_window(self._ev("2026-10-20T10:00:00Z")))       # already out
            self.assertFalse(p._history_leaves_window(self._ev("2026-12-01T10:00:00Z")))
            ev = self._ev("2026-11-05T10:00:00Z")
            ev["fetch"]["PRICE_HISTORY"]["lastAttempt"] = p.iso_now()                          # failed just now: wait a day
            self.assertFalse(p._history_leaves_window(ev))
            self.assertFalse(p._history_leaves_window({**self._ev("2026-11-05T10:00:00Z"), "security": {"bseCode": "500001"}}))

    def test_settled_row_moves_up_for_the_refresh(self):
        with mock.patch.object(p, "load_eod", return_value=self._days()), mock.patch.object(p, "_listing_empty_due", return_value=False):
            today, last = date(2026, 12, 15), date(2026, 12, 15)
            self.assertEqual(p.enrichment_group(self._ev("2026-11-05T10:00:00Z"), today, last, set()), ("A", 3))
            self.assertEqual(p.enrichment_group(self._ev("2026-12-01T10:00:00Z"), today, last, set())[0], "D")

    def test_frozen_history_is_never_a_day_two_entry(self):
        import pead_plus as pp
        import pandas as pd
        n = 60
        dates = [d.date().isoformat() for d in pd.bdate_range(end="2026-11-02", periods=n)]
        c = [100.0] * (n - 1) + [104.0]
        bars = (dates, c, [x * 1.01 for x in c], [x * 0.99 for x in c], c, [5_000_000.0] * n)
        self.assertIsNotNone(pp.d2_candidate("X", *bars, "2026-11-02", latest="2026-11-02"))
        self.assertIsNone(pp.d2_candidate("X", *bars, "2026-11-02", latest="2026-12-17"))

    def test_scan_leaves_frozen_histories_out(self):
        self.assertTrue(p._bars_current("2026-12-17", "2026-12-17"))
        self.assertTrue(p._bars_current("2026-12-14", "2026-12-17"))                           # did not trade for a few days
        self.assertFalse(p._bars_current("2026-11-02", "2026-12-17"))
        self.assertFalse(p._bars_current(None, "2026-12-17"))


class SectorIndexArchiveFallbackTests(unittest.TestCase):
    """2.9.181 (evening check, 1 Jan 2027): NSE's website answered non-JSON to the sector-index history calls
    (JSONDecodeError, NSE switched off) and the 18:51 IST answer still ended on 31 Dec, so every sector index
    stayed a session behind while NIFTY 500 got 1 Jan from the archive (2.9.101). The same archive file
    (ind_close_all) carries every index's close; sector series are now filled from it too."""

    SAMPLE = ('Index Name,Index Date,Open Index Value,High Index Value,Low Index Value,Closing Index Value,Points Change,Change(%)\n'
              'Nifty 50,01-01-2027,25300.0,25350.0,25200.0,25275.50,-34.4,-0.14\n'
              'Nifty Pharma,01-01-2027,31300.0,31500.0,31200.0,31410.25,120.0,0.38\n')

    def _series(self):
        from datetime import date, timedelta
        start = date(2026, 11, 1)
        dates = [(start + timedelta(days=i)).isoformat() for i in range(61)]        # to 31 Dec
        self.assertEqual(dates[-1], "2026-12-31")
        return {"NIFTY PHARMA": {"dates": list(dates), "closes": [31000.0] * 61, "fetchedOn": "2027-01-01"},
                "NIFTY 50": {"dates": list(dates), "closes": [25000.0] * 61, "fetchedOn": "2027-01-01"},
                "NIFTY NOTINFILE": {"dates": list(dates), "closes": [100.0] * 61, "fetchedOn": "2027-01-01"}}

    def test_fill_adds_the_missing_close_once_per_file(self):
        import pead_v2 as p
        from datetime import datetime
        from unittest import mock
        cache = {"series": self._series(), "failed": {}}
        got = []
        def fake_get(url):
            got.append(url)
            return self.SAMPLE
        with mock.patch.object(p, "_eod_get", side_effect=fake_get), \
                mock.patch.object(p, "is_trading_day", side_effect=lambda d: d.weekday() < 5):
            early = p.fill_sector_indices_from_archive(cache, now=datetime(2027, 1, 1, 16, 0, tzinfo=p.IST))
            self.assertEqual(early, 0)
            self.assertEqual(got, [])                                           # today's file not out before 17:30
            n = p.fill_sector_indices_from_archive(cache, now=datetime(2027, 1, 1, 21, 0, tzinfo=p.IST))
        self.assertEqual(n, 2)
        self.assertEqual(got, ["https://nsearchives.nseindia.com/content/indices/ind_close_all_01012027.csv"])  # one file for all
        s = cache["series"]
        self.assertEqual(s["NIFTY PHARMA"]["dates"][-1], "2027-01-01")
        self.assertEqual(s["NIFTY PHARMA"]["closes"][-1], 31410.25)
        self.assertEqual(s["NIFTY PHARMA"]["archiveFilled"], ["2027-01-01"])
        self.assertEqual(s["NIFTY 50"]["closes"][-1], 25275.50)
        self.assertEqual(s["NIFTY NOTINFILE"]["dates"][-1], "2026-12-31")        # not in the file: left alone, never guessed
        self.assertEqual(s["NIFTY PHARMA"]["fetchedOn"], "2027-01-01")            # website retry clock untouched
        with mock.patch.object(p, "_eod_get", side_effect=RuntimeError("404")), \
                mock.patch.object(p, "is_trading_day", side_effect=lambda d: d.weekday() < 5):
            self.assertEqual(p.fill_sector_indices_from_archive({"series": self._series()},
                                                                now=datetime(2027, 1, 1, 21, 0, tzinfo=p.IST)), 0)

    def test_refresh_uses_the_archive_when_the_website_fails(self):
        import pead_v2 as p
        from datetime import datetime
        from unittest import mock
        cache = {"series": self._series(), "failed": {}}
        saved = {}
        class Broken:
            def __init__(self, ctx): pass
            def __enter__(self): raise RuntimeError("Expecting value")
            def __exit__(self, *a): return False
        now = datetime(2027, 1, 1, 21, 0, tzinfo=p.IST)
        with mock.patch.object(p, "load_sector_indices", return_value=cache), \
                mock.patch.object(p, "sector_index_names", return_value=["NIFTY 50", "NIFTY PHARMA"]), \
                mock.patch.object(p, "NSEAdapter", Broken), \
                mock.patch.object(p, "now_ist", return_value=now), \
                mock.patch.object(p, "_eod_get", return_value=self.SAMPLE), \
                mock.patch.object(p, "is_trading_day", side_effect=lambda d: d.weekday() < 5), \
                mock.patch.object(p, "json_dump_atomic", side_effect=lambda path, obj: saved.update(obj=obj)):
            out = p.refresh_sector_indices(store=None, ctx=None)
        self.assertEqual(out["series"]["NIFTY PHARMA"]["dates"][-1], "2027-01-01")
        self.assertEqual(saved["obj"]["series"]["NIFTY 50"]["closes"][-1], 25275.50)
