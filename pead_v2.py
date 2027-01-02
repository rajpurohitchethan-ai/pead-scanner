#!/usr/bin/env python3
"""
PEAD Engine v2 — persistent Indian earnings-event engine.

Design goals
============
* Treat each earnings event as permanent state, keyed by security + fiscal period.
* Never overwrite a verified value with None or with a failed fetch.
* Save raw official result responses for replay/debugging.
* Keep a daily fetch log so endpoint failures are visible.
* Separate source data from derived PEAD calculations.
* Publish data.json/intelligence.json only after data-quality gates pass.
* Prefer exchange data; use Yahoo only as a fallback for price/valuation.

This file deliberately does NOT import scan.py, qualify.py, or pead_intelligence.py.
It can run beside the old system until the v2 workflow is proven stable.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import time
import traceback
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urljoin
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

import pead_plus

# Optional third-party dependencies. Self-test and bootstrap remain usable even
# before the GitHub workflow installs the network packages.
try:
    import pandas as pd
except Exception:  # pragma: no cover
    pd = None

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

try:
    import yfinance as yf
except Exception:  # pragma: no cover
    yf = None

try:
    from nse import NSE
except Exception:  # pragma: no cover
    NSE = None

try:
    from bse import BSE
except Exception:  # pragma: no cover
    BSE = None

# 2.9.83: methods of the nse library the engine calls. An incompatible pin let
# pip fall back to nse 1.1.0 (no financial_results / lookup / board_meetings) and
# every NSE call failed for a day while the self-check only WARNed.
NSE_REQUIRED_METHODS = ("financial_results", "announcements", "board_meetings",
                        "lookup", "results_comparison", "exit")


def nse_library_check(cls: Any = None, version: str | None = None) -> dict[str, Any]:
    """{"ok", "version", "missing"} for the installed nse package (2.9.83)."""
    if cls is None:
        return {"ok": False, "version": version, "missing": ["nse package not importable"]}
    missing = [m for m in NSE_REQUIRED_METHODS if not callable(getattr(cls, m, None))]
    return {"ok": not missing, "version": version, "missing": missing}


def _nse_version() -> str | None:
    try:
        from importlib.metadata import version as _v
        return _v("nse")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc
ROOT = Path(__file__).resolve().parent
EVENTS_DIR = ROOT / "events"
RAW_DIR = ROOT / "raw"
LOG_DIR = ROOT / "logs"
MASTER_DIR = ROOT / "master"
DATA_PATH = ROOT / "data.json"
INTELLIGENCE_PATH = ROOT / "intelligence.json"
PAGE_PATH = ROOT / "page.json"          # 2.9.54: slim copy for the browser (liquid + held)
PAGE_MORE_PATH = ROOT / "page-more.json" # 2.9.54: the illiquid rest, loaded after
HEALTH_PATH = ROOT / "run_health.json"
SYMBOL_MASTER_PATH = MASTER_DIR / "symbols.json"
V1_MIGRATION_MARKER_PATH = MASTER_DIR / "v1_migration_complete.json"

SCHEMA_VERSION = "pead-event-v2.1"
ENGINE_VERSION = "2.9.184"

MIN_MCAP_CR = float(os.getenv("MIN_MCAP_CR", "1000"))
DISCOVERY_LOOKBACK_DAYS = int(os.getenv("DISCOVERY_LOOKBACK_DAYS", "75"))
UPCOMING_DAYS = int(os.getenv("UPCOMING_DAYS", "45"))
EVENT_RETENTION_DAYS = int(os.getenv("EVENT_RETENTION_DAYS", "550"))
ACTIVE_ENRICH_DAYS = int(os.getenv("ACTIVE_ENRICH_DAYS", "75"))
ACTIVE_PERIOD_DAYS = int(os.getenv("ACTIVE_PERIOD_DAYS", "120"))
MAX_ACTIVE_ENRICH_EVENTS = int(os.getenv("MAX_ACTIVE_ENRICH_EVENTS", "120"))
DASHBOARD_RESULT_DAYS = int(os.getenv("DASHBOARD_RESULT_DAYS", "45"))
KEEP_WHOLE_LIVE_QUARTER = os.getenv("KEEP_WHOLE_LIVE_QUARTER", "1") != "0"   # 2.9.86: declared results stay for the whole live quarter
DASHBOARD_UPCOMING_DAYS = int(os.getenv("DASHBOARD_UPCOMING_DAYS", "45"))
PRICE_TRAIL_MAX_POINTS = int(os.getenv("PRICE_TRAIL_MAX_POINTS", "72"))
RECENT_RESULT_PRICE_REFRESH_HOURS = float(os.getenv("RECENT_RESULT_PRICE_REFRESH_HOURS", "1"))
SOURCE_RETRY_ATTEMPTS = int(os.getenv("SOURCE_RETRY_ATTEMPTS", "3"))
SOURCE_DELAY_SEC = float(os.getenv("SOURCE_DELAY_SEC", "1.25"))
HEAVY_UPCOMING_DAYS = int(os.getenv("HEAVY_UPCOMING_DAYS", "45"))   # = dashboard window (2.6.0)
VALUATION_UPCOMING_DAYS = int(os.getenv("VALUATION_UPCOMING_DAYS", "3"))
YAHOO_TIMEOUT_SEC = int(os.getenv("YAHOO_TIMEOUT_SEC", "8"))
YAHOO_NEGATIVE_TTL_HOURS = int(os.getenv("YAHOO_NEGATIVE_TTL_HOURS", "72"))
YAHOO_PRICE_BUDGET = int(os.getenv("YAHOO_PRICE_BUDGET", "40"))
YAHOO_FUNDAMENTALS_BUDGET = int(os.getenv("YAHOO_FUNDAMENTALS_BUDGET", "25"))
YAHOO_QUARTERLY_BUDGET = int(os.getenv("YAHOO_QUARTERLY_BUDGET", "25"))
YAHOO_NEGATIVE_CACHE_PATH = MASTER_DIR / "yahoo_negative_cache.json"
PENDING_INTEGRITY_PATH = MASTER_DIR / "pending_integrity.json"
INDEX_CACHE_PATH = MASTER_DIR / "index_nifty500.json"
EXCHANGE_META_REFRESH_HOURS = float(os.getenv("EXCHANGE_META_REFRESH_HOURS", "20"))
# New (engine 2.4) per-event calls are budgeted per run so hourly runs stay
# short; the backlog fills over the first few runs.
# 2.9.38: 120 ran out on the declared slots alone (extraCallsUsed 120 on 2 Nov);
# a declared event past the cap got no NSE filing listing, hence no figures.
EXTRA_CALL_BUDGET = int(os.getenv("EXTRA_CALL_BUDGET", "300"))
_EXTRA_CALLS_USED = {"n": 0}


def _extra_budget_ok(cost: int = 1) -> bool:
    if _EXTRA_CALLS_USED["n"] + cost > EXTRA_CALL_BUDGET:
        return False
    _EXTRA_CALLS_USED["n"] += cost
    return True

# Per-run caches/budgets prevent repeated calls for the same security across
# several quarterly events. The persistent negative cache prevents known Yahoo
# 404/delisted tickers from consuming time every hour.
_YAHOO_NEGATIVE_CACHE: dict[str, dict[str, Any]] | None = None
_YAHOO_HISTORY_CACHE: dict[tuple[str, str], Any] = {}
_YAHOO_FUNDAMENTALS_CACHE: dict[str, dict[str, Any]] = {}
_YAHOO_QUARTERLY_CACHE: dict[tuple[str, str], dict[str, Any]] = {}
_YAHOO_BUDGET_USED = {"price": 0, "fundamentals": 0, "quarterly": 0}

# Core PEAD thresholds. They are intentionally compact; secondary metrics modify
# conviction but do not block a valid PEAD event from existing.
REV_YOY_STRONG = 10.0
PAT_YOY_STRONG = 15.0
PRICED_IN_RUNUP_PCT = 15.0
LOW_EXPECTATION_RUNUP_PCT = 5.0
RVOL_CONFIRM = 1.20
RESULT_RETURN_CONFIRM = 2.0
LIQUIDITY_TURNOVER_CR_MIN = 5.0

STATE_ORDER = {
    "DISCOVERED": 0,
    "SCHEDULED": 1,
    "RESULT_FILED": 2,
    "FINANCIALS_PARSED": 3,
    "REACTION_PENDING": 4,
    "REACTION_READY": 5,
    "PEAD_SCORED": 6,
    "ENTRY_WATCH": 7,
}

# General source quality. Field-specific precedence is applied by source_rank().
BASE_SOURCE_RANK = {
    "NSE_XBRL": 100,
    "BSE_XBRL": 100,
    "NSE_FINANCIAL_RESULTS": 98,
    "NSE_INTEGRATED_FILING": 98,
    "BSE_RESULT_ANNOUNCEMENT": 98,
    "NSE_RESULTS_COMPARISON": 95,
    "BSE_RESULTS_SNAPSHOT": 92,
    "NSE_PRICE": 95,
    "BSE_PRICE": 95,
    "EOD_PRICE": 96,          # 2.9.51: the exchanges' daily end-of-day files (real open/high/low/close)
    "EXCHANGE_IDENTITY": 95,
    "NSE_QUOTE": 90,
    "BSE_META": 88,
    "SCREENER_FALLBACK": 60,
    "YAHOO_QUARTERLY": 55,
    "YAHOO_PRICE": 55,
    "YAHOO_FUNDAMENTALS": 50,
    "V1_MIGRATION": 20,
    "DERIVED": 10,
}

FINANCIAL_FIELDS = {
    "revenue_cr", "pat_cr", "eps", "revenue_yoy_pct", "pat_yoy_pct",
    "revenue_qoq_pct", "pat_qoq_pct", "pat_qoq_trend", "pat_trend", "basis",
    "prior_year_revenue_cr", "prior_year_pat_cr",
    "opm_pct", "opm_prev_q_pct", "opm_prior_year_pct", "margin_change_bps",
    "prev_q_revenue_yoy_pct", "prev_q_pat_yoy_pct",
    "ytd_revenue_cr", "ytd_pat_cr", "prior_ytd_revenue_cr", "prior_ytd_pat_cr",
    "ytd_revenue_yoy_pct", "ytd_pat_yoy_pct", "ytd_pat_trend",
}
EXCHANGE_META_FIELDS = {
    "exchange_pe", "sector_pe", "pb", "roe_pct", "market_cap_cr", "ffmc_cr",
    "delivery_pct", "exchange_opm_ttm_pct",
}
PRICE_FIELDS = {
    "pre_result_5d_pct", "pre_result_10d_pct", "pre_result_20d_pct",
    "result_day_return_pct", "result_day_rvol", "distance_52w_high_pct",
    "result_day_low", "result_day_high", "post_result_hold_5d",
    "post_result_hold_10d", "box_high", "box_breakout", "last_price",
    "avg_turnover_20d_cr",
}


def source_rank(field: str, source: str) -> int:
    """Return field-aware source precedence."""
    source = (source or "").upper()
    rank = BASE_SOURCE_RANK.get(source, 0)

    if field in FINANCIAL_FIELDS:
        if source.endswith("XBRL"):
            return 110
        if source == "NSE_RESULTS_COMPARISON":
            return 100
        if source == "BSE_RESULTS_SNAPSHOT":
            return 96
        if source in {"YAHOO_QUARTERLY", "SCREENER_FALLBACK"}:
            return 55
    if field in PRICE_FIELDS:
        if source in {"NSE_PRICE", "BSE_PRICE"}:
            return 105
        if source == "EOD_PRICE":
            return 106        # a real day range beats BSE's close-only history
        if source == "YAHOO_PRICE":
            return 60
    if field in {"results_released", "filing_timestamp", "result_date"}:
        if source in {"NSE_FINANCIAL_RESULTS", "NSE_INTEGRATED_FILING", "BSE_RESULT_ANNOUNCEMENT"}:
            return 110
    if field in {"isin", "nse_symbol", "bse_code"}:
        if source in {"NSE_FINANCIAL_RESULTS", "BSE_RESULT_ANNOUNCEMENT", "EXCHANGE_IDENTITY"}:
            return 105
    return rank


# ---------------------------------------------------------------------------
# Utility helpers
# ---------------------------------------------------------------------------


def now_utc() -> datetime:
    return datetime.now(UTC)


def now_ist() -> datetime:
    return datetime.now(IST)


def iso_now() -> str:
    return now_utc().isoformat(timespec="seconds").replace("+00:00", "Z")


def safe_num(value: Any) -> float | None:
    if value in (None, "", "—", "--", "NA", "N/A"):
        return None
    try:
        x = float(str(value).replace(",", "").replace("₹", "").replace("%", "").strip())
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def round2(value: Any) -> float | None:
    x = safe_num(value)
    return round(x, 2) if x is not None else None


def boolish(value: Any) -> bool | None:
    if value is True or value is False:
        return value
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return value != 0
    s = str(value).strip().lower()
    if s in {"true", "yes", "1", "pass", "passed", "released", "declared", "ok", "green"}:
        return True
    if s in {"false", "no", "0", "fail", "failed", "pending", "upcoming", "red"}:
        return False
    return None


def first(d: dict[str, Any] | None, *keys: str, default: Any = None) -> Any:
    if not isinstance(d, dict):
        return default
    lowered = {str(k).lower(): v for k, v in d.items()}
    for key in keys:
        if key in d and d[key] not in (None, ""):
            return d[key]
        value = lowered.get(key.lower())
        if value not in (None, ""):
            return value
    return default


def normalize_symbol(value: Any) -> str:
    if value in (None, ""):
        return ""
    s = str(value).upper().strip()
    s = s.replace("NSE:", "").replace("BSE:", "")
    s = re.sub(r"\.(NS|BO)$", "", s)
    return re.sub(r"[^A-Z0-9&_-]", "", s)


_ISO_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _parse_iso(s: str) -> datetime | None:
    """Parse ISO-8601 strings (YYYY-MM-DD[THH:MM:SS[.fff][tz]]) without ever
    applying day-first heuristics.

    Regression: BSE DT_TM values such as "2026-09-11T16:08:22.73" were sent to
    pandas with dayfirst=True and came back as 2026-11-09. That single bug moved
    September Q1 filings into the future and into the Q2 FY27 live quarter.
    """
    if not _ISO_PREFIX.match(s):
        return None
    t = s.replace("Z", "+00:00")
    # Python < 3.11 fromisoformat rejects fractional seconds that are not 3/6
    # digits, so normalise them first ("22.73" -> "22.730000").
    m = re.match(r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})\.(\d+)(.*)$", t)
    if m:
        t = f"{m.group(1)}.{(m.group(2) + '000000')[:6]}{m.group(3)}"
    try:
        return datetime.fromisoformat(t)
    except ValueError:
        return None


def parse_date(value: Any) -> date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    iso = _parse_iso(s)
    if iso is not None:
        return iso.date()
    if _ISO_PREFIX.match(s):
        # Looks ISO but is malformed: never guess with day-first rules.
        try:
            return datetime.strptime(s[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
    for fmt in (
        "%d-%b-%Y", "%d-%m-%Y", "%d/%m/%Y", "%d/%m/%y", "%d.%m.%Y",
        "%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d %b %Y", "%d %B %Y",
        "%b-%y", "%b %Y", "%b-%Y",
    ):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    if pd is not None:
        try:
            # Only non-ISO, human formats reach this point (e.g. "11-Oct-2026").
            ts = pd.to_datetime(s, errors="coerce", dayfirst=True)
            if not pd.isna(ts):
                return ts.date()
        except Exception:
            pass
    return None


def parse_datetime(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, dtime(12, 0))
    else:
        s = str(value).strip()
        dt = _parse_iso(s) if len(s) > 10 else None
        if dt is None and _ISO_PREFIX.match(s):
            d = parse_date(s)
            dt = datetime.combine(d, dtime(12, 0)) if d else None
            if dt is None:
                return None
        if dt is None:
            for fmt in (
                "%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d/%m/%Y %H:%M:%S",
                "%d-%m-%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M",
            ):
                try:
                    dt = datetime.strptime(s, fmt)
                    break
                except ValueError:
                    pass
        if dt is None:
            d = parse_date(s)
            if d is None:
                return None
            dt = datetime.combine(d, dtime(12, 0))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def fiscal_quarter(period_end: date | None) -> str | None:
    if period_end is None:
        return None
    if period_end.month in {4, 5, 6}:
        q = 1
    elif period_end.month in {7, 8, 9}:
        q = 2
    elif period_end.month in {10, 11, 12}:
        q = 3
    else:
        q = 4
    fy_end = period_end.year + 1 if period_end.month >= 4 else period_end.year
    return f"Q{q} FY{str(fy_end)[-2:]}"


def expected_period_end(event_date: date | None) -> date | None:
    """Best-effort quarter end corresponding to a result event date."""
    if event_date is None:
        return None
    candidates = []
    for y in (event_date.year - 1, event_date.year):
        for m, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            d = date(y, m, day)
            if d <= event_date:
                candidates.append(d)
    if not candidates:
        return None
    # Results are normally filed within ~90 days after period end. Prefer the
    # most recent quarter end that is at least a week before the event date.
    plausible = [d for d in candidates if 7 <= (event_date - d).days <= 120]
    return max(plausible) if plausible else max(candidates)


def live_reporting_period(today: date | None = None) -> date | None:
    """Fiscal period that belongs on the live PEAD dashboard.

    Example: on/after 07 Oct 2026 the live reporting period is 30 Sep 2026
    (Q2 FY27). Older quarters remain in the permanent event store but are not
    mixed into the live current-quarter radar.
    """
    return expected_period_end(today or now_ist().date())


def is_live_reporting_period(event: dict[str, Any], today: date | None = None) -> bool:
    target = live_reporting_period(today)
    if target is None:
        return True

    period_end = parse_date(event.get("period", {}).get("end"))
    if period_end is not None:
        return period_end == target

    result_date = parse_date(meta_value(event, "result_date"))
    inferred = expected_period_end(result_date) if result_date is not None else None
    return inferred == target


def pct_change(new: float | None, old: float | None) -> float | None:
    if new is None or old in (None, 0):
        return None
    return (new / old - 1.0) * 100.0


def pat_trend(current: float | None, prior: float | None) -> tuple[str | None, float | None]:
    """Classify PAT direction without nonsensical percentages on <=0 bases."""
    if current is None or prior is None:
        return None, None
    if prior <= 0 < current:
        return "TURNAROUND", None
    if prior > 0 and current < 0:
        return "DETERIORATION", None
    if prior < 0 and current < 0:
        if abs(current) < abs(prior):
            return "LOSS_NARROWING", None
        if abs(current) > abs(prior):
            return "LOSS_WIDENING", None
        return "LOSS_FLAT", None
    if prior == 0:
        if current > 0:
            return "TURNAROUND", None
        if current < 0:
            return "DETERIORATION", None
        return "FLAT", None
    yoy = pct_change(current, prior)
    if yoy is None:
        return None, None
    return ("PROFIT_GROWTH" if yoy >= 0 else "PROFIT_DECLINE"), yoy


def nonzero(value: Any) -> float | None:
    """Exchange placeholders: an exact 0 for a ratio means 'not available'."""
    x = safe_num(value)
    return None if x is None or x == 0 else x


def pat_change_pct(current: float | None, prior: float | None) -> float | None:
    """Ordinary PAT % change only when both quarters are profits (2.9.4:
    HATHWAYB 0.04 -> -0.10 Cr was published as "-350.0% profit")."""
    return pat_trend(current, prior)[1]


def load_holidays() -> set[date]:
    path = MASTER_DIR / "nse_holidays.json"
    if not path.exists():
        return set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        values = raw if isinstance(raw, list) else raw.get("holidays", [])
        return {d for d in (parse_date(x) for x in values) if d is not None}
    except Exception:
        return set()


def load_special_sessions() -> set[date]:
    """2.9.53: exchange sessions held on a weekend (Muhurat trading, Sun 8 Nov
    2026). Only the end-of-day file fetch uses them: NSE's own history carries
    the bar, so a history ending before it can only be extended through it.
    They never count as trading days for reaction sessions."""
    path = MASTER_DIR / "nse_holidays.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        values = raw.get("specialSessions", []) if isinstance(raw, dict) else []
        return {d for d in (parse_date(x) for x in values) if d is not None}
    except Exception:
        return set()


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in load_holidays()


def next_trading_day(d: date) -> date:
    x = d + timedelta(days=1)
    for _ in range(12):
        if is_trading_day(x):
            return x
        x += timedelta(days=1)
    return x


def reaction_session(filing_ts: datetime | None, fallback_date: date | None) -> tuple[date | None, str]:
    """Resolve the market session that can first react to the filing."""
    if filing_ts is not None:
        local = filing_ts.astimezone(IST)
        d = local.date()
        if not is_trading_day(d):
            return next_trading_day(d), "NON_TRADING_DAY"
        t = local.time()
        if t < dtime(9, 0):
            return d, "BEFORE_OPEN"
        if t <= dtime(15, 30):
            # Only part of the filing day can react: the reaction is measured
            # over a two-session window (filing day + next session) and the
            # next session is the "reaction day" for entries and holds.
            return next_trading_day(d), "INTRADAY"
        return next_trading_day(d), "AFTER_CLOSE"
    if fallback_date is not None:
        # No timestamp = do not pretend the same-day candle is clean. Use the
        # next session and label the timing unknown so the UI can disclose it.
        return next_trading_day(fallback_date), "UNKNOWN_TIME_NEXT_SESSION"
    return None, "UNKNOWN"


def session_closed(d: date | None) -> bool:
    """A trading session counts only after its close (15:30 IST + 15 min for
    EOD data). Before 2.6.2 the reaction day counted from midnight, so at
    6 am the card said "Data pending" instead of "Awaiting reaction session"."""
    if d is None:
        return False
    now = now_ist()
    return d < now.date() or (d == now.date() and (now.hour, now.minute) >= (15, 45))


def reaction_window_start(filing_ts: datetime | None, timing: str | None, reaction: date | None) -> date | None:
    """First session of the reaction window: the filing day for intraday
    filings, otherwise the reaction session itself."""
    if timing == "INTRADAY" and filing_ts is not None:
        return filing_ts.astimezone(IST).date()
    return reaction


def safe_filename(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", value or "unknown")
    return value[:180]


def event_id_for(security_key: str, period_end: date | None) -> str:
    period = period_end.isoformat() if period_end else "UNKNOWN_PERIOD"
    return f"{security_key}|{period}"


def security_key_from_values(isin: Any = None, nse_symbol: Any = None, bse_code: Any = None, symbol: Any = None) -> str:
    isin_s = str(isin or "").strip().upper()
    if re.fullmatch(r"IN[A-Z0-9]{10}", isin_s):
        return isin_s
    ns = normalize_symbol(nse_symbol or symbol)
    if ns:
        return f"NSE:{ns}"
    bc = str(bse_code or "").strip()
    if bc.isdigit():
        return f"BSE:{bc}"
    return f"SYM:{normalize_symbol(symbol) or 'UNKNOWN'}"


def json_dump_atomic(path: Path, payload: Any, compact: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    text = (json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str) if compact
            else json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# Raw cache and fetch log
# ---------------------------------------------------------------------------


class RawCache:
    def __init__(self, root: Path = RAW_DIR):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, source: str, event_id: str, endpoint: str, payload: Any, *, suffix: str = "json") -> str:
        if isinstance(payload, bytes):
            blob = payload
        elif isinstance(payload, str):
            blob = payload.encode("utf-8", errors="replace")
        else:
            blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        digest = hashlib.sha256(blob).hexdigest()[:16]
        folder = self.root / safe_filename(source.lower()) / safe_filename(event_id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{safe_filename(endpoint)}-{digest}.{suffix}"
        if not path.exists():
            path.write_bytes(blob)
        return str(path.relative_to(ROOT))


class FetchLogger:
    def __init__(self, root: Path = LOG_DIR):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def write(
        self,
        *,
        source: str,
        endpoint: str,
        status: str,
        event_id: str | None = None,
        symbol: str | None = None,
        error: str | None = None,
        http_status: int | None = None,
        raw_ref: str | None = None,
        elapsed_ms: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        day = now_ist().date().isoformat()
        path = self.root / f"fetch_{day}.jsonl"
        record = {
            "at": iso_now(),
            "source": source,
            "endpoint": endpoint,
            "status": status,
            "eventId": event_id,
            "symbol": symbol,
            "httpStatus": http_status,
            "error": error,
            "rawRef": raw_ref,
            "elapsedMs": elapsed_ms,
        }
        if extra:
            record.update(extra)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")


# ---------------------------------------------------------------------------
# Persistent event store
# ---------------------------------------------------------------------------


def _bse_lookup_confirms(event: dict[str, Any]) -> bool:
    """2.9.37: BSE's own lookup payload saved for this event maps the event's
    BSE code to the event's ISIN."""
    sec = event.get("security") or {}
    code, isin = str(sec.get("bseCode") or "").strip(), str(sec.get("isin") or "").strip().upper()
    ref = ((event.get("fetch") or {}).get("BSE_LOOKUP") or {}).get("rawRef")
    if not (code and isin and ref):
        return False
    path = Path(ref)
    if not path.is_absolute():
        path = RAW_DIR.parent / ref
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return (isinstance(obj, dict) and str(obj.get("bse_code") or "").strip() == code
            and str(obj.get("isin") or "").strip().upper() == isin)


def same_bse_listing(existing: dict[str, Any], incoming_sec: dict[str, Any]) -> bool:
    """2.9.37: one BSE scrip code is one company. Two identities with the same
    BSE code are the same company although the names differ (BSE renamed
    530521 "Virat Industries" to "Brahm Virat Industries Corporation"; BSE
    writes "Twentyfirst Century" for 21st Century Management) when the code
    is the existing event's only identity (no NSE symbol, no ISIN) or BSE's
    lookup confirms the code for the existing event's ISIN. A code attached to
    an NSE company by a fuzzy lookup (Bright Solar with Bright Outdoor's
    543831) is neither, so it never counts. `existing` is an event."""
    sec = existing.get("security") or {}
    code = str(sec.get("bseCode") or "").strip()
    if not code.isdigit() or code != str(incoming_sec.get("bseCode") or "").strip():
        return False
    ia, ib = str(sec.get("isin") or "").upper(), str(incoming_sec.get("isin") or "").upper()
    if ia and ib and ia != ib:
        return False
    if incoming_sec.get("nseSymbol") and normalize_symbol(incoming_sec.get("nseSymbol")) != normalize_symbol(sec.get("nseSymbol")):
        return False
    if not sec.get("nseSymbol") and not sec.get("isin"):
        return True
    return _bse_lookup_confirms(existing)


def _identity_conflict(existing: dict[str, Any], incoming: dict[str, Any], existing_event: dict[str, Any] | None = None) -> bool:
    """True when an incoming security clearly is a different company from the
    event its key resolved to (different BSE code / ISIN, or unrelated names)."""
    if existing_event is not None and same_bse_listing(existing_event, incoming):
        return False
    ia, ib = str(existing.get("isin") or "").upper(), str(incoming.get("isin") or "").upper()
    if ia and ib and (ia == ib or (_issuer_code(ia) and _issuer_code(ia) == _issuer_code(ib))):
        return False
    for k in ("bseCode", "isin"):
        a, b = str(existing.get(k) or "").strip().upper(), str(incoming.get(k) or "").strip().upper()
        if a and b and a != b and not (k == "isin" and b in [str(x).upper() for x in existing.get("altIsins") or []]):
            if k == "isin" and _issuer_code(a) and _issuer_code(a) == _issuer_code(b):
                continue
            return True
    na, nb = existing.get("name"), incoming.get("name")
    if (na and nb and not ib and normalize_symbol(nb) != normalize_symbol(incoming.get("symbol"))
            and not same_company({"name": na}, {"name": nb})):
        return True
    return False


class EventStore:
    def __init__(self, root: Path = EVENTS_DIR):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, event_id: str) -> Path:
        return self.root / f"{safe_filename(event_id)}.json"

    # Merged duplicate ids point at the surviving event (engine 2.5.3), so
    # discovery under an old NSE:/second-ISIN key reuses it instead of
    # re-creating the duplicate every run. Stored as events/_aliases.map
    # (not *.json, so all() never treats it as an event).
    def _alias_path(self) -> Path:
        return self.root / "_aliases.map"

    def aliases(self) -> dict[str, str]:
        if not hasattr(self, "_aliases"):
            try:
                obj = json.loads(self._alias_path().read_text(encoding="utf-8"))
                self._aliases = obj if isinstance(obj, dict) else {}
            except Exception:
                self._aliases = {}
        return self._aliases

    def resolve(self, event_id: str) -> str:
        a, seen, start = self.aliases(), set(), event_id
        # 2.9.1: aliases are left by deleted (rekeyed/folded) files, so an id
        # whose own file exists is a live event and is never redirected
        # ("NSE:BRIGHT" -> "NSE:BCG" was left by the 2.5.4 identity repair).
        if event_id in a and self._path(event_id).exists():
            return event_id
        while event_id in a and event_id not in seen:
            seen.add(event_id)
            event_id = a[event_id]
        # A dangling alias (target deleted/rekeyed) must not resurrect the
        # old target id; fall back to the id that was asked for.
        if event_id != start and not self._path(event_id).exists():
            return start
        return event_id

    def add_alias(self, old_id: str, new_id: str) -> None:
        if old_id and new_id and old_id != new_id:
            self.aliases()[old_id] = new_id
            json_dump_atomic(self._alias_path(), self._aliases)

    def load(self, event_id: str) -> dict[str, Any] | None:
        path = self._path(self.resolve(event_id))
        if not path.exists():
            return None
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None

    def save(self, event: dict[str, Any]) -> None:
        event["schemaVersion"] = SCHEMA_VERSION
        event["updatedAt"] = iso_now()
        event.setdefault("createdAt", event["updatedAt"])
        json_dump_atomic(self._path(event["eventId"]), event)

    def all(self) -> list[dict[str, Any]]:
        events = []
        for path in sorted(self.root.glob("*.json")):
            try:
                obj = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(obj, dict) and obj.get("eventId"):
                    events.append(obj)
            except Exception:
                continue
        return events

    def ensure_event(
        self,
        *,
        security: dict[str, Any],
        period_end: date | None,
        quarter: str | None = None,
    ) -> dict[str, Any]:
        security_key = security_key_from_values(
            security.get("isin"), security.get("nseSymbol"), security.get("bseCode"), security.get("symbol")
        )
        eid = self.resolve(event_id_for(security_key, period_end))
        event = self.load(eid)
        if event is not None and _identity_conflict(event.get("security") or {}, security, event):
            # 2.6.1: a BSE scrip id that equals another company's NSE symbol
            # (BRIGHT = Bright Outdoor Media on BSE, Bright Solar on NSE) must
            # not land in that company's event; key it by its BSE code.
            code = str(security.get("bseCode") or "").strip()
            alt = f"BSE:{code}" if code.isdigit() else f"SYM:{normalize_symbol(security.get('symbol'))}:{normalize_symbol(security.get('name'))}"
            alt_id = event_id_for(alt, period_end)
            eid = self.resolve(alt_id)
            event = self.load(eid)
            # 2.9.1: a stale alias (BSE:543831 -> NSE:BRIGHT) must not lead
            # back into the namesake; drop it and use the BSE key itself.
            if event is not None and _identity_conflict(event.get("security") or {}, security, event):
                self.aliases().pop(alt_id, None)
                json_dump_atomic(self._alias_path(), self.aliases())
                eid, event = alt_id, None
                if self._path(alt_id).exists():
                    event = json.loads(self._path(alt_id).read_text(encoding="utf-8"))
        if event is None:
            event = {
                "schemaVersion": SCHEMA_VERSION,
                "eventId": eid,
                "createdAt": iso_now(),
                "updatedAt": iso_now(),
                "security": {},
                "period": {
                    "end": period_end.isoformat() if period_end else None,
                    "quarter": quarter or fiscal_quarter(period_end),
                },
                "state": "DISCOVERED",
                "stateHistory": [{"state": "DISCOVERED", "at": iso_now(), "reason": "event created"}],
                "fields": {},
                "fetch": {},
                "derived": {},
            }
        self.merge_security(event, security)
        if period_end and not event.get("period", {}).get("end"):
            event.setdefault("period", {})["end"] = period_end.isoformat()
        if quarter and not event.get("period", {}).get("quarter"):
            event.setdefault("period", {})["quarter"] = quarter
        return event

    def merge_security(self, event: dict[str, Any], incoming: dict[str, Any]) -> None:
        sec = event.setdefault("security", {})
        for key, value in incoming.items():
            if value not in (None, ""):
                # Identity fields are non-destructive; later verified exchange
                # values can fill blanks but not erase earlier mappings.
                if sec.get(key) in (None, "") or key in {"name", "sector", "industry"}:
                    sec[key] = value
        # Convenience canonical symbol.
        if not sec.get("symbol"):
            sec["symbol"] = normalize_symbol(sec.get("nseSymbol") or sec.get("yahooTicker") or sec.get("bseSymbol"))

    def rekey_and_merge(self, event: dict[str, Any]) -> dict[str, Any]:
        """Move an event to its strongest identity (prefer ISIN) and merge duplicates."""
        sec = event.get("security", {})
        period_end = parse_date(event.get("period", {}).get("end"))
        new_id = event_id_for(
            security_key_from_values(
                sec.get("isin"), sec.get("nseSymbol"), sec.get("bseCode"), sec.get("symbol")
            ),
            period_end,
        )
        old_id = event.get("eventId")
        if not old_id or new_id == old_id:
            return event

        target = self.load(new_id)
        if target is None:
            old_path = self._path(old_id)
            event["eventId"] = new_id
            self.save(event)
            if old_path.exists():
                old_path.unlink()
            self.add_alias(old_id, new_id)
            return event

        return self.fold_into(target, event)

    def fold_into(self, target: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
        """Merge duplicate `event` into `target` (normal source precedence),
        delete the duplicate file and leave an alias to the target."""
        old_id = event.get("eventId")
        sec = event.get("security") or {}
        tsec = target.setdefault("security", {})
        if sec.get("isin") and tsec.get("isin") and sec["isin"] != tsec["isin"]:
            alt = tsec.setdefault("altIsins", [])
            if sec["isin"] not in alt:
                alt.append(sec["isin"])
        incoming = {}
        for k, v in sec.items():
            if k in {"isin", "altIsins"} and tsec.get("isin"):
                continue
            # merge_security lets name/sector/industry overwrite; a duplicate
            # must not replace a real sector with a placeholder like "—".
            if k in {"name", "sector", "industry"} and str(tsec.get(k) or "").strip() not in {"", "—", "-"}:
                continue
            incoming[k] = v
        self.merge_security(target, incoming)
        for extra in ("filings", "financialSnapshots", "priceTrail", "concall", "tradeLog"):
            if event.get(extra) and not target.get(extra):
                target[extra] = event[extra]
        if (event.get("plus") or {}).get("price") and not (target.get("plus") or {}).get("price"):
            target["plus"] = event["plus"]
        # Raw price/filing folders stay under the old id; remember it so
        # replays still find them.
        merged_from = target.setdefault("mergedFrom", [])
        for oid in [old_id, *(event.get("mergedFrom") or [])]:
            if oid and oid != target.get("eventId") and oid not in merged_from:
                merged_from.append(oid)
        for field, meta in (event.get("fields") or {}).items():
            if not isinstance(meta, dict) or meta.get("status") != "OK":
                continue
            self.merge_field(
                target, field, meta.get("value"),
                source=str(meta.get("source") or "V1_MIGRATION"),
                fetched_at=meta.get("fetchedAt"), raw_ref=meta.get("rawRef"), note=meta.get("note"),
            )
        # Keep the furthest reached state and all source health.
        if STATE_ORDER.get(event.get("state", "DISCOVERED"), 0) > STATE_ORDER.get(target.get("state", "DISCOVERED"), 0):
            target["state"] = event.get("state")
        target.setdefault("stateHistory", []).extend(event.get("stateHistory") or [])
        target_fetch = target.setdefault("fetch", {})
        for key, val in (event.get("fetch") or {}).items():
            old = target_fetch.get(key) or {}
            if str((val or {}).get("lastAttempt") or "") >= str(old.get("lastAttempt") or ""):
                target_fetch[key] = val
        self.save(target)
        old_path = self._path(old_id)
        if old_path.exists() and old_id != target.get("eventId"):
            old_path.unlink()
        self.add_alias(old_id, target.get("eventId"))
        return target

    def merge_field(
        self,
        event: dict[str, Any],
        field: str,
        value: Any,
        *,
        source: str,
        fetched_at: str | None = None,
        raw_ref: str | None = None,
        note: str | None = None,
    ) -> bool:
        """Non-null, source-aware merge. Failed/missing fetches never erase data."""
        if value is None or value == "":
            return False
        fields = event.setdefault("fields", {})
        existing = fields.get(field)
        fetched_at = fetched_at or iso_now()
        new_rank = source_rank(field, source)

        replace = existing is None
        if isinstance(existing, dict):
            old_rank = int(existing.get("rank") or source_rank(field, str(existing.get("source") or "")))
            old_time = str(existing.get("fetchedAt") or "")
            if new_rank > old_rank:
                replace = True
            elif new_rank == old_rank and fetched_at >= old_time:
                replace = True
            else:
                replace = False

        if replace:
            fields[field] = {
                "value": value,
                "source": source,
                "fetchedAt": fetched_at,
                "status": "OK",
                "rank": new_rank,
                "rawRef": raw_ref,
                "note": note,
            }
            return True
        return False

    def force_field(
        self,
        event: dict[str, Any],
        field: str,
        value: Any,
        *,
        source: str,
        raw_ref: str | None = None,
        note: str | None = None,
    ) -> bool:
        """Authoritative write used only by integrity logic (atomic financial
        snapshot selection, evidence re-verification). Unlike merge_field it may
        replace a higher-ranked value that was proven wrong or belongs to a
        different snapshot, and it keeps the previous value in history."""
        if value is None or value == "":
            return False
        fields = event.setdefault("fields", {})
        existing = fields.get(field)
        if isinstance(existing, dict) and existing.get("status") == "OK" and existing.get("value") == value and existing.get("source") == source:
            # 2.9.4: same value from another document of the same source (GMBREW
            # standalone vs consolidated XBRL): keep provenance true to the
            # document actually applied, without a history entry.
            if raw_ref and (existing.get("rawRef") != raw_ref or (note and existing.get("note") != note)):
                existing["rawRef"] = raw_ref
                if note:
                    existing["note"] = note
                return True
            return False
        if isinstance(existing, dict):
            hist = event.setdefault("fieldHistory", {}).setdefault(field, [])
            hist.append({k: existing.get(k) for k in ("value", "source", "fetchedAt", "status", "note")} | {"replacedAt": iso_now()})
            del hist[:-5]
        fields[field] = {
            "value": value,
            "source": source,
            "fetchedAt": iso_now(),
            "status": "OK",
            "rank": source_rank(field, source),
            "rawRef": raw_ref,
            "note": note,
        }
        return True

    def revoke_field(self, event: dict[str, Any], field: str, reason: str) -> bool:
        """Withdraw a value that is proven invalid (not merely missing).

        The value is kept for audit with status REVOKED; meta/value readers
        treat it as absent so the UI shows —. Failed fetches never call this.
        """
        meta = (event.get("fields") or {}).get(field)
        if not isinstance(meta, dict) or meta.get("status") != "OK":
            return False
        meta["status"] = "REVOKED"
        meta["revokedAt"] = iso_now()
        meta["revokedReason"] = reason
        return True

    def force_state(self, event: dict[str, Any], state: str, reason: str) -> None:
        """Move state backwards when the evidence that advanced it was invalid."""
        if event.get("state") == state:
            return
        event["state"] = state
        event.setdefault("stateHistory", []).append({"state": state, "at": iso_now(), "reason": reason})

    def record_fetch(
        self,
        event: dict[str, Any],
        source: str,
        *,
        ok: bool,
        error: str | None = None,
        raw_ref: str | None = None,
    ) -> None:
        fetch = event.get("fetch")
        if not isinstance(fetch, dict):
            fetch = {}
            event["fetch"] = fetch
        previous = fetch.get(source) or {}
        fetch[source] = {
            "lastAttempt": iso_now(),
            "lastSuccess": iso_now() if ok else previous.get("lastSuccess"),
            "status": "OK" if ok else "FAILED",
            "error": None if ok else error,
            "rawRef": raw_ref if raw_ref else previous.get("rawRef"),
        }

    def value(self, event: dict[str, Any], field: str, default: Any = None) -> Any:
        meta = event.get("fields", {}).get(field)
        if isinstance(meta, dict) and meta.get("status") == "OK":
            return meta.get("value", default)
        return default

    def set_state(self, event: dict[str, Any], state: str, reason: str) -> None:
        old = event.get("state") or "DISCOVERED"
        # Allow forward progression freely. Backward state is allowed only when
        # the old state was derived prematurely; with persistent fields this is rare.
        if old == state:
            return
        if STATE_ORDER.get(state, 0) >= STATE_ORDER.get(old, 0):
            event["state"] = state
            event.setdefault("stateHistory", []).append({"state": state, "at": iso_now(), "reason": reason})


# ---------------------------------------------------------------------------
# Symbol master
# ---------------------------------------------------------------------------


class SymbolMaster:
    def __init__(self, path: Path = SYMBOL_MASTER_PATH):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data = {"schemaVersion": 1, "updatedAt": iso_now(), "securities": {}}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data = loaded
                    self.data.setdefault("securities", {})
            except Exception:
                pass

    def merge(self, security: dict[str, Any]) -> str:
        key = security_key_from_values(
            security.get("isin"), security.get("nseSymbol"), security.get("bseCode"), security.get("symbol")
        )
        current = self.data["securities"].setdefault(key, {})
        for k, v in security.items():
            if v not in (None, ""):
                if current.get(k) in (None, "") or k in {"name", "sector", "industry"}:
                    current[k] = v
        current["securityKey"] = key
        current["updatedAt"] = iso_now()
        return key

    def save(self) -> None:
        self.data["updatedAt"] = iso_now()
        json_dump_atomic(self.path, self.data)


# ---------------------------------------------------------------------------
# Resilient source wrappers
# ---------------------------------------------------------------------------


@dataclass
class SourceContext:
    raw: RawCache
    log: FetchLogger


def _exc_status(exc: Exception) -> int | None:
    for attr in ("status_code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    return code if isinstance(code, int) else None


EXPLICIT_PERIOD_SOURCES = frozenset({"FILING_TEXT", "EXCHANGE_PERIOD_FIELD"})


# Run guard (2.9.4). The 23:58 run on 9 Oct hung for 60 minutes and was
# killed by the workflow timeout, losing the hour: when NSE stops answering,
# every call waits out the library's own retries (5 x 15 s + backoff) times
# ours. A host that keeps failing is switched off for the rest of the run, and
# once the run's network budget is spent remaining calls are skipped, so the
# run still saves the store and publishes what it has.
RUN_BUDGET_SEC = float(os.getenv("RUN_BUDGET_MIN", "40")) * 60
# 2.9.43: discovery and the overdue-filing check must leave time for enrichment
# (6 Nov 21:00 IST: all 40 minutes went there, 0 of 120 events enriched).
DISCOVERY_BUDGET_SEC = float(os.getenv("DISCOVERY_BUDGET_MIN", "12")) * 60
OVERDUE_CUTOFF_SEC = float(os.getenv("OVERDUE_CUTOFF_MIN", "16")) * 60
SOURCE_BREAKER_ATTEMPTS = int(os.getenv("SOURCE_BREAKER_ATTEMPTS", "12"))
SOURCE_BREAKER_FAIL_SEC = float(os.getenv("SOURCE_BREAKER_FAIL_SEC", "300"))


class SourceSkipped(RuntimeError):
    """Raised instead of calling a source that is down or after the run budget."""


class RunGuard:
    def __init__(self) -> None:
        self.reset()

    def reset(self, started: float | None = None) -> None:
        self.started = time.monotonic() if started is None else started
        self.streak: dict[str, int] = {}
        self.fail_sec: dict[str, float] = {}
        self.down: dict[str, str] = {}
        self.skipped: dict[str, int] = {}
        self.budget_hit = False
        self.deadline: float | None = None   # 2.9.43: a phase's own limit (elapsed seconds)

    @staticmethod
    def host(source: str | None) -> str:
        s = str(source or "").upper()
        for h in ("NSE", "BSE", "YAHOO"):
            if s.startswith(h):
                return h
        return s or "OTHER"

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def check(self, source: str | None) -> None:
        h = self.host(source)
        if self.elapsed() >= RUN_BUDGET_SEC:
            self.budget_hit = True
            self.skipped[h] = self.skipped.get(h, 0) + 1
            raise SourceSkipped(f"run budget of {RUN_BUDGET_SEC / 60:.0f} min spent")
        if self.deadline is not None and self.elapsed() >= self.deadline:
            self.skipped[h] = self.skipped.get(h, 0) + 1
            raise SourceSkipped("phase budget spent")
        if h in self.down:
            self.skipped[h] = self.skipped.get(h, 0) + 1
            raise SourceSkipped(f"{h} switched off for this run: {self.down[h]}")

    @staticmethod
    def outage_like(exc: Exception) -> bool:
        """A missing page (404 etc.) is an answer, not an outage."""
        status = _exc_status(exc)
        if status is None:
            return True
        return status in (401, 403, 429) or status >= 500

    def failed(self, source: str | None, exc: Exception, seconds: float) -> None:
        if not self.outage_like(exc):
            return
        h = self.host(source)
        self.streak[h] = self.streak.get(h, 0) + 1
        self.fail_sec[h] = self.fail_sec.get(h, 0.0) + max(0.0, seconds)
        if h not in self.down and (self.streak[h] >= SOURCE_BREAKER_ATTEMPTS
                                   or self.fail_sec[h] >= SOURCE_BREAKER_FAIL_SEC):
            self.down[h] = (f"{self.streak[h]} failures in a row, {self.fail_sec[h]:.0f} s spent failing; "
                            f"last: {type(exc).__name__}")
            print(f"[run guard] {h} switched off for the rest of this run ({self.down[h]})")

    def ok(self, source: str | None) -> None:
        self.streak[self.host(source)] = 0

    def summary(self) -> dict[str, Any]:
        return {"elapsedMin": round(self.elapsed() / 60, 1), "budgetMin": round(RUN_BUDGET_SEC / 60),
                "budgetHit": self.budget_hit, "sourcesDown": dict(self.down),
                "skippedCalls": dict(self.skipped)}


RUN_GUARD = RunGuard()


def with_retry(fn, *, attempts: int = SOURCE_RETRY_ATTEMPTS, base_delay: float = SOURCE_DELAY_SEC,
               source: str | None = None):
    last = None
    for attempt in range(1, attempts + 1):
        if source is not None:
            RUN_GUARD.check(source)
        started = time.monotonic()
        try:
            result = fn()
            if source is not None:
                RUN_GUARD.ok(source)
            return result
        except Exception as exc:
            last = exc
            if source is not None:
                RUN_GUARD.failed(source, exc, time.monotonic() - started)
            if attempt >= attempts:
                break
            delay = base_delay * (2 ** (attempt - 1)) + random.uniform(0.05, 0.45)
            time.sleep(delay)
    assert last is not None
    raise last


class NSEAdapter:
    def __init__(self, ctx: SourceContext):
        self.ctx = ctx
        self.client = None

    def __enter__(self):
        if NSE is None:
            raise RuntimeError("nse package unavailable")
        kwargs_variants = [
            {"download_folder": str(ROOT), "use_http2": True},
            {"download_folder": str(ROOT), "server": True},
            {"download_folder": str(ROOT)},
        ]
        last = None
        for kwargs in kwargs_variants:
            try:
                self.client = NSE(**kwargs)
                return self
            except TypeError as exc:
                last = exc
                continue
        raise last or RuntimeError("unable to initialize NSE client")

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.client is not None:
                self.client.exit()
        except Exception:
            pass

    def _call(self, endpoint: str, fn, *, event_id: str | None = None, symbol: str | None = None, raw_source: str = "NSE"):
        started = time.perf_counter()
        try:
            payload = with_retry(fn, source=raw_source)
            raw_ref = self.ctx.raw.save(raw_source, event_id or "DISCOVERY", endpoint, payload)
            self.ctx.log.write(
                source=raw_source, endpoint=endpoint, status="OK", event_id=event_id,
                symbol=symbol, raw_ref=raw_ref,
                elapsed_ms=round((time.perf_counter() - started) * 1000),
            )
            time.sleep(SOURCE_DELAY_SEC)
            return payload, raw_ref
        except Exception as exc:
            self.ctx.log.write(
                source=raw_source, endpoint=endpoint,
                status="SKIPPED" if isinstance(exc, SourceSkipped) else "FAILED", event_id=event_id,
                symbol=symbol, error=f"{type(exc).__name__}: {exc}", http_status=_exc_status(exc),
                elapsed_ms=round((time.perf_counter() - started) * 1000),
            )
            raise

    def financial_results(self, from_dt: datetime | None, to_dt: datetime | None, symbol: str | None = None,
                          event_id: str | None = None):
        # 2.5.4: NSE's date-filtered query returns a handful of stale rows; a
        # per-symbol query WITHOUT dates returns that company's filings.
        return self._call(
            "financial_results",
            lambda: self.client.financial_results(
                segment="equities", period="quarterly", symbol=symbol,
                from_date=from_dt, to_date=to_dt,
            ) or [],
            event_id=event_id, symbol=symbol,
        )

    def _api_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET an NSE /api endpoint the library has no method for (same
        transport, cookies and throttling as the library's own calls)."""
        url = f"{getattr(self.client, 'base_url', 'https://www.nseindia.com/api')}/{path.lstrip('/')}"
        transport = getattr(self.client, "_transport", None)
        if transport is not None:
            resp = transport.request(url, params=params)
        elif hasattr(self.client, "_req"):
            resp = self.client._req(url, params=params)
        else:
            sess = getattr(self.client, "session", None) or getattr(self.client, "_NSE__session", None)
            if sess is None:
                raise RuntimeError("NSE client has no request transport")
            resp = sess.get(url, params=params)
        return resp.json() if hasattr(resp, "json") else resp

    def market_breadth(self, index: str = "NIFTY 500"):
        """Advances / declines of an index today (2.9.0)."""
        return self._call("advance_decline", lambda: self._api_get("equity-stockIndices-adu", {"index": index.upper()}),
                          symbol=index, raw_source="NSE_INDEX")

    def fii_dii(self):
        """Provisional FII/FPI and DII cash-market net buy/sell for the latest day (2.9.0)."""
        return self._call("fii_dii", lambda: self._api_get("fiidiiTradeReact"), symbol="FII_DII", raw_source="NSE_INDEX")

    def deals(self, option_type: str, start: date, end: date):
        """2.9.15: market-wide bulk / block / short-selling report (NSE)."""
        params = {"optionType": option_type, "from": start.strftime("%d-%m-%Y"), "to": end.strftime("%d-%m-%Y")}
        return self._call(option_type, lambda: self._api_get("historicalOR/bulk-block-short-deals", params),
                          symbol=option_type.upper(), raw_source="NSE_DEALS")

    def insider_trades(self, symbol: str):
        """2.9.72: SEBI (PIT) insider-trading disclosures of one company (NSE corporates-pit).
        2.9.75: the market-wide (date-only) query returns no rows; only the per-symbol query answers.
        Not saved under raw/ (one file a stock every 6 hours would bloat the repo)."""
        params = {"index": "equities", "symbol": symbol}
        return with_retry(lambda: self._api_get("corporates-pit", params), source="NSE_PIT")

    def insider_filings(self, start: date, end: date):
        """2.9.80: since May 2026 NSE lists insider (PIT Reg 7) filings market-wide on corporates-pit-gg,
        one XBRL file each; corporates-pit is now only the archive (nothing after Apr 2026)."""
        params = {"index": "equities", "from_date": start.strftime("%d-%m-%Y"), "to_date": end.strftime("%d-%m-%Y")}
        return with_retry(lambda: self._api_get("corporates-pit-gg", params), source="NSE_PIT")

    def integrated_filings(self, symbol: str, event_id: str | None = None):
        """NSE "Integrated Filing - Financials" index for one company (engine 2.6.1).
        Since the Mar-2025 quarter SEBI moved quarterly results here; the old
        corporates-financial-results index stops at Dec-2024."""
        def go():
            url = f"{getattr(self.client, 'base_url', 'https://www.nseindia.com/api')}/integrated-filing-results"
            params = {"index": "equities", "symbol": symbol, "type": "Integrated Filing- Financials"}
            transport = getattr(self.client, "_transport", None)
            if transport is not None:
                resp = transport.request(url, params=params)
            elif hasattr(self.client, "_req"):
                resp = self.client._req(url, params=params)
            else:
                sess = getattr(self.client, "session", None) or getattr(self.client, "_NSE__session", None)
                if sess is None:
                    raise RuntimeError("NSE client has no request transport")
                resp = sess.get(url, params=params)
            data = resp.json() if hasattr(resp, "json") else resp
            rows = data.get("data", []) if isinstance(data, dict) else (data or [])
            fin = [r for r in rows if isinstance(r, dict) and "financ" in str(r.get("type") or "").lower()]
            if not fin:      # 2.9.111: MCX, ABBOTINDIA ... come back empty; say what NSE answered
                types = sorted({str(r.get("type")) for r in rows if isinstance(r, dict)})[:6]
                print(f"NSE integrated filings {symbol}: {len(rows)} rows, none financial"
                      + (f" (types: {', '.join(types)})" if types else "")
                      + (f"; keys {sorted(data.keys())[:8]}, totalCount {data.get('totalCount')}, page {data.get('page')}, "
                         f"size {data.get('size')}" if isinstance(data, dict) else ""))
            return fin
        return self._call("integrated_filings", go, event_id=event_id, symbol=symbol)

    def board_meetings(self, from_dt: datetime, to_dt: datetime):
        return self._call(
            "board_meetings",
            lambda: self.client.board_meetings(index="equities", from_date=from_dt, to_date=to_dt) or [],
        )

    def results_comparison(self, symbol: str, event_id: str):
        return self._call(
            "results_comparison",
            lambda: self.client.results_comparison(symbol),
            event_id=event_id, symbol=symbol,
        )

    def lookup(self, symbol: str, event_id: str):
        return self._call(
            "lookup",
            lambda: self.client.lookup(query=symbol, segment="equity"),
            event_id=event_id, symbol=symbol,
        )

    def quote(self, symbol: str, event_id: str, series: str | None = None):
        fn = getattr(self.client, "quote", None)
        if fn is None:
            raise RuntimeError("NSE quote method unavailable")
        if series and series.upper() != "EQ":
            # 2.9.4: a BE/BZ stock's EQ quote is all nulls (no market cap).
            return self._call("quote", lambda: fn(symbol, series=series.lower()), event_id=event_id, symbol=symbol)
        return self._call("quote", lambda: fn(symbol), event_id=event_id, symbol=symbol)

    def announcements(self, symbol: str, start: datetime, end: datetime, event_id: str):
        fn = getattr(self.client, "announcements", None)
        if fn is None:
            raise RuntimeError("NSE announcements method unavailable")
        return self._call("announcements", lambda: fn(index="equities", symbol=symbol, from_date=start, to_date=end) or [],
                          event_id=event_id, symbol=symbol)

    def index_history(self, index: str, start: date, end: date):
        fn = getattr(self.client, "fetch_historical_index_data", None)
        if fn is None:
            raise RuntimeError("NSE index-history method unavailable")
        return self._call("index_history", lambda: fn(index, from_date=start, to_date=end), symbol=index, raw_source="NSE_INDEX")

    def history(self, symbol: str, start: date, end: date, event_id: str, series_hint: str | None = None):
        """EQ-series history, plus the stock's active series when EQ stops
        early (2.9.4). NSE moves stocks under surveillance to BE (trade-to-
        trade); an EQ-only request then ends on the switch day (KABRAEXTRU
        30 Sep, MODISONLTD 10 Sep 2026) and the EQ quote comes back empty.
        One combined payload is saved, so replays see the whole history."""
        fn = getattr(self.client, "fetch_equity_historical_data", None)
        if fn is None:
            raise RuntimeError("NSE historical-data method unavailable")
        self.last_series = None

        def go():
            rows = list(fn(symbol=symbol, from_date=start, to_date=end) or [])
            last = nse_rows_last_date(rows)
            # 2.9.43: also stale after NSE_SERIES_MISSED_SESSIONS missed sessions
            # (OMNI left EQ on 2 Nov; on 6 Nov "<= 7 days" still called it fresh).
            fresh = (last is not None and (end - last).days <= NSE_SERIES_STALE_DAYS
                     and nse_sessions_missed(last, end) < NSE_SERIES_MISSED_SESSIONS)
            gapped = bool(nse_rows_gaps(rows))
            if fresh and not gapped:
                self.last_series = "EQ"
                return rows
            hint = str(series_hint or "").upper()
            if hint in NSE_ALT_PRICE_SERIES:
                alt = [hint]            # 2.9.6: known series (VIJIFIN) - no meta call needed
            elif fresh:
                alt = ["BE"]            # 2.9.6: back in EQ after a spell in BE (FAIRCHEMOR gap Jul-Oct)
            else:
                alt = [x for x in self.active_series(symbol) if x in NSE_ALT_PRICE_SERIES]
            if not alt or not _series_budget_ok():
                return rows
            try:
                more = list(fn(symbol=symbol, from_date=start, to_date=end, series=alt[0].lower()) or [])
            except Exception:
                return rows
            if fresh:
                self.last_series = "EQ"
            elif more:
                self.last_series = alt[0]
            return merge_nse_history_rows(rows, more)

        return self._call("equity_history", go, event_id=event_id, symbol=symbol, raw_source="NSE_PRICE")

    def active_series(self, symbol: str) -> list[str]:
        """Trading series NSE lists as active for a symbol (getMetaData)."""
        meta_fn = getattr(self.client, "equity_meta_info", None)
        if meta_fn is None or not _series_budget_ok():
            return []
        try:
            meta = meta_fn(symbol) or {}
        except Exception:
            return []
        return [str(x).upper() for x in (meta.get("activeSeries") or []) if x]


class BSEAdapter:
    def __init__(self, ctx: SourceContext):
        self.ctx = ctx
        self.client = None

    def __enter__(self):
        if BSE is None:
            raise RuntimeError("bse package unavailable")
        self.client = BSE(str(ROOT))
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if self.client is not None:
                self.client.exit()
        except Exception:
            pass

    def _call(self, endpoint: str, fn, *, event_id: str | None = None, symbol: str | None = None, raw_source: str = "BSE"):
        started = time.perf_counter()
        try:
            payload = with_retry(fn, source=raw_source)
            raw_ref = self.ctx.raw.save(raw_source, event_id or "DISCOVERY", endpoint, payload)
            self.ctx.log.write(
                source=raw_source, endpoint=endpoint, status="OK", event_id=event_id,
                symbol=symbol, raw_ref=raw_ref,
                elapsed_ms=round((time.perf_counter() - started) * 1000),
            )
            time.sleep(SOURCE_DELAY_SEC)
            return payload, raw_ref
        except Exception as exc:
            self.ctx.log.write(
                source=raw_source, endpoint=endpoint,
                status="SKIPPED" if isinstance(exc, SourceSkipped) else "FAILED", event_id=event_id,
                symbol=symbol, error=f"{type(exc).__name__}: {exc}", http_status=_exc_status(exc),
                elapsed_ms=round((time.perf_counter() - started) * 1000),
            )
            raise

    def result_announcements(self, from_dt: datetime, to_dt: datetime):
        # Package versions differ: announcements() in older versions, circulars()
        # in newer versions. Try both without changing the higher-level engine.
        if hasattr(self.client, "announcements"):
            def fn():
                collected = []
                page = 1
                while page <= 30:
                    try:
                        res = self.client.announcements(
                            page_no=page, from_date=from_dt, to_date=to_dt, category="Result"
                        ) or {}
                    except Exception as exc:
                        # 2.9.40: newest rows come first. A timeout on a later page
                        # must not throw away the pages already read (4 Nov: one
                        # timeout cost two runs every filing of the day).
                        if not collected or isinstance(exc, SourceSkipped):
                            raise
                        print(f"BSE announcements: page {page} failed ({type(exc).__name__}); keeping {len(collected)} rows", flush=True)
                        break
                    table = res.get("Table") or []
                    if not table:
                        break
                    collected.extend(table)
                    total = None
                    try:
                        total = int((res.get("Table1") or [{}])[0].get("ROWCNT"))
                    except Exception:
                        pass
                    if total is not None and len(collected) >= total:
                        break
                    page += 1
                return collected
        elif hasattr(self.client, "circulars"):
            def fn():
                res = self.client.circulars(
                    from_date=from_dt, to_date=to_dt, segment="Equity", category="Result"
                ) or {}
                return res.get("Table") or res.get("data") or []
        else:
            raise RuntimeError("BSE announcement API unavailable")
        return self._call("result_announcements", fn)

    CATALYST_CATEGORIES = ("Company Update", "Corp. Action")

    def all_announcements(self, from_dt: datetime, to_dt: datetime, stop_ids: set[str], max_pages: int = 25):
        """2.9.120: company announcements, newest first, until a NEWSID already read (or max_pages).
        2.9.124: per category ("Company Update", "Corp. Action"); BSE answers an all-category request (-1) with an
        empty table (8 Dec run: 0 rows)."""
        def fn():
            out = []
            for cat in self.CATALYST_CATEGORIES:
                page = 1
                while page <= max_pages:
                    try:
                        res = self.client.announcements(page_no=page, from_date=from_dt, to_date=to_dt, category=cat) or {}
                    except Exception:
                        if not out:
                            raise
                        break
                    table = res.get("Table") or []
                    if not table:
                        break
                    out.extend(table)
                    if any(str(r.get("NEWSID") or "") in stop_ids for r in table):
                        break
                    page += 1
            return out
        return self._call("all_announcements", fn)

    def result_calendar(self, from_dt: datetime, to_dt: datetime):
        fn = getattr(self.client, "resultCalendar", None) or getattr(self.client, "result_calendar", None)
        if fn is None:
            raise RuntimeError("BSE result calendar API unavailable")
        return self._call("result_calendar", lambda: fn(from_date=from_dt, to_date=to_dt) or [])

    def lookup(self, text: str, event_id: str):
        return self._call("lookup", lambda: self.client.lookup(text), event_id=event_id, symbol=text)

    def scrip_name(self, code: str, event_id: str):
        return self._call("get_scrip_name", lambda: self.client.getScripName(code), event_id=event_id, symbol=code)

    def results_snapshot(self, code: str, event_id: str, symbol: str | None = None):
        return self._call(
            "results_snapshot", lambda: self.client.resultsSnapshot(str(code)),
            event_id=event_id, symbol=symbol,
        )

    def scrip_announcements(self, code: str, start: datetime, end: datetime, event_id: str):
        def fn():
            res = self.client.announcements(page_no=1, from_date=start, to_date=end, scripcode=str(code)) or {}
            return res.get("Table") or []
        return self._call("scrip_announcements", fn, event_id=event_id, symbol=str(code))

    def scrip_results(self, code: str, start: datetime, end: datetime, event_id: str):
        def fn():
            res = self.client.announcements(page_no=1, from_date=start, to_date=end, scripcode=str(code), category="Result") or {}
            return res.get("Table") or []
        return self._call("scrip_results", fn, event_id=event_id, symbol=str(code))

    def meta(self, code: str, event_id: str, symbol: str | None = None):
        fn = getattr(self.client, "equityMetaInfo", None)
        if fn is None:
            raise RuntimeError("BSE equityMetaInfo unavailable")
        return self._call("equity_meta", lambda: fn(str(code)), event_id=event_id, symbol=symbol)

    def price_history(self, code: str, event_id: str, symbol: str | None = None):
        return self._call(
            "price_volume_12m", lambda: self.client.equityPriceVolumeT12M(str(code)),
            event_id=event_id, symbol=symbol, raw_source="BSE_PRICE",
        )



def _load_yahoo_negative_cache() -> dict[str, dict[str, Any]]:
    global _YAHOO_NEGATIVE_CACHE
    if _YAHOO_NEGATIVE_CACHE is not None:
        return _YAHOO_NEGATIVE_CACHE
    cache: dict[str, dict[str, Any]] = {}
    try:
        if YAHOO_NEGATIVE_CACHE_PATH.exists():
            raw = json.loads(YAHOO_NEGATIVE_CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cache = {str(k).upper(): v for k, v in raw.items() if isinstance(v, dict)}
    except Exception:
        cache = {}
    _YAHOO_NEGATIVE_CACHE = cache
    return cache


def _save_yahoo_negative_cache() -> None:
    cache = _load_yahoo_negative_cache()
    now = now_ist()
    cleaned = {}
    for ticker, meta in cache.items():
        until = parse_datetime(meta.get("until"))
        if until is None or until > now:
            cleaned[ticker] = meta
    global _YAHOO_NEGATIVE_CACHE
    _YAHOO_NEGATIVE_CACHE = cleaned
    try:
        YAHOO_NEGATIVE_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        json_dump_atomic(YAHOO_NEGATIVE_CACHE_PATH, cleaned)
    except Exception:
        pass


def _yahoo_is_negative(ticker: str) -> bool:
    ticker = str(ticker or "").upper().strip()
    meta = _load_yahoo_negative_cache().get(ticker)
    if not meta:
        return False
    until = parse_datetime(meta.get("until"))
    if until is None:
        return False
    if until <= now_ist():
        _load_yahoo_negative_cache().pop(ticker, None)
        return False
    return True


def _yahoo_mark_negative(ticker: str, reason: str, hours: int | None = None) -> None:
    ticker = str(ticker or "").upper().strip()
    if not ticker:
        return
    ttl = int(hours or YAHOO_NEGATIVE_TTL_HOURS)
    _load_yahoo_negative_cache()[ticker] = {
        "failedAt": iso_now(),
        "until": (now_ist() + timedelta(hours=ttl)).isoformat(),
        "reason": str(reason or "Yahoo unavailable")[:500],
    }


def _yahoo_clear_negative(ticker: str) -> None:
    _load_yahoo_negative_cache().pop(str(ticker or "").upper().strip(), None)


def _yahoo_hard_failure(text: str) -> bool:
    low = str(text or "").lower()
    return any(token in low for token in (
        "quote not found", "possibly delisted", "may be delisted",
        "no data found", "404", "empty history", "empty info",
    ))


def _yahoo_budget(kind: str, limit: int) -> bool:
    used = int(_YAHOO_BUDGET_USED.get(kind, 0))
    if used >= max(0, int(limit)):
        return False
    if RUN_GUARD.elapsed() >= RUN_BUDGET_SEC or "YAHOO" in RUN_GUARD.down:
        return False
    _YAHOO_BUDGET_USED[kind] = used + 1
    return True


def _heavy_enrichment_due(event: dict[str, Any], store: EventStore) -> bool:
    if boolish(store.value(event, "results_released")) is True:
        return True
    rd = parse_date(store.value(event, "result_date")) or parse_date(event.get("period", {}).get("end"))
    if rd is None:
        return False
    days = (rd - now_ist().date()).days
    return -ACTIVE_ENRICH_DAYS <= days <= HEAVY_UPCOMING_DAYS


def _valuation_due(event: dict[str, Any], store: EventStore) -> bool:
    if boolish(store.value(event, "results_released")) is True:
        return True
    rd = parse_date(store.value(event, "result_date"))
    if rd is None:
        return False
    return 0 <= (rd - now_ist().date()).days <= VALUATION_UPCOMING_DAYS


def _enrichment_priority(event: dict[str, Any]) -> tuple[int, int, int, str]:
    released = boolish(meta_value(event, "results_released")) is True
    rd = parse_date(meta_value(event, "result_date")) or parse_date(event.get("period", {}).get("end"))
    today = now_ist().date()
    if released:
        bucket = 0
    elif rd is not None and rd <= today:
        bucket = 1
    elif rd is not None and (rd - today).days <= HEAVY_UPCOMING_DAYS:
        bucket = 2
    else:
        bucket = 3
    distance = abs((rd - today).days) if rd is not None else 9999
    # 2.5.4: events whose price/sector are already fresh drop behind those
    # that still need work, so the 120 slots rotate through the whole list
    # (HINDUNILVR, TATAPOWER... never got a price because the same nearest
    # 120 events won every run).
    fetch = event.get("fetch") or {}
    def age_h(key: str) -> float:
        t = parse_datetime((fetch.get(key) or {}).get("lastSuccess")) or parse_datetime((fetch.get(key) or {}).get("lastAttempt"))
        return (now_ist() - t).total_seconds() / 3600 if t else 1e9
    never_priced = not (event.get("plus") or {}).get("price") and not (fetch.get("PRICE_HISTORY") or {}).get("lastSuccess")
    price_due = age_h("PRICE_HISTORY") >= (1 if released else 4)
    meta_due = age_h("EXCHANGE_META") >= EXCHANGE_META_REFRESH_HOURS
    # 0 never priced, 1 price due, 2 only sector/valuation due, 3 nothing due
    tier = 0 if (released or never_priced) else 1 if price_due else 2 if meta_due else 3
    return bucket, tier, distance, str(event.get("eventId") or "")


# 2.9.19: slot reservation. With 123 declared results and a 120-event cap the
# declared-first sort above gave every slot to declared companies (all of them
# are "tier 0"), so from 12 Oct no upcoming company was re-priced (BPCL's last
# session stayed 09 Oct a week before its result) and never-enriched companies
# (LICI, TEAMLEASE: no price, no sector) were never reached.
ENRICH_SLOTS_DECLARED = int(os.getenv("ENRICH_SLOTS_DECLARED", "35"))   # A: declared that still need work
ENRICH_SLOTS_UPCOMING = int(os.getenv("ENRICH_SLOTS_UPCOMING", "45"))   # B: reporting within 7 days, prices stale
# 2.9.38: peak of the season. When more liquid reactions / unread figures are
# due than A has slots, A borrows from C (then B) up to this; the total stays
# MAX_ACTIVE_ENRICH_EVENTS. RELIANCE's 2 Nov reaction waited among 254 due rows.
# 2.9.42: 70 -> 95. 527 rows were urgent on 5 Nov; pre-result prices of upcoming
# companies wait with no harm (a result's pass re-reads the whole history).
ENRICH_SLOTS_DECLARED_SURGE = int(os.getenv("ENRICH_SLOTS_DECLARED_SURGE", "95"))
ENRICH_LARGE_CAP_CR = 5000        # 2.9.42: urgent rows of this size or more go first
ENRICH_UPCOMING_WINDOW_DAYS = 7
ENRICH_RECENT_RESULT_DAYS = 5     # declared this recently: concall / transcript / reaction still moving
REACTION_DUE_TRADED_DAYS = 10   # 2.9.34: reaction-due rank only for stocks that traded this recently
ENRICH_RESERVE_LIVE = 20          # 2.9.39: of the surge's declared slots, kept for live Radar plans
ENRICH_RESERVE_GAPS = 5           # 2.9.39: ... and for a tradable stock's figure gaps
FILING_MISSING_RETRY_DAYS = 30    # 2.9.39: look for a quarter's NSE filing this long after the result
ENRICH_RETRY_FRESH_HOURS = 2      # 2.9.33: a fresh result without figures re-jumps the queue after this


def last_completed_session(today: date | None = None) -> date:
    """Latest trading session whose close is in (session_closed)."""
    d = today or now_ist().date()
    for _ in range(15):
        if is_trading_day(d) and session_closed(d):
            return d
        d -= timedelta(days=1)
    return d


def _last_enriched(event: dict[str, Any]) -> datetime:
    """Latest attempt of any per-event fetch; oldest first rotates the list."""
    ts = [parse_datetime((v or {}).get("lastAttempt")) for v in (event.get("fetch") or {}).values() if isinstance(v, dict)]
    ts = [t for t in ts if t is not None]
    return max(ts) if ts else datetime(1970, 1, 1, tzinfo=timezone.utc)


def enrichment_group(event: dict[str, Any], today: date | None = None,
                     last_session: date | None = None, held: set[str] | None = None) -> tuple[str, int]:
    """(group, rank within the group; lower first).
    A  declared, still needs work. Rank -1 open trade (positions.json) with
       prices behind; 0 result in the last 2 days with
       prices behind or figures missing; 1 open trade / live plan with prices
       behind; 2 prices behind the last closed session; 3 figures not read;
       4 concall pending or result in the last 5 days (transcript check).
       2.9.33: rank 3 also holds results of the last 10 days with figures
       but no YoY; a fresh no-figures row tried < 2 h ago drops from 0 to 3.
       2.9.39: ranks are not the processing order; see _a_order.
    B  not declared: result due today or in the last 2 days (filing awaited,
       rank 0), or within 7 days / overdue with prices behind (rank 1).
    C  never enriched: no price history or no sector.
    D  everything else (settled declared, fresh upcoming, far upcoming)."""
    today = today or now_ist().date()
    last_session = last_session or last_completed_session(today)
    released = boolish(meta_value(event, "results_released")) is True
    rd = parse_date(meta_value(event, "result_date"))
    price = (event.get("plus") or {}).get("price") or {}
    ls = parse_date(price.get("last_session"))
    never_priced = not price
    behind = never_priced or ls is None or ls < last_session
    if released:
        age = (today - rd).days if rd is not None else None
        concall = str((event.get("concall") or {}).get("status") or "").upper() == "SCHEDULED"
        no_figures = meta_value(event, "revenue_cr") is None or meta_value(event, "pat_cr") is None
        sec = event.get("security") or {}
        signal = str((((event.get("derived") or {}).get("plus") or {}).get("plan") or {}).get("signal") or "")
        is_held = bool(held and {str(sec.get("nseSymbol") or "").upper(),
                                 str(sec.get("bseSymbol") or "").upper()} & held)
        live = signal in LIVE_SIGNALS or is_held
        if behind and is_held:
            # 2.9.32: the owner's open trades first. After the close 47 fresh
            # results (rank 0) took every declared slot each hour and GROWW /
            # THELEELA were judged on the previous close all evening.
            return "A", -1
        # 2.9.33: a fresh result without figures jumps the queue only when not
        # tried for ENRICH_RETRY_FRESH_HOURS (the NSE listing is cached 3 h);
        # otherwise it rotates with the other figure gaps in rank 3. A result
        # of the last 10 days with figures but no YoY rotates there too, so
        # its 3-hourly XBRL re-read is actually reached (DRREDDY 23-26 Oct).
        tried_recently = (now_ist() - _last_enriched(event)).total_seconds() < ENRICH_RETRY_FRESH_HOURS * 3600
        yoy_missing = (not no_figures and age is not None and 0 <= age <= 10
                       and comparatives_missing({k: meta_value(event, k) for k in
                                                 ("revenue_yoy_pct", "pat_yoy_pct", "pat_trend")}))
        # 2.9.39: the cached NSE listing was read before the quarter's filing
        # appeared (DRREDDY: read 23 Oct, still no filing on day 11). Keep
        # looking for FILING_MISSING_RETRY_DAYS, not only 10.
        filing_unread = (not no_figures and age is not None and 0 <= age <= FILING_MISSING_RETRY_DAYS
                         and comparatives_missing({k: meta_value(event, k) for k in
                                                   ("revenue_yoy_pct", "pat_yoy_pct", "pat_trend")})
                         and _listing_lacks_period(event))
        yoy_missing = yoy_missing or filing_unread
        # 2.9.112: NSE answered an EMPTY listing (MCX, TIMEX, ELANTAS ... Rs 1,000 Cr+, no YoY for weeks): the
        # rules above need a listed row, so these sat in group D. Ask again once a day, at most EMPTY_LISTING_REREADS.
        if not tried_recently and (_listing_empty_due(event) or _half_year_refile_due(event)):
            return "A", 3
        if age is not None and 0 <= age <= 2 and (behind or (no_figures and not tried_recently)):
            return "A", 0
        # 2.9.37: a parser bump re-reads stored XBRL only on enrichment. When
        # figures are missing and the stored XBRL snapshot is from an older
        # parser, the re-read may fill them (STARHEALTH: 2.9.36's Ind AS 117
        # revenue waited 24 h in rank A2/A3), so it jumps the queue once.
        if no_figures and not tried_recently and _xbrl_reread_pending(event):
            return "A", 0
        # 2.9.47: the cached listing already names this quarter's XBRL, but it
        # was never read (or only skipped by an outage): KUSUMGAR waited 6 days
        # in rank A3 after the 6 Nov NSE outage skipped its read.
        if no_figures and not tried_recently and _known_xbrl_unread(event):
            return "A", 0
        # 2.9.55: BSE table figures do not replace the exchange XBRL. LTF, JSL,
        # SUZLON ... had the 5 Nov XBRL read skipped by the run guard after the
        # BSE table was read; with figures present and daily files keeping
        # prices current they sat in group D for 13 days.
        if not tried_recently and _bse_figures_hide_xbrl(event):
            return "A", 0
        # 2.9.40: declared late by check_overdue_filings; the result date is old,
        # so nothing else here would bring its figures forward in season.
        late = parse_datetime(event.get("lateDeclaredAt"))
        if no_figures and late is not None:
            # 2.9.41: the listing read that declared it stamps lastAttempt; only
            # a real pass since then (prices are always attempted) counts as tried.
            passed = parse_datetime(((event.get("fetch") or {}).get("PRICE_HISTORY") or {}).get("lastAttempt"))
            unserved = passed is None or passed < late
            # 2.9.43: the window only limits repeats; a declaration that has
            # not had one real pass keeps its place however long the queue is.
            if unserved or ((now_ist() - late).total_seconds() < LATE_DECLARED_PRIORITY_DAYS * 86400 and not tried_recently):
                return "A", 0
        # 2.9.34: a closed reaction session the stored prices do not cover yet
        # is as urgent as a fresh result. "age <= 2" counts calendar days, so
        # a Friday after-close filing (reaction Monday) fell to rank 2 on
        # Monday evening and COFORGE's reaction was still unmeasured on
        # Tuesday. Only for stocks that traded within REACTION_DUE_TRADED_DAYS
        # of the session (untraded scrips never fill it) and not tried < 2 h.
        if _reaction_bar_due(event, last_session) and not tried_recently:
            return "A", 0
        if behind and live:
            return "A", 1
        # 2.9.95: a missing YoY that a re-read can now fill (2.9.93: year-ago filing listed, or the other-basis
        # quarterly filing when this one is half-year only) is looked at once a day. With daily EOD files the
        # prices are never "behind", so AARTIIND / UDS / NIVABUPA sat in group D and the fix never ran.
        if not no_figures and _yoy_reread_due(event):
            return "A", 3
        if not behind and _history_leaves_window(event):               # 2.9.162: refetch before it freezes
            return "A", 3
        # 2.9.39: a tradable stock's figure gap goes before plain price
        # catch-up (select_for_enrichment orders rank 3 before 2). After every
        # close ~1,000 rows are "prices behind", so a gap ranked under them was
        # never reached in season. Tried < 2 h ago: back to its old place.
        if behind and (no_figures or yoy_missing) and not tried_recently and not _known_illiquid(event):
            return "A", 3
        if behind:
            return "A", 2
        if no_figures or yoy_missing:
            return "A", 3
        if concall or (age is not None and 0 <= age <= ENRICH_RECENT_RESULT_DAYS):
            return "A", 4
        return "D", 0
    if rd is not None and 0 <= (today - rd).days <= 2:
        return "B", 0
    if rd is not None and (rd - today).days <= ENRICH_UPCOMING_WINDOW_DAYS and behind:
        return "B", 1
    if never_priced or not sector_key(event.get("security") or {}):
        return "C", 0
    return "D", 1


def _reaction_bar_due(event: dict[str, Any], last_session: date) -> bool:
    """A closed reaction session the stored prices do not cover. The stock must
    have traded within REACTION_DUE_TRADED_DAYS of it, so untraded scrips never
    fill the queue. 2.9.43: prices that are old only because nobody fetched them
    since the session say nothing about trading (UNIVCABLES: priced 21 Oct by
    rotation, session 5 Nov, read as untraded)."""
    ls = parse_date(((event.get("plus") or {}).get("price") or {}).get("last_session"))
    rs = parse_date(meta_value(event, "reaction_session"))
    if rs is None or rs > last_session or ls is None or ls >= rs:
        return False
    if (rs - ls).days <= REACTION_DUE_TRADED_DAYS:
        return True
    tried = parse_datetime(((event.get("fetch") or {}).get("PRICE_HISTORY") or {}).get("lastAttempt"))
    return tried is None or tried.astimezone(IST).date() <= rs


def _xbrl_reread_pending(event: dict[str, Any]) -> bool:
    """A stored, not rejected XBRL snapshot parsed by an older XBRL parser."""
    for src in ("NSE_XBRL", "BSE_XBRL"):
        snap = (event.get("financialSnapshots") or {}).get(src) or {}
        if snap and snap.get("parserVersion") != XBRL_PARSER_VERSION \
                and (snap.get("validation") or {}).get("status") != "REJECTED":
            return True
    return False


YOY_REREAD_MAX = 3   # 2.9.95: daily re-reads for a missing YoY before giving up (no retry loop)


def xbrl_doc_key(url: Any) -> str:
    """2.9.96: one XBRL document under either archive host (nsearchives.nseindia.com / .in) is one file."""
    return str(url or "").split("?")[0].rstrip("/").rsplit("/", 1)[-1].lower()


def other_quarterly_filing(rows: list[dict[str, Any]], period_end: date, tried: set[str]) -> dict[str, Any] | None:
    """2.9.96: the period's first listed filing whose document is not among `tried` (host-independent)."""
    keys = {xbrl_doc_key(u) for u in tried if u}
    return next((r for r in listing_rows(rows, period_end) if r.get("xbrlUrl") and xbrl_doc_key(r.get("xbrlUrl")) not in keys), None)


HISTORY_REFRESH_MARGIN = 5     # 2.9.162: sessions before a saved history falls out of the end-of-day window


def _history_leaves_window(event: dict[str, Any]) -> bool:
    """2.9.162: the last full price history is about to be (or already is) older
    than the first stored end-of-day file. After that the daily files can no
    longer extend it (a session would be missing): PHOENIXLTD froze on 2 Nov
    when the 3 Nov file was dropped on 17 Dec. NSE stocks that can be traded;
    one try a day."""
    if not normalize_symbol((event.get("security") or {}).get("nseSymbol")) or _known_illiquid(event):
        return False
    pf = (event.get("fetch") or {}).get("PRICE_HISTORY") or {}
    done, tried = parse_datetime(pf.get("lastSuccess")), parse_datetime(pf.get("lastAttempt"))
    days = load_eod()
    if done is None or len(days) < 2 * HISTORY_REFRESH_MARGIN:
        return False
    if tried is not None and (now_ist() - tried).total_seconds() < 20 * 3600:
        return False
    return done.astimezone(IST).date() <= days[HISTORY_REFRESH_MARGIN]["date"]


def _yoy_reread_due(event: dict[str, Any]) -> bool:
    """2.9.95: YoY missing, at least a day since the last XBRL attempt, and something new to read:
    last year's quarterly filing is listed, or this quarter's other-basis filing after a half-year-only one."""
    if not comparatives_missing({k: meta_value(event, k) for k in ("revenue_yoy_pct", "pat_yoy_pct", "pat_trend")}):
        return False
    if int(event.get("yoyRereads") or 0) >= YOY_REREAD_MAX or _known_illiquid(event):
        return False
    last = parse_datetime((((event.get("fetch") or {}).get("NSE_XBRL")) or {}).get("lastAttempt"))
    if last is not None and (now_ist() - last).total_seconds() < 24 * 3600:
        return False
    pe = parse_date((event.get("period") or {}).get("end"))
    rows = (event.get("nseResultListing") or {}).get("rows") or []
    if pe is None or not rows:
        return False
    snap = (event.get("financialSnapshots") or {}).get("NSE_XBRL") or {}
    issues = ((snap.get("validation") or {}).get("issues") or []) + (((snap.get("lastRejected") or {}).get("issues")) or [])
    if "NO_QUARTER_CONTEXT_FOR_PERIOD" in issues:
        skip = set(event.get("xbrlNoQuarter") or []) | {snap.get("documentUrl")}
        return other_quarterly_filing(rows, pe, skip) is not None
    basis = snap.get("basis") if snap.get("basis") in ("CONSOLIDATED", "STANDALONE") else None
    return snap.get("validation", {}).get("status") != "REJECTED" and listing_row(rows, _shift_quarters(pe, -4), basis) is not None


def _known_xbrl_unread(event: dict[str, Any]) -> bool:
    """2.9.47: the cached NSE listing has this quarter's XBRL and no read of it
    is stored: never attempted, attempted before the listing was read, or the
    last attempt was skipped by the run guard (outage). A parse that failed or
    was rejected does not count (no retry loop)."""
    pe = parse_date((event.get("period") or {}).get("end"))
    if pe is None or not (event.get("security") or {}).get("nseSymbol"):
        return False
    listing = event.get("nseResultListing") or {}
    row = listing_row(listing.get("rows") or [], pe)
    if row is None:
        return False
    snap = (event.get("financialSnapshots") or {}).get("NSE_XBRL") or {}
    if snap.get("documentUrl") == row.get("xbrlUrl"):
        return False
    f = (event.get("fetch") or {}).get("NSE_XBRL") or {}
    tried = parse_datetime(f.get("lastAttempt"))
    if tried is None:
        return True
    seen = parse_datetime(listing.get("fetchedAt"))
    if seen is not None and tried < seen:
        return True
    return str(f.get("error") or "").startswith("SourceSkipped")


def _bse_figures_hide_xbrl(event: dict[str, Any]) -> bool:
    """2.9.55: the cached NSE listing names this quarter's XBRL, it was never
    read because the run guard skipped it (outage), and no XBRL snapshot
    exists: the visible figures come from a lower source (BSE table / Yahoo)."""
    snaps = event.get("financialSnapshots") or {}
    err = str((((event.get("fetch") or {}).get("NSE_XBRL") or {}).get("error")) or "")
    # Only the documented case (last read skipped by an outage), so a filing
    # the engine never tries to read cannot jump the queue every 2 h.
    return (err.startswith("SourceSkipped") and not snaps.get("NSE_XBRL") and not snaps.get("BSE_XBRL")
            and _known_xbrl_unread(event))


def _a0_subrank(event: dict[str, Any], last_session: date) -> int:
    """2.9.35: order inside rank A0. 0 = a closed reaction session the stored
    prices do not cover yet (stock traded within REACTION_DUE_TRADED_DAYS),
    1 = figures not read, 2 = only behind by the latest bar (reaction already
    measured). TATACAP's 28 Oct reaction waited behind ~80 results of 26 Oct
    that only needed the new bar."""
    if _reaction_bar_due(event, last_session):
        return 0
    if meta_value(event, "revenue_cr") is None or meta_value(event, "pat_cr") is None:
        return 1
    if _bse_figures_hide_xbrl(event):
        return 1
    return 2


def _known_illiquid(event: dict[str, Any]) -> bool:
    """Failed the liquidity test on stored prices. Unknown is not illiquid."""
    return (((event.get("derived") or {}).get("plus") or {}).get("liquidity") or {}).get("pass") is False


def _live_plan(event: dict[str, Any]) -> bool:
    """The plan shows on the Radar (stored signal) and the stock can be traded."""
    signal = str((((event.get("derived") or {}).get("plus") or {}).get("plan") or {}).get("signal") or "")
    return signal in LIVE_SIGNALS and not _known_illiquid(event)


EMPTY_LISTING_REREADS = 3


def _listing_empty_due(event: dict[str, Any]) -> bool:
    """2.9.112: an NSE company, figures read but no YoY, whose cached NSE listing is EMPTY, read 24 h+ ago, and
    asked again fewer than EMPTY_LISTING_REREADS times (each new read of an empty listing counts one)."""
    if not (event.get("security") or {}).get("nseSymbol") or _known_illiquid(event):
        return False
    if meta_value(event, "revenue_cr") is None or not comparatives_missing(
            {k: meta_value(event, k) for k in ("revenue_yoy_pct", "pat_yoy_pct", "pat_trend")}):
        return False
    listing = event.get("nseResultListing")
    if not isinstance(listing, dict) or listing.get("rows"):
        return False
    if int(event.get("emptyListingRereads") or 0) >= EMPTY_LISTING_REREADS:
        return False
    fetched = parse_datetime(listing.get("fetchedAt"))
    return fetched is None or (now_ist() - fetched).total_seconds() >= 24 * 3600


HALF_YEAR_REFILE_DAYS = 7


def _half_year_refile_due(event: dict[str, Any]) -> bool:
    """2.9.159: the quarter's XBRL held half-year figures only. Companies refile it with the quarter weeks later
    (KRISHNADEF: filed 30 Oct, corrected 16 Dec), so NSE's listing is asked again HALF_YEAR_REFILE_DAYS after the
    last read (a failed ask waits a day). A new document is then read by enrich_financials as usual."""
    if not (event.get("security") or {}).get("nseSymbol") or _known_illiquid(event):
        return False
    snap = (event.get("financialSnapshots") or {}).get("NSE_XBRL") or {}
    if not {"NO_QUARTER_CONTEXT_FOR_PERIOD", "QUARTER_EQUALS_YTD"} & set((snap.get("validation") or {}).get("issues") or []):
        return False
    asked = parse_datetime(((event.get("fetch") or {}).get("NSE_RESULT_LISTING") or {}).get("lastAttempt"))
    if asked is not None and (now_ist() - asked).total_seconds() < 24 * 3600:
        return False
    fetched = parse_datetime((event.get("nseResultListing") or {}).get("fetchedAt"))
    return fetched is None or (now_ist() - fetched).total_seconds() >= HALF_YEAR_REFILE_DAYS * 86400


def _listing_lacks_period(event: dict[str, Any]) -> bool:
    """An NSE company whose cached listing has rows but none for this quarter."""
    rows = (event.get("nseResultListing") or {}).get("rows") or []
    period_end = (event.get("period") or {}).get("end")
    return bool((event.get("security") or {}).get("nseSymbol") and rows
                and not any(r.get("periodEnd") == period_end for r in rows))


def _a_order(rank: int, sub: int, live: bool, illiquid: bool) -> int:
    """2.9.39: processing order of the declared group. Open trades; reaction
    due / figures not read on a fresh result; live Radar plans with prices
    behind (a result of the last 2 days that only needs the latest bar counts
    here when its plan is live); other rows only behind by the latest bar;
    a tradable stock's figure gaps; prices behind; an illiquid stock's gaps;
    transcript checks. On 3 Nov 163 of 196 live plans were priced on a close
    older than the day before: rank 0 sub 2 took every slot ahead of them."""
    if rank < 0:
        return 0
    if rank == 0 and sub <= 1:
        return 1
    if rank == 1 and not illiquid or (rank == 0 and live):
        return 2
    if rank == 0:
        return 3
    if rank == 3 and not illiquid:
        return 4
    if rank in (1, 2):
        return 5
    if rank == 3:
        return 6
    return 7


def _take_declared(keyed: list[tuple[tuple, dict[str, Any]]], slots: int, surge: bool) -> list[dict[str, Any]]:
    """The first `slots` declared rows. 2.9.39: in a surge part of them is kept
    for live Radar plans and for figure gaps: results without figures are
    retried every 2 h, so in season that queue never empties and everything
    under it would wait until the season ends. Processing order is kept."""
    rows = keyed[:slots]
    if surge:
        reserve = {2: ENRICH_RESERVE_LIVE, 4: ENRICH_RESERVE_GAPS}
        kept = {order: [x for x in keyed if x[0][0] == order][:n] for order, n in reserve.items()}
        kept_ids = {id(x[1]) for v in kept.values() for x in v}
        free = max(0, slots - len(kept_ids))
        others = [x for x in keyed if id(x[1]) not in kept_ids][:free]
        rows = sorted(others + [x for v in kept.values() for x in v], key=lambda x: x[0])
    return [e for _, e in rows]


def select_for_enrichment(candidates: list[dict[str, Any]], cap: int, today: date | None = None
                          ) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Reserve slots: A up to ENRICH_SLOTS_DECLARED, B up to
    ENRICH_SLOTS_UPCOMING, C fills the rest; unused slots go to the leftovers
    in the old priority order. Within a group the least recently enriched
    goes first, so a company whose figures never parse cannot hold a slot
    every hour. Order of the result = processing order (run budget)."""
    today = today or now_ist().date()
    last_session = last_completed_session(today)
    held = {str(r.get("symbol") or "").upper() for r in open_positions()} - {""}
    groups: dict[str, list[tuple[tuple, dict[str, Any]]]] = {"A": [], "B": [], "C": [], "D": []}
    tag: dict[int, str] = {}
    urgent = 0
    for ev in candidates:
        g, rank = enrichment_group(ev, today, last_session, held)
        tag[id(ev)] = g
        rd = parse_date(meta_value(ev, "result_date"))
        dist = abs((rd - today).days) if rd is not None else 9999
        last = _last_enriched(ev)
        eid = str(ev.get("eventId") or "")
        if g == "A":
            sub = _a0_subrank(ev, last_session) if rank == 0 else 0
            # 2.9.38: among equally urgent rows, stocks that can be traded go
            # first; an illiquid scrip's reaction can wait for a quiet run.
            known_illiquid = _known_illiquid(ev)
            illiquid = rank == 0 and known_illiquid
            order = _a_order(rank, sub, _live_plan(ev), known_illiquid)
            if rank < 0 or (rank == 0 and sub <= 1 and not illiquid) or order == 2:
                urgent += 1
            # 2.9.42: inside the urgent order large tradable companies go first.
            # HDFCBANK and LT (declared late, listing read just stamped them)
            # sat behind ~390 smaller rows for three runs without figures.
            small = order == 1 and (known_illiquid or (safe_num(meta_value(ev, "market_cap_cr")) or 0) < ENRICH_LARGE_CAP_CR)
            key = (order, small, sub if order == 1 else 0, illiquid, last, dist, eid)
        elif g in ("B", "C"):
            # Pure rotation, least recently enriched first. A result due now
            # jumps the queue only when not looked at for 3 h (the per-company
            # filing listing is cached 3 h anyway), so the 38 "due today"
            # rows cannot take all 45 upcoming slots every hour.
            due_now = g == "B" and rank == 0 and (now_ist() - last).total_seconds() >= 3 * 3600
            key = (0 if due_now else 1, last, dist, eid)
        else:
            key = _enrichment_priority(ev)
        groups[g].append((key, ev))
    for g in groups:
        groups[g].sort(key=lambda x: x[0])
    a = [e for _, e in groups["A"]]
    b = [e for _, e in groups["B"]]
    c = [e for _, e in groups["C"]]
    d = [e for _, e in groups["D"]]
    cap = max(0, int(cap))
    a_slots = ENRICH_SLOTS_DECLARED_SURGE if urgent > ENRICH_SLOTS_DECLARED else ENRICH_SLOTS_DECLARED
    take_a = _take_declared(groups["A"], min(a_slots, cap), surge=urgent > ENRICH_SLOTS_DECLARED)
    take_b = b[:min(ENRICH_SLOTS_UPCOMING, cap - len(take_a))]
    take_c = c[:cap - len(take_a) - len(take_b)]
    selected = take_a + take_b + take_c
    taken = {id(e) for e in take_a}
    rest = [e for e in a if id(e) not in taken] + b[len(take_b):] + c[len(take_c):] + d
    selected += rest[:cap - len(selected)]
    counts = {"declaredNeedsWork": len(a), "upcomingStale": len(b), "neverEnriched": len(c), "settled": len(d),
              "selectedDeclared": sum(1 for e in selected if tag[id(e)] == "A"),
              "selectedUpcoming": sum(1 for e in selected if tag[id(e)] == "B"),
              "selectedNeverEnriched": sum(1 for e in selected if tag[id(e)] == "C"),
              "urgentDeclared": urgent}
    return selected, counts


class YahooAdapter:
    def __init__(self, ctx: SourceContext):
        self.ctx = ctx

    def _ticker_candidates(self, event: dict[str, Any]) -> list[str]:
        sec = event.get("security", {})
        out: list[str] = []
        explicit = str(sec.get("yahooTicker") or "").upper().strip()
        nse_symbol = normalize_symbol(sec.get("nseSymbol"))
        bse_code = str(sec.get("bseCode") or "").strip()

        # Do not invent .NS for a BSE-only company. This was the main source of
        # MICROSE.NS / MACIND.NS 404 loops. Prefer the exchange identity we
        # actually know.
        if nse_symbol:
            if explicit:
                out.append(explicit)
            out.append(f"{nse_symbol}.NS")
            if bse_code.isdigit():
                out.append(f"{bse_code}.BO")
        elif bse_code.isdigit():
            out.append(f"{bse_code}.BO")
            if explicit and explicit.endswith(".BO"):
                out.append(explicit)
        else:
            if explicit:
                out.append(explicit)
            generic = normalize_symbol(sec.get("symbol"))
            if generic and not generic.isdigit():
                out.append(f"{generic}.NS")

        return [t for t in dict.fromkeys(out) if t and not _yahoo_is_negative(t)]

    def history(self, event: dict[str, Any], period: str = "18mo") -> tuple[Any, str | None, str | None]:
        if yf is None:
            return None, None, "yfinance unavailable"
        eid = event["eventId"]
        symbol = event.get("security", {}).get("symbol")
        errors = []
        candidates = self._ticker_candidates(event)
        if not candidates:
            return None, None, "no eligible Yahoo ticker (negative-cached or unmapped)"
        for ticker in candidates:
            key = (ticker, period)
            if key in _YAHOO_HISTORY_CACHE:
                cached = _YAHOO_HISTORY_CACHE[key]
                return cached.copy() if hasattr(cached, "copy") else cached, ticker, None
            if not _yahoo_budget("price", YAHOO_PRICE_BUDGET):
                return None, None, "Yahoo price budget exhausted for this run"
            started = time.perf_counter()
            try:
                frame = yf.download(
                    ticker, period=period, interval="1d", auto_adjust=False,
                    progress=False, threads=False, timeout=YAHOO_TIMEOUT_SEC,
                )
                if frame is None or frame.empty:
                    raise RuntimeError("empty history")
                if pd is not None and isinstance(frame.columns, pd.MultiIndex):
                    try:
                        frame = frame.xs(ticker, axis=1, level=1)
                    except Exception:
                        frame.columns = frame.columns.get_level_values(0)
                _YAHOO_HISTORY_CACHE[key] = frame.copy() if hasattr(frame, "copy") else frame
                _yahoo_clear_negative(ticker)
                self.ctx.log.write(
                    source="YAHOO_PRICE", endpoint="history", status="OK",
                    event_id=eid, symbol=str(symbol or ticker),
                    elapsed_ms=round((time.perf_counter() - started) * 1000),
                    extra={"ticker": ticker},
                )
                return frame, ticker, None
            except Exception as exc:
                msg = f"{ticker}: {type(exc).__name__}: {exc}"
                errors.append(msg)
                if _yahoo_hard_failure(msg):
                    _yahoo_mark_negative(ticker, msg)
                self.ctx.log.write(
                    source="YAHOO_PRICE", endpoint="history", status="FAILED",
                    event_id=eid, symbol=str(symbol or ticker), error=msg,
                    elapsed_ms=round((time.perf_counter() - started) * 1000),
                    extra={"ticker": ticker},
                )
        return None, None, "; ".join(errors)

    def fundamentals(self, event: dict[str, Any]) -> tuple[dict[str, Any], str | None, str | None]:
        if yf is None:
            return {}, None, "yfinance unavailable"
        eid = event["eventId"]
        symbol = event.get("security", {}).get("symbol")
        errors = []
        candidates = self._ticker_candidates(event)
        if not candidates:
            return {}, None, "no eligible Yahoo ticker (negative-cached or unmapped)"
        for ticker in candidates:
            if ticker in _YAHOO_FUNDAMENTALS_CACHE:
                return dict(_YAHOO_FUNDAMENTALS_CACHE[ticker]), ticker, None
            if not _yahoo_budget("fundamentals", YAHOO_FUNDAMENTALS_BUDGET):
                return {}, None, "Yahoo fundamentals budget exhausted for this run"
            started = time.perf_counter()
            try:
                t = yf.Ticker(ticker)
                info = t.info or {}
                if not info:
                    raise RuntimeError("empty info")
                out = {
                    "ticker": ticker,
                    "market_cap_cr": round2((safe_num(info.get("marketCap")) or 0) / 1e7) if safe_num(info.get("marketCap")) is not None else None,
                    "trailing_pe": safe_num(info.get("trailingPE")),
                    "forward_pe": safe_num(info.get("forwardPE")),
                    "peg": safe_num(info.get("pegRatio") or info.get("trailingPegRatio")),
                    "roe_pct": (safe_num(info.get("returnOnEquity")) * 100) if safe_num(info.get("returnOnEquity")) is not None and abs(safe_num(info.get("returnOnEquity"))) <= 5 else safe_num(info.get("returnOnEquity")),
                    "free_cash_flow": safe_num(info.get("freeCashflow")),
                    "sector": info.get("sector"),
                    "industry": info.get("industry"),
                    "name": info.get("longName") or info.get("shortName"),
                    "shares_outstanding": safe_num(info.get("sharesOutstanding")),
                    "last_price": safe_num(info.get("currentPrice") or info.get("regularMarketPrice")),
                }
                mcap = safe_num(info.get("marketCap"))
                fcf = safe_num(info.get("freeCashflow"))
                out["fcf_yield_pct"] = (fcf / mcap * 100) if fcf is not None and mcap not in (None, 0) else None
                _YAHOO_FUNDAMENTALS_CACHE[ticker] = dict(out)
                _yahoo_clear_negative(ticker)
                self.ctx.log.write(
                    source="YAHOO_FUNDAMENTALS", endpoint="info", status="OK",
                    event_id=eid, symbol=str(symbol or ticker),
                    elapsed_ms=round((time.perf_counter() - started) * 1000),
                    extra={"ticker": ticker},
                )
                return out, ticker, None
            except Exception as exc:
                msg = f"{ticker}: {type(exc).__name__}: {exc}"
                errors.append(msg)
                if _yahoo_hard_failure(msg):
                    _yahoo_mark_negative(ticker, msg)
                self.ctx.log.write(
                    source="YAHOO_FUNDAMENTALS", endpoint="info", status="FAILED",
                    event_id=eid, symbol=str(symbol or ticker), error=msg,
                    elapsed_ms=round((time.perf_counter() - started) * 1000),
                    extra={"ticker": ticker},
                )
        return {}, None, "; ".join(errors)

    def quarterly(self, event: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        if yf is None or pd is None:
            return {}, "yfinance/pandas unavailable"
        period_end = parse_date(event.get("period", {}).get("end"))
        if period_end is None:
            return {}, "period end unavailable"
        errors = []
        candidates = self._ticker_candidates(event)
        if not candidates:
            return {}, "no eligible Yahoo ticker (negative-cached or unmapped)"
        period_key = period_end.isoformat()
        for ticker in candidates:
            cache_key = (ticker, period_key)
            if cache_key in _YAHOO_QUARTERLY_CACHE:
                return dict(_YAHOO_QUARTERLY_CACHE[cache_key]), None
            if not _yahoo_budget("quarterly", YAHOO_QUARTERLY_BUDGET):
                return {}, "Yahoo quarterly budget exhausted for this run"
            try:
                t = yf.Ticker(ticker)
                stmt = t.quarterly_income_stmt
                if stmt is None or stmt.empty:
                    stmt = t.quarterly_financials
                if stmt is None or stmt.empty:
                    raise RuntimeError("quarterly statement empty")
                cols = []
                for col in stmt.columns:
                    try:
                        cols.append((pd.Timestamp(col).date(), col))
                    except Exception:
                        pass
                if not cols:
                    raise RuntimeError("statement has no date columns")
                current_date, current_col = min(cols, key=lambda x: abs((x[0] - period_end).days))
                if abs((current_date - period_end).days) > 5:
                    raise RuntimeError("latest statement does not match event quarter")

                def row_name(names):
                    normalized = {str(idx).strip().lower(): idx for idx in stmt.index}
                    for name in names:
                        if name.lower() in normalized:
                            return normalized[name.lower()]
                    for low, original in normalized.items():
                        if any(name.lower() in low for name in names):
                            return original
                    return None

                rev_row = row_name(["Total Revenue", "Operating Revenue", "Revenue", "Total Operating Income"])
                pat_row = row_name(["Net Income", "Net Income Common Stockholders", "Profit After Tax"])
                eps_row = row_name(["Basic EPS", "Diluted EPS"])
                if rev_row is None and pat_row is None:
                    raise RuntimeError("revenue/PAT rows unavailable")

                current_rev = safe_num(stmt.loc[rev_row, current_col]) if rev_row is not None else None
                current_pat = safe_num(stmt.loc[pat_row, current_col]) if pat_row is not None else None
                eps = safe_num(stmt.loc[eps_row, current_col]) if eps_row is not None else None

                older = sorted([(d, c) for d, c in cols if d < current_date], reverse=True)
                prev_col = older[0][1] if older else None
                prev_rev = safe_num(stmt.loc[rev_row, prev_col]) if rev_row is not None and prev_col is not None else None
                prev_pat = safe_num(stmt.loc[pat_row, prev_col]) if pat_row is not None and prev_col is not None else None
                target = date(current_date.year - 1, current_date.month, min(current_date.day, 28))
                yoy_options = [(abs((d - target).days), c) for d, c in cols if d < current_date]
                yoy_col = min(yoy_options, key=lambda x: x[0])[1] if yoy_options and min(yoy_options, key=lambda x: x[0])[0] <= 50 else None
                prior_rev = safe_num(stmt.loc[rev_row, yoy_col]) if rev_row is not None and yoy_col is not None else None
                prior_pat = safe_num(stmt.loc[pat_row, yoy_col]) if pat_row is not None and yoy_col is not None else None
                trend, pat_yoy = pat_trend(current_pat, prior_pat)

                scale = 1e7  # yfinance statements are INR; convert to crore.
                out = {
                    "revenue_cr": current_rev / scale if current_rev is not None else None,
                    "pat_cr": current_pat / scale if current_pat is not None else None,
                    "eps": eps,
                    "prior_year_revenue_cr": prior_rev / scale if prior_rev is not None else None,
                    "prior_year_pat_cr": prior_pat / scale if prior_pat is not None else None,
                    "revenue_yoy_pct": pct_change(current_rev, prior_rev),
                    "pat_yoy_pct": pat_yoy,
                    "pat_trend": trend,
                    "revenue_qoq_pct": pct_change(current_rev, prev_rev),
                    "pat_qoq_pct": pat_change_pct(current_pat, prev_pat),
                    "pat_qoq_trend": pat_trend(current_pat, prev_pat)[0],
                    "basis": "UNKNOWN",
                    "statementPeriodEnd": period_end.isoformat() if abs((current_date - period_end).days) <= 5 else current_date.isoformat(),
                    "ticker": ticker,
                    "statement_period": current_date.isoformat(),
                }
                _YAHOO_QUARTERLY_CACHE[cache_key] = dict(out)
                _yahoo_clear_negative(ticker)
                return out, None
            except Exception as exc:
                msg = f"{ticker}: {type(exc).__name__}: {exc}"
                errors.append(msg)
                if _yahoo_hard_failure(msg):
                    _yahoo_mark_negative(ticker, msg, hours=24)
        return {}, "; ".join(errors)


# ---------------------------------------------------------------------------
# XBRL parser (generic, exchange-first)
# ---------------------------------------------------------------------------


class XBRLParser:
    REVENUE_NAMES = [
        "revenuefromoperations", "revenuefromsaleofproducts", "revenue",
        "totalrevenue", "totalincome",
    ]
    PAT_NAMES = [
        "profitloss", "profitaftertax", "netprofitloss", "profitlossfortheperiod",
        "profitlossattributabletoownersofparent",
    ]
    EPS_NAMES = [
        "basicearningslosspershare", "basiceps", "dilutedearningslosspershare",
    ]

    def __init__(self, ctx: SourceContext):
        self.ctx = ctx

    def _fetch(self, url: str, event_id: str, source: str) -> tuple[bytes, str]:
        if requests is None:
            raise RuntimeError("requests unavailable")
        if url.startswith("/"):
            base = "https://www.nseindia.com" if "NSE" in source else "https://www.bseindia.com"
            url = urljoin(base, url)
        sess = requests.Session()
        sess.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/134 Safari/537.36",
            "Accept": "application/xml,text/xml,application/xhtml+xml,text/html,*/*;q=0.8",
            "Accept-Language": "en-IN,en;q=0.9",
            "Referer": "https://www.nseindia.com/" if "NSE" in source else "https://www.bseindia.com/",
        })
        if "nseindia.com" in url:
            try:
                sess.get("https://www.nseindia.com/", timeout=12)
            except Exception:
                pass
        started = time.perf_counter()
        try:
            response = with_retry(lambda: sess.get(url, timeout=25), source=source)
            response.raise_for_status()
            blob = response.content
            suffix = "zip" if blob[:2] == b"PK" else "xml"
            raw_ref = self.ctx.raw.save(source, event_id, "xbrl", blob, suffix=suffix)
            self.ctx.log.write(
                source=source, endpoint="xbrl", status="OK", event_id=event_id,
                http_status=response.status_code, raw_ref=raw_ref,
                elapsed_ms=round((time.perf_counter() - started) * 1000),
                extra={"url": url},
            )
            return blob, raw_ref
        except Exception as exc:
            self.ctx.log.write(
                source=source, endpoint="xbrl",
                status="SKIPPED" if isinstance(exc, SourceSkipped) else "FAILED", event_id=event_id,
                error=f"{type(exc).__name__}: {exc}", http_status=_exc_status(exc),
                elapsed_ms=round((time.perf_counter() - started) * 1000), extra={"url": url},
            )
            raise

    @staticmethod
    def _local(tag: str) -> str:
        return tag.split("}")[-1].split(":")[-1]

    @staticmethod
    def _num_text(text: str | None, scale: int = 0) -> float | None:
        if text is None:
            return None
        s = text.strip().replace(",", "")
        if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?", s):
            return None
        try:
            return float(s) * (10 ** scale)
        except Exception:
            return None

    def _documents(self, blob: bytes) -> list[bytes]:
        if blob[:2] != b"PK":
            return [blob]
        docs = []
        try:
            from io import BytesIO
            with zipfile.ZipFile(BytesIO(blob)) as zf:
                for name in zf.namelist():
                    if name.lower().endswith((".xml", ".xbrl", ".html", ".xhtml")):
                        docs.append(zf.read(name))
        except Exception:
            pass
        return docs

    def parse(self, blob: bytes, period_end: date) -> dict[str, Any]:
        return parse_xbrl_financials(self._documents(blob), period_end)

    def fetch_parse(self, url: str, event_id: str, period_end: date, source: str) -> tuple[dict[str, Any], str]:
        blob, raw_ref = self._fetch(url, event_id, source)
        return self.parse(blob, period_end), raw_ref


# ---------------------------------------------------------------------------
# XBRL financial extraction (strict)
# ---------------------------------------------------------------------------

# Exact concept names (lower-case local names). Order = preference. No substring
# matching: "profitloss" must never resolve to ProfitLossBeforeTax.
XBRL_REVENUE_CONCEPTS = [
    "revenuefromoperations", "totalrevenuefromoperations", "revenuefromoperationsnet",
    "netsalesincomefromoperations", "incomefromoperations", "revenuefromcontractswithcustomers",
]
XBRL_BANK_REVENUE_CONCEPTS = ["interestearned", "totalinterestearned"]
# Insurers (in-capmkt insurance taxonomy, verified on ICICIGI / SBILIFE Q1 FY27 filings).
XBRL_INSURANCE_REVENUE_CONCEPTS = ["premiumearned", "netpremiumincome", "netpremiumwritten", "grosspremiumincome",
                                   "grosspremiumswritten"]
# 2.9.36: insurers filing under Ind AS 117 (NSE taxonomy IF_INS_COM_IND_AS,
# STARHEALTH Q2 FY27): the top line is InsuranceRevenue. A different concept
# from premium earned, so never compared with an old-format filing.
XBRL_IND_AS_117_REVENUE_CONCEPTS = ["insurancerevenue"]
XBRL_TOTAL_INCOME_CONCEPTS = ["income", "totalincome", "totalrevenue"]
XBRL_PAT_OWNER_CONCEPTS = [
    "profitlossforperiodattributabletoownersofparent", "profitorlossattributabletoownersofparent",
    "profitlossattributabletoownersofparent", "netprofitlossforperiodattributabletoownersofparent",
    "profitlossfortheperiodattributabletoownersofparent",
    # banking taxonomy (HDFCBANK consolidated Q1 FY27)
    "profitlossaftertaxesminorityinterestandshareofprofitlossofassociates",
]
XBRL_PAT_CONCEPTS = [
    "profitlossforperiod", "profitloss", "netprofitlossforperiod", "profitlossfortheperiod",
    "netprofitloss", "netprofitlossfortheperiod", "profitaftertax",
    # insurance taxonomy
    "profitlossaftertax", "profitlossaftertaxandextraordinaryitems", "profitlossaftertaxbeforeextraordinaryitems",
]
XBRL_EPS_CONCEPTS = [
    "basicearningslosspershareforcontinuinganddiscontinuedoperations",
    "basicearningslosspersharefromcontinuinganddiscontinuedoperations",
    "basicearningslosspershare", "basicearningspershare", "basiceps",
    "basicearningspershareafterextraordinaryitems", "basicearningspersharebeforeextraordinaryitems",
]
QUARTER_DAYS = (80, 100)
SNAPSHOT_PARSER_VERSION = 2   # 2.9.4: re-parse saved BSE/NSE result tables once (PAT model on QoQ)
XBRL_DISCONTINUED_CONCEPTS = ["profitlossfromdiscontinuedoperationsaftertax", "profitlossfromdiscontinuedoperations"]
XBRL_PARSER_VERSION = 11  # bump to re-read every stored XBRL snapshot once
PAT_JUMP_CHECK = 1        # 2.9.94: bump to re-read only parses with a >500% profit jump


def _xbrl_local(tag: str) -> str:
    return tag.split("}")[-1].split(":")[-1]


def _shift_quarters(d: date, quarters: int) -> date:
    month_index = d.year * 12 + (d.month - 1) + 3 * quarters
    y, m = divmod(month_index, 12)
    m += 1
    last = {1: 31, 2: 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28, 3: 31, 4: 30,
            5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}[m]
    return date(y, m, min(d.day if d.day < 28 else last, last))


def parse_xbrl_financials(documents: list[bytes], period_end: date) -> dict[str, Any]:
    """Extract one quarter's revenue/PAT/EPS from an exchange XBRL instance.

    Rules that prevent mixed or wrong numbers:
    * only contexts without segment/scenario dimensions (no segment revenue);
    * only 80–100 day duration contexts (no half-year / YTD cumulative values);
    * exact concept names, in preference order (no PBT/OCI/minority leakage);
    * prior-year and previous-quarter comparatives come from the SAME document,
      so basis (standalone/consolidated) and restatements always match;
    * monetary facts must be in an INR unit; values are converted to crore.
    """
    contexts: dict[str, dict[str, Any]] = {}
    units: dict[str, str] = {}
    facts: list[dict[str, Any]] = []
    text_facts: dict[str, str] = {}
    for doc in documents:
        try:
            root = ET.fromstring(doc)
        except Exception:
            continue
        for elem in root.iter():
            local = _xbrl_local(elem.tag).lower()
            if local == "context":
                cid = elem.attrib.get("id")
                if not cid:
                    continue
                info: dict[str, Any] = {"start": None, "end": None, "instant": None, "dimensional": False}
                for x in elem.iter():
                    name = _xbrl_local(x.tag).lower()
                    if name == "startdate":
                        info["start"] = parse_date(x.text)
                    elif name == "enddate":
                        info["end"] = parse_date(x.text)
                    elif name == "instant":
                        info["instant"] = parse_date(x.text)
                    elif name in {"explicitmember", "typedmember"}:
                        info["dimensional"] = True
                contexts[cid] = info
                continue
            if local == "unit":
                uid = elem.attrib.get("id")
                if uid:
                    units[uid] = " ".join((x.text or "").strip() for x in elem.iter() if _xbrl_local(x.tag).lower() == "measure").upper()
                continue
            cref = elem.attrib.get("contextRef") or elem.attrib.get("contextref")
            if not cref:
                continue
            text = (elem.text or "").strip()
            unit_ref = elem.attrib.get("unitRef") or elem.attrib.get("unitref")
            if unit_ref is None:
                if text and local not in text_facts:
                    text_facts[local] = text
                continue
            num = text.replace(",", "")
            if not re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", num):
                continue
            value = float(num)
            if elem.attrib.get("sign") == "-":
                value = -value
            facts.append({"name": local, "context": cref, "unit": unit_ref, "value": value})

    issues: list[str] = []

    def quarter_contexts(target_end: date) -> set[str]:
        out = set()
        for cid, c in contexts.items():
            if c["dimensional"] or c["start"] is None or c["end"] is None:
                continue
            days = (c["end"] - c["start"]).days
            if QUARTER_DAYS[0] <= days <= QUARTER_DAYS[1] and abs((c["end"] - target_end).days) <= 3:
                out.add(cid)
        return out

    def pick(concepts: list[str], ctx_ids: set[str], monetary: bool = True) -> tuple[float | None, str | None]:
        for concept in concepts:
            values = {round(f["value"], 4) for f in facts if f["name"] == concept and f["context"] in ctx_ids}
            if not values:
                continue
            use_ids = ctx_ids
            if len(values) > 1:
                # Pre-2025 NSE results XBRL labels its year-to-date context
                # ("FourD") with quarter dates; the period column is "OneD".
                one = {c for c in ctx_ids if c.lower().startswith("one")}
                one_vals = {round(f["value"], 4) for f in facts if f["name"] == concept and f["context"] in one}
                if len(one_vals) == 1:
                    values, use_ids = one_vals, one
            fact = next(f for f in facts if f["name"] == concept and f["context"] in use_ids)
            if len(values) > 1:
                issues.append(f"CONFLICTING_FACTS:{concept}")
                return None, concept
            unit = units.get(fact["unit"], str(fact["unit"]).upper())
            if monetary:
                if "INR" not in unit or "SHARE" in unit:
                    issues.append(f"NON_INR_UNIT:{concept}:{unit}")
                    return None, concept
                return fact["value"] / 1e7, concept
            return fact["value"], concept
        return None, None

    current_ctx = quarter_contexts(period_end)
    prior_ctx = quarter_contexts(_shift_quarters(period_end, -4))
    prev_ctx = quarter_contexts(_shift_quarters(period_end, -1))
    if not current_ctx:
        issues.append("NO_QUARTER_CONTEXT_FOR_PERIOD")
        # 2.9.6: some companies (CORDELIA, newly listed) file only the
        # six-month figure; that is not a parse failure, just no quarter.
        if any(not c["dimensional"] and c["start"] and c["end"] and 170 <= (c["end"] - c["start"]).days <= 190
               and abs((c["end"] - period_end).days) <= 3 for c in contexts.values()):
            issues.append("HALF_YEAR_ONLY")

    nature = " ".join(v for k, v in text_facts.items() if "natureofreport" in k or "standaloneconsolidated" in k).lower()
    basis = "CONSOLIDATED" if "consolidated" in nature and "standalone" not in nature else ("STANDALONE" if "standalone" in nature else "UNKNOWN")

    revenue_definition = "REVENUE_FROM_OPERATIONS"
    rev, rev_concept = pick(XBRL_REVENUE_CONCEPTS, current_ctx)
    revenue_concepts = XBRL_REVENUE_CONCEPTS
    if rev is None and rev_concept is None:
        rev, rev_concept = pick(XBRL_BANK_REVENUE_CONCEPTS, current_ctx)
        revenue_concepts, revenue_definition = XBRL_BANK_REVENUE_CONCEPTS, "INTEREST_EARNED"
    if rev is None and rev_concept is None:
        rev, rev_concept = pick(XBRL_IND_AS_117_REVENUE_CONCEPTS, current_ctx)
        revenue_concepts, revenue_definition = XBRL_IND_AS_117_REVENUE_CONCEPTS, "INSURANCE_REVENUE"
    if rev is None and rev_concept is None:
        rev, rev_concept = pick(XBRL_INSURANCE_REVENUE_CONCEPTS, current_ctx)
        revenue_concepts, revenue_definition = XBRL_INSURANCE_REVENUE_CONCEPTS, "PREMIUM_INCOME"
    if rev is None and rev_concept is None:
        rev, rev_concept = pick(XBRL_TOTAL_INCOME_CONCEPTS, current_ctx)
        revenue_concepts, revenue_definition = XBRL_TOTAL_INCOME_CONCEPTS, "TOTAL_INCOME"
        if rev is not None:
            issues.append("REVENUE_IS_TOTAL_INCOME")

    pat_concepts = (XBRL_PAT_OWNER_CONCEPTS + XBRL_PAT_CONCEPTS) if basis != "STANDALONE" else XBRL_PAT_CONCEPTS
    pat, pat_concept = pick(pat_concepts, current_ctx)
    if pat == 0 and pat_concept in XBRL_PAT_OWNER_CONCEPTS:
        # 2.6.2: companies without minority interest often file the owners'
        # line as 0 (GMBREW Q2 FY27: owners 0, profit for period ₹39.29 Cr).
        total, total_concept = pick(XBRL_PAT_CONCEPTS, current_ctx)
        if total not in (None, 0):
            pat, pat_concept = total, total_concept
            issues.append("OWNERS_PAT_ZERO_USED_TOTAL")
    # 2.9.10: total profit for the period next to the owners' line, so a
    # comparative filing whose owners' line was a 0 placeholder (it then used
    # the total) can be matched when this filing's owners PAT == total PAT.
    pat_total = pat_total_concept = None
    if pat_concept in XBRL_PAT_OWNER_CONCEPTS:
        n_issues = len(issues)
        pat_total, pat_total_concept = pick(XBRL_PAT_CONCEPTS, current_ctx)
        del issues[n_issues:]
    elif pat_concept in XBRL_PAT_CONCEPTS:
        pat_total, pat_total_concept = pat, pat_concept
    # Comparatives must use the SAME concept as the current quarter.
    same_rev = [rev_concept] if rev_concept else revenue_concepts
    same_pat = [pat_concept] if pat_concept else pat_concepts
    prior_rev, _ = pick(same_rev, prior_ctx)
    prior_pat, _ = pick(same_pat, prior_ctx)
    prev_rev, _ = pick(same_rev, prev_ctx)
    prev_pat, _ = pick(same_pat, prev_ctx)
    eps, eps_concept = pick(XBRL_EPS_CONCEPTS, current_ctx, monetary=False)

    # 2.9.8: year-to-date (fiscal year start -> period end), same concepts.
    def ytd_contexts(target_end: date) -> set[str]:
        fy_start = date(target_end.year if target_end.month >= 4 else target_end.year - 1, 4, 1)
        return {cid for cid, c in contexts.items()
                if not c["dimensional"] and c["start"] and c["end"] and abs((c["start"] - fy_start).days) <= 3
                and abs((c["end"] - target_end).days) <= 3 and (c["end"] - c["start"]).days > 100}

    def quiet(concept: str | None, ctx_ids: set[str]) -> float | None:
        if not concept or not ctx_ids:
            return None
        vals = {round(f["value"], 4) for f in facts if f["name"] == concept and f["context"] in ctx_ids}
        if len(vals) != 1:
            return None
        fact = next(f for f in facts if f["name"] == concept and f["context"] in ctx_ids)
        unit = units.get(fact["unit"], str(fact["unit"]).upper())
        return fact["value"] / 1e7 if "INR" in unit and "SHARE" not in unit else None

    ytd_now, ytd_prior = ytd_contexts(period_end), ytd_contexts(_shift_quarters(period_end, -4))
    ytd_rev, ytd_pat = quiet(rev_concept, ytd_now), quiet(pat_concept, ytd_now)
    ytd_prior_rev, ytd_prior_pat = quiet(rev_concept, ytd_prior), quiet(pat_concept, ytd_prior)
    ytd_trend, ytd_pat_pct = pat_trend(ytd_pat, ytd_prior_pat)

    # 2.9.29: profit from discontinued operations in the quarter (None = no
    # such line). A filing with a non-zero figure reports revenue for the
    # continuing perimeter only (LTTS Q2 FY27 after selling a unit).
    discontinued = None
    for c_ in XBRL_DISCONTINUED_CONCEPTS:
        discontinued = quiet(c_, current_ctx)
        if discontinued is not None:
            break

    trend, pat_yoy = pat_trend(pat, prior_pat)
    return {
        "ytd_revenue_cr": round2(ytd_rev),
        "ytd_pat_cr": round2(ytd_pat),
        "prior_ytd_revenue_cr": round2(ytd_prior_rev),
        "prior_ytd_pat_cr": round2(ytd_prior_pat),
        "ytd_revenue_yoy_pct": round2(pct_change(ytd_rev, ytd_prior_rev)),
        "ytd_pat_yoy_pct": round2(ytd_pat_pct),
        "ytd_pat_trend": ytd_trend,
        "revenue_cr": round2(rev),
        "pat_cr": round2(pat),
        "eps": round2(eps),
        "prior_year_revenue_cr": round2(prior_rev),
        "prior_year_pat_cr": round2(prior_pat),
        "revenue_yoy_pct": round2(pct_change(rev, prior_rev)),
        "pat_yoy_pct": round2(pat_yoy),
        "pat_trend": trend,
        "revenue_qoq_pct": round2(pct_change(rev, prev_rev)),
        "pat_qoq_pct": round2(pat_change_pct(pat, prev_pat)),
        "pat_qoq_trend": pat_trend(pat, prev_pat)[0],
        "basis": basis,
        "_meta": {
            "periodEnd": period_end.isoformat(),
            "revenueDefinition": revenue_definition if rev is not None else None,
            "concepts": {"revenue": rev_concept, "pat": pat_concept, "eps": eps_concept},
            # 2.9.4: unrounded crore figures; growth from rounded crores was off
            # for small companies (INDBANK PAT -13.44% vs -12.97% exact).
            "exact": {"revenue_cr": rev, "pat_cr": pat, "ytd_revenue_cr": ytd_rev, "ytd_pat_cr": ytd_pat},
            "patTotalCr": pat_total,
            # 2.9.17: which total-profit element patTotalCr is, so a filing with
            # no owners' line (TATATECH / MRPL Q2 FY27) can be compared with the
            # SAME element in last year's filing.
            "patTotalConcept": pat_total_concept if pat_total is not None else None,
            "patQoQRawPct": round2(pct_change(pat, prev_pat)),
            "discontinuedCr": round2(discontinued),
            "issues": issues,
            "comparativesFromSameDocument": True,
        },
    }


# ---------------------------------------------------------------------------
# Discovery normalization
# ---------------------------------------------------------------------------


_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_QUARTER_ENDS = {(3, 31), (6, 30), (9, 30), (12, 31)}


def extract_period_from_text(text: Any, filed_on: date | None = None) -> date | None:
    """Return the fiscal quarter-end explicitly named in a filing headline.

    BSE announcements carry the period only in free text ("quarter ended
    31.12.2025", "Half year ended on 30th September,2026", "June 30, 2026").
    Inferring the period from the filing date alone mislabels late filers: a
    Q4 FY25 result filed on 07-Oct-2026 is NOT a Q2 FY27 result.
    Only real quarter-end dates on/before the filing date are accepted.
    """
    if not text:
        return None
    t = re.sub(r"\s+", " ", str(text))
    found: list[date] = []

    def add(y: Any, m: Any, d: Any) -> None:
        try:
            y, m, d = int(y), int(m), int(d)
        except (TypeError, ValueError):
            return
        if y < 100:
            y += 2000
        if (m, d) not in _QUARTER_ENDS or not (2000 <= y <= 2100):
            return
        candidate = date(y, m, d)
        if filed_on is not None and candidate > filed_on:
            return
        found.append(candidate)

    for d, m, y in re.findall(r"(?<!\d)(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})(?!\d)", t):
        add(y, m, d)
    for d, mon, y in re.findall(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?[\s.\-]*(?:of\s+)?([A-Za-z]{3,9})[\s,.\-]*(\d{4})", t):
        if mon.lower() in _MONTHS:
            add(y, _MONTHS[mon.lower()], d)
    for mon, d, y in re.findall(r"([A-Za-z]{3,9})[\s.\-]*(\d{1,2})(?:st|nd|rd|th)?[\s,]*(\d{4})", t):
        if mon.lower() in _MONTHS:
            add(y, _MONTHS[mon.lower()], d)
    # "Q2 FY27", "Q2 FY 2026-27", "Q2FY2027".
    for q, a, b in re.findall(r"\bQ([1-4])\s*(?:FY|F\.Y\.?)\s*'?(\d{2,4})(?:\s*[-/]\s*(\d{2,4}))?", t, flags=re.I):
        fy_end = int(b or a)
        fy_end = fy_end + 2000 if fy_end < 100 else fy_end
        q = int(q)
        y, m, d = {1: (fy_end - 1, 6, 30), 2: (fy_end - 1, 9, 30), 3: (fy_end - 1, 12, 31), 4: (fy_end, 3, 31)}[q]
        add(y, m, d)
    # "quarter ended June 2026" / "Sep-2026": month + year names a quarter end.
    for mon, y in re.findall(r"\b([A-Za-z]{3,9})[\s,.\-']*(\d{4})(?!\d)", t):
        m = _MONTHS.get(mon.lower())
        if m in (3, 6, 9, 12):
            add(y, m, 31 if m in (3, 12) else 30)
    if found:
        return max(found)
    # Last resort: "half year ended on 30th September" (no year). Use the most
    # recent such quarter end on/before the filing date.
    if filed_on is not None:
        pairs = re.findall(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th)?\s*(?:of\s+)?([A-Za-z]{3,9})\b", t)
        pairs += [(d, mon) for mon, d in re.findall(r"\b([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?\b", t)]
        for d, mon in pairs:
            m = _MONTHS.get(mon.lower())
            if m is None:
                continue
            for y in (filed_on.year, filed_on.year - 1):
                before = len(found)
                add(y, m, d)
                if len(found) > before:
                    break
    return max(found) if found else None



def extract_isin(item: dict[str, Any]) -> str | None:
    for key, value in item.items():
        if "isin" in str(key).lower() and value:
            s = str(value).strip().upper()
            if re.fullmatch(r"IN[A-Z0-9]{10}", s):
                return s
    return None


def extract_xbrl_url(item: dict[str, Any]) -> str | None:
    for key in (
        "xbrl", "xbrlLink", "xbrl_url", "xbrlURL", "filePath", "fileName",
        "attachment", "ATTACHMENTNAME", "ATTACHMENT", "NSURL",
    ):
        value = first(item, key)
        if value and any(token in str(value).lower() for token in ("xbrl", ".xml", ".zip", ".xhtml")):
            return str(value)
    return None


def normalize_nse_filing(item: dict[str, Any]) -> dict[str, Any] | None:
    symbol = normalize_symbol(first(item, "symbol", "Symbol", "symbolCode", "securitySymbol"))
    if not symbol:
        return None
    filing_ts = parse_datetime(first(item, "broadCastDate", "broadcastDate", "filingDate", "date"))
    period_end = parse_date(first(item, "toDate", "periodEnded", "periodEnd", "endDate"))
    period_source = "EXCHANGE_PERIOD_FIELD"
    if period_end is None:
        period_end = expected_period_end(filing_ts.date() if filing_ts else None)
        period_source = "INFERRED_FROM_FILING_DATE"
    consolidated = str(first(item, "consolidated", default="") or "").strip().lower()
    basis = "CONSOLIDATED" if consolidated == "consolidated" else ("STANDALONE" if consolidated in {"non-consolidated", "standalone"} else "UNKNOWN")
    cumulative = str(first(item, "cumulative", default="") or "").strip().lower()
    return {
        "security": {
            "symbol": symbol,
            "nseSymbol": symbol,
            "isin": extract_isin(item),
            "name": first(item, "companyName", "company", "comp", default=symbol),
        },
        "periodEnd": period_end,
        "quarter": fiscal_quarter(period_end),
        "released": True,
        "filingTimestamp": filing_ts,
        "source": "NSE_FINANCIAL_RESULTS",
        "xbrlUrl": extract_xbrl_url(item),
        "basis": basis,
        "cumulative": cumulative == "cumulative",
        "periodSource": period_source,
        "fromDate": parse_date(first(item, "fromDate")),
        "headline": f"{first(item, 'relatingTo', default='')} {first(item, 'period', default='')} {first(item, 'consolidated', default='')}".strip(),
        "raw": item,
    }


def normalize_nse_integrated(item: dict[str, Any]) -> dict[str, Any] | None:
    """Row of NSE's Integrated Filing (Financials) index -> filing candidate."""
    if "financ" not in str(item.get("type") or "").lower():
        return None
    symbol = normalize_symbol(first(item, "symbol"))
    period_end = parse_date(first(item, "qe_Date", "qeDate"))
    if not symbol or period_end is None:
        return None
    filed = parse_datetime(first(item, "broadcast_Date", "broadcastDate", "creation_Date"))
    revised = parse_datetime(item.get("revised_Date"))
    nature = str(item.get("consolidated") or "").strip().lower()
    basis = "CONSOLIDATED" if nature.startswith("consolidated") else ("STANDALONE" if nature.startswith("standalone") else "UNKNOWN")
    xbrl = str(item.get("xbrl") or "").strip()
    if not xbrl.startswith("http") or xbrl.rstrip("/").endswith("/null"):
        xbrl = None
    m = period_end.month - 2
    from_date = date(period_end.year if m > 0 else period_end.year - 1, m if m > 0 else m + 12, 1)
    return {
        "security": {"symbol": symbol, "nseSymbol": symbol, "isin": None,
                     "name": first(item, "cmName", "smName", default=symbol)},
        "periodEnd": period_end,
        "quarter": fiscal_quarter(period_end),
        "released": True,
        "filingTimestamp": filed,
        "revisedAt": revised,
        "source": "NSE_INTEGRATED_FILING",
        "xbrlUrl": xbrl,
        "basis": basis,
        "cumulative": False,
        "periodSource": "EXCHANGE_PERIOD_FIELD",
        "fromDate": from_date,
        "headline": f"Integrated Filing - Financials {item.get('consolidated') or ''} {item.get('type_Sub') or ''}".strip(),
        "raw": item,
    }


def normalize_nse_meeting(item: dict[str, Any]) -> dict[str, Any] | None:
    purpose = str(first(item, "bm_purpose", "purpose", "bmPurpose", "subject", "description", "bm_desc", default="") or "")
    desc = str(first(item, "bm_desc", "description", default="") or "")
    # 2.9.6: "Board Meeting Intimation" rows name the results only in the
    # description (BSHSL: meeting on 15-Oct-2026 "to consider ... results").
    if "result" not in purpose.lower() and "result" not in desc.lower():
        return None
    symbol = normalize_symbol(first(item, "bm_symbol", "symbol", "Symbol", "symbolCode", "securitySymbol"))
    d = parse_date(first(item, "bm_date", "meetingDate", "bmDate", "date", "boardMeetingDate"))
    if not symbol or d is None:
        return None
    period_end = expected_period_end(d)
    return {
        "security": {
            "symbol": symbol,
            "nseSymbol": symbol,
            "name": first(item, "sm_name", "companyName", "company", "comp", default=symbol),
            "sector": first(item, "sm_indusrty", "industry"),
            "isin": extract_isin(item),
        },
        "periodEnd": period_end,
        "quarter": fiscal_quarter(period_end),
        "released": False,
        "resultDate": d,
        "source": "NSE_FINANCIAL_RESULTS",
        "raw": item,
    }


def bse_symbol_code(item: dict[str, Any]) -> tuple[str, str | None]:
    code = first(item, "SCRIP_CD", "SCRIPCODE", "SCRIP_CODE", "scripcode", "scrip_Code", "SecurityCode", "Code")
    code_s = str(code).strip() if code not in (None, "") else None
    symbol = normalize_symbol(first(item, "SYMBOL", "symbol", "short_name", "SHORT_NAME"))
    return symbol, code_s


def normalize_bse_announcement(item: dict[str, Any]) -> dict[str, Any] | None:
    symbol, code = bse_symbol_code(item)
    event_ts = parse_datetime(first(item, "NEWS_DT", "DT_TM", "NEWS_DATE", "BroadcastDate", "date"))
    if event_ts is None:
        return None
    headline = " ".join(str(first(item, k, default="") or "") for k in ("HEADLINE", "NEWSSUB", "MORE"))
    text_period = extract_period_from_text(headline, event_ts.date())
    if text_period is not None:
        period_end, period_source = text_period, "FILING_TEXT"
    else:
        period_end, period_source = expected_period_end(event_ts.date()), "INFERRED_FROM_FILING_DATE"
    low = headline.lower()
    basis = "CONSOLIDATED" if "consolidated" in low else ("STANDALONE" if "standalone" in low else "UNKNOWN")
    return {
        "security": {
            "symbol": symbol,
            "bseSymbol": symbol or None,
            "bseCode": code,
            "isin": extract_isin(item),
            "name": first(item, "SLONGNAME", "LONG_NAME", "COMPANYNAME", "CompanyName", default=symbol or code),
        },
        "periodEnd": period_end,
        "quarter": fiscal_quarter(period_end),
        "released": True,
        "filingTimestamp": event_ts,
        "source": "BSE_RESULT_ANNOUNCEMENT",
        "xbrlUrl": extract_xbrl_url(item),
        "basis": basis,
        "periodSource": period_source,
        "headline": headline.strip()[:300],
        "raw": item,
    }


def normalize_bse_calendar(item: dict[str, Any]) -> dict[str, Any] | None:
    symbol, code = bse_symbol_code(item)
    d = parse_date(first(item, "meeting_date", "ResultDate", "RESULTDATE", "MeetingDate", "BoardMeetingDate", "date"))
    if d is None:
        return None
    period_end = expected_period_end(d)
    return {
        "security": {
            "symbol": symbol,
            "bseSymbol": symbol or None,
            "bseCode": code,
            "isin": extract_isin(item),
            "name": first(item, "SLONGNAME", "LONG_NAME", "COMPANYNAME", "CompanyName", default=symbol or code),
        },
        "periodEnd": period_end,
        "quarter": fiscal_quarter(period_end),
        "released": False,
        "resultDate": d,
        "source": "BSE_RESULT_ANNOUNCEMENT",
        "raw": item,
    }


FILING_HISTORY_MAX = 20


def record_filing(event: dict[str, Any], candidate: dict[str, Any], raw_ref: str | None) -> None:
    """Keep every exchange filing seen for this event (evidence + XBRL choice)."""
    filing_ts = candidate.get("filingTimestamp")
    entry = {
        "source": candidate.get("source"),
        "filedAt": filing_ts.isoformat() if filing_ts else None,
        "periodEnd": candidate["periodEnd"].isoformat() if candidate.get("periodEnd") else None,
        "periodSource": candidate.get("periodSource"),
        "basis": candidate.get("basis") or "UNKNOWN",
        "cumulative": candidate.get("cumulative"),
        "xbrlUrl": candidate.get("xbrlUrl"),
        "headline": candidate.get("headline"),
        "rawRef": raw_ref,
        "seenAt": iso_now(),
    }
    filings = event.setdefault("filings", [])
    key = (entry["source"], entry["filedAt"], entry["xbrlUrl"])
    for existing in filings:
        if (existing.get("source"), existing.get("filedAt"), existing.get("xbrlUrl")) == key:
            existing.update({k: v for k, v in entry.items() if v is not None})
            break
    else:
        filings.append(entry)
    filings.sort(key=lambda f: str(f.get("filedAt") or ""))
    del filings[:-FILING_HISTORY_MAX]


def select_xbrl_filing(event: dict[str, Any]) -> dict[str, Any] | None:
    """Pick one XBRL document for the event quarter.

    Preference: matching period > consolidated > non-cumulative > latest filed
    (a later filing for the same period is usually a revision). Standalone and
    consolidated documents are never blended; the parser reads only one.
    """
    period_end = event.get("period", {}).get("end")
    options = [f for f in event.get("filings") or [] if f.get("xbrlUrl") and f.get("periodEnd") == period_end]
    if not options:
        return None
    return max(
        options,
        key=lambda f: (
            f.get("basis") == "CONSOLIDATED",
            f.get("cumulative") is not True,
            str(f.get("filedAt") or ""),
        ),
    )


def apply_discovery(store: EventStore, master: SymbolMaster, candidate: dict[str, Any], raw_ref: str | None = None) -> dict[str, Any]:
    security = candidate["security"]
    master.merge(security)
    period_end = candidate.get("periodEnd")
    filing_ts = candidate.get("filingTimestamp")
    if candidate.get("released") and period_end and filing_ts and filing_ts.date() < period_end:
        # A result cannot be filed before its own period ends. This only happens
        # when a date was parsed wrongly; never let it create a declared event.
        return {}
    if candidate.get("released") and candidate.get("periodSource") == "INFERRED_FROM_FILING_DATE":
        # 2.9.4: a filing whose period is only guessed from its date never
        # declares a result (NATURO: "Revised Outcome Of The Board Meeting Held
        # On Thursday, November 20, 2025", filed 9 Oct 2026, was shown as a
        # declared Q2 FY27 result). The raw payload stays saved; promotion needs
        # a filing that names the period (integrity_pass).
        return {}
    event = store.ensure_event(security=security, period_end=period_end, quarter=candidate.get("quarter"))
    source = candidate["source"]
    if candidate.get("released"):
        record_filing(event, candidate, raw_ref)
        known = parse_datetime(store.value(event, "filing_timestamp")) if boolish(store.value(event, "results_released")) is True else None
        if known and filing_ts and period_end and known.date() >= period_end and filing_ts > known:
            # 2.9.182: a later filing of a result already declared (a revision) is kept as evidence and never moves the
            # result's dates. HEGAM filed its Q2 on 3 Nov 2026 and a revised copy on 1 Jan 2027: every run moved the dates to
            # January, the integrity pass moved them back, and the reaction was revoked each time and never measured.
            return event
        store.merge_field(event, "results_released", True, source=source, raw_ref=raw_ref)
        effective_result_date = (
            candidate.get("filingTimestamp").date()
            if candidate.get("filingTimestamp")
            else candidate.get("resultDate") or now_ist().date()
        )
        store.merge_field(event, "result_date", effective_result_date.isoformat(), source=source, raw_ref=raw_ref)
        if candidate.get("filingTimestamp"):
            store.merge_field(event, "filing_timestamp", candidate["filingTimestamp"].isoformat(), source=source, raw_ref=raw_ref)
        store.merge_field(event, "result_source", source, source=source, raw_ref=raw_ref)
        store.set_state(event, "RESULT_FILED", "official exchange result filing/announcement detected")
    else:
        rd_meta = (event.get("fields") or {}).get("result_date") or {}
        detached = (candidate.get("resultDate") is not None and rd_meta.get("status") == "REVOKED"
                    and str(rd_meta.get("revokedReason") or "").startswith("meeting ")
                    and rd_meta.get("value") == candidate["resultDate"].isoformat())
        if detached:
            # 2.9.4: this meeting was shown to be for an earlier quarter.
            store.save(event)
            return event
        cur = parse_date(store.value(event, "result_date"))
        new = candidate.get("resultDate")
        today = now_ist().date()
        # 2.9.6: a date already past (no filing came) never replaces a future
        # scheduled date (BSHSL: rows for 10-Oct and 15-Oct filed together).
        if new and not (cur and cur >= today and new < today):
            store.merge_field(event, "result_date", new.isoformat(), source=source, raw_ref=raw_ref)
        if boolish(store.value(event, "results_released")) is not True:
            store.set_state(event, "SCHEDULED", "board meeting/result calendar discovered")
    chosen = select_xbrl_filing(event)
    if chosen:
        store.force_field(
            event, "xbrl_url", chosen["xbrlUrl"], source=chosen.get("source") or source,
            raw_ref=chosen.get("rawRef"), note=f"basis={chosen.get('basis')} cumulative={chosen.get('cumulative')}",
        )
    store.save(event)
    return event


# ---------------------------------------------------------------------------
# Financial result parsing helpers
# ---------------------------------------------------------------------------


def record_period_end(record: dict[str, Any]) -> date | None:
    return parse_date(first(record, "re_to_dt", "toDate", "periodEnd", "endDate", "period", "quarterEnd"))


def metric(record: dict[str, Any], *aliases: str) -> float | None:
    if not isinstance(record, dict):
        return None
    lowered = {str(k).lower(): v for k, v in record.items()}
    for alias in aliases:
        value = lowered.get(alias.lower())
        x = safe_num(value)
        if x is not None:
            return x
    for k, value in lowered.items():
        if any(alias.lower() in k for alias in aliases):
            x = safe_num(value)
            if x is not None:
                return x
    return None


def margin_bps(now: Any, before: Any) -> float | None:
    a, b = safe_num(now), safe_num(before)
    if a is None or b is None or abs(a) > 150 or abs(b) > 150:
        return None
    return round((a - b) * 100)


def _exact_metric(record: dict[str, Any] | None, *keys: str) -> tuple[float | None, str | None]:
    """Exact-key lookup only (no substring fallback that could pick PBT/OCI)."""
    if not isinstance(record, dict):
        return None, None
    for key in keys:
        x = safe_num(record.get(key))
        if x is not None:
            return x, key
    return None, None


def parse_nse_comparison(payload: dict[str, Any], period_end: date) -> dict[str, Any]:
    """NSE 'results comparison' (5 quarters, values in ₹ lakh).

    * Revenue = re_net_sale (revenue from operations). re_total_inc includes
      other income and is used only as a flagged fallback.
    * Only true quarterly rows (80–100 day from→to span) are used, so half-year
      or annual rows can never be read as a quarter.
    * Current row must end within 3 days of the event period end.
    * This endpoint publishes the standalone statement; the basis is recorded as
      STANDALONE with an explicit assumption flag.
    """
    records = []
    if isinstance(payload, dict):
        records = payload.get("resCmpData") or payload.get("data") or []
    if not isinstance(records, list):
        return {}
    rows: list[tuple[date, dict[str, Any]]] = []
    for r in records:
        if not isinstance(r, dict):
            continue
        to_d = parse_date(first(r, "re_to_dt", "toDate"))
        from_d = parse_date(first(r, "re_from_dt", "fromDate"))
        if to_d is None:
            continue
        if from_d is not None and not (QUARTER_DAYS[0] <= (to_d - from_d).days <= QUARTER_DAYS[1]):
            continue
        rows.append((to_d, r))

    def row_for(target: date) -> dict[str, Any] | None:
        matches = [r for d, r in rows if abs((d - target).days) <= 3]
        if not matches:
            return None
        # A later filing for the same quarter (revision) wins.
        return max(matches, key=lambda r: str(first(r, "re_seq_num", default="") or ""))

    current = row_for(period_end)
    if current is None:
        return {}
    prior = row_for(_shift_quarters(period_end, -4))
    prev = row_for(_shift_quarters(period_end, -1))
    bank = str(payload.get("bankNonBnking") or "").upper() == "Y"

    issues: list[str] = ["BASIS_ASSUMED_STANDALONE"]
    rev_keys = ("re_int_earned", "re_net_sale") if bank else ("re_net_sale",)
    revenue, rev_key = _exact_metric(current, *rev_keys)
    definition = "INTEREST_EARNED" if rev_key == "re_int_earned" else "REVENUE_FROM_OPERATIONS"
    if revenue is None:
        revenue, rev_key = _exact_metric(current, "re_total_inc", "re_tot_inc")
        definition = "TOTAL_INCOME"
        if revenue is not None:
            issues.append("REVENUE_IS_TOTAL_INCOME")
    pat, pat_key = _exact_metric(current, "re_net_profit", "re_con_pro_loss")
    eps, _ = _exact_metric(current, "re_basic_eps_for_cont_dic_opr", "re_basic_eps")
    same_rev = (rev_key,) if rev_key else ()
    same_pat = (pat_key,) if pat_key else ()
    prior_rev, _ = _exact_metric(prior, *same_rev)
    prior_pat, _ = _exact_metric(prior, *same_pat)
    prev_rev, _ = _exact_metric(prev, *same_rev)
    prev_pat, _ = _exact_metric(prev, *same_pat)

    def cr(lakh: float | None) -> float | None:
        return lakh / 100 if lakh is not None else None

    def opm(row: dict[str, Any] | None, sales: float | None) -> float | None:
        """Operating margin = (PBT + interest + depreciation - other income) / revenue."""
        if row is None or not sales or bank:
            return None
        pbt, _ = _exact_metric(row, "re_pro_loss_bef_tax", "re_pro_loss_bef_tax_sum")
        if pbt is None:
            return None
        interest, _ = _exact_metric(row, "re_int_new")
        dep, _ = _exact_metric(row, "re_depr_und_exp")
        oth, _ = _exact_metric(row, "re_oth_inc_new", "re_oth_inc")
        ebitda = pbt + (interest or 0) + (dep or 0) - (oth or 0)
        return ebitda / sales * 100

    opm_now = opm(current, revenue)
    opm_prev = opm(prev, prev_rev)
    opm_prior = opm(prior, prior_rev)
    trend, pat_yoy = pat_trend(cr(pat), cr(prior_pat))
    return {
        "revenue_cr": round2(cr(revenue)),
        "pat_cr": round2(cr(pat)),
        "eps": round2(eps),
        "prior_year_revenue_cr": round2(cr(prior_rev)),
        "prior_year_pat_cr": round2(cr(prior_pat)),
        "revenue_yoy_pct": round2(pct_change(revenue, prior_rev)),
        "pat_yoy_pct": round2(pat_yoy),
        "pat_trend": trend,
        "revenue_qoq_pct": round2(pct_change(revenue, prev_rev)),
        "pat_qoq_pct": round2(pat_change_pct(pat, prev_pat)),
        "pat_qoq_trend": pat_trend(pat, prev_pat)[0],
        "opm_pct": round2(opm_now),
        "opm_prev_q_pct": round2(opm_prev),
        "opm_prior_year_pct": round2(opm_prior),
        "margin_change_bps": margin_bps(opm_now, opm_prior if opm_prior is not None else opm_prev),
        "basis": "STANDALONE",
        "_meta": {
            "periodEnd": period_end.isoformat(),
            "revenueDefinition": definition if revenue is not None else None,
            "patQoQRawPct": round2(pct_change(pat, prev_pat)),
            "concepts": {"revenue": rev_key, "pat": pat_key},
            "issues": issues,
            "comparativesFromSameDocument": True,
            "filedOn": str(first(current, "re_create_dt", default="") or "") or None,
        },
    }


def parse_bse_snapshot(snapshot: dict[str, Any], period_end: date) -> dict[str, Any]:
    """BSE 'results snapshot' (₹ crore, latest 1–2 quarters + last FY).

    * The event quarter must be an exact month/year column; there is no
      "use the first column if close enough" fallback any more.
    * QoQ uses only the column for the immediately preceding quarter, never a
      full-year (FYxx-yy) column.
    * BSE does not say whether these are standalone or consolidated figures and
      provides no prior-year quarter, so YoY stays null (—) from this source.
    """
    if not isinstance(snapshot, dict):
        return {}
    block = snapshot.get("results_in_crores")
    if not isinstance(block, dict):
        return {}
    unit = str(snapshot.get("currency_unit") or "").lower()
    if unit and "cr" not in unit:
        return {}
    fields = block.get("fields") or []
    data = block.get("data") or []
    if len(fields) < 2 or not data:
        return {}
    periods = [str(x).strip() for x in fields[1:]]

    def norm_title(x: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", x.lower()).strip()

    table = {norm_title(str(row[0])): row[1:] for row in data if isinstance(row, list) and row}

    def column_for(target: date) -> int | None:
        for i, label in enumerate(periods):
            if not re.fullmatch(r"[A-Za-z]{3}-\d{2}", label):
                continue  # skip FY25-26, Period2, etc.
            d = parse_date(label)
            if d and d.year == target.year and d.month == target.month:
                return i
        return None

    current_idx = column_for(period_end)
    if current_idx is None:
        return {}
    fy_idx = next((i for i, label in enumerate(periods) if re.fullmatch(r"FY\d{2}-\d{2}", label)), None)
    prev_idx = column_for(_shift_quarters(period_end, -1))
    prior_idx = column_for(_shift_quarters(period_end, -4))

    def val(title: str, idx: int | None) -> float | None:
        values = table.get(title)
        if values is None or idx is None or not (0 <= idx < len(values)):
            return None
        return safe_num(values[idx])

    revenue, pat, eps = val("revenue", current_idx), val("net profit", current_idx), val("eps", current_idx)
    opm_now, opm_prev, opm_prior = val("opm", current_idx), val("opm", prev_idx), val("opm", prior_idx)
    prev_rev, prev_pat = val("revenue", prev_idx), val("net profit", prev_idx)
    prior_rev, prior_pat = val("revenue", prior_idx), val("net profit", prior_idx)
    trend, pat_yoy = pat_trend(pat, prior_pat)
    return {
        "revenue_cr": round2(revenue),
        "pat_cr": round2(pat),
        "eps": round2(eps),
        "prior_year_revenue_cr": round2(prior_rev),
        "prior_year_pat_cr": round2(prior_pat),
        "revenue_yoy_pct": round2(pct_change(revenue, prior_rev)),
        "pat_yoy_pct": round2(pat_yoy),
        "pat_trend": trend,
        "revenue_qoq_pct": round2(pct_change(revenue, prev_rev)),
        "pat_qoq_pct": round2(pat_change_pct(pat, prev_pat)),
        "pat_qoq_trend": pat_trend(pat, prev_pat)[0],
        "opm_pct": round2(opm_now),
        "opm_prev_q_pct": round2(opm_prev),
        "opm_prior_year_pct": round2(opm_prior),
        "margin_change_bps": margin_bps(opm_now, opm_prior if opm_prior is not None else opm_prev),
        "basis": "UNKNOWN",
        "_meta": {
            "periodEnd": period_end.isoformat(),
            "revenueDefinition": "BSE_SNAPSHOT_REVENUE" if revenue is not None else None,
            "patQoQRawPct": round2(pct_change(pat, prev_pat)),
            "concepts": {"revenue": "Revenue", "pat": "Net Profit"},
            "issues": ["BASIS_UNKNOWN"] + ([] if prior_idx is not None else ["NO_PRIOR_YEAR_COLUMN"]),
            "comparativesFromSameDocument": True,
            "reference": {"fy_revenue_cr": val("revenue", fy_idx), "fy_pat_cr": val("net profit", fy_idx)},
        },
    }


# ---------------------------------------------------------------------------
# Price normalization and reaction metrics
# ---------------------------------------------------------------------------


NSE_SERIES_STALE_DAYS = 7
NSE_ALT_PRICE_SERIES = ("BE", "BZ", "SM", "ST")


def _nse_row_date(r: dict[str, Any]) -> date | None:
    return parse_date(first(r, "mTIMESTAMP", "mtimestamp", "CH_TIMESTAMP", "chTimestamp", "date", "Date"))


def nse_rows_last_date(rows: list[Any]) -> date | None:
    ds = [d for d in (_nse_row_date(r) for r in rows if isinstance(r, dict)) if d]
    return max(ds) if ds else None


NSE_SERIES_MISSED_SESSIONS = 3   # today's and yesterday's bar may still be unposted


def nse_sessions_missed(last: date, end: date) -> int:
    """Trading sessions after `last` up to and including `end`."""
    return sum(1 for n in range(1, (end - last).days + 1) if is_trading_day(last + timedelta(days=n)))


NSE_GAP_DAYS = 10            # > 10 calendar days between sessions = missing data, not a holiday
SERIES_CALL_BUDGET = int(os.getenv("SERIES_CALL_BUDGET", "60"))
_SERIES_CALLS = {"n": 0}


def _series_budget_ok() -> bool:
    """Own budget for series look-ups: the shared extra-call budget is often
    spent by then, which let an EQ-only payload replace a full one (VIJIFIN)."""
    if _SERIES_CALLS["n"] >= SERIES_CALL_BUDGET:
        return False
    _SERIES_CALLS["n"] += 1
    return True


def nse_rows_gaps(rows: list[Any]) -> list[tuple[date, date]]:
    ds = sorted({d for d in (_nse_row_date(r) for r in rows if isinstance(r, dict)) if d})
    return [(a, b) for a, b in zip(ds, ds[1:]) if (b - a).days > NSE_GAP_DAYS]


def merge_nse_history_rows(rows: list[Any], more: list[Any]) -> list[Any]:
    """One row per session across series (a stock trades in one at a time)."""
    by: dict[date, dict[str, Any]] = {}
    for r in list(rows) + list(more):
        d = _nse_row_date(r) if isinstance(r, dict) else None
        if d is not None:
            by[d] = r
    return [by[d] for d in sorted(by)]


def nse_history_to_frame(records: Any):
    if pd is None or not isinstance(records, list) or not records:
        return None
    rows = []
    for r in records:
        if not isinstance(r, dict):
            continue
        # NSE renamed its history fields (2025: CH_CLOSING_PRICE -> chClosingPrice,
        # mTIMESTAMP -> mtimestamp). Both spellings are accepted; before this fix
        # every NSE history was silently discarded and BSE close-only data used.
        d = parse_date(first(r, "mTIMESTAMP", "mtimestamp", "CH_TIMESTAMP", "chTimestamp", "date", "Date"))
        if d is None:
            continue
        series = str(first(r, "CH_SERIES", "chSeries", default="EQ") or "EQ").upper()
        if series not in {"EQ", "BE", "BZ", "SM", "ST"}:
            continue
        rows.append({
            "Date": pd.Timestamp(d),
            "Open": safe_num(first(r, "CH_OPENING_PRICE", "chOpeningPrice", "open", "Open")),
            "High": safe_num(first(r, "CH_TRADE_HIGH_PRICE", "chTradeHighPrice", "high", "High")),
            "Low": safe_num(first(r, "CH_TRADE_LOW_PRICE", "chTradeLowPrice", "low", "Low")),
            "Close": safe_num(first(r, "CH_CLOSING_PRICE", "chClosingPrice", "close", "Close")),
            "Volume": safe_num(first(r, "CH_TOT_TRADED_QTY", "chTotTradedQty", "volume", "Volume")),
        })
    if not rows:
        return None
    frame = pd.DataFrame(rows).dropna(subset=["Close"]).sort_values("Date").drop_duplicates("Date", keep="last").reset_index(drop=True)
    return pead_plus.adjust_corporate_actions(frame)


def bse_history_to_frame(payload: Any):
    if pd is None or not isinstance(payload, dict):
        return None
    block = payload.get("Data") or payload.get("data") or {}
    if isinstance(block, dict):
        fields = block.get("fields") or []
        rows = block.get("data") or []
    else:
        return None
    if not fields or not rows:
        return None
    lookup = {str(name).lower(): i for i, name in enumerate(fields)}
    date_i = lookup.get("dttm")
    close_i = lookup.get("vale1")
    volume_i = lookup.get("vole")
    high_i = lookup.get("highe")
    low_i = lookup.get("lowe")
    open_i = lookup.get("opene")
    if date_i is None or close_i is None:
        return None
    out = []
    for row in rows:
        if not isinstance(row, (list, tuple)):
            continue
        d = parse_date(row[date_i] if date_i < len(row) else None)
        close = safe_num(row[close_i] if close_i < len(row) else None)
        if d is None or close is None:
            continue
        out.append({
            "Date": pd.Timestamp(d),
            "Open": safe_num(row[open_i]) if open_i is not None and open_i < len(row) else None,
            "High": safe_num(row[high_i]) if high_i is not None and high_i < len(row) else None,
            "Low": safe_num(row[low_i]) if low_i is not None and low_i < len(row) else None,
            "Close": close,
            "Volume": safe_num(row[volume_i]) if volume_i is not None and volume_i < len(row) else None,
        })
    if not out:
        return None
    return pead_plus.adjust_corporate_actions(pd.DataFrame(out).sort_values("Date").drop_duplicates("Date", keep="last").reset_index(drop=True))


def normalize_yahoo_frame(frame: Any):
    if pd is None or frame is None or getattr(frame, "empty", True):
        return None
    f = frame.copy().reset_index()
    date_col = next((c for c in f.columns if str(c).lower() in {"date", "datetime", "index"}), f.columns[0])
    rename = {date_col: "Date"}
    for name in ("Open", "High", "Low", "Close", "Volume"):
        if name in f.columns:
            rename[name] = name
    f = f.rename(columns=rename)
    if "Date" not in f.columns or "Close" not in f.columns:
        return None
    f["Date"] = pd.to_datetime(f["Date"], errors="coerce").dt.tz_localize(None)
    for name in ("Open", "High", "Low", "Close", "Volume"):
        if name in f.columns:
            f[name] = pd.to_numeric(f[name], errors="coerce")
        else:
            f[name] = None
    return f.dropna(subset=["Date", "Close"]).sort_values("Date").reset_index(drop=True)


PRE_RESULT_MAX_GAP_DAYS = 10
PRE_RESULT_FIELDS = ("pre_result_5d_pct", "pre_result_10d_pct", "pre_result_20d_pct")


def drop_stale_pre_result(store: "EventStore", event: dict[str, Any], metrics: dict[str, Any]) -> bool:
    """Withdraw stored run-up values when the price history before the result is
    months old (untraded scrip): they were computed from stale closes."""
    gapped = metrics.pop("_preResultGap", None) or []
    changed = any([store.revoke_field(event, f, "price history has a hole across this window") for f in gapped])
    if not metrics.pop("_preResultStale", False):
        return changed
    return any([store.revoke_field(event, f, "no trades in the sessions before the result") for f in PRE_RESULT_FIELDS]) or changed


def price_metrics(frame: Any, reaction_date: date | None, window_start: date | None = None) -> dict[str, Any]:
    if pd is None or frame is None or getattr(frame, "empty", True):
        return {}
    f = frame.copy()
    f["Date"] = pd.to_datetime(f["Date"], errors="coerce").dt.tz_localize(None)
    f = f.dropna(subset=["Date", "Close"]).sort_values("Date").reset_index(drop=True)
    if f.empty:
        return {}

    def pct_idx(a: int, b: int):
        old = safe_num(f.loc[a, "Close"])
        new = safe_num(f.loc[b, "Close"])
        return round2(pct_change(new, old))

    reaction_idx = None
    if reaction_date is not None:
        candidates = f.index[f["Date"].dt.date >= reaction_date].tolist()
        reaction_idx = candidates[0] if candidates else None
        # 2.9.6: the reaction session itself is missing from the data.
        if reaction_idx is not None and (f.loc[reaction_idx, "Date"].date() - reaction_date).days > 5:
            reaction_idx = None
    # Two-session window for intraday filings: measure from the close before
    # the filing day; highs/lows/volume span both sessions.
    win_idx = reaction_idx
    if reaction_idx is not None and window_start is not None and window_start < reaction_date:
        w = f.index[(f["Date"].dt.date >= window_start) & (f.index <= reaction_idx)].tolist()
        win_idx = w[0] if w else reaction_idx
    pre_end = win_idx if win_idx is not None else len(f)
    # 2.9.4: a run-up needs recent sessions. ALSTONE (no trades since May)
    # showed 5D/10D 0.0% from months-old closes; missing is not zero.
    today = now_ist().date()
    ref = min(window_start or reaction_date or today, today)
    last_pre = f.loc[pre_end - 1, "Date"].date() if pre_end >= 1 else None
    pre_stale = last_pre is None or (ref - last_pre).days > PRE_RESULT_MAX_GAP_DAYS

    dates = f["Date"].dt.date.tolist()

    def spans_gap(a: int, b: int) -> bool:
        # 2.9.6: a hole in the history (stock in another series) is not a move.
        return any((dates[i + 1] - dates[i]).days > NSE_GAP_DAYS for i in range(max(a, 0), min(b, len(dates) - 1)))

    gapped: list[str] = []

    def pre_move(n: int):
        if pre_stale or pre_end < n + 1:
            return None
        if spans_gap(pre_end - n - 1, pre_end - 1):
            gapped.append(f"pre_result_{n}d_pct")
            return None
        return pct_idx(pre_end - n - 1, pre_end - 1)

    close = pd.to_numeric(f["Close"], errors="coerce")
    latest = safe_num(close.iloc[-1])
    high_52 = safe_num(close.tail(252).max()) if len(close) else None
    out = {
        "pre_result_5d_pct": pre_move(5),
        "pre_result_10d_pct": pre_move(10),
        "pre_result_20d_pct": pre_move(20),
        "_preResultStale": pre_stale,
        "_preResultGap": gapped,
        "distance_52w_high_pct": round2(pct_change(latest, high_52)) if latest is not None and high_52 not in (None, 0) else None,
        "last_price": round2(latest),
        "result_day_return_pct": None,
        "result_day_rvol": None,
        "result_day_low": None,
        "result_day_high": None,
        "post_result_hold_5d": None,
        "post_result_hold_10d": None,
        "box_high": None,
        "box_breakout": None,
        "avg_turnover_20d_cr": None,
    }

    if "Volume" in f.columns:
        volume = pd.to_numeric(f["Volume"], errors="coerce")
        turnover = close * volume / 1e7
        if turnover.tail(20).notna().any():
            out["avg_turnover_20d_cr"] = round(float(turnover.tail(20).mean()), 4)

    if reaction_idx is not None and reaction_idx < len(f):
        if win_idx > 0:
            out["result_day_return_pct"] = pct_idx(win_idx - 1, reaction_idx)
        window = f.loc[win_idx:reaction_idx]
        lows = pd.to_numeric(window["Low"], errors="coerce").dropna()
        highs_w = pd.to_numeric(window["High"], errors="coerce").dropna()
        closes_w = pd.to_numeric(window["Close"], errors="coerce").dropna()
        result_low = safe_num(lows.min()) if not lows.empty else safe_num(closes_w.min())
        result_high = safe_num(highs_w.max()) if not highs_w.empty else safe_num(closes_w.max())
        out["result_day_low"] = round2(result_low)
        out["result_day_high"] = round2(result_high)

        if "Volume" in f.columns:
            vols_w = pd.to_numeric(window["Volume"], errors="coerce").dropna()
            rv = safe_num(vols_w.max()) if not vols_w.empty else None
            prior = pd.to_numeric(f.loc[max(0, win_idx - 20):win_idx - 1, "Volume"], errors="coerce").dropna()
            avg = float(prior.mean()) if not prior.empty else None
            if rv is not None and avg not in (None, 0):
                out["result_day_rvol"] = round2(rv / avg)

        for n in (5, 10):
            end = min(len(f), reaction_idx + n + 1)
            segment = f.iloc[reaction_idx + 1:end]
            if len(segment) >= min(n, 1) and result_low is not None:
                lows = pd.to_numeric(segment["Low"], errors="coerce").dropna()
                if lows.empty:
                    lows = pd.to_numeric(segment["Close"], errors="coerce").dropna()
                if not lows.empty:
                    out[f"post_result_hold_{n}d"] = bool((lows >= result_low).all())

        # Simple Darvas-style post-result box: first 5 sessions after reaction.
        box = f.iloc[win_idx:min(len(f), reaction_idx + 6)]
        highs = pd.to_numeric(box["High"], errors="coerce").dropna()
        if highs.empty:
            highs = pd.to_numeric(box["Close"], errors="coerce").dropna()
        if not highs.empty:
            box_high = float(highs.max())
            out["box_high"] = round2(box_high)
            if latest is not None:
                out["box_breakout"] = bool(latest > box_high * 1.002)

    return out


# ---------------------------------------------------------------------------
# Bootstrap / v1 migration
# ---------------------------------------------------------------------------


def extract_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("stocks", "companies", "data"):
        value = payload.get(key)
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]
    return []


def _canonical_v1_source(row: dict[str, Any]) -> str:
    text = " ".join(
        str(first(row, key, default="") or "")
        for key in ("resultSource", "resultDataSource", "discoverySource", "resultsEvidence", "resultSourceUrl")
    ).lower()
    if "nse" in text and ("financial" in text or "result" in text or "filing" in text):
        return "NSE_FINANCIAL_RESULTS"
    if "bse" in text and "snapshot" in text:
        return "BSE_RESULTS_SNAPSHOT"
    if "bse" in text and ("result" in text or "announcement" in text or "filing" in text):
        return "BSE_RESULT_ANNOUNCEMENT"
    if "yahoo" in text:
        return "YAHOO_QUARTERLY"
    return "V1_MIGRATION"


def _lakh_to_cr(value: Any) -> float | None:
    x = safe_num(value)
    return x / 100 if x is not None else None


def bootstrap_from_v1(store: EventStore, master: SymbolMaster) -> int:
    """One-time, idempotent migration of the last known good v1 feed.

    The old implementation skipped migration as soon as *any* v2 event file
    existed.  A partial run could therefore create exchange-discovered events
    and permanently prevent the previous good data.json from being preserved.
    A committed marker is safer: until migration completes successfully, the
    v1 feed may be replayed and merged non-destructively.
    """
    if V1_MIGRATION_MARKER_PATH.exists() or not DATA_PATH.exists():
        return 0
    try:
        payload = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except Exception:
        return 0
    count = 0
    for row in extract_rows(payload):
        symbol = normalize_symbol(first(row, "symbol", "sym", "ticker", "code"))
        if not symbol:
            continue
        rd = parse_date(first(row, "resultDate", "result_date", "resultsDate", "earningsDate"))
        period_end = parse_date(first(row, "resultPeriodEnd")) or expected_period_end(rd)
        ticker = str(first(row, "yahooTicker", "ticker", default="") or "").upper()
        bse_code = first(row, "bseCode", "bse_code", "scripCode")
        security = {
            "symbol": symbol,
            "nseSymbol": symbol if ticker.endswith(".NS") or (not bse_code and not ticker.endswith(".BO")) else None,
            "bseCode": bse_code,
            "isin": first(row, "isin", "ISIN"),
            "yahooTicker": ticker or None,
            "name": first(row, "name", "company", "companyName", default=symbol),
            "sector": first(row, "sector", "industry"),
            "industry": first(row, "industry"),
        }
        master.merge(security)
        event = store.ensure_event(
            security=security,
            period_end=period_end,
            quarter=first(row, "quarter", "earningsPeriod") or fiscal_quarter(period_end),
        )
        release_source = _canonical_v1_source(row)
        released = boolish(first(row, "resultsReleased", "resultReleased"))
        if released is True:
            store.merge_field(event, "results_released", True, source=release_source, note="migrated last-known-good v1 release proof")
        if rd:
            store.merge_field(event, "result_date", rd.isoformat(), source=release_source if released else "V1_MIGRATION")
        filing_ts = parse_datetime(first(row, "resultVerifiedAt", "filingTimestamp", "broadcastDate"))
        if filing_ts and released:
            store.merge_field(event, "filing_timestamp", filing_ts.isoformat(), source=release_source)
        source_url = first(row, "resultSourceUrl")
        if source_url and any(tok in str(source_url).lower() for tok in ("xbrl", ".xml", ".zip", ".xhtml")):
            store.merge_field(event, "xbrl_url", str(source_url), source=release_source)

        # Preserve all useful last-known-good numeric fields. They have low rank
        # unless the v1 row explicitly names an official source, so v2 exchange
        # data can upgrade them later without losing anything in the meantime.
        revenue_cr = first(row, "latestRevenueCr", "revenueCr")
        if revenue_cr in (None, ""):
            revenue_cr = _lakh_to_cr(first(row, "latestRevenueLakh"))
        pat_cr = first(row, "latestPatCr", "patCr")
        if pat_cr in (None, ""):
            pat_cr = _lakh_to_cr(first(row, "latestPatLakh"))

        mappings = {
            "revenue_cr": revenue_cr,
            "pat_cr": pat_cr,
            "eps": first(row, "reportedEps", "eps"),
            "revenue_yoy_pct": first(row, "revenueYoY"),
            "pat_yoy_pct": first(row, "patYoY"),
            "pat_trend": first(row, "patYoYStatus") or ("TURNAROUND" if boolish(first(row, "patYoYTurnaround")) else None),
            "revenue_qoq_pct": first(row, "revenueQoQ"),
            "pat_qoq_pct": first(row, "patQoQ"),
            "pre_result_5d_pct": first(row, "preResult5dPct", "pre5dPct"),
            "pre_result_10d_pct": first(row, "preResult10dPct", "pre10dPct"),
            "pre_result_20d_pct": first(row, "preResultRunupPct", "pre20dPct"),
            "result_day_return_pct": first(row, "resultDayReturnPct", "resultDayPct"),
            "result_day_rvol": first(row, "relativeVolume", "rvol"),
            "distance_52w_high_pct": first(row, "distanceFrom52wHighPct"),
            "market_cap_cr": first(row, "marketCapCr", "mcapCr"),
            "last_price": first(row, "price", "lastPrice", "ltp"),
            "avg_turnover_20d_cr": first(row, "avgTurnover20dCr"),
            "trailing_pe": first(row, "trailingPE"),
            "forward_pe": first(row, "forwardPE"),
            "peg": first(row, "peg"),
            "roe_pct": first(row, "roePct"),
            "fcf_yield_pct": first(row, "fcfYieldPct"),
        }
        financial_source = _canonical_v1_source(row) if _canonical_v1_source(row) in {
            "NSE_FINANCIAL_RESULTS", "BSE_RESULTS_SNAPSHOT", "YAHOO_QUARTERLY"
        } else "V1_MIGRATION"
        for field, value in mappings.items():
            if value in (None, ""):
                continue
            src = financial_source if field in FINANCIAL_FIELDS else "V1_MIGRATION"
            store.merge_field(event, field, value, source=src, note="migrated from v1 data.json")

        if released is True:
            store.set_state(event, "RESULT_FILED", "migrated last-known-good released result")
            if store.value(event, "revenue_cr") is not None and store.value(event, "pat_cr") is not None:
                store.set_state(event, "FINANCIALS_PARSED", "migrated current-quarter financials")
        elif rd:
            store.set_state(event, "SCHEDULED", "migrated result calendar row")
        store.save(event)
        count += 1
    master.save()
    if count > 0:
        V1_MIGRATION_MARKER_PATH.parent.mkdir(parents=True, exist_ok=True)
        json_dump_atomic(
            V1_MIGRATION_MARKER_PATH,
            {
                "completedAt": iso_now(),
                "rowsProcessed": count,
                "source": "data.json",
                "engineVersion": ENGINE_VERSION,
            },
        )
    return count


def bootstrap_from_v1_intelligence(store: EventStore) -> int:
    """Fill migration gaps from the old intelligence.json without downgrading data."""
    if not INTELLIGENCE_PATH.exists():
        return 0
    try:
        payload = json.loads(INTELLIGENCE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return 0
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return 0

    index: dict[tuple[str, str], dict[str, Any]] = {}
    for event in store.all():
        sym = normalize_symbol(event.get("security", {}).get("symbol") or event.get("security", {}).get("nseSymbol"))
        q = str(event.get("period", {}).get("quarter") or "")
        if sym:
            index[(sym, q)] = event

    changed = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        sym = normalize_symbol(item.get("symbol"))
        q = str(item.get("quarter") or "")
        event = index.get((sym, q))
        if event is None:
            # Fall back to symbol only when there is a single event for it.
            matches = [e for (s, _), e in index.items() if s == sym]
            event = matches[0] if len(matches) == 1 else None
        if event is None:
            continue
        fs = item.get("fundamentalSnapshot") or {}
        pc = item.get("priceContext") or {}
        vm = (item.get("valuationReality") or {}).get("metrics") or {}
        values = {
            "revenue_yoy_pct": item.get("revenueYoY") if item.get("revenueYoY") is not None else fs.get("revenueYoYCalc"),
            "pat_yoy_pct": item.get("patYoY") if item.get("patYoY") is not None else fs.get("patYoYCalc"),
            "pat_trend": item.get("patYoYStatus") or fs.get("patYoYStatus") or ("TURNAROUND" if item.get("patYoYTurnaround") or fs.get("patYoYTurnaround") else None),
            "pre_result_5d_pct": pc.get("pre5dPct"),
            "pre_result_10d_pct": pc.get("pre10dPct"),
            "pre_result_20d_pct": pc.get("pre20dPct"),
            "result_day_return_pct": pc.get("resultDayPct"),
            "result_day_rvol": pc.get("relativeVolume"),
            "distance_52w_high_pct": pc.get("distanceFrom52wHighPct"),
            "last_price": pc.get("lastClose"),
            "trailing_pe": vm.get("trailingPE"),
            "forward_pe": vm.get("forwardPE"),
            "peg": vm.get("peg"),
            "roe_pct": vm.get("roePct"),
            "fcf_yield_pct": vm.get("fcfYieldPct"),
        }
        local_changed = False
        for field, value in values.items():
            if value not in (None, ""):
                local_changed |= store.merge_field(event, field, value, source="V1_MIGRATION", note="migrated from v1 intelligence.json")
        if local_changed:
            store.save(event)
            changed += 1
    return changed


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


# 2.9.38: BSE announcement rows carry the scrip code but no short name.
# Asking the exchange per row, per run cost 1,362 calls (~45 min) on 2 Nov and
# spent the whole run budget before enrichment; codes already in the store never
# need the call. A code is asked at most once a run, and only this many times.
BSE_SCRIP_NAME_BUDGET = int(os.getenv("BSE_SCRIP_NAME_BUDGET", "60"))


def bse_code_symbols(store: EventStore) -> dict[str, str]:
    """BSE code -> BSE short name from the stored events. A code stored with
    two different names is left out (the exchange is asked instead)."""
    seen: dict[str, set[str]] = {}
    for ev in store.all():
        sec = ev.get("security") or {}
        code, sym = str(sec.get("bseCode") or "").strip(), normalize_symbol(sec.get("bseSymbol"))
        if code and sym:
            seen.setdefault(code, set()).add(sym)
    return {code: next(iter(names)) for code, names in seen.items() if len(names) == 1}


def discover_events(store: EventStore, master: SymbolMaster, ctx: SourceContext) -> dict[str, Any]:
    stats = {"nseFilings": 0, "nseUpcoming": 0, "bseFilings": 0, "bseUpcoming": 0, "errors": []}
    now_naive = now_ist().replace(tzinfo=None)

    try:
        with NSEAdapter(ctx) as nse:
            filings, raw_ref = nse.financial_results(
                now_naive - timedelta(days=DISCOVERY_LOOKBACK_DAYS), now_naive
            )
            for item in filings:
                if not isinstance(item, dict):
                    continue
                c = normalize_nse_filing(item)
                if c:
                    apply_discovery(store, master, c, raw_ref)
                    stats["nseFilings"] += 1
            meetings, raw_ref2 = nse.board_meetings(now_naive, now_naive + timedelta(days=UPCOMING_DAYS))
            for item in meetings:
                if not isinstance(item, dict):
                    continue
                c = normalize_nse_meeting(item)
                if c:
                    apply_discovery(store, master, c, raw_ref2)
                    stats["nseUpcoming"] += 1
    except Exception as exc:
        stats["errors"].append(f"NSE discovery: {type(exc).__name__}: {exc}")

    try:
        with BSEAdapter(ctx) as bse:
            # 2.9.40: the calendar has its own try, so a timeout on the
            # announcements does not also lose the schedule.
            try:
                announcements, raw_ref = bse.result_announcements(
                    now_naive - timedelta(days=min(DISCOVERY_LOOKBACK_DAYS, 30)), now_naive
                )
                known_codes = bse_code_symbols(store)
                asked: set[str] = set()
                for item in announcements:
                    if not isinstance(item, dict):
                        continue
                    c = normalize_bse_announcement(item)
                    if c:
                        # Resolve missing BSE symbol if code exists.
                        code = str(c["security"].get("bseCode") or "")
                        if not c["security"].get("symbol") and code:
                            if code not in known_codes and code not in asked and len(asked) < BSE_SCRIP_NAME_BUDGET:
                                asked.add(code)
                                try:
                                    name_payload, _ = bse.scrip_name(code, "DISCOVERY")
                                    known_codes[code] = normalize_symbol(name_payload)
                                except Exception:
                                    pass
                            if known_codes.get(code):
                                c["security"]["symbol"] = known_codes[code]
                                c["security"]["bseSymbol"] = known_codes[code]
                        apply_discovery(store, master, c, raw_ref)
                        stats["bseFilings"] += 1
            except Exception as exc:
                stats["errors"].append(f"BSE announcements: {type(exc).__name__}: {exc}")
            try:
                calendar, raw_ref2 = bse.result_calendar(now_naive, now_naive + timedelta(days=UPCOMING_DAYS))
                for item in calendar:
                    if not isinstance(item, dict):
                        continue
                    c = normalize_bse_calendar(item)
                    if c:
                        apply_discovery(store, master, c, raw_ref2)
                        stats["bseUpcoming"] += 1
            except Exception as exc:
                stats["errors"].append(f"BSE calendar: {type(exc).__name__}: {exc}")
    except Exception as exc:
        stats["errors"].append(f"BSE discovery: {type(exc).__name__}: {exc}")

    master.save()
    return stats


# ---------------------------------------------------------------------------
# Integrity pass: re-verify declarations against saved exchange evidence
# ---------------------------------------------------------------------------

POST_RESULT_FIELDS = (
    "result_day_return_pct", "result_day_rvol", "result_day_low", "result_day_high",
    "post_result_hold_5d", "post_result_hold_10d", "box_high", "box_breakout",
)
RELEASE_FIELDS = ("results_released", "filing_timestamp", "result_source", "reaction_session", "filing_session")


def _security_keys(sec: dict[str, Any]) -> set[str]:
    keys = set()
    if sec.get("isin"):
        keys.add("ISIN:" + str(sec["isin"]).upper())
    for alt in sec.get("altIsins") or []:
        keys.add("ISIN:" + str(alt).upper())
    if sec.get("bseCode"):
        keys.add("BSE:" + str(sec["bseCode"]).strip())
    if sec.get("nseSymbol"):
        keys.add("NSE:" + normalize_symbol(sec["nseSymbol"]))
    return keys


def build_evidence_index(raw_root: Path = RAW_DIR) -> dict[str, list[dict[str, Any]]]:
    """Re-normalise every saved exchange discovery payload with today's
    (corrected) parsers. Evidence = official filing + explicit/derived period."""
    index: dict[str, list[dict[str, Any]]] = {}
    sources = (
        (raw_root / "bse" / "DISCOVERY", "result_announcements-*.json", normalize_bse_announcement),
        (raw_root / "nse" / "DISCOVERY", "financial_results-*.json", normalize_nse_filing),
        # 2.5.4: per-company NSE result listings are evidence too.
        (raw_root / "nse", "[!D]*/financial_results-*.json", normalize_nse_filing),
        (raw_root / "nse", "[!D]*/integrated_filings-*.json", normalize_nse_integrated),
    )
    for folder, pattern, normalizer in sources:
        if not folder.exists():
            continue
        for path in sorted(folder.glob(pattern)):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            items = payload if isinstance(payload, list) else (payload.get("data") or payload.get("Table") or []) if isinstance(payload, dict) else []
            for item in items:
                if not isinstance(item, dict):
                    continue
                c = normalizer(item)
                if not c or not c.get("released") or not c.get("periodEnd") or not c.get("filingTimestamp"):
                    continue
                c = dict(c)
                c.pop("raw", None)
                c["rawRef"] = str(path.relative_to(raw_root.parent)) if raw_root.parent in path.parents else str(path)
                for key in _security_keys(c["security"]):
                    index.setdefault(key, []).append(c)
    return index


def _detach_calendar_date_of_other_period(store: EventStore, event: dict[str, Any], period_end: date,
                                          index: dict[str, list[dict[str, Any]]], sec_keys: list[str],
                                          stats: dict[str, Any]) -> bool:
    """BSE's result calendar gives a meeting date but no period; the period is
    guessed from the date. A late filer's meeting for an EARLIER quarter then
    lands on this quarter (2.9.4: SRUSTEELS / KRRAIL met on 8-9 Oct 2026 for
    their June-2026 results and were listed as Q2 results due that day). When
    the company filed results naming an earlier period on the meeting day (or
    within two days), the date belongs to that period, not this one."""
    meta = (event.get("fields") or {}).get("result_date") or {}
    meeting = parse_date(meta.get("value")) if meta.get("status") == "OK" else None
    if meeting is None:
        return False
    for c in (c for k in sec_keys for c in index.get(k, [])):
        if (c.get("periodSource") in EXPLICIT_PERIOD_SOURCES and c["periodEnd"] < period_end
                and 0 <= (c["filingTimestamp"].date() - meeting).days <= 2):
            store.revoke_field(event, "result_date",
                               f"meeting {meeting.isoformat()} was for period {c['periodEnd'].isoformat()} "
                               f"(filing {c['filingTimestamp'].date().isoformat()} names it)")
            stats["calendarDatesDetached"] = stats.get("calendarDatesDetached", 0) + 1
            if event.get("state") == "SCHEDULED":
                store.force_state(event, "DISCOVERED", "calendar date belonged to an earlier quarter")
            return True
    return False


def _revoke_release(store: EventStore, event: dict[str, Any], reasons: list[str], today: date) -> dict[str, Any]:
    reason = "; ".join(reasons)
    before = {f: store.value(event, f) for f in ("results_released", "result_date", "filing_timestamp")}
    for field in RELEASE_FIELDS + POST_RESULT_FIELDS:
        store.revoke_field(event, field, f"release evidence invalid: {reason}")
    rd_meta = (event.get("fields") or {}).get("result_date") or {}
    rd = parse_date(rd_meta.get("value"))
    if rd_meta.get("status") == "OK" and (rd_meta.get("source") in {"BSE_RESULT_ANNOUNCEMENT", "NSE_FINANCIAL_RESULTS", "NSE_INTEGRATED_FILING"} or (rd and rd < today)):
        store.revoke_field(event, "result_date", f"release evidence invalid: {reason}")
    for field in FINANCIAL_FIELDS:
        store.revoke_field(event, field, "financials belonged to a revoked declaration")
    event.pop("financialIntegrity", None)
    has_calendar = store.value(event, "result_date") is not None
    store.force_state(event, "SCHEDULED" if has_calendar else "DISCOVERED", f"declaration revoked: {reason}")
    entry = {"at": iso_now(), "reasons": reasons, "before": before}
    event.setdefault("integrity", {}).setdefault("revocations", []).append(entry)
    return entry


def rederive_snapshots_from_raw(event: dict[str, Any], raw_root: Path = RAW_DIR) -> int:
    """Replay saved NSE/BSE result payloads through the strict parsers."""
    period_end = parse_date(event.get("period", {}).get("end"))
    if period_end is None:
        return 0
    # Payloads are company-level (multi-quarter) and the parsers select the
    # event's own period column/row, so any saved payload for the same company
    # (including folders of duplicate/sibling events) can be replayed safely.
    sec = event.get("security") or {}
    prefixes = {safe_filename(event["eventId"]).rsplit("_", 1)[0]}
    for oid in event.get("mergedFrom") or []:
        prefixes.add(safe_filename(oid).rsplit("_", 1)[0])
    for alt in sec.get("altIsins") or []:
        prefixes.add(safe_filename(str(alt).upper()))
    if sec.get("isin"):
        prefixes.add(safe_filename(str(sec["isin"]).upper()))
    if sec.get("nseSymbol") or sec.get("symbol"):
        prefixes.add(safe_filename("NSE:" + normalize_symbol(sec.get("nseSymbol") or sec.get("symbol"))))
    replay = (
        ("NSE_RESULTS_COMPARISON", raw_root / "nse", "results_comparison-*.json", parse_nse_comparison),
        ("BSE_RESULTS_SNAPSHOT", raw_root / "bse", "results_snapshot-*.json", parse_bse_snapshot),
    )
    added = 0
    for source, base, pattern, parser in replay:
        current = ((event.get("financialSnapshots") or {}).get(source) or {}).get("parserVersion") == SNAPSHOT_PARSER_VERSION
        if not base.exists() or (_has_snapshot(event, source) and current):
            continue
        paths = sorted(
            path for prefix in prefixes for folder in base.glob(f"{prefix}_*") if folder.is_dir()
            for path in folder.glob(pattern)
        )
        for path in sorted(set(paths), key=lambda x: x.stat().st_mtime):
            try:
                parsed = parser(json.loads(path.read_text(encoding="utf-8")) or {}, period_end)
            except Exception:
                continue
            if parsed:
                rel = str(path.relative_to(raw_root.parent)) if raw_root.parent in path.parents else str(path)
                snap = store_financial_snapshot(event, source, parsed, raw_ref=rel)
                added += int(snap["validation"]["status"] != "REJECTED")
    return added


_NAME_STOP = {"ltd", "limited", "the", "co", "company", "corp", "corporation", "inc", "and", "of", "pvt", "private"}


def _issuer_code(isin: Any) -> str | None:
    s = str(isin or "").strip().upper()
    return s[3:7] if re.fullmatch(r"IN[A-Z0-9]{10}", s) else None


def _name_tokens(name: Any) -> list[str]:
    toks = re.findall(r"[a-z0-9]+", str(name or "").lower().replace("&", " and "))
    return [t for t in toks if t not in _NAME_STOP]


def same_company(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Guard before folding two events that share a symbol or BSE code.
    Two ISINs: same issuer code (INE690A01010 / INE690A01028 = old and
    post-split ISIN of one company). Otherwise the first two name words must
    agree; with no names, only an identical BSE code counts."""
    ta, tb = _name_tokens(a.get("name")), _name_tokens(b.get("name"))
    ja, jb = "".join(ta), "".join(tb)
    names_match = bool(ta and tb) and (
        ta[:2] == tb[:2] or (min(len(ta), len(tb)) == 1 and ta[0] == tb[0])
        or (min(len(ja), len(jb)) >= 8 and ja[:12] == jb[:12])    # "Extrusiontechnik" vs "Extrusion Technik"
        # 2.9.37: "NRB Bearing" vs "NRB Bearings": the shorter joined name (>= 8
        # letters) is the start of the longer one.
        or (min(len(ja), len(jb)) >= 8 and ja[:min(12, len(ja), len(jb))] == jb[:min(12, len(ja), len(jb))]))
    ia, ib = _issuer_code(a.get("isin")), _issuer_code(b.get("isin"))
    if ia and ib and ia != ib:
        # Different issuer codes: only the same NSE symbol AND the same full
        # name overrides (one of the two ISINs is malformed/stale).
        na, nb = normalize_symbol(a.get("nseSymbol")), normalize_symbol(b.get("nseSymbol"))
        return bool(na and na == nb and ja and ja == jb)
    if ia and ib:
        return True
    if ta and tb:
        return names_match
    bc_a, bc_b = str(a.get("bseCode") or "").strip(), str(b.get("bseCode") or "").strip()
    return bool(bc_a and bc_a == bc_b)


def _merge_keys(sec: dict[str, Any]) -> set[str]:
    keys = set()
    for k in ("nseSymbol", "symbol", "bseSymbol"):
        sym = normalize_symbol(sec.get(k))
        if sym and not sym.endswith((".BO", ".NS")):
            keys.add("SYM:" + sym)
    bc = str(sec.get("bseCode") or "").strip()
    if bc.isdigit():
        keys.add("BSE:" + bc)
    isin = str(sec.get("isin") or "").strip().upper()
    if re.fullmatch(r"IN[A-Z0-9]{10}", isin):
        keys.add("ISIN:" + isin)        # 2.9.32: one ISIN = one company (renamed symbol)
    return keys


def _quote_identity(payload: Any) -> dict[str, Any] | None:
    """(symbol, isin, companyName) from a saved NSE quote payload."""
    if not isinstance(payload, dict):
        return None
    for key in ("metaData", "metadata", "info"):
        m = payload.get(key)
        if isinstance(m, dict) and m.get("symbol"):
            isin = str(m.get("isinCode") or m.get("isin") or "").strip().upper()
            return {"symbol": normalize_symbol(m.get("symbol")), "companyName": m.get("companyName"),
                    "isin": isin if re.fullmatch(r"IN[A-Z0-9]{10}", isin) else None}
    return None


def adopt_quote_isins(store: EventStore, raw_root: Path = RAW_DIR) -> list[dict[str, Any]]:
    """2.9.32: an event without an ISIN takes the ISIN of the NSE quote saved
    for its own NSE symbol (same symbol, matching company name). ICICILIFE (the
    renamed ICICI Prudential Life) was a second event because NSE's lookup row
    has no ISIN; the quote says INE726G01019. When another event of the period
    already holds that ISIN under an older symbol, that event takes the current
    symbol / name (old symbol kept in security.formerSymbols) so the fold that
    follows keeps the current identity, and a 2.9.26 'wrong BSE code' repair
    made because of the old name is withdrawn."""
    base = raw_root / "nse"
    if not base.exists():
        return []
    events = store.all()
    adopted = []
    for e in events:
        sec = e.get("security") or {}
        sym = normalize_symbol(sec.get("nseSymbol"))
        if sec.get("isin") or not sym:
            continue
        files = []
        for eid in [e["eventId"], *(e.get("mergedFrom") or [])]:
            prefix = safe_filename(eid).rsplit("_", 1)[0]
            files += list(base.glob(f"{prefix}_*/quote-*.json"))
        ident = None
        for fpath in sorted(files, key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                ident = _quote_identity(json.loads(fpath.read_text(encoding="utf-8")))
            except Exception:
                ident = None
            if ident:
                break
        if not ident or not ident.get("isin") or ident.get("symbol") != sym:
            continue
        if sec.get("name") and ident.get("companyName") and not same_company(
                {"name": sec.get("name")}, {"name": ident["companyName"]}):
            continue
        isin = ident["isin"]
        sec["isin"] = isin
        sec["isinSource"] = "NSE_QUOTE"
        end = (e.get("period") or {}).get("end")
        owner = next((o for o in events if o["eventId"] != e["eventId"] and (o.get("period") or {}).get("end") == end
                      and str((o.get("security") or {}).get("isin") or "").upper() == isin), None)
        rep = sec.get("identityRepaired") or {}
        if rep.get("wrongBseCode") and owner is not None \
                and str((owner.get("security") or {}).get("bseCode") or "") == str(rep["wrongBseCode"]):
            sec.pop("identityRepaired", None)
        if owner is not None:
            osec = owner.setdefault("security", {})
            old_sym = normalize_symbol(osec.get("nseSymbol"))
            if old_sym and old_sym != sym:
                former = osec.setdefault("formerSymbols", [])
                if old_sym not in former:
                    former.append(old_sym)
                osec["nseSymbol"] = sym
                osec["symbol"] = sym
                if str(osec.get("yahooTicker") or "").endswith(".NS") or not osec.get("yahooTicker"):
                    osec["yahooTicker"] = f"{sym}.NS"
                if ident.get("companyName"):
                    osec["name"] = ident["companyName"]
                store.save(owner)
        store.save(e)
        adopted.append({"eventId": e["eventId"], "symbol": sym, "isin": isin,
                        "owner": owner["eventId"] if owner is not None else None})
    return adopted


def merge_duplicate_events(store: EventStore) -> list[dict[str, Any]]:
    """One company + one period = one event.

    Regressions: GOLKONDA appeared twice (NSE:GOLKONDA|… and INE327C01031|…);
    in 2.5.2, 82 companies appeared twice in the watchlist because the NSE
    list gave one copy (ISIN + NSE symbol) and the BSE list another (BSE code
    + scrip id, sometimes the post-split ISIN, e.g. TTKPRESTIG INE690A01010 vs
    INE690A01028), and the copies shared no identical key. Events of the same
    period sharing an NSE symbol / BSE scrip id / BSE code are folded into one
    when same_company() agrees. Survivor: has ISIN, then has NSE symbol, then
    most fields. The duplicate id becomes an alias of the survivor.
    """
    events = store.all()
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.get(x, x) != x:
            x = parent[x]
        return x

    by_id = {e["eventId"]: e for e in events}
    seen: dict[tuple[str, str], list[str]] = {}
    for e in events:
        pe = (e.get("period") or {}).get("end")
        if not pe:
            continue
        sec = e.get("security") or {}
        for k in _merge_keys(sec):
            for other in seen.get((k, pe), []):
                osec = by_id[other].get("security") or {}
                if find(other) != find(e["eventId"]) and (
                        same_company(sec, osec) or (k.startswith("BSE:") and (
                            same_bse_listing(by_id[other], sec) or same_bse_listing(e, osec)))):
                    parent[find(e["eventId"])] = find(other)
            seen.setdefault((k, pe), []).append(e["eventId"])

    groups: dict[str, list[dict[str, Any]]] = {}
    for e in events:
        groups.setdefault(find(e["eventId"]), []).append(e)

    def rank(e: dict[str, Any]) -> tuple:
        sec = e.get("security") or {}
        ok = sum(1 for m in (e.get("fields") or {}).values() if isinstance(m, dict) and m.get("status") == "OK")
        # 2.9.32: an event keyed by its own ISIN survives (stable identity).
        keyed = bool(sec.get("isin")) and str(e["eventId"]).upper().startswith(str(sec["isin"]).upper() + "|")
        return (bool(sec.get("isin")), keyed, bool(sec.get("nseSymbol")), ok, e["eventId"])

    merged: list[dict[str, Any]] = []
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=rank, reverse=True)
        target = members[0]
        for e in members[1:]:
            both_declared = (boolish(store.value(e, "results_released")) is True
                             and boolish(store.value(target, "results_released")) is True)
            target = store.fold_into(target, e)
            merged.append({"eventId": e["eventId"], "symbol": (e.get("security") or {}).get("symbol"), "at": iso_now(),
                           "reasons": [f"DUPLICATE_MERGED_INTO:{target['eventId']}"], "before": {},
                           "bothDeclared": both_declared})
    return merged


def repair_quote_market_caps(store: EventStore) -> int:
    """2.9.16: re-read the saved NSE quote behind every stored NSE_QUOTE market
    cap with the current parser and correct values taken from a quote that
    reported free float as the total. Returns the number of events fixed."""
    fixed = 0
    for e in store.all():
        fv = (e.get("fields") or {}).get("market_cap_cr") or {}
        ref = fv.get("rawRef")
        if fv.get("source") != "NSE_QUOTE" or not ref:
            continue
        try:
            payload = json.loads(Path(ref).read_text(encoding="utf-8"))
        except Exception:
            continue
        new = parse_nse_quote(payload).get("market_cap_cr")
        old = safe_num(fv.get("value"))
        if new and old and abs(new / old - 1) > 0.2:
            store.force_field(e, "market_cap_cr", new, source="NSE_QUOTE", raw_ref=ref,
                              note=f"was {old:,.2f} Cr: quote reported free float as total; shares in issue x price")
            store.save(e)
            fixed += 1
    return fixed


def integrity_pass(store: EventStore, *, today: date | None = None, raw_root: Path = RAW_DIR,
                   master: "SymbolMaster | None" = None) -> dict[str, Any]:
    """Idempotent repair run before scoring/publishing.

    1. Every declared event must be backed by an exchange filing for the SAME
       period (re-checked with corrected date/period parsing). Matching evidence
       re-writes filing timestamp and result date; a filing in the future, a
       filing dated before period end, a filing for another period, or a
       migrated v1 'released' flag with no evidence revokes the declaration.
    2. Post-result fields (reaction, RVOL, box…) can only exist after a valid
       release whose reaction session has occurred.
    3. Financial snapshots are replayed from saved raw payloads and exactly one
       validated snapshot is applied.
    Revocation keeps the old values with status REVOKED for audit.
    """
    today = today or now_ist().date()
    index = build_evidence_index(raw_root)
    stats: dict[str, Any] = {"checked": 0, "reverified": 0, "revoked": 0, "postResultPurged": 0,
                             "snapshotsReplayed": 0, "financialsApplied": 0, "revocations": []}
    adopted = adopt_quote_isins(store, raw_root)
    stats["isinFromQuote"] = len(adopted)
    repaired = repair_lookup_mismatches(store, master, raw_root)
    stats["identityRepaired"] = len(repaired)
    stats["revocations"].extend(repaired)
    merges = merge_duplicate_events(store)
    stats["duplicatesMerged"] = len(merges)
    stats["declaredMerged"] = sum(1 for r in merges if r.get("bothDeclared"))
    # Merges change the event count, so they are part of the approval signature.
    stats["revocations"].extend(merges)
    for event in store.all():
        period_end = parse_date(event.get("period", {}).get("end"))
        if period_end is None:
            continue
        changed = False
        released = boolish(store.value(event, "results_released")) is True
        if released:
            stats["checked"] += 1
            sec_keys = _security_keys(event.get("security") or {})
            evidence = [c for k in sec_keys for c in index.get(k, [])]
            # 2.9.4: only evidence that names the period keeps a declaration
            # (same rule as promotion below); a date-inferred period does not.
            inferred_only = [c for c in evidence if c["periodEnd"] == period_end
                             and c.get("periodSource") not in EXPLICIT_PERIOD_SOURCES]
            matching = [c for c in evidence if c["periodEnd"] == period_end
                        and c.get("periodSource") in EXPLICIT_PERIOD_SOURCES]
            if matching:
                best = min(matching, key=lambda c: c["filingTimestamp"])
                ts = best["filingTimestamp"]
                store.force_field(event, "results_released", True, source=best["source"], raw_ref=best["rawRef"],
                                  note="re-verified from saved exchange evidence")
                store.force_field(event, "filing_timestamp", ts.isoformat(), source=best["source"], raw_ref=best["rawRef"])
                store.force_field(event, "result_date", ts.date().isoformat(), source=best["source"], raw_ref=best["rawRef"])
                for c in matching:
                    record_filing(event, c, c["rawRef"])
                new_session, timing = reaction_session(ts, None)
                old_session = store.value(event, "reaction_session")
                if new_session and old_session != new_session.isoformat():
                    store.force_field(event, "reaction_session", new_session.isoformat(), source="DERIVED", note=timing)
                    store.force_field(event, "filing_session", timing, source="DERIVED")
                    ws = reaction_window_start(ts, timing, new_session)
                    if ws and ws != new_session:
                        store.force_field(event, "reaction_window_start", ws.isoformat(), source="DERIVED", note="intraday filing")
                    old_d = parse_date(old_session)
                    if old_d and not is_trading_day(old_d) and next_trading_day(old_d) == new_session:
                        # 2.9.24: the old session was an exchange holiday; the
                        # first bar on/after it (the one measured) is the new
                        # session, so the reaction stays valid: relabel only.
                        stats["holidayRelabelled"] = stats.get("holidayRelabelled", 0) + 1
                        recompute = False
                    else:
                        recompute = True
                    for f in (POST_RESULT_FIELDS if recompute else ()):
                        store.revoke_field(event, f, f"reaction session corrected {old_session} -> {new_session}; recompute")
                    if recompute:
                        (event.setdefault("fetch", {}).get("PRICE_HISTORY") or {}).pop("lastSuccess", None)
                        event.pop("reactionReplayAt", None)           # 2.9.182: measure it again from the saved prices this run
                # 2.9.182: a window start left behind by other dates (HEGAM: 1 Jan 2027 for a 4 Nov 2026 session)
                win = reaction_window_start(ts, timing, new_session)
                stored_win = parse_date(store.value(event, "reaction_window_start"))
                if new_session and win and stored_win and stored_win != win:
                    store.force_field(event, "reaction_window_start", win.isoformat(), source="DERIVED", note=timing)
                    event.pop("reactionReplayAt", None)
                stats["reverified"] += 1
                changed = True
            else:
                rel = (event.get("fields") or {}).get("results_released") or {}
                fts = parse_datetime(store.value(event, "filing_timestamp"))
                rd = parse_date(store.value(event, "result_date"))
                filed_on = fts.date() if fts else rd
                reasons = []
                if filed_on and filed_on > today:
                    reasons.append("FUTURE_FILING_DATE")
                if filed_on and filed_on < period_end:
                    reasons.append("FILED_BEFORE_PERIOD_END")
                if "migrated" in str(rel.get("note") or "") and not rel.get("rawRef"):
                    reasons.append("UNVERIFIED_MIGRATED_RELEASE")
                other_periods = sorted({c["periodEnd"].isoformat() for c in evidence if c["periodEnd"] != period_end})
                if inferred_only:
                    reasons.append("ONLY_DATE_INFERRED_EVIDENCE")
                if other_periods:
                    reasons.append("EVIDENCE_IS_FOR_OTHER_PERIOD:" + ",".join(other_periods))
                if reasons:
                    entry = _revoke_release(store, event, reasons, today)
                    stats["revoked"] += 1
                    stats["revocations"].append({"eventId": event["eventId"], "symbol": event.get("security", {}).get("symbol"), **entry})
                    changed = True
                    released = False

        elif period_end == live_reporting_period(today) or period_end >= today - timedelta(days=200):
            # Promote a scheduled/discovered event only on an official filing that
            # EXPLICITLY names this period (never on a date-inferred period).
            sec_keys = _security_keys(event.get("security") or {})
            explicit = [
                c for k in sec_keys for c in index.get(k, [])
                if c["periodEnd"] == period_end and c.get("periodSource") in EXPLICIT_PERIOD_SOURCES
                and c["filingTimestamp"].date() <= today
            ]
            if explicit:
                best = min(explicit, key=lambda c: c["filingTimestamp"])
                ts = best["filingTimestamp"]
                store.force_field(event, "results_released", True, source=best["source"], raw_ref=best["rawRef"],
                                  note="declared from saved exchange evidence (explicit period)")
                store.force_field(event, "filing_timestamp", ts.isoformat(), source=best["source"], raw_ref=best["rawRef"])
                store.force_field(event, "result_date", ts.date().isoformat(), source=best["source"], raw_ref=best["rawRef"])
                store.force_field(event, "result_source", best["source"], source=best["source"], raw_ref=best["rawRef"])
                session, timing = reaction_session(ts, None)
                if session:
                    store.force_field(event, "reaction_session", session.isoformat(), source="DERIVED", note=timing)
                    store.force_field(event, "filing_session", timing, source="DERIVED")
                for c in explicit:
                    record_filing(event, c, c["rawRef"])
                store.set_state(event, "RESULT_FILED", "official filing naming this period found in saved evidence")
                (event.setdefault("fetch", {}).get("PRICE_HISTORY") or {}).pop("lastSuccess", None)
                stats["promoted"] = stats.get("promoted", 0) + 1
                released = True
                changed = True
            else:
                changed |= _detach_calendar_date_of_other_period(store, event, period_end, index, sec_keys, stats)

        # Post-result fields are impossible without a released, already-traded reaction session.
        reaction = parse_date(store.value(event, "reaction_session"))
        if not released or (reaction is not None and reaction > today):
            purged = sum(store.revoke_field(event, f, "no valid released result / reaction session not yet traded") for f in POST_RESULT_FIELDS)
            if purged:
                stats["postResultPurged"] += 1
                changed = True
            if not released:
                for field in FINANCIAL_FIELDS:
                    changed |= store.revoke_field(event, field, "financial fields require a verified release for this period")

        if released:
            replayed = rederive_snapshots_from_raw(event, raw_root)
            stats["snapshotsReplayed"] += replayed
            if event.get("financialSnapshots") or any(((event.get("fields") or {}).get(f) or {}).get("status") == "OK" for f in FINANCIAL_FIELDS):
                integ = apply_financial_snapshots(store, event)
                stats["financialsApplied"] += int(integ.get("selectedSource") is not None)
                changed = True
        if changed:
            store.save(event)
    return stats


def append_price_snapshot(event: dict[str, Any], price: Any, source: str | None) -> None:
    """Keep a compact hourly price trail for active-event tracking.

    Snapshots are non-authoritative UI telemetry. Official/exchange price fields
    remain in the field store with normal source precedence.
    """
    p = safe_num(price)
    if p is None or p <= 0:
        return
    trail = event.get("priceTrail")
    if not isinstance(trail, list):
        trail = []
        event["priceTrail"] = trail

    ts = iso_now()
    hour_bucket = ts[:13]
    snap = {
        "timestamp": ts,
        "price": round2(p),
        "source": source or field_source(event, "last_price") or "UNKNOWN",
    }
    if trail and isinstance(trail[-1], dict) and str(trail[-1].get("timestamp") or "")[:13] == hour_bucket:
        trail[-1] = snap
    else:
        trail.append(snap)
    event["priceTrail"] = trail[-PRICE_TRAIL_MAX_POINTS:]


def price_trail_change(event: dict[str, Any]) -> float | None:
    trail = event.get("priceTrail")
    if not isinstance(trail, list):
        return None
    prices = []
    for rec in trail:
        if not isinstance(rec, dict):
            continue
        p = safe_num(rec.get("price"))
        if p is not None and p > 0:
            prices.append(p)
    if len(prices) < 2:
        return None
    # Move since the first tracked price (hour-over-hour was almost always
    # 0.0% for thinly traded stocks and looked like a fake zero).
    return round2(pct_change(prices[-1], prices[0]))


def latest_price_timestamp(event: dict[str, Any]) -> str | None:
    trail = event.get("priceTrail")
    if isinstance(trail, list) and trail and isinstance(trail[-1], dict):
        return trail[-1].get("timestamp")
    return None




# ---------------------------------------------------------------------------
# Event enrichment
# ---------------------------------------------------------------------------


def pick_lookup_row(rows: Any, symbol: str | None, name: Any = None) -> dict[str, Any] | None:
    """NSE lookup is a fuzzy search: "ALKALI" returns GUJALKALI first,
    "AGRITECH" returns DHANUKA, "DEEPA" returns DEEPAKNTR. Accept only the row
    whose symbol is exactly the one asked for, or a row whose company name
    matches the name we already have (2.5.4). Otherwise: no NSE mapping."""
    if not isinstance(rows, list):
        return None
    rows = [r for r in rows if isinstance(r, dict)]
    want = normalize_symbol(symbol)
    for r in rows:
        if want and normalize_symbol(r.get("symbol")) == want:
            # 2.9.26: an exact symbol can still be another company (BSE 'SEL'
            # = Sanathnagar Enterprises, NSE 'SEL' = Sungarner Energies).
            if name and r.get("companyName") and not same_company({"name": name}, {"name": r.get("companyName")}):
                return None
            return r
    if name:
        for r in rows[:3]:
            if r.get("companyName") and same_company({"name": name}, {"name": r.get("companyName")}):
                return r
    return None


def _lookup_guesses(raw_root: Path = RAW_DIR) -> dict[str, dict[str, Any]]:
    """Saved NSE lookups whose first row was NOT the symbol asked for:
    {queried symbol: {"guess": symbol taken, "exact": exact row or None}}."""
    out: dict[str, dict[str, Any]] = {}
    base = raw_root / "nse"
    if not base.exists():
        return out
    for folder in base.glob("NSE_*"):
        q = normalize_symbol(folder.name[4:].rsplit("_", 1)[0])
        for f in folder.glob("lookup-*.json"):
            try:
                payload = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            rows = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
                continue
            guess = normalize_symbol(rows[0].get("symbol"))
            if q and guess and guess != q:
                exact = next((r for r in rows if isinstance(r, dict) and normalize_symbol(r.get("symbol")) == q), None)
                out[q] = {"guess": guess, "exact": exact}
    return out


_NSE_IDENTITY_KEYS = ("nseSymbol", "yahooTicker", "basicIndustry", "macroSector", "sectorIndex", "exchangeSector",
                      "sector", "industry")


def repair_lookup_mismatches(store: EventStore, master: "SymbolMaster | None" = None,
                             raw_root: Path = RAW_DIR) -> list[dict[str, Any]]:
    """Undo identities created by the old first-row NSE lookup (pre-2.5.4).
    An event whose BSE symbol Q was looked up on NSE and got another company's
    symbol N loses N and every NSE/Yahoo-sourced field (prices, quote, sector,
    concall) so the next run refetches them for the right company. N is
    replaced by Q only when NSE lists Q itself under a matching name."""
    guesses = _lookup_guesses(raw_root)
    bse_names: dict[str, str] = {}
    if master is not None:
        for k, v in (master.data.get("securities") or {}).items():
            if isinstance(v, dict) and k.startswith("NSE:") and not v.get("nseSymbol") and v.get("name"):
                bse_names[normalize_symbol(k[4:])] = v["name"]
    fixed: list[dict[str, Any]] = []
    for e in store.all():
        sec = e.get("security") or {}
        n = normalize_symbol(sec.get("nseSymbol"))
        for q in {normalize_symbol(sec.get("bseSymbol")), normalize_symbol(sec.get("symbol"))} - {None, "", n}:
            g = guesses.get(q)
            if not n or not g or g["guess"] != n:
                continue
            bse_name = bse_names.get(q)
            exact = g["exact"]
            new_n = None
            if exact and (not bse_name or same_company({"name": bse_name}, {"name": exact.get("companyName")})):
                new_n = q
            old_id = e["eventId"]
            for k in _NSE_IDENTITY_KEYS:
                sec.pop(k, None)
            if new_n:
                sec["nseSymbol"] = new_n
                sec["yahooTicker"] = f"{new_n}.NS"
            elif str(sec.get("bseCode") or "").isdigit():
                sec["yahooTicker"] = f"{sec['bseCode']}.BO"
            sec["symbol"] = q
            if bse_name or (exact and new_n):
                sec["name"] = bse_name or exact.get("companyName")
            sec["identityRepaired"] = {"wrongNseSymbol": n, "at": iso_now()}
            for f_name in list((e.get("fields") or {}).keys()):
                src = str((e["fields"][f_name] or {}).get("source") or "")
                if src.startswith(("NSE_PRICE", "NSE_QUOTE", "YAHOO", "NSE_COMPARISON", "NSE_XBRL", "EOD_PRICE")) or src == "DERIVED_PRICE":
                    e["fields"].pop(f_name, None)
            for extra in ("plus", "priceTrail", "concall", "tradeLog", "mergedFrom"):
                e.pop(extra, None)
            # Aliases that pointed at this event under the wrong NSE symbol go.
            for k in [k for k, v in store.aliases().items() if v == old_id or (n and k.startswith(f"NSE:{n}|"))]:
                store.aliases().pop(k, None)
            store.save(e)
            if store._alias_path().exists() or store.aliases():
                json_dump_atomic(store._alias_path(), store.aliases())
            merged = store.rekey_and_merge(e)
            if merged.get("eventId") != old_id:
                store.aliases().pop(old_id, None)          # never route N back here
                json_dump_atomic(store._alias_path(), store.aliases())
            if master is not None:
                for k in [k for k, v in master.data["securities"].items()
                          if isinstance(v, dict) and normalize_symbol(v.get("nseSymbol")) == n
                          and str(v.get("bseCode") or "") == str(sec.get("bseCode") or "")]:
                    master.data["securities"].pop(k, None)
            fixed.append({"eventId": old_id, "symbol": q, "at": iso_now(), "before": {"nseSymbol": n},
                          "reasons": [f"IDENTITY_REPAIRED:{n}->{new_n or 'BSE_ONLY'}"]})
            break
    fixed += _repair_bse_lookup_mismatches(store, raw_root, master)
    if master is not None:
        master.save()
    return fixed


_BSE_IDENTITY_KEYS = ("macroSector", "exchangeSector", "industry", "basicIndustry", "bseGroup")


def _repair_bse_lookup_mismatches(store: EventStore, raw_root: Path = RAW_DIR,
                                  master: "SymbolMaster | None" = None) -> list[dict[str, Any]]:
    """Undo BSE codes attached by a BSE lookup that returned a different
    company (NSE:BRIGHT 'Bright Solar' got 543831 'Bright Outdoor Media')."""
    base = raw_root / "bse"
    if not base.exists():
        return []
    fixed = []
    for e in store.all():
        sec = e.get("security") or {}
        code, name = str(sec.get("bseCode") or ""), sec.get("name")
        if not code or not name or not sec.get("nseSymbol"):
            # 2.9.1: events repaired by 2.9.0 still carry the other company's
            # sector / P/E / alias / mergedFrom; finish the clean-up.
            done = (sec.get("identityRepaired") or {}).get("wrongBseCode")
            if done and not code and sec.get("nseSymbol"):
                _clean_wrong_bse_traces(store, e, str(done), raw_root, master)
            continue
        prefix = safe_filename(e["eventId"]).rsplit("_", 1)[0]
        wrong = None
        # 2.9.26: the code belongs to another event of this period that has
        # an ISIN and another company's name (NSE:SEL Sungarner Energies vs
        # BSE 509423 Sanathnagar Enterprises; the BSE lookup payload was null).
        if not sec.get("isin"):
            owner = _bse_code_owner(store, e, code)
            if owner is not None and not same_company({"name": name}, {"name": (owner.get("security") or {}).get("name")}):
                wrong = (owner.get("security") or {}).get("name")
        for f in ([] if wrong else base.glob(f"{prefix}_*/lookup-*.json")):
            try:
                pl = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(pl, dict) and str(pl.get("bse_code") or "") == code and pl.get("company_name") \
                    and not same_company({"name": name}, {"name": pl["company_name"]}):
                wrong = pl["company_name"]
                break
        if not wrong:
            continue
        for k in ("bseCode", "bseSymbol", "bseGroup"):
            sec.pop(k, None)
        if str(sec.get("yahooTicker") or "").endswith(".BO"):
            sec["yahooTicker"] = f"{normalize_symbol(sec['nseSymbol'])}.NS"
        sec["identityRepaired"] = {"wrongBseCode": code, "wrongBseName": wrong, "at": iso_now()}
        bse_pe = store.value(e, "exchange_pe") if field_source(e, "exchange_pe") == "BSE_META" else None
        for f_name in list((e.get("fields") or {}).keys()):
            src = str((e["fields"][f_name] or {}).get("source") or "")
            if src.startswith("BSE_") or (f_name in {"reaction_session", "filing_session"} and src == "DERIVED"):
                e["fields"].pop(f_name, None)
        if bse_pe is not None and safe_num(store.value(e, "trailing_pe")) == safe_num(bse_pe):
            e["fields"].pop("trailing_pe", None)
        if str((e.get("plus") or {}).get("priceSource") or "").startswith("BSE"):
            e.pop("plus", None)
        for extra in ("concall", "tradeLog", "financialSnapshots", "financialIntegrity"):
            e.pop(extra, None)
        _clean_wrong_bse_traces(store, e, code, raw_root, master, save=False)
        store.save(e)
        fixed.append({"eventId": e["eventId"], "symbol": sec.get("symbol"), "at": iso_now(), "before": {"bseCode": code},
                      "reasons": [f"IDENTITY_REPAIRED:BSE {code} ({wrong}) removed"]})
    return fixed


def _bse_code_owner(store: EventStore, e: dict[str, Any], code: str) -> dict[str, Any] | None:
    """Another event of the same period that carries BSE code `code` and an ISIN."""
    end = (e.get("period") or {}).get("end")
    return next((o for o in store.all() if o["eventId"] != e["eventId"]
                 and str((o.get("security") or {}).get("bseCode") or "") == code
                 and (o.get("security") or {}).get("isin")
                 and (o.get("period") or {}).get("end") == end), None)


def _clean_wrong_bse_traces(store: EventStore, e: dict[str, Any], code: str, raw_root: Path,
                            master: "SymbolMaster | None", save: bool = True) -> bool:
    """Remove what the wrong BSE code left behind (2.9.1): sector labels and
    P/E that equal the other company's saved BSE meta, mergedFrom / aliases
    keyed by that code (re-pointed to the event that owns the code), and the
    code in the symbol master. Idempotent; returns True when something changed."""
    sec = e.setdefault("security", {})
    eid = e["eventId"]
    changed = False
    prefix = safe_filename(eid).rsplit("_", 1)[0]
    wrong_isins = set()
    for f in (raw_root / "bse").glob(f"{prefix}_*/lookup-*.json"):
        try:
            pl = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if isinstance(pl, dict) and str(pl.get("bse_code") or "") == code and pl.get("isin"):
            wrong_isins.add(str(pl["isin"]).upper())
    code_owner = _bse_code_owner(store, e, code)
    if code_owner is not None:
        wrong_isins.add(str(code_owner["security"]["isin"]).upper())
    wrong_ident: dict[str, set] = {}
    wrong_pe: set = set()
    for f in (raw_root / "bse").glob(f"{prefix}_*/equity_meta-*.json"):
        try:
            pl = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(pl, dict) or str(pl.get("ISIN") or "").upper() not in wrong_isins:
            continue
        parsed = parse_bse_meta(pl)
        for k, v in (parsed.get("identity") or {}).items():
            if v:
                wrong_ident.setdefault(k, set()).add(v)
        if parsed.get("exchange_pe") is not None:
            wrong_pe.add(safe_num(parsed["exchange_pe"]))
    for k in _BSE_IDENTITY_KEYS:
        if sec.get(k) is not None and sec.get(k) in wrong_ident.get(k, set()):
            sec.pop(k, None)
            changed = True
    for f_name in ("trailing_pe", "exchange_pe", "pb", "roe_pct", "exchange_opm_ttm_pct"):
        meta = (e.get("fields") or {}).get(f_name) or {}
        if f_name == "trailing_pe" and safe_num(meta.get("value")) in wrong_pe and wrong_pe:
            e["fields"].pop(f_name, None)
            changed = True
        elif f_name != "trailing_pe" and str(meta.get("source") or "").startswith("BSE_"):
            e["fields"].pop(f_name, None)
            changed = True
    bse_ids = {i for i in (e.get("mergedFrom") or []) if str(i).startswith(f"BSE:{code}|")}
    if bse_ids:
        e["mergedFrom"] = [i for i in e["mergedFrom"] if i not in bse_ids] or None
        if not e["mergedFrom"]:
            e.pop("mergedFrom", None)
        changed = True
    owner = next((o["eventId"] for o in store.all() if o["eventId"] != eid
                  and str((o.get("security") or {}).get("bseCode") or "") == code
                  and (o.get("period") or {}).get("end") == (e.get("period") or {}).get("end")), None)
    aliases = store.aliases()
    stale = [k for k, v in aliases.items() if v == eid and k.startswith(f"BSE:{code}|")]
    for k in stale:
        if owner:
            aliases[k] = owner
        else:
            aliases.pop(k, None)
    if stale:
        json_dump_atomic(store._alias_path(), aliases)
        changed = True
    if master is not None:
        for k, v in (master.data.get("securities") or {}).items():
            if isinstance(v, dict) and str(v.get("bseCode") or "") == code and \
                    normalize_symbol(v.get("nseSymbol")) == normalize_symbol(sec.get("nseSymbol")) and \
                    (v.get("name") == sec.get("name") or k == f"NSE:{normalize_symbol(sec.get('nseSymbol'))}"):
                for kk in ("bseCode", "bseSymbol", "bseGroup"):
                    v.pop(kk, None)
                for kk in _BSE_IDENTITY_KEYS:
                    if v.get(kk) in wrong_ident.get(kk, set()):
                        v.pop(kk, None)
                v["identityRepaired"] = sec.get("identityRepaired")
                changed = True
    if changed and save:
        store.save(e)
    return changed


def fill_security_identity(event: dict[str, Any], store: EventStore, master: SymbolMaster, ctx: SourceContext) -> dict[str, Any]:
    sec = event.get("security", {})
    symbol = normalize_symbol(sec.get("nseSymbol") or sec.get("symbol"))
    if sec.get("isin") and sec.get("bseCode") and sec.get("yahooTicker"):
        # Fully identified securities still need to return the event.  The
        # previous bare `return` produced None and crashed the enrichment loop.
        return store.rekey_and_merge(event)

    if symbol and not sec.get("isin"):
        try:
            with NSEAdapter(ctx) as nse:
                payload, raw_ref = nse.lookup(symbol, event["eventId"])
                rows = payload.get("data") if isinstance(payload, dict) else []
                rec = pick_lookup_row(rows, symbol, sec.get("name"))
                if rec is not None:
                    isin = extract_isin(rec)
                    if isin:
                        sec["isin"] = isin
                    sec["nseSymbol"] = normalize_symbol(first(rec, "symbol", default=symbol)) or symbol
                    sec["name"] = first(rec, "companyName", default=sec.get("name") or symbol)
                    store.record_fetch(event, "NSE_LOOKUP", ok=True, raw_ref=raw_ref)
        except Exception as exc:
            store.record_fetch(event, "NSE_LOOKUP", ok=False, error=f"{type(exc).__name__}: {exc}")

    if (not sec.get("bseCode") or not sec.get("isin")) and (sec.get("name") or symbol):
        try:
            with BSEAdapter(ctx) as bse:
                payload, raw_ref = bse.lookup(str(sec.get("name") or symbol), event["eventId"])
                bse_name = payload.get("company_name") or payload.get("companyName") if isinstance(payload, dict) else None
                # 2.6.1: BSE lookup is a search too ("Bright Solar" -> BRIGHT
                # OUTDOOR MEDIA 543831); accept it only for the same company.
                if isinstance(payload, dict) and sec.get("name") and bse_name and not same_company(
                        {"name": sec.get("name")}, {"name": bse_name}):
                    store.record_fetch(event, "BSE_LOOKUP", ok=False, raw_ref=raw_ref,
                                       error=f"lookup returned another company: {bse_name}")
                    payload = None
                if isinstance(payload, dict):
                    code = payload.get("bse_code") or payload.get("bseCode")
                    isin = payload.get("isin") or payload.get("ISIN")
                    bsym = payload.get("symbol")
                    if code:
                        sec["bseCode"] = str(code)
                    if isin and not sec.get("isin"):
                        sec["isin"] = str(isin).upper()
                    if bsym:
                        sec["bseSymbol"] = normalize_symbol(bsym)
                    store.record_fetch(event, "BSE_LOOKUP", ok=True, raw_ref=raw_ref)
        except Exception as exc:
            store.record_fetch(event, "BSE_LOOKUP", ok=False, error=f"{type(exc).__name__}: {exc}")

    if not sec.get("yahooTicker"):
        if sec.get("nseSymbol"):
            sec["yahooTicker"] = f"{normalize_symbol(sec['nseSymbol'])}.NS"
        elif str(sec.get("bseCode") or "").isdigit():
            sec["yahooTicker"] = f"{sec['bseCode']}.BO"
    master.merge(sec)
    return store.rekey_and_merge(event)


# ---------------------------------------------------------------------------
# Financial snapshots: validate per source, apply exactly one atomically
# ---------------------------------------------------------------------------

FINANCIAL_SNAPSHOT_RANK = {
    "NSE_XBRL": 110, "BSE_XBRL": 110,
    "NSE_RESULTS_COMPARISON": 100,
    "BSE_RESULTS_SNAPSHOT": 96,
    "YAHOO_QUARTERLY": 55,
}
# Issues that make a snapshot unusable.
SNAPSHOT_REJECT_ISSUES = ("NO_CORE_VALUES", "PERIOD_MISMATCH", "NEGATIVE_REVENUE", "NO_QUARTER_CONTEXT_FOR_PERIOD", "UNIT_SUSPECT",
                          "QUARTER_EQUALS_YTD")
# Issues produced by validate_financial_snapshot itself (recomputed every run);
# anything else in a snapshot's issue list came from the parser and is kept.
VALIDATOR_ISSUES = {"NO_CORE_VALUES", "PERIOD_MISMATCH", "NEGATIVE_REVENUE", "ZERO_REVENUE", "EXTREME_REVENUE_YOY",
                    "PAT_EXCEEDS_REVENUE", "UNOFFICIAL_SOURCE", "UNIT_SUSPECT", "CROSS_SOURCE_MISMATCH", "PAT_SWING",
                    "QUARTER_EQUALS_YTD"}
# Issues that keep the snapshot usable but require a visible review flag.
SNAPSHOT_FLAG_ISSUES = (
    "EXTREME_REVENUE_YOY", "PAT_EXCEEDS_REVENUE", "REVENUE_IS_TOTAL_INCOME",
    "UNOFFICIAL_SOURCE", "CROSS_SOURCE_MISMATCH", "CONFLICTING_FACTS", "NON_INR_UNIT",
    "ZERO_REVENUE",
)
CROSS_SOURCE_TOLERANCE_PCT = 2.0


def validate_financial_snapshot(parsed: dict[str, Any], source: str, period_end: date | None) -> dict[str, Any]:
    meta = parsed.get("_meta") or {}
    issues = list(meta.get("issues") or [])
    rev = safe_num(parsed.get("revenue_cr"))
    pat = safe_num(parsed.get("pat_cr"))
    if rev is None and pat is None:
        issues.append("NO_CORE_VALUES")
    if period_end is not None and meta.get("periodEnd") and meta["periodEnd"] != period_end.isoformat():
        issues.append("PERIOD_MISMATCH")
    if rev is not None and rev < 0:
        issues.append("NEGATIVE_REVENUE")
    if rev == 0:
        issues.append("ZERO_REVENUE")
    rev_yoy = safe_num(parsed.get("revenue_yoy_pct"))
    if rev_yoy is not None and abs(rev_yoy) > 300:
        issues.append("EXTREME_REVENUE_YOY")
    if rev is not None and pat is not None and rev > 0 and pat > 1.5 * rev:
        issues.append("PAT_EXCEEDS_REVENUE")
    # A >20x jump or collapse versus the previous quarter almost always means
    # the company/exchange filed in the wrong unit (₹ instead of ₹ lakh, etc.).
    # Regression: Golkonda Sep-26 revenue 1,399 Cr vs 0.15 Cr in Jun-26.
    rev_qoq = safe_num(parsed.get("revenue_qoq_pct"))
    if rev_qoq is not None and (rev_qoq > 1900 or rev_qoq < -95):
        issues.append("UNIT_SUSPECT")
    if rev_yoy is not None and (rev_yoy > 1900 or rev_yoy < -95):
        issues.append("UNIT_SUSPECT")
    # Profit 50x larger than last quarter's (in either direction) and at least
    # ₹1 Cr: Alstone Sep-26 PAT -106.72 Cr vs +0.07 Cr in Jun-26.
    pat_qoq = safe_num(parsed.get("pat_qoq_pct"))
    if pat_qoq is None:
        # 2.9.4: profit->loss swings publish no ordinary %, but the size of the
        # swing still feeds the unit check.
        pat_qoq = safe_num(meta.get("patQoQRawPct"))
    ref = meta.get("reference") or {}
    fy_rev = safe_num(ref.get("fy_revenue_cr"))
    # 2.6.2: a unit error scales EVERY figure. When revenue is in line with
    # last quarter and with last year's total, a big profit swing is a real
    # swing (LOTUSCHO: revenue -0.6% QoQ, loss -3.8 Cr after a 0.02 Cr profit),
    # so it is flagged, not rejected.
    revenue_sane = (rev is not None and rev_qoq is not None and -60 < rev_qoq < 150
                    and (fy_rev in (None, 0) or rev <= 1.5 * abs(fy_rev)))
    pat_unit_issue = "PAT_SWING" if revenue_sane else "UNIT_SUSPECT"
    if pat is not None and abs(pat) >= 1 and pat_qoq is not None and abs(pat_qoq) > 5000:
        issues.append(pat_unit_issue)
    # One quarter larger than 10x the entire previous financial year.
    for key, value in (("fy_revenue_cr", rev), ("fy_pat_cr", pat)):
        fy = safe_num(ref.get(key))
        if fy not in (None, 0) and value is not None and abs(value) >= 1 and abs(value) > 10 * abs(fy):
            issues.append("UNIT_SUSPECT" if key == "fy_revenue_cr" else pat_unit_issue)
    # 2.9.160: after June, quarter = year to date (revenue and profit) although the previous quarter had sales:
    # the half-year was filed in the quarter's column (MTARTECH, refiled 12 Dec 2026). Below last quarter's
    # revenue it cannot be a half-year (HILINFRA), and a company with no sales before is left alone.
    ytd_rev, ytd_pat = safe_num(parsed.get("ytd_revenue_cr")), safe_num(parsed.get("ytd_pat_cr"))
    if (period_end is not None and period_end.month != 6 and None not in (rev, pat, ytd_rev, ytd_pat) and rev > 0
            and abs(rev - ytd_rev) <= 0.001 * rev and abs(pat - ytd_pat) <= max(0.001 * abs(pat), 0.01)
            and rev_qoq is not None and 0 <= rev_qoq <= 1900):
        issues.append("QUARTER_EQUALS_YTD")
    if FINANCIAL_SNAPSHOT_RANK.get(source, 0) < 90:
        issues.append("UNOFFICIAL_SOURCE")
    issues = sorted(set(issues))
    if any(i.split(":")[0] in SNAPSHOT_REJECT_ISSUES for i in issues):
        status = "REJECTED"
    elif any(i.split(":")[0] in SNAPSHOT_FLAG_ISSUES for i in issues):
        status = "FLAGGED"
    else:
        status = "VERIFIED"
    return {"status": status, "issues": issues}


def store_financial_snapshot(
    event: dict[str, Any], source: str, parsed: dict[str, Any], *, raw_ref: str | None = None, document_url: str | None = None,
) -> dict[str, Any]:
    """Persist one source's complete parse. A rejected/empty parse never
    replaces an earlier usable snapshot from the same source."""
    period_end = parse_date(event.get("period", {}).get("end"))
    validation = validate_financial_snapshot(parsed, source, period_end)
    meta = parsed.get("_meta") or {}
    snapshot = {
        "source": source,
        "fetchedAt": iso_now(),
        "rawRef": raw_ref,
        "documentUrl": document_url,
        "periodEnd": meta.get("periodEnd"),
        "basis": parsed.get("basis") or "UNKNOWN",
        "revenueDefinition": meta.get("revenueDefinition"),
        "concepts": meta.get("concepts"),
        "reference": meta.get("reference"),
        "values": {k: parsed.get(k) for k in FINANCIAL_FIELDS if k != "basis" and parsed.get(k) is not None},
        "validation": validation,
        "parserVersion": SNAPSHOT_PARSER_VERSION,
    }
    snaps = event.setdefault("financialSnapshots", {})
    old = snaps.get(source)
    if validation["status"] == "REJECTED" and isinstance(old, dict) and (old.get("validation") or {}).get("status") != "REJECTED":
        old["lastRejected"] = {"at": snapshot["fetchedAt"], "issues": validation["issues"], "rawRef": raw_ref}
        return old
    snaps[source] = snapshot
    return snapshot


def _snapshot_completeness(snap: dict[str, Any]) -> int:
    v = snap.get("values") or {}
    return sum(v.get(k) is not None for k in ("revenue_cr", "pat_cr", "prior_year_revenue_cr", "prior_year_pat_cr", "eps"))


def apply_financial_snapshots(store: EventStore, event: dict[str, Any]) -> dict[str, Any]:
    """Choose ONE usable snapshot and make it the visible financial record.

    Every visible financial field (revenue, PAT, YoY, QoQ, trend, basis) then
    comes from the same document. A field the winner lacks is shown as —, never
    borrowed from another source, because borrowing is how consolidated revenue
    ended up next to a standalone prior-year figure.
    """
    period_end = event.get("period", {}).get("end")
    snaps = [s for s in (event.get("financialSnapshots") or {}).values() if isinstance(s, dict)]
    # Validation rules evolve: re-check every stored snapshot so a value that
    # passed an older, weaker validator cannot stay visible.
    pe = parse_date(period_end)
    for snap in snaps:
        old_v = snap.get("validation") or {}
        parser_issues = [i for i in old_v.get("issues") or [] if i.split(":")[0] not in VALIDATOR_ISSUES]
        replay = dict(snap.get("values") or {})
        replay["_meta"] = {"periodEnd": snap.get("periodEnd"), "issues": parser_issues, "reference": snap.get("reference")}
        snap["validation"] = validate_financial_snapshot(replay, snap.get("source") or "", pe)
    usable = [
        s for s in snaps
        if (s.get("validation") or {}).get("status") in {"VERIFIED", "FLAGGED"} and s.get("periodEnd") == period_end
    ]
    integrity: dict[str, Any] = {"checkedAt": iso_now(), "snapshotsConsidered": len(snaps)}
    if not usable:
        rejected = sorted({i for s in snaps for i in (s.get("validation") or {}).get("issues") or []
                           if i.split(":")[0] in SNAPSHOT_REJECT_ISSUES})
        integrity.update({"status": "NO_VERIFIED_SNAPSHOT", "selectedSource": None, "issues": rejected or None})
        # Unverified legacy numbers, and numbers from a snapshot that is now
        # rejected, must not masquerade as parsed financials.
        for field in FINANCIAL_FIELDS:
            meta = (event.get("fields") or {}).get(field) or {}
            if meta.get("status") != "OK":
                continue
            if (meta.get("source") in {"V1_MIGRATION", "DERIVED"} or "migrated" in str(meta.get("note") or "")
                    or meta.get("source") in FINANCIAL_SNAPSHOT_RANK):
                store.revoke_field(event, field, "no usable exchange snapshot for this period: " + ",".join(rejected or ["none"]))
        if event.get("state") == "FINANCIALS_PARSED":
            store.force_state(event, "RESULT_FILED", "financial snapshot rejected on re-validation")
        event["financialIntegrity"] = integrity
        return integrity

    winner = max(
        usable,
        key=lambda s: (FINANCIAL_SNAPSHOT_RANK.get(s["source"], 0), _snapshot_completeness(s), str(s.get("fetchedAt") or "")),
    )
    cross = []
    w_rev = safe_num((winner.get("values") or {}).get("revenue_cr"))
    for other in usable:
        if other is winner:
            continue
        o_rev = safe_num((other.get("values") or {}).get("revenue_cr"))
        if w_rev in (None, 0) or o_rev is None:
            continue
        diff = abs(o_rev / w_rev - 1) * 100
        same_basis = winner.get("basis") == other.get("basis") and winner.get("basis") != "UNKNOWN"
        cross.append({"source": other["source"], "basis": other.get("basis"), "revenueCr": o_rev, "diffPct": round2(diff), "sameBasis": same_basis})
        if same_basis and diff > CROSS_SOURCE_TOLERANCE_PCT:
            v = winner.setdefault("validation", {"status": "VERIFIED", "issues": []})
            if "CROSS_SOURCE_MISMATCH" not in v["issues"]:
                v["issues"] = sorted(v["issues"] + ["CROSS_SOURCE_MISMATCH"])
            v["status"] = "FLAGGED"

    values = dict(winner.get("values") or {})
    values["basis"] = winner.get("basis") or "UNKNOWN"
    note = f"snapshot {winner['source']} basis={values['basis']}"
    for field in FINANCIAL_FIELDS:
        value = values.get(field)
        if value is not None:
            store.force_field(event, field, value, source=winner["source"], raw_ref=winner.get("rawRef"), note=note)
        else:
            meta = (event.get("fields") or {}).get(field) or {}
            if meta.get("status") == "OK":
                # 2.9.4: also when an older parse of the SAME source set it
                # (HATHWAYB kept "-350%" after the PAT-model fix re-parse).
                store.revoke_field(event, field, f"not in selected {winner['source']} snapshot"
                                   + (" (cross-source mixing prevented)" if meta.get("source") != winner["source"] else " (re-parsed)"))
    integrity.update({
        "status": (winner.get("validation") or {}).get("status"),
        "issues": (winner.get("validation") or {}).get("issues"),
        "selectedSource": winner["source"],
        "documentUrl": winner.get("documentUrl"),
        "basis": values["basis"],
        "revenueDefinition": winner.get("revenueDefinition"),
        "concepts": winner.get("concepts"),
        "periodEnd": winner.get("periodEnd"),
        "crossCheck": cross,
    })
    event["financialIntegrity"] = integrity
    if store.value(event, "revenue_cr") is not None and store.value(event, "pat_cr") is not None:
        store.set_state(event, "FINANCIALS_PARSED", f"verified {winner['source']} snapshot applied")
    return integrity


def _has_snapshot(event: dict[str, Any], *sources: str) -> bool:
    snaps = event.get("financialSnapshots") or {}
    return any((snaps.get(s) or {}).get("validation", {}).get("status") in {"VERIFIED", "FLAGGED"} for s in sources)


def _exact(parsed: dict[str, Any], key: str) -> float | None:
    """Unrounded value from a parse (meta.exact), else the published one."""
    v = ((parsed.get("_meta") or {}).get("exact") or {}).get(key)
    return safe_num(v) if v is not None else safe_num(parsed.get(key))


def _owners_zero_fallback(doc: dict[str, Any]) -> bool:
    return "OWNERS_PAT_ZERO_USED_TOTAL" in ((doc.get("_meta") or {}).get("issues") or [])


def _owners_equal_total(doc: dict[str, Any]) -> bool:
    meta = doc.get("_meta") or {}
    if ((meta.get("concepts") or {}).get("pat")) not in XBRL_PAT_OWNER_CONCEPTS:
        return False
    owners, total = _exact(doc, "pat_cr"), safe_num(meta.get("patTotalCr"))
    return owners is not None and total is not None and abs(owners - total) < 0.005


def same_pat_concept(cur: dict[str, Any], other: dict[str, Any]) -> bool:
    """Same PAT concept in two filings. 2.9.10: a filing whose owners' line was
    a 0 placeholder used total profit (OWNERS_PAT_ZERO_USED_TOTAL); it matches
    an owners'-line filing only when that filing's owners PAT equals its total
    PAT (no minority interest), so both numbers mean the same thing (SWANDEF)."""
    c = ((cur.get("_meta") or {}).get("concepts") or {}).get("pat")
    o = ((other.get("_meta") or {}).get("concepts") or {}).get("pat")
    if c == o:
        return True
    if _owners_zero_fallback(other) and o in XBRL_PAT_CONCEPTS and _owners_equal_total(cur):
        return True
    if _owners_zero_fallback(cur) and c in XBRL_PAT_CONCEPTS and _owners_equal_total(other):
        return True
    return False


def owners_line_suspect(cur: dict[str, Any], other: dict[str, Any]) -> bool:
    """2.9.94: last year's owners'-profit line is a filing error when it is under half of that filing's own
    total profit while this year's owners' line is within 10% of its total (no large minority interest).
    CGPOWER Sep-2025: owners 18.24 Cr against total 284.44 Cr (reported profit Rs 284 Cr) -> PAT YoY +2,159%."""
    cm, om = cur.get("_meta") or {}, other.get("_meta") or {}
    if ((cm.get("concepts") or {}).get("pat")) not in XBRL_PAT_OWNER_CONCEPTS or ((om.get("concepts") or {}).get("pat")) not in XBRL_PAT_OWNER_CONCEPTS:
        return False
    c_own, c_tot = _exact(cur, "pat_cr"), safe_num(cm.get("patTotalCr"))
    o_own, o_tot = _exact(other, "pat_cr"), safe_num(om.get("patTotalCr"))
    if None in (c_own, c_tot, o_own, o_tot) or c_tot <= 0 or o_tot <= 0 or o_own <= 0:
        return False
    return abs(c_own - c_tot) <= 0.10 * c_tot and o_own < 0.5 * o_tot


def comparable_pat(cur: dict[str, Any], other: dict[str, Any], key: str = "pat_cr") -> float | None:
    """The other filing's PAT measured with the current filing's concept, or None.
    2.9.17: when the current filing has no owners' line and its PAT is the total
    profit element (not the zero-owners fallback), last year's filing is read
    through its own total of the SAME element (_meta.patTotalCr /
    patTotalConcept), even if that filing also has an owners' line. Only the
    quarter figure is available that way (no year-to-date total)."""
    if owners_line_suspect(cur, other):
        # the other filing's own total profit, which this year's owners' line matches; no YTD figure that way
        return safe_num((other.get("_meta") or {}).get("patTotalCr")) if key == "pat_cr" else None
    if same_pat_concept(cur, other):
        return safe_num(other.get(key))
    if key != "pat_cr":
        return None
    c = ((cur.get("_meta") or {}).get("concepts") or {}).get("pat")
    om = other.get("_meta") or {}
    if (c in XBRL_PAT_CONCEPTS and not _owners_zero_fallback(cur)
            and ((om.get("concepts") or {}).get("pat")) in XBRL_PAT_OWNER_CONCEPTS
            and om.get("patTotalConcept") == c):
        return safe_num(om.get("patTotalCr"))
    # 2.9.21: the reverse (DLF). The current owners' line EQUALS its own total
    # profit (no minority interest) and the other filing has only that total
    # element: both numbers are the same element's total profit. An owners'
    # line that differs from its total (TRF) is never compared with a total.
    cm = cur.get("_meta") or {}
    o = (om.get("concepts") or {}).get("pat")
    if (c in XBRL_PAT_OWNER_CONCEPTS and _owners_equal_total(cur)
            and cm.get("patTotalConcept") and o == cm.get("patTotalConcept")
            and not _owners_zero_fallback(other)):
        return safe_num(other.get(key))
    return None


def comparatives_missing(vals: dict[str, Any]) -> bool:
    """Year-ago revenue or profit comparison missing from a stored snapshot.
    2.9.21: a missing PAT change counts too (DLF: revenue YoY found, PAT YoY
    blank), so the 3-hourly re-read within 10 days of the result covers it."""
    vals = vals or {}
    return vals.get("revenue_yoy_pct") is None or (vals.get("pat_yoy_pct") is None and not vals.get("pat_trend"))


def revenue_perimeter_changed(cur: dict[str, Any], other: dict[str, Any]) -> bool:
    """2.9.29: True when `cur` reports a discontinued operation (non-zero) and
    the older filing `other` reports none (0 or no line): cur's revenue is the
    continuing perimeter, other's still includes the unit. The reverse (an
    older filing with a unit since sold) is comparable."""
    d_cur = (cur.get("_meta") or {}).get("discontinuedCr")
    d_oth = (other.get("_meta") or {}).get("discontinuedCr")
    return d_cur not in (None, 0) and d_oth in (None, 0)


# Fields fill_comparatives_from_listing writes from the year-ago (-4) and the
# previous-quarter (-1) filing.
COMPARATIVE_FIELDS = {
    -4: ("prior_year_revenue_cr", "revenue_yoy_pct", "prior_year_pat_cr", "pat_trend", "pat_yoy_pct",
         "prior_ytd_revenue_cr", "ytd_revenue_yoy_pct", "prior_ytd_pat_cr", "ytd_pat_trend", "ytd_pat_yoy_pct"),
    -1: ("revenue_qoq_pct", "pat_qoq_trend", "pat_qoq_pct"),
}
COMPARATIVE_UNIT_RATIO = 20.0


def _unit_like(cur: Any, other: Any) -> bool:
    cur, other = safe_num(cur), safe_num(other)
    if cur is None or other is None or cur <= 0 or other <= 0:
        return False
    ratio = cur / other
    return ratio > COMPARATIVE_UNIT_RATIO or ratio < 1 / COMPARATIVE_UNIT_RATIO


def _drop_unit_suspect_comparatives(parsed: dict[str, Any], filled: dict[int, tuple]) -> None:
    """2.9.31: a comparative filing filed in the wrong unit (METROBRAND's
    Sep-2025 consolidated XBRL: revenue Rs 6.51 Cr instead of ~Rs 651 Cr) made
    this quarter's correct filing look like a unit error and REJECTED it. When
    the revenue read from another filing is > 20x off this filing's while the
    other comparison (QoQ for the year-ago filing, YoY for the previous
    quarter's) is ordinary, the other filing is the suspect: its figures are
    dropped (missing, never rescaled). One lone wild comparative is kept, so
    the validator still decides which filing is wrong."""
    meta = parsed.setdefault("_meta", {})
    rev = _exact(parsed, "revenue_cr")
    for shift, witness_key, lo, hi in ((-4, "revenue_qoq_pct", -60, 150), (-1, "revenue_yoy_pct", -60, 300)):
        if shift not in filled:
            continue
        target, fields, rev_o = filled[shift]
        if not _unit_like(rev, rev_o):
            continue
        other_shift = -1 if shift == -4 else -4
        if other_shift in filled and witness_key in filled[other_shift][1] and _unit_like(rev, filled[other_shift][2]):
            continue
        witness = safe_num(parsed.get(witness_key))
        if witness is None or not (lo < witness < hi):
            continue
        for k in fields:
            parsed.pop(k, None)
        if shift == -1:
            meta.pop("patQoQRawPct", None)
            meta.pop("prevQuarter", None)
        (meta.get("comparativeSources") or {}).pop(target, None)
        meta.setdefault("issues", []).append(f"COMPARATIVE_UNIT_SUSPECT:{target}")


def _copy_of_current(parsed: dict[str, Any], other: dict[str, Any]) -> bool:
    """2.9.47: a filing of another period whose revenue and profit equal this
    filing's to the rupee is this document filed again under the wrong period
    (TAJGVK 12 Nov 2026: Sep-2026 figures re-filed as Sep-2025), not that
    quarter's own figures."""
    vals = []
    for key in ("revenue_cr", "pat_cr"):
        a, b = _exact(parsed, key), _exact(other, key)
        if a is None or b is None:
            return False
        vals.append((a, b))
    if all(abs(a) < 1e-9 for a, _ in vals):
        return False
    return all(abs(a - b) < 1e-6 for a, b in vals)


def fill_comparatives_from_listing(parsed: dict[str, Any], listing: list[dict[str, Any]], period_end: date,
                                   basis: str | None, fetch_parse) -> dict[str, Any]:
    """NSE's quarterly XBRL often carries only the current period. When the
    year-ago (or previous-quarter) figures are missing from the document, read
    them from that quarter's own XBRL filing - same basis, same revenue/PAT
    concept - instead of leaving YoY blank (engine 2.5.4)."""
    if not parsed or parsed.get("revenue_cr") is None:
        return parsed
    meta = parsed.setdefault("_meta", {})
    concepts = meta.get("concepts") or {}
    basis = basis if basis in {"CONSOLIDATED", "STANDALONE"} else (parsed.get("basis") if parsed.get("basis") in {"CONSOLIDATED", "STANDALONE"} else None)
    need_ytd = ((parsed.get("ytd_revenue_cr") is not None and parsed.get("prior_ytd_revenue_cr") is None)
                or (parsed.get("ytd_pat_cr") is not None and parsed.get("prior_ytd_pat_cr") is None))
    filled: dict[int, tuple[str, list[str], float | None]] = {}
    for shift, need in ((-4, parsed.get("prior_year_revenue_cr") is None or parsed.get("prior_year_pat_cr") is None or need_ytd),
                        (-1, parsed.get("revenue_qoq_pct") is None)):
        if not need:
            continue
        before = {k: parsed.get(k) for k in COMPARATIVE_FIELDS[shift]}
        target = _shift_quarters(period_end, shift)
        row, other = None, {}
        for cand in listing_rows(listing, target, basis):
            try:
                doc = fetch_parse(cand["xbrlUrl"], target) or {}
            except Exception as exc:
                meta.setdefault("issues", []).append(f"COMPARATIVE_FETCH_FAILED:{target.isoformat()}:{type(exc).__name__}")
                break
            if _copy_of_current(parsed, doc):
                # 2.9.47: TAJGVK re-filed this quarter's document labelled Sep-2025.
                meta.setdefault("issues", []).append(f"COMPARATIVE_COPY_OF_CURRENT:{target.isoformat()}")
                continue
            row, other = cand, doc
            break
        if row is None:
            continue
        oc = (other.get("_meta") or {}).get("concepts") or {}
        other = {**other, **{k: v for k, v in ((other.get("_meta") or {}).get("exact") or {}).items() if v is not None}}
        same_rev = oc.get("revenue") == concepts.get("revenue")
        if same_rev and revenue_perimeter_changed(parsed, other):
            # 2.9.29: this filing's revenue excludes a discontinued unit that
            # the older filing still included (LTTS): not comparable.
            same_rev = False
            meta.setdefault("issues", []).append(f"DISCONTINUED_OPS_NOT_RESTATED:{target.isoformat()}")
        same_pat = same_pat_concept(parsed, other)
        rev_o = other.get("revenue_cr") if same_rev else None
        pat_o = comparable_pat(parsed, other)
        rev_n, pat_n = _exact(parsed, "revenue_cr"), _exact(parsed, "pat_cr")
        if shift == -4:
            # 2.9.8: last year's YTD from last year's own filing when this one lacks it.
            if parsed.get("ytd_revenue_cr") is not None or parsed.get("ytd_pat_cr") is not None:
                y_rev = _exact(other, "ytd_revenue_cr") if same_rev else None
                y_pat = _exact(other, "ytd_pat_cr") if same_pat and not owners_line_suspect(parsed, other) else None
                if owners_line_suspect(parsed, other):
                    meta.setdefault("issues", []).append(f"COMPARATIVE_OWNERS_PAT_SUSPECT:{target.isoformat()}")
                if parsed.get("prior_ytd_revenue_cr") is None and y_rev is not None:
                    parsed["prior_ytd_revenue_cr"] = round2(y_rev)
                    parsed["ytd_revenue_yoy_pct"] = round2(pct_change(_exact(parsed, "ytd_revenue_cr"), y_rev))
                if parsed.get("prior_ytd_pat_cr") is None and y_pat is not None:
                    parsed["prior_ytd_pat_cr"] = round2(y_pat)
                    parsed["ytd_pat_trend"], yp = pat_trend(_exact(parsed, "ytd_pat_cr"), y_pat)
                    parsed["ytd_pat_yoy_pct"] = round2(yp)
            if parsed.get("prior_year_revenue_cr") is None and rev_o is not None:
                parsed["prior_year_revenue_cr"] = rev_o
                parsed["revenue_yoy_pct"] = round2(pct_change(rev_n, rev_o))
            if parsed.get("prior_year_pat_cr") is None and pat_o is not None:
                parsed["prior_year_pat_cr"] = pat_o
                trend, yoy = pat_trend(pat_n, pat_o)
                parsed["pat_trend"], parsed["pat_yoy_pct"] = trend, round2(yoy)
        else:
            if rev_o is not None:
                parsed["revenue_qoq_pct"] = round2(pct_change(rev_n, rev_o))
            if pat_o is not None and pat_n is not None:
                parsed["pat_qoq_trend"], qoq = pat_trend(pat_n, pat_o)
                parsed["pat_qoq_pct"] = round2(qoq)
                meta["patQoQRawPct"] = round2(pct_change(pat_n, pat_o))
            meta["prevQuarter"] = {"revenue_cr": rev_o, "pat_cr": pat_o,
                                   "discontinuedCr": (other.get("_meta") or {}).get("discontinuedCr")}
        if rev_o is not None or pat_o is not None:
            meta["comparativesFromSameDocument"] = False
            meta.setdefault("comparativeSources", {})[target.isoformat()] = row["xbrlUrl"]
        changed = [k for k in COMPARATIVE_FIELDS[shift] if parsed.get(k) != before.get(k)]
        if changed:
            filled[shift] = (target.isoformat(), changed, rev_o)
    _drop_unit_suspect_comparatives(parsed, filled)
    # 2.7.0 earnings acceleration: last quarter's own YoY = previous quarter vs
    # the quarter a year before it (one more filing, same basis and concept).
    prev = meta.get("prevQuarter") or {}
    if (prev.get("revenue_cr") is not None or prev.get("pat_cr") is not None) and parsed.get("prev_q_revenue_yoy_pct") is None:
        target = _shift_quarters(period_end, -5)
        row = listing_row(listing, target, basis)
        if row is not None:
            try:
                other = fetch_parse(row["xbrlUrl"], target) or {}
            except Exception as exc:
                other = {}
                meta.setdefault("issues", []).append(f"COMPARATIVE_FETCH_FAILED:{target.isoformat()}:{type(exc).__name__}")
            oc = (other.get("_meta") or {}).get("concepts") or {}
            o_rev = _exact(other, "revenue_cr")
            o_pat = _exact(other, "pat_cr") if same_pat_concept(parsed, other) else comparable_pat(parsed, other)
            prev_perimeter = {"_meta": {"discontinuedCr": prev.get("discontinuedCr")}}
            if (oc.get("revenue") == concepts.get("revenue") and o_rev is not None and prev.get("revenue_cr") is not None
                    and not revenue_perimeter_changed(prev_perimeter, other)):
                parsed["prev_q_revenue_yoy_pct"] = round2(pct_change(prev["revenue_cr"], o_rev))
            if o_pat is not None and prev.get("pat_cr") is not None:
                parsed["prev_q_pat_yoy_pct"] = round2(pat_change_pct(prev["pat_cr"], o_pat))
    return parsed


def enrich_financials(event: dict[str, Any], store: EventStore, ctx: SourceContext) -> None:
    if boolish(store.value(event, "results_released")) is not True:
        return
    period_end = parse_date(event.get("period", {}).get("end"))
    if period_end is None:
        return
    sec = event.get("security", {})
    symbol = normalize_symbol(sec.get("nseSymbol"))
    bse_code = str(sec.get("bseCode") or "").strip()
    listing = nse_result_listing(event, store, ctx) if sec.get("nseSymbol") else []
    chosen = select_xbrl_filing(event)
    # 2.6.2: compare like with like. If the year-ago quarter exists only as
    # STANDALONE (GMBREW began consolidated filing in 2026), use the
    # standalone filing for this quarter too, so YoY is not left blank.
    if chosen and listing and chosen.get("basis") == "CONSOLIDATED":
        ya = _shift_quarters(period_end, -4)
        if listing_row(listing, ya, "CONSOLIDATED") is None and listing_row(listing, ya, "STANDALONE") is not None:
            alt = listing_row(listing, period_end, "STANDALONE")
            if alt is not None:
                chosen = next((f for f in event.get("filings") or [] if f.get("xbrlUrl") == alt["xbrlUrl"]),
                              {"xbrlUrl": alt["xbrlUrl"], "basis": "STANDALONE", "source": "NSE_INTEGRATED_FILING"})
    # 2.9.93: a document that holds only the six-month figures (ARVIND, AARTIIND, DEEPAKFERT consolidated
    # Q2 FY27 filings) is remembered and the same period's other-basis quarterly filing is read instead.
    no_quarter = set(event.get("xbrlNoQuarter") or [])
    _snap0 = (event.get("financialSnapshots") or {}).get("NSE_XBRL") or {}
    if "NO_QUARTER_CONTEXT_FOR_PERIOD" in (((_snap0.get("validation") or {}).get("issues")) or []) and _snap0.get("documentUrl"):
        no_quarter.add(str(_snap0["documentUrl"]))           # 2.9.95: a stored half-year-only read counts at once
        event["xbrlNoQuarter"] = sorted(no_quarter)
    if chosen and xbrl_doc_key(chosen.get("xbrlUrl")) in {xbrl_doc_key(u) for u in no_quarter} and listing:
        alt = other_quarterly_filing(listing, period_end, no_quarter)      # 2.9.96: same file on another host is not "other"
        if alt is not None:
            chosen = {"xbrlUrl": alt["xbrlUrl"], "basis": alt.get("basis"), "source": "NSE_INTEGRATED_FILING"}
            event["yoyRereads"] = int(event.get("yoyRereads") or 0) + 1
    xbrl_url = (chosen or {}).get("xbrlUrl") or store.value(event, "xbrl_url")

    # 1) Exchange XBRL (highest authority). Re-fetch only for a new document.
    if xbrl_url:
        source = "NSE_XBRL" if "nse" in str(xbrl_url).lower() else "BSE_XBRL"
        existing = (event.get("financialSnapshots") or {}).get(source) or {}
        ev_vals = existing.get("values") or {}
        last_try = parse_datetime(((event.get("fetch") or {}).get(source) or {}).get("lastAttempt"))
        rd_fin = parse_date(store.value(event, "result_date"))
        retry_comparatives = (comparatives_missing(ev_vals) and rd_fin is not None
                              and (now_ist().date() - rd_fin).days <= 10 and
                              (last_try is None or (now_ist() - last_try).total_seconds() > 3 * 3600))
        # 2.9.93: after 10 days, once a day while last year's same-basis filing is listed
        # (UDS, NIVABUPA, HBLENGINE: one failed NSE fetch left YoY blank for weeks).
        if (not retry_comparatives and comparatives_missing(ev_vals) and ev_vals.get("revenue_cr") is not None and listing
                and listing_row(listing, _shift_quarters(period_end, -4), existing.get("basis") or (chosen or {}).get("basis")) is not None
                and (last_try is None or (now_ist() - last_try).total_seconds() > 24 * 3600)):
            retry_comparatives = True
            event["yoyRereads"] = int(event.get("yoyRereads") or 0) + 1      # 2.9.95: at most YOY_REREAD_MAX
        # 2.9.47: a stored parse whose year-ago figures equal this quarter's
        # (TAJGVK: comparative read from a copy of this document) is re-read
        # once with the copy check, without a parser bump for every company.
        copy_suspect = (ev_vals.get("revenue_cr") is not None and ev_vals.get("pat_cr") is not None
                        and ev_vals.get("prior_year_revenue_cr") == ev_vals.get("revenue_cr")
                        and ev_vals.get("prior_year_pat_cr") == ev_vals.get("pat_cr"))
        # 2.9.94: a profit jump above 500% on revenue growth under 100% is re-read once with the owners'-line check.
        pat_jump = (safe_num(ev_vals.get("pat_yoy_pct")) or 0) > 500 and (safe_num(ev_vals.get("revenue_yoy_pct")) or 0) < 100 \
            and existing.get("patJumpChecked") != PAT_JUMP_CHECK
        if (existing.get("documentUrl") != str(xbrl_url) or (existing.get("validation") or {}).get("status") == "REJECTED"
                or existing.get("parserVersion") != XBRL_PARSER_VERSION or retry_comparatives or copy_suspect or pat_jump):
            try:
                parsed, raw_ref = XBRLParser(ctx).fetch_parse(str(xbrl_url), event["eventId"], period_end, source)
                fill_comparatives_from_listing(parsed, listing, period_end, (chosen or {}).get("basis"),
                                               lambda url, pe: XBRLParser(ctx).fetch_parse(url, event["eventId"], pe, source)[0])
                snap = store_financial_snapshot(event, source, parsed, raw_ref=raw_ref, document_url=str(xbrl_url))
                snap["parserVersion"] = XBRL_PARSER_VERSION
                snap["patJumpChecked"] = PAT_JUMP_CHECK
                ok = (snap.get("validation") or {}).get("status") != "REJECTED"
                if "NO_QUARTER_CONTEXT_FOR_PERIOD" in (((parsed or {}).get("_meta") or {}).get("issues") or []):
                    event["xbrlNoQuarter"] = sorted(no_quarter | {str(xbrl_url)})     # 2.9.93: try the other basis next run
                store.record_fetch(event, source, ok=ok, raw_ref=raw_ref,
                                   error=None if ok else "XBRL rejected: " + ",".join(snap["validation"]["issues"]))
            except Exception as exc:
                store.record_fetch(event, source, ok=False, error=f"{type(exc).__name__}: {exc}")

    # 2) NSE results comparison: also used as an independent cross-check.
    if symbol and not _has_snapshot(event, "NSE_RESULTS_COMPARISON") and not fetch_cooling_down(event, "NSE_RESULTS_COMPARISON", 24):
        try:
            with NSEAdapter(ctx) as nse:
                payload, raw_ref = nse.results_comparison(symbol, event["eventId"])
            parsed = parse_nse_comparison(payload or {}, period_end)
            if parsed:
                snap = store_financial_snapshot(event, "NSE_RESULTS_COMPARISON", parsed, raw_ref=raw_ref)
                store.record_fetch(event, "NSE_RESULTS_COMPARISON", ok=snap["validation"]["status"] != "REJECTED", raw_ref=raw_ref,
                                   error=",".join(snap["validation"]["issues"]) or None)
            else:
                store.record_fetch(event, "NSE_RESULTS_COMPARISON", ok=False, error="no quarterly row for event period", raw_ref=raw_ref)
        except Exception as exc:
            store.record_fetch(event, "NSE_RESULTS_COMPARISON", ok=False, error=f"{type(exc).__name__}: {exc}")

    # 3) BSE snapshot: essential for BSE-only companies.
    if bse_code and not _has_snapshot(event, "NSE_XBRL", "BSE_XBRL", "NSE_RESULTS_COMPARISON", "BSE_RESULTS_SNAPSHOT"):
        try:
            with BSEAdapter(ctx) as bse:
                payload, raw_ref = bse.results_snapshot(bse_code, event["eventId"], symbol)
            parsed = parse_bse_snapshot(payload or {}, period_end)
            if parsed:
                snap = store_financial_snapshot(event, "BSE_RESULTS_SNAPSHOT", parsed, raw_ref=raw_ref)
                store.record_fetch(event, "BSE_RESULTS_SNAPSHOT", ok=snap["validation"]["status"] != "REJECTED", raw_ref=raw_ref)
            else:
                store.record_fetch(event, "BSE_RESULTS_SNAPSHOT", ok=False, error="snapshot has no column for event quarter", raw_ref=raw_ref)
        except Exception as exc:
            store.record_fetch(event, "BSE_RESULTS_SNAPSHOT", ok=False, error=f"{type(exc).__name__}: {exc}")

    # 4) Yahoo only when no exchange snapshot exists; always FLAGGED.
    if not _has_snapshot(event, *[s for s in FINANCIAL_SNAPSHOT_RANK if s != "YAHOO_QUARTERLY"]):
        data, err = YahooAdapter(ctx).quarterly(event)
        if data:
            data = dict(data)
            data["_meta"] = {"periodEnd": data.pop("statementPeriodEnd", None) or period_end.isoformat(),
                             "revenueDefinition": "YAHOO_TOTAL_REVENUE", "issues": ["BASIS_UNKNOWN"]}
            store_financial_snapshot(event, "YAHOO_QUARTERLY", data)
            store.record_fetch(event, "YAHOO_QUARTERLY", ok=True)
        elif err:
            store.record_fetch(event, "YAHOO_QUARTERLY", ok=False, error=err)

    apply_financial_snapshots(store, event)


# ---------------------------------------------------------------------------
# Exchange meta: sector, valuation, market cap, delivery (engine 2.4)
# ---------------------------------------------------------------------------

def parse_nse_quote(payload: Any) -> dict[str, Any]:
    """Accept both the new getSymbolData shape (metaData/tradeInfo/secInfo/
    priceInfo) and the older quote-equity shape (info/metadata/industryInfo)."""
    if not isinstance(payload, dict):
        return {}
    out: dict[str, Any] = {}
    sec = payload.get("secInfo") or {}
    trade = payload.get("tradeInfo") or {}
    price = payload.get("priceInfo") or {}
    meta = payload.get("metadata") or {}
    ind = payload.get("industryInfo") or {}
    out["exchange_pe"] = safe_num(first(sec, "pdSymbolPe") or first(meta, "pdSymbolPe"))
    spe = safe_num(first(sec, "pdSectorPe") or first(meta, "pdSectorPe"))
    out["sector_pe"] = spe if spe is not None and spe > 0 else None   # 2.9.4: "0" = not available
    mcap = safe_num(first(trade, "totalMarketCap"))
    ffmc = safe_num(first(trade, "ffmc"))
    # 2.9.16: NSE sometimes reports the free-float figure as totalMarketCap
    # (PREMIERPOL 15 Oct: 294.6 Cr for a 1,144 Cr company). Shares in issue x
    # last price is the definition; use it when the reported total is > 20% off.
    issued = safe_num(first(trade, "issuedSize"))
    last = quote_last_price(payload)
    calc = issued * last if issued and last else None
    if calc and (not mcap or abs(mcap / calc - 1) > 0.2):
        mcap = calc
    out["market_cap_cr"] = round2(mcap / 1e7) if mcap else None          # rupees -> crore
    out["ffmc_cr"] = round2(ffmc / 1e7) if ffmc else None
    out["delivery_pct"] = safe_num(first(trade, "deliveryToTradedQuantity") or first(sec, "deliveryTotradedQuantity"))
    wk = price.get("weekHighLow") if isinstance(price.get("weekHighLow"), dict) else {}
    out["week52_high"] = safe_num(first(price, "yearHigh") or first(wk, "max"))
    out["week52_low"] = safe_num(first(price, "yearLow") or first(wk, "min"))
    sector_index = str(first(sec, "pdSectorInd") or first(meta, "pdSectorInd") or "").strip()
    out["identity"] = {
        "basicIndustry": first(sec, "basicIndustry") or first(ind, "basicIndustry"),
        "industry": first(ind, "industry"),
        "exchangeSector": first(ind, "sector"),
        "macroSector": first(ind, "macro"),
        "sectorIndex": sector_index if sector_index and sector_index.upper() not in {"NA", "N/A", "-"} else None,
    }
    return out


def parse_bse_meta(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}

    def n(key: str) -> float | None:
        v = safe_num(payload.get(key))
        return v if v not in (0,) else None

    return {
        "exchange_pe": n("PE"),
        "pb": n("PB"),
        # 2.9.4: BSE sends "0.00" when it has no figure (TIAANC, GOLKONDA).
        "roe_pct": n("ROE"),
        "exchange_opm_ttm_pct": n("OPM"),
        "identity": {
            "macroSector": payload.get("Sector") or None,
            "exchangeSector": payload.get("IndustryNew") or None,
            "industry": payload.get("IGroup") or None,
            "basicIndustry": payload.get("ISubGroup") or payload.get("Industry") or None,
            "bseGroup": payload.get("Group") or None,
        },
    }


def sector_key(sec: dict[str, Any]) -> str | None:
    """One sector name per company for peer comparison: the exchange 'Sector'
    level (≈22 groups) when known, else basic industry, else Yahoo sector."""
    # 2.5.4: always one of NSE's ~22 sector names (pead_plus.canonical_sector),
    # whichever source label we have; most specific exchange label first.
    return pead_plus.canonical_sector(sec.get("exchangeSector"), sec.get("basicIndustry"), sec.get("industry"),
                                      sec.get("sector"), sec.get("macroSector"))


def enrich_exchange_meta(event: dict[str, Any], store: EventStore, ctx: SourceContext) -> None:
    fetch = (event.get("fetch") or {}).get("EXCHANGE_META") or {}
    last = parse_datetime(fetch.get("lastSuccess"))
    if last and (now_ist() - last).total_seconds() < EXCHANGE_META_REFRESH_HOURS * 3600:
        return
    sec = event.setdefault("security", {})
    symbol = normalize_symbol(sec.get("nseSymbol"))
    bse_code = str(sec.get("bseCode") or "").strip()
    if not _extra_budget_ok(int(bool(symbol)) + int(bool(bse_code))):
        return
    got, errors = False, []
    if symbol:
        try:
            with NSEAdapter(ctx) as nse:
                payload, raw_ref = nse.quote(symbol, event["eventId"], series=sec.get("nseSeries"))
            parsed = parse_nse_quote(payload)
            for field, value in parsed.items():
                if field != "identity" and value is not None:
                    store.merge_field(event, field, value, source="NSE_QUOTE", raw_ref=raw_ref)
            for k, v in (parsed.get("identity") or {}).items():
                if v:
                    sec[k] = v
            qid = _quote_identity(payload)
            if qid and qid.get("isin") and not sec.get("isin") and qid.get("symbol") == symbol and (
                    not sec.get("name") or not qid.get("companyName")
                    or same_company({"name": sec.get("name")}, {"name": qid["companyName"]})):
                sec["isin"] = qid["isin"]          # 2.9.32: folded into the ISIN event by the next integrity pass
                sec["isinSource"] = "NSE_QUOTE"
            got = got or bool(parsed)
        except Exception as exc:
            errors.append(f"NSE quote: {type(exc).__name__}: {exc}")
    if bse_code:
        try:
            with BSEAdapter(ctx) as bse:
                payload, raw_ref = bse.meta(bse_code, event["eventId"], symbol)
            parsed = parse_bse_meta(payload)
            for field, value in parsed.items():
                if field != "identity" and value is not None:
                    store.merge_field(event, field, value, source="BSE_META", raw_ref=raw_ref)
            for k, v in (parsed.get("identity") or {}).items():
                if v and not sec.get(k):
                    sec[k] = v
            got = got or bool(parsed)
        except Exception as exc:
            errors.append(f"BSE meta: {type(exc).__name__}: {exc}")
    # The exchange PE is the trailing P/E; keep the legacy field in sync so the
    # existing valuation logic and sorting use exchange data before Yahoo.
    pe = store.value(event, "exchange_pe")
    if pe is not None:
        # 2.9.1: label it with the source that actually supplied exchange_pe
        # (an SME's NSE quote has no P/E, so it came from BSE meta).
        store.merge_field(event, "trailing_pe", pe,
                          source=field_source(event, "exchange_pe") or ("NSE_QUOTE" if symbol else "BSE_META"))
    store.record_fetch(event, "EXCHANGE_META", ok=got, error="; ".join(errors) or None)


_INDEX_CACHE_MEMO: dict[str, Any] = {}


LIVE_QUOTE_MAX = int(os.getenv("LIVE_QUOTE_MAX", "40"))
LIVE_SIGNALS = {"NEAR_ENTRY", "WATCH_BREAKOUT", "WAIT_RECLAIM", "ENTRY_EARLY", "ENTRY_PULLBACK", "ENTRY_BREAKOUT",
                "ENTRY_TRIGGERED", "WAIT_ACCEPTANCE", "WAIT_BOX",
                # 2.9.9: everything on the Radar tab gets a live price too
                "PULLBACK_ZONE", "WATCH", "RISK_TOO_WIDE", "EXTENDED", "WAIT_CONCALL"}


def market_open_now() -> bool:
    now = now_ist()
    return is_trading_day(now.date()) and (9, 15) <= (now.hour, now.minute) <= (15, 35)   # 2.9.24: holidays


def quote_last_price(payload: Any) -> float | None:
    """Last traded price from an NSE quote. 2.9.9: the getSymbolData shape has
    it under orderBook (priceInfo has no lastPrice), so live prices were never
    stored and the 3 pm alert had nothing to read."""
    if not isinstance(payload, dict):
        return None
    for sect in ("priceInfo", "orderBook", "metaData", "tradeInfo"):
        v = safe_num(first(payload.get(sect) or {}, "lastPrice", "ltp", "lastTradedPrice"))
        if v:
            return v
    return safe_num(first(payload, "lastPrice", "ltp")) or None


def order_live_quotes(picks: list[tuple[dict[str, Any], str]], held: set[str]) -> list[tuple[dict[str, Any], str]]:
    """2.9.43: who gets one of the LIVE_QUOTE_MAX quotes: open trades, then
    fresh entries, near-trigger setups, the other live plans; larger first."""
    def key(pick):
        e, sym = pick
        signal = str((((e.get("derived") or {}).get("plus") or {}).get("plan") or {}).get("signal") or "")
        tier = 0 if signal.startswith("ENTRY_") and signal != "ENTRY_TRIGGERED" else 1 if signal in ("NEAR_ENTRY", "PULLBACK_ZONE") else 2
        return (sym not in held, tier, -(safe_num(meta_value(e, "market_cap_cr")) or 0.0), sym)
    return sorted(picks, key=key)


# ---------------------------------------------------------------------------
# 2.9.59 Upstox live prices (owner's read-only Analytics Token, 23 Nov 2026)
#
# The token is a GitHub Actions secret (UPSTOX_TOKEN); it is never written to
# the repo or printed. One request answers up to 500 stocks by ISIN, so every
# declared company with a plan gets a live price each run (NSE's quote API
# times out from GitHub's runners and was capped at LIVE_QUOTE_MAX = 40).
# ---------------------------------------------------------------------------
UPSTOX_LTP_URL = "https://api.upstox.com/v3/market-quote/ltp"
UPSTOX_BATCH = 200   # 500 keys make a ~12,000-character URL; the first live run got 1,237 of 1,603 (BHAGERIA missing)


def upstox_token() -> str | None:
    tok = (os.getenv("UPSTOX_TOKEN") or "").strip()
    return tok or None


def parse_upstox_ltp(payload: Any) -> dict[str, dict[str, Any]]:
    """{"data": {"NSE_EQ:SYM": {"last_price", "instrument_token": "NSE_EQ|ISIN", "volume", "cp"}}}
    -> {ISIN: {"price", "prevClose", "volume"}}. Rows without a positive price are left out."""
    out: dict[str, dict[str, Any]] = {}
    for row in ((payload or {}).get("data") or {}).values() if isinstance(payload, dict) else []:
        if not isinstance(row, dict):
            continue
        key = str(row.get("instrument_token") or "")
        isin = key.split("|", 1)[1].strip().upper() if "|" in key else ""
        price = safe_num(row.get("last_price"))
        if isin and price and price > 0:
            out[isin] = {"price": price, "prevClose": safe_num(row.get("cp")), "volume": safe_num(row.get("volume"))}
    return out


UPSTOX_INSTRUMENTS_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
_UPSTOX_KEYS: dict[str, dict[str, str]] = {}


def upstox_instrument_keys(timeout: int = 60) -> dict[str, dict[str, str]]:
    """Upstox's public NSE instrument list (no token): {"symbol": {SYMBOL: key},
    "isin": {ISIN: key}} for the NSE_EQ segment. Looked up by trading symbol
    because a stored ISIN can be out of date after a split or face-value change
    (BHAGERIA: INE354C01019 stored, INE354C01027 trading; 366 of 1,603 stocks
    got no price when looked up by stored ISIN)."""
    if _UPSTOX_KEYS:
        return _UPSTOX_KEYS
    import gzip
    resp = requests.get(UPSTOX_INSTRUMENTS_URL, timeout=timeout)
    resp.raise_for_status()
    rows = json.loads(gzip.decompress(resp.content))
    by_sym: dict[str, str] = {}
    by_isin: dict[str, str] = {}
    fno: dict[str, str] = {}
    etype: dict[str, str] = {}                                   # 2.9.169: EQ / BE / SM ... (new listings: mainboard only)
    names: dict[str, str] = {}
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("segment") == "NSE_FO" and r.get("instrument_type") == "FUT" \
                and r.get("underlying_type") == "EQUITY" and r.get("underlying_symbol") and r.get("underlying_key"):
            fno[str(r["underlying_symbol"]).upper()] = str(r["underlying_key"])    # 2.9.98: the F&O stocks (intraday)
        if not isinstance(r, dict) or r.get("segment") != "NSE_EQ" or not r.get("instrument_key"):
            continue
        sym = normalize_symbol(r.get("trading_symbol"))
        if sym and (sym not in by_sym or r.get("instrument_type") == "EQ"):
            by_sym[sym] = r["instrument_key"]
            etype[sym] = str(r.get("instrument_type") or "")
            names[sym] = str(r.get("name") or "")
        if r.get("isin"):
            by_isin[str(r["isin"]).upper()] = r["instrument_key"]
    _UPSTOX_KEYS.update({"symbol": by_sym, "isin": by_isin, "fno": fno, "etype": etype, "name": names})
    return _UPSTOX_KEYS


def upstox_key_for(symbol: str | None, isin: str | None, keys: dict[str, dict[str, str]] | None) -> str | None:
    """Trading symbol first, then the stored ISIN, then NSE_EQ|ISIN as is."""
    keys = keys or {}
    sym, isin = normalize_symbol(symbol), str(isin or "").strip().upper()
    return ((keys.get("symbol") or {}).get(sym) if sym else None) or ((keys.get("isin") or {}).get(isin) if isin else None) \
        or (f"NSE_EQ|{isin}" if isin.startswith("IN") else None)


def upstox_ltp(stocks: list[tuple[str | None, str | None]], token: str | None = None, timeout: int = 20) -> dict[str, dict[str, Any]]:
    """Last traded price for NSE stocks given (symbol, ISIN) pairs, UPSTOX_BATCH
    per request. Returns {SYMBOL or ISIN as given: quote}. Raises
    PermissionError on a rejected token so the caller can fall back and say why."""
    token = token or upstox_token()
    if not token:
        return {}
    try:
        keys = upstox_instrument_keys()
    except Exception as exc:
        print(f"Upstox instrument list unavailable ({type(exc).__name__}); using stored ISINs")
        keys = {}
    want: dict[str, str] = {}                                  # instrument key -> caller's id
    for sym, isin in stocks:
        key = upstox_key_for(sym, isin, keys)
        if key:
            want.setdefault(key, normalize_symbol(sym) or str(isin).upper())
    out: dict[str, dict[str, Any]] = {}
    ks = sorted(want)
    for i in range(0, len(ks), UPSTOX_BATCH):
        batch = ks[i:i + UPSTOX_BATCH]
        resp = requests.get(UPSTOX_LTP_URL, params={"instrument_key": ",".join(batch)},
                            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, timeout=timeout)
        if resp.status_code == 401:
            raise PermissionError("Upstox rejected the token (HTTP 401): it may have expired or been revoked")
        resp.raise_for_status()
        for isin, q in parse_upstox_ltp(resp.json()).items():
            who = want.get(f"NSE_EQ|{isin}")
            if who:
                out[who] = q
    return out


UPSTOX_OHLC_URL = "https://api.upstox.com/v3/market-quote/ohlc"
UPSTOX_NIFTY500_KEY = "NSE_INDEX|Nifty 500"


def parse_upstox_ohlc(payload: Any) -> dict[str, dict[str, Any]]:
    """2.9.89: {"data": {"NSE_EQ:SYM": {"last_price", "instrument_token", "live_ohlc": {open, high, low, close, volume}}}}
    -> {instrument_token: {"price", "open", "high", "low", "volume"}}."""
    out: dict[str, dict[str, Any]] = {}
    for row in ((payload or {}).get("data") or {}).values() if isinstance(payload, dict) else []:
        if not isinstance(row, dict):
            continue
        lo = row.get("live_ohlc") or {}
        price = safe_num(row.get("last_price")) or safe_num(lo.get("close"))
        key = str(row.get("instrument_token") or "")
        if key and price and price > 0:
            out[key] = {"price": price, "open": safe_num(lo.get("open")), "high": safe_num(lo.get("high")),
                        "low": safe_num(lo.get("low")), "volume": safe_num(lo.get("volume"))}
    return out


def upstox_ohlc(stocks: list[tuple[str | None, str | None]], extra_keys: tuple[str, ...] = (), token: str | None = None,
                timeout: int = 20) -> dict[str, dict[str, Any]]:
    """2.9.89: today's live open / high / low and last price for (symbol, ISIN) pairs (and raw
    instrument keys such as the NIFTY 500 index). Returns {SYMBOL or the raw key: quote}."""
    token = token or upstox_token()
    if not token:
        return {}
    try:
        keys = upstox_instrument_keys()
    except Exception:
        keys = {}
    want: dict[str, str] = {k: k for k in extra_keys}
    for sym, isin in stocks:
        key = upstox_key_for(sym, isin, keys)
        if key:
            want.setdefault(key, normalize_symbol(sym) or str(isin).upper())
    out: dict[str, dict[str, Any]] = {}
    ks = sorted(want)
    for i in range(0, len(ks), UPSTOX_BATCH):
        batch = ks[i:i + UPSTOX_BATCH]
        resp = requests.get(UPSTOX_OHLC_URL, params={"instrument_key": ",".join(batch), "interval": "1d"},
                            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, timeout=timeout)
        if resp.status_code == 401:
            raise PermissionError("Upstox rejected the token (HTTP 401): it may have expired or been revoked")
        resp.raise_for_status()
        for k, q in parse_upstox_ohlc(resp.json()).items():
            who = want.get(k)
            if who:
                out[who] = q
    return out


def refresh_live_quotes(store: EventStore, ctx: SourceContext) -> int:
    """2.7.0: during market hours, read the live NSE price of every declared
    company that has an entry plan (for the 3 pm entry alert and the card's
    'live vs entry' line). Plans themselves still use closing prices."""
    if not market_open_now():
        return 0
    picks = []
    held = {normalize_symbol(p_.get("symbol")) for p_ in open_positions()}   # 2.9.12: always quote open trades
    for e in store.all():
        if not dashboard_activity(e) or boolish(store.value(e, "results_released")) is not True:
            continue
        plan = ((e.get("derived") or {}).get("plus") or {}).get("plan") or {}
        sym = normalize_symbol((e.get("security") or {}).get("nseSymbol"))
        if sym and (plan.get("signal") in LIVE_SIGNALS or safe_num(plan.get("entry")) is not None
                    or sym in held):
            picks.append((e, sym))
    n = 0
    if not picks:
        return 0
    if upstox_token():                                   # 2.9.59: every pick in a few requests
        try:
            prices = upstox_ltp([(sym, (e.get("security") or {}).get("isin")) for e, sym in picks])
        except Exception as exc:
            prices = {}
            print(f"Upstox live prices skipped: {type(exc).__name__}: {exc}")
        at = iso_now()
        rest = []
        for e, sym in picks:
            q = prices.get(normalize_symbol(sym))
            if q:
                e["live"] = {"price": q["price"], "at": at, "source": "UPSTOX"}
                store.save(e)
                n += 1
            else:
                rest.append((e, sym))
        print(f"Upstox live prices: {n} of {len(picks)}")
        picks = rest
        if not picks:
            return n
    try:
        with NSEAdapter(ctx) as nse:
            for e, sym in order_live_quotes(picks, held)[:LIVE_QUOTE_MAX]:
                try:
                    payload, raw_ref = nse.quote(sym, e["eventId"], series=(e.get("security") or {}).get("nseSeries"))
                    price = quote_last_price(payload)
                    if price:
                        e["live"] = {"price": price, "at": iso_now()}
                        store.save(e)
                        n += 1
                except Exception as exc:
                    store.record_fetch(e, "LIVE_QUOTE", ok=False, error=f"{type(exc).__name__}: {exc}")
    except Exception as exc:
        print(f"Live quotes skipped: {type(exc).__name__}: {exc}")
    return n


MARKET_INTERNALS_PATH = MASTER_DIR / "market_internals.json"
POSITIONS_PATH = MASTER_DIR / "positions.json"            # 2.9.12: owner's open trades (symbol, date, price)
POSITIONS_STATE_PATH = MASTER_DIR / "positions_state.json"


def open_positions() -> list[dict[str, Any]]:
    try:
        data = json.loads(POSITIONS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = data.get("positions") if isinstance(data, dict) else data
    return [r for r in (rows or []) if isinstance(r, dict) and r.get("symbol")
            and str(r.get("status") or "OPEN").upper() == "OPEN"]


_HELD_CACHE: dict[str, Any] = {"key": None, "syms": frozenset()}


def held_symbols() -> frozenset:
    """2.9.84: symbols of OPEN trades in positions.json (cached on the file's mtime)."""
    try:
        st = POSITIONS_PATH.stat()
        key = (str(POSITIONS_PATH), st.st_mtime_ns, st.st_size)
    except OSError:
        return frozenset()
    if _HELD_CACHE["key"] != key:
        _HELD_CACHE["syms"] = frozenset(normalize_symbol(r.get("symbol")) for r in open_positions()) - {""}
        _HELD_CACHE["key"] = key
    return _HELD_CACHE["syms"]


def event_symbols(event: dict[str, Any]) -> set[str]:
    sec = event.get("security") or {}
    return {normalize_symbol(sec.get(k)) for k in ("nseSymbol", "symbol")} - {""}


def closed_positions() -> list[dict[str, Any]]:
    """2.9.28: trades marked CLOSED in positions.json, newest exit first."""
    try:
        data = json.loads(POSITIONS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = data.get("positions") if isinstance(data, dict) else data
    out = [pead_plus.closed_trade_view(r) for r in (rows or []) if isinstance(r, dict)
           and str(r.get("status") or "").upper() == "CLOSED"]
    return sorted([r for r in out if r], key=lambda r: str(r.get("exitDate") or ""), reverse=True)


def closed_without_price() -> list[str]:
    """2.9.182: closed trades whose sale price is not recorded. They are in no count, R total or review, so the page names
    them (JYOTICNC, KRISHANA, CMLL, ATHERENERG were silently left out of "20 closed trades")."""
    try:
        data = json.loads(POSITIONS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    rows = data.get("positions") if isinstance(data, dict) else data
    return [str(r.get("symbol")) for r in rows or [] if isinstance(r, dict) and str(r.get("status") or "").upper() == "CLOSED"
            and safe_num(r.get("exitPrice")) is None and r.get("symbol")]


def trade_journal_view(items: list[dict[str, Any]], open_views: list[dict[str, Any]]) -> dict[str, Any] | None:
    """2.9.61: stats and mistake tags over the owner's trades (pead_plus.trade_journal)."""
    try:
        data = json.loads(POSITIONS_PATH.read_text(encoding="utf-8"))
        state = json.loads(POSITIONS_STATE_PATH.read_text(encoding="utf-8")) if POSITIONS_STATE_PATH.exists() else {}
    except Exception:
        return None
    raw = data.get("positions") if isinstance(data, dict) else data
    last = {}
    for it in items or []:
        sym = str(it.get("symbol") or "").upper()
        v = safe_num(((it.get("plus") or {}).get("live") or {}).get("price")) or safe_num((it.get("priceContext") or {}).get("lastClose"))
        if sym and v:
            last[sym] = v
    try:
        return pead_plus.trade_journal(raw or [], state or {}, last, open_views)
    except Exception as exc:
        print(f"Trade journal skipped: {type(exc).__name__}: {exc}")
        return None


def discipline_view_of(journal: dict[str, Any] | None) -> dict[str, Any] | None:
    """2.9.166 (owner, 22 Dec 2026: "All five"; display only): pead_plus.discipline_view over positions.json."""
    try:
        data = json.loads(POSITIONS_PATH.read_text(encoding="utf-8"))
        raw = data.get("positions") if isinstance(data, dict) else data
        return pead_plus.discipline_view(raw or [], journal)
    except Exception as exc:
        print(f"Discipline view skipped: {type(exc).__name__}: {exc}")
        return None


def position_session_marks(pos: dict[str, Any], view: dict[str, Any], days: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """2.9.163 (owner, 19 Dec review; display only): the last session's high / low from the stored end-of-day files,
    and for a Darvas trade with no part sold yet, the first session after the buy whose high reached the +2R
    half target. The half sells with a limit order, so a high through the target means the order would have
    filled even when the close is back under it (ATHERENERG 18 Dec: high 2,253.70, target 2,206.82, close
    2,200.10). No rule reads these fields."""
    sym = str(pos.get("symbol") or "").upper()
    entry_day = parse_date(pos.get("entryDate"))
    if not sym:
        return {}
    days = load_eod() if days is None else days
    bars = []
    for d in days:
        row = (d.get("nse") or {}).get(sym)
        if isinstance(row, list) and len(row) >= 4 and safe_num(row[1]) is not None and safe_num(row[2]) is not None:
            bars.append((d["date"], safe_num(row[1]), safe_num(row[2])))
    out: dict[str, Any] = {}
    if bars:
        dd, hi, lo = bars[-1]
        out["lastBar"] = {"date": dd.isoformat(), "high": round(hi, 2), "low": round(lo, 2)}
    target = safe_num(view.get("halfTarget"))
    if str(view.get("strategy") or "").upper() == "DARVAS" and target and not pos.get("partialExits") and entry_day:
        # 2.9.164: the owner can say a touch did not fill (positions.json halfNotFilled = that session); only a later
        # touch is flagged then (ATHERENERG: limit not filled on 18 Dec, owner 19 Dec)
        not_filled = parse_date(pos.get("halfNotFilled"))
        if not_filled:
            out["halfNotFilled"] = not_filled.isoformat()
        for dd, hi, _lo in bars:
            if dd > entry_day and hi >= target and not (not_filled and dd <= not_filled):
                out["halfTouched"] = {"date": dd.isoformat(), "high": round(hi, 2), "target": round(target, 2)}
                break
    return out


def position_views(items: list[dict[str, Any]], today: date, next_results: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    pos = open_positions()
    if not pos:
        return []
    try:
        state = json.loads(POSITIONS_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        state = {}
    try:
        watch = json.loads(HOLDINGS_WATCH_PATH.read_text(encoding="utf-8"))
    except Exception:
        watch = {}
    notes = holdings_notes(today)                                     # 2.9.18
    by_sym = {}
    for it in items:
        by_sym.setdefault(str(it.get("symbol") or "").upper(), it)
    views = []
    for p_ in pos:
        key = f"{str(p_['symbol']).upper()}|{p_.get('entryDate')}"
        it = by_sym.get(str(p_["symbol"]).upper())
        try:                                                          # 2.9.105 +3R wide trail: re-judge an old half signal
            px_ = ((it or {}).get("plus") or {}).get("price")
            if isinstance(px_, dict) and px_.get("ema50") is None:  # 2.9.108: features from before 2.9.105
                e50_ = pead_plus.ema50_from_chart((it or {}).get("plus"))
                if e50_ is not None:
                    px_["ema50"], px_["ema50Source"] = e50_, "chart"
            state[key] = pead_plus.rejudge_half(p_, state.get(key), (it or {}).get("plus"))
        except Exception as exc:
            print(f"Half re-judge {p_.get('symbol')}: {type(exc).__name__}: {exc}")
        view, st = pead_plus.position_view(p_, it, state.get(key), today)
        state[key] = st
        view["hands"] = ((it or {}).get("plus") or {}).get("hands")   # 2.9.45
        view["stage"] = (((it or {}).get("plus") or {}).get("price") or {}).get("stage")   # 2.9.48
        view["sector"] = ((it or {}).get("plus") or {}).get("sectorKey") or (it or {}).get("sector")   # 2.9.61 portfolio heat
        try:                                                          # 2.9.15
            pl = (it or {}).get("plus") or {}
            sym = str(p_["symbol"]).upper()
            view["watch"] = pead_plus.holding_watch_view(
                sym, (watch.get("symbols") or {}).get(sym), watch.get("deals") or [],
                (pl.get("price") or {}).get("pressure"), pl.get("deliveryPct"),
                (watch.get("global") or {}).get("rows") or {}, _plus_sector(pl), today,
                industry=(it or {}).get("industry"),
                rsi_weekly_local=(pl.get("price") or {}).get("rsi_weekly"))
        except Exception as exc:
            print(f"Holdings watch view {p_['symbol']} failed: {type(exc).__name__}: {exc}")
        view["notes"] = (notes.get("symbols") or {}).get(str(p_["symbol"]).upper())
        view["sectorFavour"] = ((it or {}).get("plus") or {}).get("favour")   # 2.9.20
        view["rsSector"] = ((it or {}).get("plus") or {}).get("rsSector")     # 2.9.23
        view["surveillance"] = surveillance_for(p_["symbol"])                 # 2.9.87
        view["nextResult"] = (next_results or {}).get(normalize_symbol(p_["symbol"]))
        try:                                                          # 2.9.163 display: did a limit level trade intraday?
            view.update(position_session_marks(p_, view))
        except Exception as exc:
            print(f"Session marks {p_.get('symbol')}: {type(exc).__name__}: {exc}")
        views.append(view)
    json_dump_atomic(POSITIONS_STATE_PATH, state)
    return views


SURVEILLANCE_PATH = MASTER_DIR / "surveillance.json"   # 2.9.87: NSE ASM / GSM / ESM lists and price bands
SEC_LIST_URL = "https://nsearchives.nseindia.com/content/equities/sec_list.csv"
SURVEILLANCE_EVERY_MIN = 180
_SURV_MEMO: dict[str, Any] = {}


def refresh_surveillance(ctx: SourceContext) -> dict[str, Any]:
    """2.9.87 (owner: "surveillance and circuit-limit check"): NSE's ASM, GSM and ESM lists and
    the daily security list's price bands, every 3 hours. Each source is kept from its last
    successful fetch, so one failing list does not wipe the others."""
    try:
        cache = json.loads(SURVEILLANCE_PATH.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    if not _due(cache.get("checkedAt"), SURVEILLANCE_EVERY_MIN) and cache.get("date") == now_ist().date().isoformat() \
            and "bands" in (cache.get("parts") or {}):          # 2.9.157: fetch once more if the all-bands part is missing
        _SURV_MEMO.clear()
        return cache
    parts = cache.setdefault("parts", {})
    errors = []
    try:
        with NSEAdapter(ctx) as nse:
            for name, ep in (("asm", "reportASM"), ("gsm", "reportGSM"), ("esm", "reportESM")):
                try:
                    raw = with_retry(lambda ep=ep: nse._api_get(ep, {}), source="NSE_SURV")
                    if raw is not None:
                        parts[name] = {"at": iso_now(), "symbols": pead_plus.parse_surveillance(**{name: raw})}
                except Exception as exc:
                    errors.append(f"{name}: {type(exc).__name__}")
    except Exception as exc:
        errors.append(f"NSE: {type(exc).__name__}")
    try:
        text = _eod_get(SEC_LIST_URL)
        if text and "Symbol" in text[:200]:
            parts["band"] = {"at": iso_now(), "symbols": pead_plus.parse_surveillance(sec_list=text)}
            parts["bands"] = {"at": iso_now(), "all": pead_plus.parse_price_bands(text)}   # 2.9.157 display only
    except Exception as exc:
        errors.append(f"band: {type(exc).__name__}")
    cache.update(date=now_ist().date().isoformat(), checkedAt=iso_now(), errors=errors)
    json_dump_atomic(SURVEILLANCE_PATH, cache, compact=True)
    _SURV_MEMO.clear()
    merged = surveillance_map()
    n_block = sum(1 for r in merged.values() if (pead_plus.surveillance_view(r) or {}).get("level") == "BLOCK")
    print(f"Surveillance: {len(merged)} flagged symbols ({n_block} blocked){' errors ' + ', '.join(errors) if errors else ''}")
    return cache


def surveillance_map() -> dict[str, dict[str, Any]]:
    if "symbols" not in _SURV_MEMO:
        merged: dict[str, dict[str, Any]] = {}
        try:
            parts = json.loads(SURVEILLANCE_PATH.read_text(encoding="utf-8")).get("parts") or {}
        except Exception:
            parts = {}
        for name in ("band", "asm", "gsm", "esm"):
            for sym, rec in ((parts.get(name) or {}).get("symbols") or {}).items():
                merged.setdefault(sym, {}).update(rec)
        _SURV_MEMO["symbols"] = merged
    return _SURV_MEMO["symbols"]


def price_bands_map() -> dict[str, int]:
    """2.9.157: every symbol's price band from the last sec_list.csv (display only)."""
    try:
        return ((json.loads(SURVEILLANCE_PATH.read_text(encoding="utf-8")).get("parts") or {}).get("bands") or {}).get("all") or {}
    except Exception:
        return {}


def stock_info_view(store: "EventStore", items: list[dict[str, Any]], darvas: Any, today: date) -> dict[str, Any]:
    """2.9.157 (owner, 16 Dec: "Build all 7"): display facts for Today rows: each stock's price band and its next
    announced result date (not yet declared). Display only: no rule reads them."""
    syms = {normalize_symbol(it.get("symbol")) for it in items if it.get("symbol")}
    if isinstance(darvas, dict):
        syms |= {normalize_symbol(r.get("symbol")) for r in darvas.get("rows") or [] if r.get("symbol")}
    syms.discard("")
    bands = price_bands_map()
    return {"asOf": today.isoformat(), "bands": pead_plus.bands_view(bands, syms), "bandsKnown": bool(bands),
            "nextResults": next_results_for(store, syms, today)}


def surveillance_for(*symbols: Any) -> dict[str, Any] | None:
    m = surveillance_map()
    for s in symbols:
        rec = m.get(normalize_symbol(s)) if s else None
        if rec:
            return pead_plus.surveillance_view(rec)
    return None


def trading_sessions_between(start: date, end: date) -> int:
    """Trading days after start, up to and including end."""
    n, d = 0, start
    while d < end:
        d += timedelta(days=1)
        n += is_trading_day(d)
    return n


def held_next_results(store: "EventStore", today: date) -> dict[str, dict[str, Any]]:
    """2.9.87: for each open trade, its next announced (not yet declared) result date."""
    return next_results_for(store, held_symbols(), today)


def next_results_for(store: "EventStore", symbols: Any, today: date) -> dict[str, dict[str, Any]]:
    """2.9.88: next announced (not yet declared) result date for each of these symbols."""
    held = {normalize_symbol(x) for x in symbols or []} - {""}
    best: dict[str, date] = {}
    for e in store.all():
        sec = e.get("security") or {}
        syms = {normalize_symbol(sec.get(k)) for k in ("nseSymbol", "symbol", "bseSymbol")} & held
        if not syms or boolish(store.value(e, "results_released")) is True:
            continue
        d = parse_date(store.value(e, "result_date"))
        if d is None or d < today:
            continue
        for sym in syms:
            if sym not in best or d < best[sym]:
                best[sym] = d
    return {sym: pead_plus.next_result_view(d.isoformat(), today, trading_sessions_between(today, d)) for sym, d in best.items()}


def notify_owner(title: str, body: str, prio: str = "default") -> bool:
    """2.9.87: one message to the owner's phone: Telegram (when set up) and ntfy (NTFY_TOPIC)."""
    ok = False
    try:
        import telegram_bot as _tg
        ok = _tg.send(title, body)
    except Exception as exc:
        print(f"Telegram not sent: {type(exc).__name__}")
    topic = (os.getenv("NTFY_TOPIC") or "").strip()
    if topic and requests is not None:
        try:
            r = requests.post("https://ntfy.sh/" + topic, data=body.encode("utf-8"), timeout=15,
                              headers={"Title": title.encode("utf-8"), "Priority": prio, "Tags": "warning" if prio == "high" else "information_source"})
            ok = ok or r.status_code < 300
        except Exception as exc:
            print(f"ntfy not sent: {type(exc).__name__}")
    return ok


HOLDINGS_WATCH_PATH = MASTER_DIR / "holdings_watch.json"   # 2.9.15: filings / deals / global / news for open trades
HOLDINGS_WATCH_EVERY_MIN = int(os.getenv("HOLDINGS_WATCH_EVERY_MIN", "110"))
HOLDINGS_FILINGS_DAYS = 30
HOLDINGS_DEALS_DAYS = 10
RADAR_DEALS_DAYS = 30          # 2.9.64: bulk / block deals kept for every stock
INSIDER_EVERY_MIN = 360        # 2.9.72: insider / promoter disclosures, fetched every 6 hours
INSIDER_MAX_STOCKS = 600       # 2.9.80: holdings + Radar stocks (filtered from one market-wide list)
INSIDER_XML_MAX = 150          # 2.9.80: XBRL files read a run (newest first; the rest next run)
INSIDER_KEEP_DAYS = 45


def _held_events(store: EventStore) -> dict[str, dict[str, Any]]:
    """Open-trade symbol -> its live-quarter event (NSE symbol, else BSE symbol)."""
    held = {normalize_symbol(p_.get("symbol")) for p_ in open_positions()}
    out: dict[str, dict[str, Any]] = {}
    for e in store.all():
        if not dashboard_activity(e):
            continue
        sec = e.get("security") or {}
        for sym in (normalize_symbol(sec.get("nseSymbol")), normalize_symbol(sec.get("symbol")),
                    normalize_symbol(sec.get("bseSymbol"))):
            if sym and sym in held and sym not in out:
                out[sym] = e
    return out


def _sec_industry(sec: dict[str, Any]) -> str | None:
    """Most specific industry label of a security (NSE basic industry first)."""
    return next((str(v) for v in (sec.get("basicIndustry"), sec.get("industry")) if str(v or "").strip()), None)


def _plus_sector(pl: dict[str, Any] | None) -> str | None:
    """Canonical sector of a plus block (sectorKey; plus.sector is the sector-stats dict)."""
    pl = pl or {}
    s_ = pl.get("sectorKey") or pl.get("sector")
    if isinstance(s_, dict):
        s_ = s_.get("sector")
    return s_ if isinstance(s_, str) else None


QUALITY_CACHE_PATH = MASTER_DIR / "quality_cache.json"   # 2.9.76: facts per XBRL file (files are content-addressed)


def attach_earnings_quality(items: list[dict[str, Any]], root: Path | None = None) -> int:
    """plus.earningsQuality from the stored exchange XBRL of each declared result (same basis
    as the result when both exist). Facts are cached by file name. Returns how many were set."""
    root = root or (RAW_DIR / "nse_xbrl")
    cache = _eod_read(QUALITY_CACHE_PATH) or {} if QUALITY_CACHE_PATH.exists() else {}
    seen, n = set(), 0
    for it in items:
        plus = it.get("plus")
        if not isinstance(plus, dict):
            continue
        plus["earningsQuality"] = None
        isin, _, period = str(it.get("eventId") or "").partition("|")
        if not it.get("resultsReleased") or not isin or not period:
            continue
        try:
            pend = date.fromisoformat(period)
        except ValueError:
            continue
        folder = root / f"{isin}_{period}"
        found = []
        for f in sorted(folder.glob("xbrl-*.xml")) if folder.exists() else []:
            key = f"{folder.name}/{f.name}"
            seen.add(key)
            if key not in cache:
                try:
                    cache[key] = pead_plus.xbrl_quality_facts(f.read_bytes(), pend)
                except OSError:
                    cache[key] = None
            fx = cache[key]
            if fx and fx.get("pbt") is not None:
                found.append(fx)
        if not found:
            continue
        want = str(it.get("financialBasis") or "").upper()
        fx = next((x for x in found if x.get("basis") == want), found[0])
        plus["earningsQuality"] = pead_plus.earnings_quality(fx, it.get("revenueYoY"))
        n += plus["earningsQuality"] is not None
    kept = {k: v for k, v in sorted(cache.items()) if k in seen}       # only files still in use
    before = _eod_read(QUALITY_CACHE_PATH) if QUALITY_CACHE_PATH.exists() else None
    if kept != before:                                                 # rewrite only on a change (repo size)
        json_dump_atomic(QUALITY_CACHE_PATH, kept, compact=True)
    return n


def insider_symbols(held: set[str] | Any) -> list[str]:
    """2.9.75: the stocks whose insider trades are read: holdings first, then the Radar
    stocks of the last published page (best grade first; 2.9.80: all of them, not only A/B)."""
    out = [str(s).upper() for s in held or []]
    try:
        page = json.loads(PAGE_PATH.read_text(encoding="utf-8"))
        ab = list(page.get("items") or [])                                 # 2.9.80: every Radar stock, best grade first
        ab.sort(key=lambda it: -(((it.get("plus") or {}).get("grade") or {}).get("score") or 0))
        out += [str(it.get("symbol") or "").upper() for it in ab]
    except (OSError, ValueError):
        pass
    return [s for s in dict.fromkeys(out) if s][:INSIDER_MAX_STOCKS]


def _due(stamp: Any, minutes: int) -> bool:
    t = parse_datetime(stamp)
    return t is None or (now_ist() - t).total_seconds() >= minutes * 60


def _deal_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        payload = payload.get("data")
    return [r for r in (payload or []) if isinstance(r, dict)]


def _yahoo_closes(tickers: list[str]) -> dict[str, list[tuple[str, float]]]:
    """Daily closes (last ~15 days) for several Yahoo tickers in one call."""
    if yf is None or not tickers:
        return {}
    frame = yf.download(tickers, period="15d", interval="1d", auto_adjust=False, progress=False,
                        threads=False, timeout=YAHOO_TIMEOUT_SEC, group_by="ticker")
    out: dict[str, list[tuple[str, float]]] = {}
    if frame is None or getattr(frame, "empty", True):
        return out
    for t in tickers:
        try:
            sub = frame[t] if (pd is not None and isinstance(frame.columns, pd.MultiIndex)) else frame
            col = sub["Close"].dropna()
            out[t] = [(idx.date().isoformat(), float(v)) for idx, v in col.items()]
        except Exception:
            continue
    return out


def _yahoo_bars(ticker: str, interval: str, period: str) -> list[tuple[str, float, float, float]]:
    """2.9.28: (date, high, low, close) bars from Yahoo for the RSI check (long
    history the NSE daily store does not keep). The last bar is the period in progress."""
    if yf is None or not ticker:
        return []
    frame = yf.download(ticker, period=period, interval=interval, auto_adjust=False, progress=False,
                        threads=False, timeout=YAHOO_TIMEOUT_SEC)
    if frame is None or getattr(frame, "empty", True):
        return []
    if pd is not None and isinstance(frame.columns, pd.MultiIndex):
        frame.columns = frame.columns.get_level_values(0)
    out = []
    for idx, r in frame.iterrows():
        c = safe_num(r.get("Close"))
        if c is None:
            continue
        out.append((idx.date().isoformat(), safe_num(r.get("High")), safe_num(r.get("Low")), c))
    return out


def _yahoo_news(query: str, count: int = 8) -> list[dict[str, Any]]:
    if yf is None or not query:
        return []
    search = getattr(yf, "Search", None)
    if search is not None:
        return pead_plus.normalize_news(getattr(search(query, news_count=count, max_results=1), "news", None) or [])
    return []


NEWS_SOURCE_COUNTS: dict[str, Any] = {}


def _yahoo_ticker_news(ticker: str) -> list[dict[str, Any]]:
    """Yahoo's per-ticker news feed (works for indices and US peers)."""
    if yf is None or not ticker:
        return []
    return pead_plus.normalize_news(getattr(yf.Ticker(ticker), "news", None) or [], limit=10)


def _yahoo_news_multi(queries: Any = (), tickers: Any = (), count: int = 6) -> list[dict[str, Any]]:
    """Merge Yahoo headlines from short keyword searches and per-ticker feeds
    (newest first, deduped). Per-source counts go to NEWS_SOURCE_COUNTS."""
    if isinstance(queries, str):
        queries = (queries,)
    per_source: list[list[dict[str, Any]]] = []
    cutoff = (now_utc() - timedelta(days=7)).strftime("%Y-%m-%d")
    for kind, keys, fn in (("search", queries or (), _yahoo_news), ("ticker", tickers or (), _yahoo_ticker_news)):
        for q in keys:
            try:
                got = [n for n in fn(q) if str(n.get("at") or "")[:10] >= cutoff]   # last 7 days only
                NEWS_SOURCE_COUNTS[f"{kind}:{q}"] = len(got)
                per_source.append(got)
            except Exception as exc:
                NEWS_SOURCE_COUNTS[f"{kind}:{q}"] = f"{type(exc).__name__}: {str(exc)[:80]}"
    return pead_plus.balanced_news(per_source, count)


# 2.9.135: text of the exchange filings of open trades, saved in the repo so the
# morning / evening news checks can read what a filing says (their sandbox cannot
# reach nsearchives / bseindia; GitHub's runner can).
FILING_TEXT_DIR = MASTER_DIR / "filing_text"
FILING_TEXT_MAX_PER_RUN = 12          # PDFs downloaded a run
FILING_TEXT_MAX_CHARS = 20000         # text kept per filing (the start of the document)
FILING_PDF_MAX_BYTES = 15_000_000
FILING_TEXT_KEEP_DAYS = 45
FILING_TEXT_MAX_TRIES = 3


def filing_doc_name(url: str | None) -> str | None:
    """Safe file name for a filing's text, from the attachment's own name."""
    if not url:
        return None
    base = str(url).split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base)[:120]
    if not base or base in {"null", "None"} or "." not in base:
        return None
    return re.sub(r"\.pdf$", "", base, flags=re.I) + ".txt"


def _filing_url_variants(url: str) -> list[str]:
    out = [url]
    for a, b in (("nseindia.in/", "nseindia.com/"), ("nseindia.com/", "nseindia.in/")):
        if a in url:
            out.append(url.replace(a, b))
    return out


def fetch_filing_pdf(url: str) -> bytes:
    """Download a filing PDF (NSE archive host variants tried in turn)."""
    last: Exception | None = None
    for u in _filing_url_variants(url):
        try:
            ref = "https://www.bseindia.com/" if "bseindia" in u else "https://www.nseindia.com/"
            resp = requests.get(u, headers={"User-Agent": EOD_UA, "Accept": "application/pdf,*/*",
                                            "Referer": ref}, timeout=45)
            resp.raise_for_status()
            data = resp.content
            if len(data) > FILING_PDF_MAX_BYTES:
                raise ValueError(f"PDF too large ({len(data)} bytes)")
            if not data.lstrip()[:5].startswith(b"%PDF"):
                raise ValueError("not a PDF")
            return data
        except Exception as exc:
            last = exc
    raise last or ValueError("no URL")


def pdf_to_text(data: bytes) -> str:
    """Text of a PDF: pypdf, else poppler's pdftotext. '' for a scanned PDF (no text layer)."""
    text = ""
    try:
        import io
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        parts = []
        for page in reader.pages[:40]:
            try:
                parts.append(page.extract_text() or "")
            except Exception:
                continue
        text = "\n".join(parts)
    except Exception:
        text = ""
    if len(text.strip()) < 40:
        try:
            import subprocess
            r = subprocess.run(["pdftotext", "-layout", "-l", "40", "-", "-"], input=data,
                               capture_output=True, timeout=60)
            if r.returncode == 0:
                text = r.stdout.decode("utf-8", "replace")
        except Exception:
            pass
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return text if len(text) >= 40 else ""


def refresh_filing_texts(cache: dict[str, Any], held: set[str], fetch=None, now: datetime | None = None) -> dict[str, int]:
    """Save the text of each open trade's (non-routine) filings to
    master/filing_text/<SYMBOL>/<attachment>.txt, record it in
    holdings_watch symbols[SYM].texts {name: {status OK|NO_TEXT|FAILED, file, chars, at, tries}}
    and on the filing row (textFile / textStatus). Symbols no longer held and texts
    older than FILING_TEXT_KEEP_DAYS are removed. A failed download is retried on
    later runs, at most FILING_TEXT_MAX_TRIES times."""
    fetch = fetch or fetch_filing_pdf
    now = now or now_ist()
    stats = {"saved": 0, "noText": 0, "failed": 0, "removed": 0}
    budget = FILING_TEXT_MAX_PER_RUN
    cutoff = (now - timedelta(days=FILING_TEXT_KEEP_DAYS)).isoformat()
    for sym, w in (cache.get("symbols") or {}).items():
        if sym not in held:
            continue
        texts = w.setdefault("texts", {})
        for f in w.get("filings") or []:
            name = filing_doc_name(f.get("url"))
            if not name:
                continue
            rec = texts.get(name) or {}
            if rec.get("status") in ("OK", "NO_TEXT") or int(rec.get("tries") or 0) >= FILING_TEXT_MAX_TRIES:
                pass
            elif budget > 0:
                budget -= 1
                rec = {"tries": int(rec.get("tries") or 0) + 1, "at": now.isoformat(timespec="seconds"),
                       "filedAt": f.get("at"), "kind": f.get("kind"), "url": f.get("url")}
                try:
                    text = pdf_to_text(fetch(f["url"]))
                    if text:
                        path = FILING_TEXT_DIR / sym / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        cut = text[:FILING_TEXT_MAX_CHARS]
                        head = (f"Symbol: {sym}\nFiled: {f.get('at')}\nKind: {f.get('kind')}\n"
                                f"Headline: {f.get('text')}\nSource: {f.get('url')}\n"
                                f"Characters: {len(text)}{' (cut to ' + str(FILING_TEXT_MAX_CHARS) + ')' if len(text) > len(cut) else ''}\n\n")
                        path.write_text(head + cut, encoding="utf-8")
                        rec.update(status="OK", file=str(path.relative_to(MASTER_DIR.parent)), chars=len(text))
                        stats["saved"] += 1
                    else:
                        rec["status"] = "NO_TEXT"          # scanned image, no text layer
                        stats["noText"] += 1
                except Exception as exc:
                    rec.update(status="FAILED", error=f"{type(exc).__name__}: {str(exc)[:80]}")
                    stats["failed"] += 1
                texts[name] = rec
            if rec.get("status"):
                f["textStatus"] = rec["status"]
                if rec.get("file"):
                    f["textFile"] = rec["file"]
        for name in list(texts):
            if str(texts[name].get("filedAt") or texts[name].get("at") or "") < cutoff:
                fp = FILING_TEXT_DIR / sym / name
                if fp.exists():
                    fp.unlink()
                    stats["removed"] += 1
                del texts[name]
    if FILING_TEXT_DIR.exists():
        for d in FILING_TEXT_DIR.iterdir():
            if d.is_dir() and d.name not in held:
                for fp in d.glob("*"):
                    fp.unlink()
                    stats["removed"] += 1
                d.rmdir()
    return stats


def refresh_holdings_watch(store: EventStore, ctx: SourceContext) -> dict[str, Any]:
    """2.9.15: for the owner's open trades only - exchange filings (orders,
    deals, insider / pledge, legal, management), NSE bulk / block / short-
    selling reports, global indices / sector peers / commodities (Yahoo) and
    headlines (Yahoo news search: company, sector macro, market macro).
    Refreshed about every 2 h; a failed source keeps the stored data."""
    try:
        cache = json.loads(HOLDINGS_WATCH_PATH.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    events = _held_events(store)
    if not events:
        return cache
    syms = cache.setdefault("symbols", {})
    today = now_ist().date()
    for sym, e in events.items():
        w = syms.setdefault(sym, {})
        sec = e.get("security") or {}
        if _due(w.get("filingsAt"), HOLDINGS_WATCH_EVERY_MIN):
            start = datetime.combine(today - timedelta(days=HOLDINGS_FILINGS_DAYS), dtime(0, 0))
            end = datetime.combine(today, dtime(23, 59))
            rows = []
            try:
                nse_sym = normalize_symbol(sec.get("nseSymbol"))
                if nse_sym:
                    with NSEAdapter(ctx) as nse:
                        payload, _ = nse.announcements(nse_sym, start, end, e["eventId"])
                    for r in payload or []:
                        if isinstance(r, dict):
                            rows.append({"filedAt": parse_datetime(first(r, "an_dt", "sort_date", "dt")),
                                         "text": f"{r.get('desc') or ''}: {r.get('attchmntText') or ''}",
                                         "url": r.get("attchmntFile")})
                elif sec.get("bseCode"):
                    with BSEAdapter(ctx) as bse:
                        payload, _ = bse.scrip_announcements(str(sec["bseCode"]), start, end, e["eventId"])
                    for r in payload or []:
                        if isinstance(r, dict):
                            att = r.get("ATTACHMENTNAME")
                            rows.append({"filedAt": parse_datetime(first(r, "NEWS_DT", "DT_TM")),
                                         "text": f"{r.get('SUBCATNAME') or ''}: {r.get('HEADLINE') or r.get('NEWSSUB') or ''}",
                                         "url": f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{att}" if att else None})
                w["filings"] = pead_plus.holding_filings(rows)
                w["filingsAt"] = iso_now()
            except Exception as exc:
                print(f"Holdings filings {sym} failed: {type(exc).__name__}: {exc}")
        if _due(w.get("rsiAt"), 12 * 60):                              # 2.9.28 weekly / monthly RSI
            try:
                tick = f"{sym}.NS" if normalize_symbol(sec.get("nseSymbol")) else (f"{sec.get('bseCode')}.BO" if sec.get("bseCode") else None)
                res = {"source": f"Yahoo {tick}"}
                for tf, interval, period in (("weekly", "1wk", "5y"), ("monthly", "1mo", "10y")):
                    bars = _yahoo_bars(tick, interval, period) if tick else []
                    res[tf] = pead_plus.rsi_divergence(bars, tf) if bars else None
                if res.get("weekly") or res.get("monthly"):
                    w["rsi"] = res
                w["rsiAt"] = iso_now()
            except Exception as exc:
                print(f"Holdings RSI {sym} failed: {type(exc).__name__}: {exc}")
        if _due(w.get("newsAt"), HOLDINGS_WATCH_EVERY_MIN):
            try:
                name = re.sub(r"\b(ltd|limited)\.?$", "", str(sec.get("name") or sym), flags=re.I).strip()
                sector = _plus_sector((e.get("derived") or {}).get("plus"))
                w["news"] = _yahoo_news_multi((name,), (f"{sym}.NS",))
                industry = _sec_industry(sec)                                  # 2.9.19
                q = pead_plus.macro_queries_for(sector, industry)
                peers = [t for t, _ in pead_plus.global_peers_for(sector, industry) if "=" not in t][:3]
                w["sectorNews"] = _yahoo_news_multi(q, peers)
                w["newsAt"] = iso_now()
            except Exception as exc:
                print(f"Holdings news {sym} failed: {type(exc).__name__}: {exc}")
    held = set(events)
    if _due(cache.get("dealsAt"), HOLDINGS_WATCH_EVERY_MIN):
        try:
            deals, radar = [], []
            with NSEAdapter(ctx) as nse:
                for opt, kind in (("bulk_deals", "BULK"), ("block_deals", "BLOCK"), ("short_selling", "SHORT")):
                    try:
                        payload, _ = nse.deals(opt, today - timedelta(days=HOLDINGS_DEALS_DAYS), today)
                        rows_ = _deal_rows(payload)
                        deals += pead_plus.parse_deal_rows(rows_, kind, held)
                        if kind != "SHORT":                              # 2.9.64: smart money on every stock
                            radar += pead_plus.parse_deal_rows(rows_, kind, None)
                    except Exception as exc:
                        print(f"Deals {opt} failed: {type(exc).__name__}: {exc}")
            old = [d for d in cache.get("deals") or [] if d.get("symbol") in held
                   and str(d.get("date")) >= (today - timedelta(days=HOLDINGS_DEALS_DAYS)).isoformat()]
            seen, merged = set(), []
            for d in deals + old:
                k = (d["symbol"], d["date"], d["kind"], d.get("client"), d.get("side"), d.get("qty"))
                if k not in seen:
                    seen.add(k)
                    merged.append(d)
            cache["deals"] = merged
            cutoff = (today - timedelta(days=RADAR_DEALS_DAYS)).isoformat()
            seen, keep = set(), []
            for d in radar + (cache.get("radarDeals") or []):
                k = (d["symbol"], d["date"], d["kind"], d.get("client"), d.get("side"), d.get("qty"))
                if k not in seen and str(d.get("date")) >= cutoff:
                    seen.add(k)
                    keep.append(d)
            cache["radarDeals"] = keep
            cache["dealsAt"] = iso_now()
        except Exception as exc:
            print(f"Deals skipped: {type(exc).__name__}: {exc}")
    if _due(cache.get("insiderAt"), INSIDER_EVERY_MIN) or "insiderRead" not in cache:   # 2.9.72 / 2.9.80 insider trades
        try:
            cutoff = (today - timedelta(days=INSIDER_KEEP_DAYS)).isoformat()
            want, failed, rows = set(insider_symbols(held)), 0, []
            with NSEAdapter(ctx) as nse:
                filings = _deal_rows(nse.insider_filings(today - timedelta(days=INSIDER_KEEP_DAYS), today))
            name = lambda f: str(f.get("xmlFileName") or "").rsplit("/", 1)[-1]
            listed = {name(f) for f in filings if name(f)}
            read = set(cache.get("insiderRead") or []) & listed
            todo = [f for f in filings if str(f.get("symbol") or "").upper() in want
                    and name(f) and name(f) not in read]
            for f in todo[:INSIDER_XML_MAX]:
                try:
                    raw = pead_plus.parse_insider_xbrl(_eod_get(str(f["xmlFileName"])), f.get("symbol"))
                    rows += [r for r in pead_plus.parse_insider_rows(raw) if r["date"] >= cutoff]
                    read.add(name(f))
                except Exception:
                    failed += 1
                time.sleep(0.3)
            cache["insiderRead"] = sorted(read)
            asked = todo
            seen, keep = set(), []
            for d in rows + (cache.get("insider") or []):
                k = (d["symbol"], d["date"], d.get("person"), d.get("kind"), d.get("qty"))
                if k not in seen and str(d.get("date")) >= cutoff:
                    seen.add(k)
                    keep.append(d)
            cache["insider"] = keep
            if len(todo) <= INSIDER_XML_MAX:                               # backlog left: read on at the next run
                cache["insiderAt"] = iso_now()
            print(f"Insider trades: {len(filings)} filings listed, {len(asked)} to read for our stocks "
                  f"({failed} failed), {len(rows)} recent trades, {len(keep)} kept")
        except Exception as exc:
            print(f"Insider trades skipped: {type(exc).__name__}: {exc}")
    if _due((cache.get("global") or {}).get("at"), HOLDINGS_WATCH_EVERY_MIN):
        try:
            sectors = {(_plus_sector((e.get("derived") or {}).get("plus")), _sec_industry(e.get("security") or {}))
                       for e in events.values()}
            tickers = [t for t, _, _ in pead_plus.GLOBAL_MARKETS]
            for s_, ind_ in sectors:
                tickers += [t for t, _ in pead_plus.global_peers_for(s_, ind_)]
            tickers = list(dict.fromkeys(tickers))
            closes = _yahoo_closes(tickers)
            rows = {t: pead_plus.summarize_series(c) for t, c in closes.items()}
            rows = {t: r for t, r in rows.items() if r}
            if rows:
                g = cache.setdefault("global", {})
                g.setdefault("rows", {}).update(rows)
                g["at"] = iso_now()
                g["marketNews"] = (_yahoo_news_multi(pead_plus.MARKET_MACRO_QUERY, ("^GSPC", "^NSEI", "^IXIC"), 8)
                                   or g.get("marketNews") or [])
        except Exception as exc:
            print(f"Global markets skipped: {type(exc).__name__}: {exc}")
    cache["symbols"] = {k: v for k, v in syms.items() if k in held}
    try:
        print(f"Filing texts: {refresh_filing_texts(cache, held)}")   # 2.9.135
    except Exception as exc:
        print(f"Filing texts skipped: {type(exc).__name__}: {exc}")
    if NEWS_SOURCE_COUNTS:
        cache["newsSources"] = dict(NEWS_SOURCE_COUNTS)     # what each headline source returned last time
    cache["updatedAt"] = iso_now()
    json_dump_atomic(HOLDINGS_WATCH_PATH, cache)
    return cache


HOLDINGS_NOTES_PATH = MASTER_DIR / "holdings_notes.json"   # 2.9.18: Claude's evening read of the news per open trade
HOLDINGS_NOTES_MAX_AGE_DAYS = 4


def holdings_notes(today: date) -> dict[str, Any]:
    """master/holdings_notes.json, written by the evening check:
    {"market": note, "symbols": {SYM: note}} where note = {date, impact
    POSITIVE|NEGATIVE|MIXED|NEUTRAL, summary, points: [{text, source, url}]}.
    Notes older than HOLDINGS_NOTES_MAX_AGE_DAYS are not shown."""
    try:
        data = json.loads(HOLDINGS_NOTES_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}

    def fresh(n: Any) -> dict[str, Any] | None:
        if not isinstance(n, dict) or not n.get("summary"):
            return None
        d = parse_date(n.get("date"))
        if d is None or (today - d).days > HOLDINGS_NOTES_MAX_AGE_DAYS or d > today:
            return None
        impact = str(n.get("impact") or "NEUTRAL").upper()
        pts = [x for x in (n.get("points") or []) if isinstance(x, dict) and x.get("text")][:8]
        return {"date": d.isoformat(), "impact": impact if impact in ("POSITIVE", "NEGATIVE", "MIXED", "NEUTRAL") else "NEUTRAL",
                "summary": str(n["summary"])[:900], "watch": str(n.get("watch") or "")[:300] or None,
                "points": [{"text": str(x["text"])[:400], "source": x.get("source"),
                            "url": x.get("url") if str(x.get("url") or "").startswith("http") else None} for x in pts]}

    syms = {str(k).upper(): fresh(v) for k, v in (data.get("symbols") or {}).items()}
    return {"market": fresh(data.get("market")), "symbols": {k: v for k, v in syms.items() if v}}


def global_markets_view() -> dict[str, Any]:
    try:
        g = json.loads(HOLDINGS_WATCH_PATH.read_text(encoding="utf-8")).get("global") or {}
    except Exception:
        return {}
    rows = g.get("rows") or {}
    markets = [{"ticker": t, "name": n, "group": grp, **rows[t]} for t, n, grp in pead_plus.GLOBAL_MARKETS if t in rows]
    return {"at": g.get("at"), "markets": markets, "news": g.get("marketNews") or []} if markets else {}


def parse_fii_dii(payload: Any) -> dict[str, Any] | None:
    """[{category: 'FII/FPI *', date: '09-Oct-2026', buyValue, sellValue, netValue}, {category: 'DII *', ...}]"""
    rows = payload if isinstance(payload, list) else (payload.get("data") if isinstance(payload, dict) else None)
    if not isinstance(rows, list):
        return None
    out: dict[str, Any] = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        cat = str(r.get("category") or "").upper()
        net = safe_num(r.get("netValue"))
        d = parse_date(r.get("date"))
        if net is None or d is None:
            continue
        if cat.startswith("FII") or "FPI" in cat:
            out["fiiNetCr"], out["date"] = round2(net), d.isoformat()
        elif cat.startswith("DII"):
            out["diiNetCr"], out["date"] = round2(net), d.isoformat()
    return out if "date" in out else None


def refresh_market_internals(ctx: SourceContext) -> dict[str, Any]:
    """NIFTY 500 advances/declines and FII/DII flows, kept as a 30-day history
    in master/market_internals.json. Failures keep the old file."""
    try:
        cache = json.loads(MARKET_INTERNALS_PATH.read_text(encoding="utf-8"))
    except Exception:
        cache = {}
    flows = {r["date"]: r for r in cache.get("flows") or [] if isinstance(r, dict) and r.get("date")}
    try:
        with NSEAdapter(ctx) as nse:
            try:
                ad, _ = nse.market_breadth("NIFTY 500")
                adv, dec = safe_num((ad or {}).get("advances")), safe_num((ad or {}).get("declines"))
                if adv is not None and dec is not None:
                    cache["advanceDecline"] = {"advances": int(adv), "declines": int(dec),
                                               "unchanged": int(safe_num((ad or {}).get("unchanged")) or 0), "at": iso_now()}
            except Exception as exc:
                print(f"Breadth fetch failed: {type(exc).__name__}: {exc}")
            try:
                fd, _ = nse.fii_dii()
                row = parse_fii_dii(fd)
                if row:
                    flows[row["date"]] = {**flows.get(row["date"], {}), **row}
            except Exception as exc:
                print(f"FII/DII fetch failed: {type(exc).__name__}: {exc}")
    except Exception as exc:
        print(f"Market internals skipped: {type(exc).__name__}: {exc}")
    cache["flows"] = [flows[k] for k in sorted(flows)][-30:]
    json_dump_atomic(MARKET_INTERNALS_PATH, cache)
    return cache


def load_index_cache() -> dict[str, Any]:
    try:
        return json.loads(INDEX_CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


pead_plus.INDEX_LOADER = load_index_cache     # 2.9.150: RS line / RS days in extended_features


def refresh_index_cache(ctx: SourceContext) -> dict[str, Any]:
    """Nifty 500 daily closes for market regime and relative strength.
    Fetched at most once per day; a failed fetch keeps the old cache."""
    cache = load_index_cache()
    last = (cache.get("dates") or [None])[-1]
    recent = bool(last) and (now_ist().date() - date.fromisoformat(last)).days <= 4
    after_close = is_trading_day(now_ist().date()) and (now_ist().hour, now_ist().minute) >= (15, 45)
    todays_close_missing = after_close and last and last < now_ist().date().isoformat()
    tried = parse_datetime(cache.get("attemptedAt"))
    if (cache.get("fetchedOn") == now_ist().date().isoformat() and cache.get("closes") and recent
            and not (todays_close_missing and (tried is None or (now_ist() - tried).total_seconds() > 2 * 3600))):
        return fill_index_from_archive(cache)          # 2.9.101
    cache["attemptedAt"] = iso_now()
    try:
        end = now_ist().date()
        # 2.5.4: NSE returns at most ~70 sessions per request, so a 330-day
        # request silently stopped in February. Fetch 80-day windows.
        found: dict[str, float] = {}
        with NSEAdapter(ctx) as nse:
            w_end = end
            while w_end > end - timedelta(days=330):
                w_start = max(w_end - timedelta(days=80), end - timedelta(days=330))
                rows, _ = nse.index_history("NIFTY 500", w_start, w_end)
                for r in rows or []:
                    d = parse_date(first(r, "EOD_TIMESTAMP", "HistoricalDate", "date"))
                    c = safe_num(first(r, "EOD_CLOSE_INDEX_VAL", "CLOSE", "close"))
                    if d and c:
                        found[d.isoformat()] = c
                w_end = w_start - timedelta(days=1)
        points = sorted(found.items())
        if points and (end - date.fromisoformat(points[-1][0])).days > 6:
            raise RuntimeError(f"index history ends {points[-1][0]}, not recent")
        if len(points) >= 55:
            cache = {"index": "NIFTY 500", "fetchedOn": end.isoformat(), "attemptedAt": iso_now(),
                     "dates": [p[0] for p in points], "closes": [p[1] for p in points]}
            json_dump_atomic(INDEX_CACHE_PATH, cache)
    except Exception as exc:
        print(f"Index history fetch failed (cache kept): {type(exc).__name__}: {exc}")
    return fill_index_from_archive(cache)


# 2.9.101 (4 Dec: NSE's website answered 403 to every scan from 3 Dec 16:50, so the NIFTY 500 history stopped at
# 2 Dec): the archive server that serves the bhavcopy also publishes every index's close each evening.
INDEX_ARCHIVE_URL = "https://nsearchives.nseindia.com/content/indices/ind_close_all_{d:%d%m%Y}.csv"
INDEX_ARCHIVE_FROM = (17, 30)          # the day's file is out in the evening; earlier days any time


def parse_index_close(text: str, name: str = "NIFTY 500") -> float | None:
    """The closing value of `name` from an ind_close_all CSV (headers matched loosely)."""
    import csv
    import io
    try:
        for row in csv.DictReader(io.StringIO(text)):
            keys = {str(k).strip().lower(): v for k, v in row.items() if k}
            if str(keys.get("index name") or "").strip().lower() == name.lower():
                c = safe_num(str(keys.get("closing index value") or "").replace(",", "").strip())
                return c if c and c > 0 else None
    except Exception:
        return None
    return None


def fill_index_from_archive(cache: dict[str, Any], now: datetime | None = None, max_days: int = 6) -> dict[str, Any]:
    """Adds missing recent sessions to the NIFTY 500 cache from the archive files (when the website API fails
    or lags). Only sessions after the cache's last date; today only after INDEX_ARCHIVE_FROM."""
    now = now or now_ist()
    dates, closes = list(cache.get("dates") or []), list(cache.get("closes") or [])
    if len(dates) < 55 or len(dates) != len(closes):
        return cache
    last = date.fromisoformat(dates[-1])
    want, d = [], now.date()
    while d > last and len(want) < max_days:
        if is_trading_day(d) and (d < now.date() or (now.hour, now.minute) >= INDEX_ARCHIVE_FROM):
            want.append(d)
        d -= timedelta(days=1)
    added = {}
    for d in sorted(want):
        try:
            c = parse_index_close(_eod_get(INDEX_ARCHIVE_URL.format(d=d)), cache.get("index") or "NIFTY 500")
        except Exception:
            c = None
        if c is None:
            break                                  # keep the history gap-free: stop at the first missing day
        added[d.isoformat()] = c
    if not added:
        return cache
    cache = {**cache, "dates": dates + list(added), "closes": closes + list(added.values()),
             "archiveFilled": sorted(set(cache.get("archiveFilled") or []) | set(added))[-30:]}
    json_dump_atomic(INDEX_CACHE_PATH, cache)
    print(f"NIFTY 500 closes added from the NSE archive: {', '.join(f'{k} {v:,.2f}' for k, v in added.items())}")
    return cache


SECTOR_INDEX_PATH = MASTER_DIR / "index_sectors.json"   # 2.9.23: sector index closes for RS vs sector index
SECTOR_INDEX_MAX = 20
STRIP_INDICES = ("NIFTY 50", "NIFTY MIDCAP 150", "NIFTY SMALLCAP 250")   # 2.9.142: market strip only, no rule reads them


def load_sector_indices() -> dict[str, Any]:
    try:
        return json.loads(SECTOR_INDEX_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def sector_index_names(store: EventStore) -> list[str]:
    names: dict[str, int] = {}
    for e in store.all():
        if not dashboard_activity(e):
            continue
        sec = e.get("security") or {}
        plus = (e.get("derived") or {}).get("plus") or {}
        n = pead_plus.sector_index_for(sec, plus.get("sectorKey") or sector_key(sec))
        names[n] = names.get(n, 0) + 1
    # 2.9.142 (owner, 13 Dec): the market strip's broad indices are always fetched, ahead of the sector ones
    return list(STRIP_INDICES) + [n for n, _ in sorted(names.items(), key=lambda kv: -kv[1])
                                  if n != "NIFTY 500" and n not in STRIP_INDICES][:SECTOR_INDEX_MAX]


def fill_sector_indices_from_archive(cache: dict[str, Any], now: datetime | None = None, max_days: int = 6) -> int:
    """2.9.181: adds missing recent sessions to each held sector / strip index series from the NSE archive file
    (ind_close_all: every index's close, one file a day), as fill_index_from_archive does for NIFTY 500.
    Only sessions after a series' last date; today only after INDEX_ARCHIVE_FROM; a series stops at its first
    missing day (gap-free); an index the file does not name is left alone. Each day's file is read once.
    Leaves fetchedOn / attemptedAt alone so the website refresh keeps its own clock. Returns closes added."""
    now = now or now_ist()
    files: dict[date, str | None] = {}
    added = 0
    for name, s_ in (cache.get("series") or {}).items():
        dates, closes = list(s_.get("dates") or []), list(s_.get("closes") or [])
        if len(dates) < 10 or len(dates) != len(closes):
            continue
        last = date.fromisoformat(dates[-1])
        want, d = [], now.date()
        while d > last and len(want) < max_days:
            if is_trading_day(d) and (d < now.date() or (now.hour, now.minute) >= INDEX_ARCHIVE_FROM):
                want.append(d)
            d -= timedelta(days=1)
        new: dict[str, float] = {}
        for d in sorted(want):
            if d not in files:
                try:
                    files[d] = _eod_get(INDEX_ARCHIVE_URL.format(d=d))
                except Exception:
                    files[d] = None
            c = parse_index_close(files[d], name) if files[d] else None
            if c is None:
                break
            new[d.isoformat()] = c
        if new:
            s_["dates"], s_["closes"] = dates + list(new), closes + list(new.values())
            s_["archiveFilled"] = sorted(set(s_.get("archiveFilled") or []) | set(new))[-30:]
            added += len(new)
    if added:
        print(f"Sector index closes added from the NSE archive: {added}", flush=True)
    return added


def refresh_sector_indices(store: EventStore, ctx: SourceContext) -> dict[str, Any]:
    """Last ~60 days of closes for each sector index the tracked stocks use,
    refreshed once a day (and after 15:45 IST until the day's close is in).
    A failed index keeps its old series; names NSE rejects are remembered for
    a day (cache['failed'])."""
    cache = load_sector_indices()
    series = cache.setdefault("series", {})
    failed = cache.setdefault("failed", {})
    today = now_ist().date()
    after_close = is_trading_day(today) and (now_ist().hour, now_ist().minute) >= (15, 45)
    todo = []
    for name in sector_index_names(store):
        s_ = series.get(name) or {}
        last = (s_.get("dates") or [None])[-1]
        # 2.9.24: skip for the day only a name NSE rejected (it never had a
        # series); an index we already hold was marked by an outage: retry it.
        if failed.get(name) == today.isoformat() and not s_.get("dates"):
            continue
        fresh = s_.get("fetchedOn") == today.isoformat() and not (after_close and last and last < today.isoformat()
                                                                      and _due(s_.get("attemptedAt"), 120))
        if not fresh:
            todo.append(name)
    if not todo:
        # 2.9.181: the website may have answered without today's close; the archive file can still have it
        try:
            if fill_sector_indices_from_archive(cache):
                json_dump_atomic(SECTOR_INDEX_PATH, cache)
        except Exception as exc:
            print(f"Sector index archive fill skipped: {type(exc).__name__}: {exc}")
        return cache
    try:
        with NSEAdapter(ctx) as nse:
            for name in todo:
                s_ = series.setdefault(name, {})
                prev_attempt = s_.get("attemptedAt")
                s_["attemptedAt"] = iso_now()
                try:
                    rows, _ = nse.index_history(name, today - timedelta(days=60), today)
                    found = {}
                    for r in rows or []:
                        d = parse_date(first(r, "EOD_TIMESTAMP", "HistoricalDate", "date"))
                        c = safe_num(first(r, "EOD_CLOSE_INDEX_VAL", "CLOSE", "close"))
                        if d and c:
                            found[d.isoformat()] = c
                    if len(found) < 10:
                        raise RuntimeError(f"only {len(found)} sessions")
                    old = dict(zip(s_.get("dates") or [], s_.get("closes") or []))
                    old.update(found)
                    pts = sorted(old.items())[-90:]
                    s_.update({"dates": [p_[0] for p_ in pts], "closes": [p_[1] for p_ in pts], "fetchedOn": today.isoformat()})
                    failed.pop(name, None)
                except SourceSkipped as exc:            # 2.9.24: outage, not a rejection
                    # 2.9.29: a skipped call is not an attempt (keeps the 2 h retry clock unstarted)
                    if prev_attempt:
                        s_["attemptedAt"] = prev_attempt
                    else:
                        s_.pop("attemptedAt", None)
                    print(f"Sector indices deferred (NSE switched off): {exc}")
                    break
                except Exception as exc:
                    failed[name] = today.isoformat()
                    print(f"Sector index {name} failed: {type(exc).__name__}: {exc}")
    except Exception as exc:
        print(f"Sector indices skipped: {type(exc).__name__}: {exc}")
    try:                                              # 2.9.181: website down or behind -> archive closes
        fill_sector_indices_from_archive(cache)
    except Exception as exc:
        print(f"Sector index archive fill skipped: {type(exc).__name__}: {exc}")
    json_dump_atomic(SECTOR_INDEX_PATH, cache)
    return cache


def enrich_valuation(event: dict[str, Any], store: EventStore, master: SymbolMaster, ctx: SourceContext) -> None:
    # Avoid hammering Yahoo every hour if a recent success exists.
    fetch = (event.get("fetch") or {}).get("YAHOO_FUNDAMENTALS") or {}
    last_success = parse_datetime(fetch.get("lastSuccess"))
    if last_success and (now_ist() - last_success).total_seconds() < 12 * 3600:
        return
    data, ticker, err = YahooAdapter(ctx).fundamentals(event)
    if not data:
        if err:
            store.record_fetch(event, "YAHOO_FUNDAMENTALS", ok=False, error=err)
        return
    for field in ("market_cap_cr", "trailing_pe", "forward_pe", "peg", "roe_pct", "fcf_yield_pct", "last_price"):
        if data.get(field) is not None:
            store.merge_field(event, field, data[field], source="YAHOO_FUNDAMENTALS")
    sec = event.setdefault("security", {})
    if ticker:
        sec["yahooTicker"] = ticker
    for field in ("name", "sector", "industry"):
        if data.get(field) and not sec.get(field):
            sec[field] = data[field]
    master.merge(sec)
    store.record_fetch(event, "YAHOO_FUNDAMENTALS", ok=True)


def fetch_cooling_down(event: dict[str, Any], source: str, hours: float) -> bool:
    """True when the last attempt for `source` failed less than `hours` ago."""
    meta = (event.get("fetch") or {}).get(source) or {}
    last = parse_datetime(meta.get("lastAttempt"))
    return bool(meta.get("status") == "FAILED" and last and (now_ist() - last).total_seconds() < hours * 3600)


NSE_LISTING_REFRESH_HOURS = float(os.getenv("NSE_LISTING_REFRESH_HOURS", "3"))
# 2.9.40: companies past their scheduled date whose own NSE listing is read per run.
OVERDUE_CHECK_MAX = int(os.getenv("OVERDUE_CHECK_MAX", "80"))
OVERDUE_CHECK_DAYS = int(os.getenv("OVERDUE_CHECK_DAYS", "45"))
LATE_DECLARED_PRIORITY_DAYS = 3


def nse_result_listing(event: dict[str, Any], store: EventStore, ctx: SourceContext, *, force: bool = False) -> list[dict[str, Any]]:
    """This company's NSE result filings (period, basis, XBRL link, time),
    cached on the event as nseResultListing (engine 2.5.4). Refreshed every
    NSE_LISTING_REFRESH_HOURS until the event quarter's own filing appears."""
    sec = event.get("security") or {}
    symbol = normalize_symbol(sec.get("nseSymbol"))
    cache = event.get("nseResultListing") or {}
    rows = cache.get("rows") or []
    if not symbol:
        return rows
    period_end = (event.get("period") or {}).get("end")
    has_current = any(r.get("periodEnd") == period_end and r.get("xbrlUrl") for r in rows)
    fetched = parse_datetime(cache.get("fetchedAt"))
    max_age = 24 if has_current else NSE_LISTING_REFRESH_HOURS
    if cache.get("v") != 2:
        fetched = None          # 2.6.1: listings cached before Integrated Filing support
    if not force and fetched and (now_ist() - fetched).total_seconds() < max_age * 3600:
        return rows
    if fetch_cooling_down(event, "NSE_RESULT_LISTING", 1) or not _extra_budget_ok(1):
        return rows
    try:
        candidates_raw: list[tuple[dict[str, Any], str | None]] = []
        raw_ref = None
        with NSEAdapter(ctx) as nse:
            try:
                payload, raw_ref = nse.integrated_filings(symbol, event_id=event["eventId"])
                candidates_raw += [(normalize_nse_integrated(i), raw_ref) for i in payload or [] if isinstance(i, dict)]
                store.record_fetch(event, "NSE_INTEGRATED_FILING", ok=True, raw_ref=raw_ref)
            except Exception as exc:
                store.record_fetch(event, "NSE_INTEGRATED_FILING", ok=False, error=f"{type(exc).__name__}: {exc}")
            if not any(c for c, _ in candidates_raw):
                # Pre-2025 quarters and a fallback if the integrated index fails.
                payload, raw_ref = nse.financial_results(None, None, symbol=symbol, event_id=event["eventId"])
                candidates_raw += [(normalize_nse_filing(i), raw_ref) for i in payload or [] if isinstance(i, dict)]
        out = []
        for c, raw_ref in candidates_raw:
            if not c or normalize_symbol(c["security"].get("symbol")) != symbol or not c.get("periodEnd"):
                continue
            ts = c.get("filingTimestamp")
            out.append({"periodEnd": c["periodEnd"].isoformat(), "fromDate": c["fromDate"].isoformat() if c.get("fromDate") else None,
                        "basis": c.get("basis"), "cumulative": c.get("cumulative"), "xbrlUrl": c.get("xbrlUrl"),
                        "filedAt": ts.isoformat() if ts else None})
            if c["periodEnd"].isoformat() == period_end:
                record_filing(event, c, raw_ref)
                # NSE-only companies were never declared (the market-wide NSE
                # listing is broken); the company's own listing declares them.
                if (ts and ts.date() >= c["periodEnd"] and c.get("cumulative") is not True
                        and boolish(store.value(event, "results_released")) is not True):
                    src = c.get("source") or "NSE_FINANCIAL_RESULTS"
                    store.merge_field(event, "results_released", True, source=src, raw_ref=raw_ref)
                    store.merge_field(event, "filing_timestamp", ts.isoformat(), source=src, raw_ref=raw_ref)
                    store.merge_field(event, "result_date", ts.date().isoformat(), source=src, raw_ref=raw_ref)
        out.sort(key=lambda r: (r["periodEnd"], str(r.get("filedAt") or "")), reverse=True)
        if not out and not rows:                                     # 2.9.112: count the empty answers
            event["emptyListingRereads"] = int(event.get("emptyListingRereads") or 0) + 1
        event["nseResultListing"] = {"fetchedAt": iso_now(), "v": 2, "rows": out[:24]}
        store.record_fetch(event, "NSE_RESULT_LISTING", ok=True, raw_ref=raw_ref)
        return out[:24]
    except Exception as exc:
        store.record_fetch(event, "NSE_RESULT_LISTING", ok=False, error=f"{type(exc).__name__}: {exc}")
        return rows


def _overdue_listing_due(event: dict[str, Any], today: date) -> bool:
    """Not declared, the scheduled date has come, NSE listed, listing not read
    in the last NSE_LISTING_REFRESH_HOURS."""
    if boolish(meta_value(event, "results_released")) is True:
        return False
    if not (event.get("security") or {}).get("nseSymbol"):
        return False
    rd = parse_date(meta_value(event, "result_date"))
    if rd is None or not 0 <= (today - rd).days <= OVERDUE_CHECK_DAYS:
        return False
    cache = event.get("nseResultListing") or {}
    fetched = parse_datetime(cache.get("fetchedAt"))
    return (cache.get("v") != 2 or fetched is None
            or (now_ist() - fetched).total_seconds() >= NSE_LISTING_REFRESH_HOURS * 3600)


def check_overdue_filings(events: list[dict[str, Any]], store: "EventStore", ctx: SourceContext,
                          today: date | None = None) -> dict[str, int]:
    """2.9.40: a date on the calendar proves nothing, and BSE rows that do not
    name the period ("Outcome of Board Meeting") rightly do not declare. So when
    the date has come, ask the company's own NSE listing, which carries the
    period. HDFCBANK waited 18 days because the listing was only read on events
    already declared. Runs before selection with a small budget of its own, so
    declared rows keep EXTRA_CALL_BUDGET. Largest companies first among those not
    read since their date; never declares without a filing for this period."""
    today = today or now_ist().date()
    due = [e for e in events if _overdue_listing_due(e, today)]

    def order(e: dict[str, Any]) -> tuple:
        rd = parse_date(meta_value(e, "result_date"))
        fetched = parse_datetime((e.get("nseResultListing") or {}).get("fetchedAt"))
        unread_since_date = fetched is None or fetched.date() <= rd
        mcap = safe_num(meta_value(e, "market_cap_cr")) or 0.0
        return (not unread_since_date, -mcap, str(e.get("eventId") or ""))

    due.sort(key=order)
    stats = {"overdue": len(due), "checked": 0, "declared": 0}
    used_before = _EXTRA_CALLS_USED["n"]
    try:
        for event in due[:OVERDUE_CHECK_MAX]:
            if RUN_GUARD.elapsed() >= min(RUN_BUDGET_SEC, OVERDUE_CUTOFF_SEC) or "NSE" in RUN_GUARD.down:
                break
            stats["checked"] += 1
            nse_result_listing(event, store, ctx)
            if boolish(store.value(event, "results_released")) is True:
                event["lateDeclaredAt"] = iso_now()
                store.set_state(event, "RESULT_FILED", "official exchange result filing found in the company's NSE listing")
                stats["declared"] += 1
            store.save(event)
    finally:
        _EXTRA_CALLS_USED["n"] = used_before
    return stats


def listing_rows(rows: list[dict[str, Any]], period_end: date, basis: str | None = None) -> list[dict[str, Any]]:
    """All quarterly XBRL rows of a period in listing_row's preference order
    (consolidated, then latest filed first). 2.9.47."""
    want = period_end.isoformat()
    opts = [r for r in rows if r.get("periodEnd") == want and r.get("xbrlUrl") and r.get("cumulative") is not True
            and (not r.get("fromDate") or 80 <= (period_end - date.fromisoformat(r["fromDate"])).days <= 100)]
    if basis in {"CONSOLIDATED", "STANDALONE"}:
        opts = [r for r in opts if r.get("basis") == basis]
    return sorted(opts, key=lambda r: (r.get("basis") == "CONSOLIDATED", str(r.get("filedAt") or "")), reverse=True)


def listing_row(rows: list[dict[str, Any]], period_end: date, basis: str | None = None) -> dict[str, Any] | None:
    """Quarterly (non-cumulative) XBRL row for a period; same basis when given."""
    want = period_end.isoformat()
    opts = [r for r in rows if r.get("periodEnd") == want and r.get("xbrlUrl") and r.get("cumulative") is not True
            and (not r.get("fromDate") or 80 <= (period_end - date.fromisoformat(r["fromDate"])).days <= 100)]
    if basis in {"CONSOLIDATED", "STANDALONE"}:
        opts = [r for r in opts if r.get("basis") == basis]
    if not opts:
        return None
    return max(opts, key=lambda r: (r.get("basis") == "CONSOLIDATED", str(r.get("filedAt") or "")))


def enrich_previous_quarter(event: dict[str, Any], store: EventStore, ctx: SourceContext) -> None:
    """Exact filing time of the previous quarter's result (for Q1->Q2 buckets),
    from NSE's per-symbol filing list or BSE's per-scrip announcements."""
    if store.value(event, "prev_quarter_result_ts") or fetch_cooling_down(event, "PREV_QUARTER", 24):
        return
    meta = (event.get("fetch") or {}).get("PREV_QUARTER") or {}
    last_ok = parse_datetime(meta.get("lastSuccess"))
    if last_ok and (now_ist() - last_ok).total_seconds() < 24 * 3600:
        return
    period_end = parse_date((event.get("period") or {}).get("end"))
    if period_end is None:
        return
    prev_end = _shift_quarters(period_end, -1)
    if not _extra_budget_ok(1):
        return
    start = datetime.combine(prev_end + timedelta(days=1), dtime(0, 0))
    end = datetime.combine(min(now_ist().date(), prev_end + timedelta(days=80)), dtime(23, 59))
    sec = event.get("security") or {}
    symbol = normalize_symbol(sec.get("nseSymbol"))
    bse_code = str(sec.get("bseCode") or "").strip()
    found: list[tuple[datetime, str, str | None]] = []
    errors = []
    if symbol:
        for r in nse_result_listing(event, store, ctx):
            ts = parse_datetime(r.get("filedAt"))
            if r.get("periodEnd") == prev_end.isoformat() and ts:
                found.append((ts, "NSE_INTEGRATED_FILING", (event.get("fetch") or {}).get("NSE_RESULT_LISTING", {}).get("rawRef")))
        if not found and fetch_cooling_down(event, "NSE_RESULT_LISTING", 1):
            errors.append("NSE: result listing unavailable")
    if not found and bse_code:
        try:
            with BSEAdapter(ctx) as bse:
                rows, raw_ref = bse.scrip_results(bse_code, start, end, event["eventId"])
            for item in rows or []:
                c = normalize_bse_announcement(item) if isinstance(item, dict) else None
                if c and c.get("periodEnd") == prev_end and c.get("periodSource") == "FILING_TEXT" and c.get("filingTimestamp"):
                    found.append((c["filingTimestamp"], "BSE_RESULT_ANNOUNCEMENT", raw_ref))
        except Exception as exc:
            errors.append(f"BSE: {type(exc).__name__}: {exc}")
    if found:
        ts, source, raw_ref = min(found, key=lambda f: f[0])
        store.merge_field(event, "prev_quarter_result_ts", ts.isoformat(), source=source, raw_ref=raw_ref,
                          note=f"previous quarter {prev_end.isoformat()}")
    store.record_fetch(event, "PREV_QUARTER", ok=bool(found) or not errors,
                       error="; ".join(errors) or (None if found else "no previous-quarter filing found"))


def enrich_concall(event: dict[str, Any], store: EventStore, ctx: SourceContext) -> None:
    """Concall notice / transcript / audio around the result (engine 2.5).
    Checked every 6 hours while a call may be pending, otherwise daily."""
    if boolish(store.value(event, "results_released")) is not True:
        return
    result_date = parse_date(store.value(event, "result_date"))
    today = now_ist().date()
    if result_date is None or (today - result_date).days > 30:
        return
    current = event.get("concall") or {}
    if current.get("status") == "DONE" and current.get("transcriptUrl"):
        return
    meta = (event.get("fetch") or {}).get("CONCALL") or {}
    last = parse_datetime(meta.get("lastAttempt"))
    # Re-check every 6 h until a transcript/recording proves the call happened
    # (2.5.3: an inferred "held" from an undated notice is re-checked too).
    proven = current.get("transcriptUrl") or current.get("audioUrl")
    gap = 24 if proven else 6
    if last and (now_ist() - last).total_seconds() < gap * 3600:
        return
    sec = event.get("security") or {}
    symbol = normalize_symbol(sec.get("nseSymbol"))
    bse_code = str(sec.get("bseCode") or "").strip()
    if not (symbol or bse_code) or not _extra_budget_ok(1):
        return
    start = datetime.combine(result_date - timedelta(days=20), dtime(0, 0))
    end = datetime.combine(today, dtime(23, 59))
    filings, errors, raw_ref = [], [], None
    try:
        if symbol:
            with NSEAdapter(ctx) as nse:
                rows, raw_ref = nse.announcements(symbol, start, end, event["eventId"])
            for r in rows or []:
                if isinstance(r, dict):
                    filings.append({"filedAt": parse_datetime(first(r, "an_dt", "sort_date", "dt")),
                                    "text": f"{r.get('desc') or ''} {r.get('attchmntText') or ''}",
                                    "url": r.get("attchmntFile")})
        else:
            with BSEAdapter(ctx) as bse:
                rows, raw_ref = bse.scrip_announcements(bse_code, start, end, event["eventId"])
            for r in rows or []:
                if isinstance(r, dict):
                    att = r.get("ATTACHMENTNAME")
                    filings.append({"filedAt": parse_datetime(first(r, "NEWS_DT", "DT_TM")),
                                    "text": f"{r.get('SUBCATNAME') or ''} {r.get('HEADLINE') or ''} {r.get('NEWSSUB') or ''}",
                                    "url": f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{att}" if att else None})
    except Exception as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    if errors:
        store.record_fetch(event, "CONCALL", ok=False, error="; ".join(errors))
        return
    status = pead_plus.concall_status([f for f in filings if f["filedAt"]], result_date, today)
    status["source"] = "NSE_ANNOUNCEMENTS" if symbol else "BSE_ANNOUNCEMENTS"
    event["concall"] = status
    store.record_fetch(event, "CONCALL", ok=True, raw_ref=raw_ref)


def previous_quarter_event(store: EventStore, event: dict[str, Any]) -> dict[str, Any] | None:
    period_end = parse_date((event.get("period") or {}).get("end"))
    if period_end is None:
        return None
    prev_end = _shift_quarters(period_end, -1)
    sec = event.get("security") or {}
    keys = []
    if sec.get("isin"):
        keys.append(security_key_from_values(sec.get("isin"), None, None, None))
    if sec.get("nseSymbol"):
        keys.append(security_key_from_values(None, sec.get("nseSymbol"), None, None))
    if sec.get("bseCode"):
        keys.append(security_key_from_values(None, None, sec.get("bseCode"), None))
    if sec.get("symbol"):
        keys.append(security_key_from_values(None, None, None, sec.get("symbol")))
    for key in keys:
        prev = store.load(event_id_for(key, prev_end))
        if prev:
            return prev
    return None


def previous_quarter_window_start(store: EventStore, event: dict[str, Any]) -> date | None:
    """First session of the previous quarter's reaction window when that result
    was filed during market hours (2.9.4: GMBREW's Q1, filed 09 Jul 12:04, was
    replayed from 09 Jul's close instead of 08 Jul's)."""
    prev = previous_quarter_event(store, event)
    if prev and boolish(store.value(prev, "results_released")) is True:
        ws = parse_date(store.value(prev, "reaction_window_start"))
        if ws:
            return ws
        ts = parse_datetime(store.value(prev, "filing_timestamp"))
    else:
        ts = parse_datetime(store.value(event, "prev_quarter_result_ts"))
    if ts:
        session, timing = reaction_session(ts, None)
        ws = reaction_window_start(ts, timing, session) if session else None
        return ws if ws and ws != session else None
    return None


def previous_quarter_reaction(store: EventStore, event: dict[str, Any]) -> date | None:
    prev = previous_quarter_event(store, event)
    if prev and boolish(store.value(prev, "results_released")) is True:
        d = parse_date(store.value(prev, "reaction_session")) or parse_date(store.value(prev, "result_date"))
        if d:
            return d
    ts = parse_datetime(store.value(event, "prev_quarter_result_ts"))
    if ts:
        session, _ = reaction_session(ts, None)
        return session
    return None


# 2.9.57 (17-23 Nov 2026): the repository grew to 7.8 GB. Every run fetched
# ~46 full one-year price histories again and kept every copy (raw/nse_price +
# raw/bse_price: 23,971 files, 1.46 GB in the tree, ~5 MB a run on disk), though
# the daily end-of-day files (2.9.51) already keep every stored history current.
EOD_REFETCH_DAYS = float(os.getenv("EOD_REFETCH_DAYS", "7"))   # a full history at least this often
FRESH_RESULT_DAYS = 3        # results this recent keep the hourly refresh (reaction day, early drift)


def eod_keeps_current(event: dict[str, Any], *, released: bool, result_date: date | None, age_hours: float) -> bool:
    """True when the daily files already carry this stock's history to the
    newest stored session, its full history is under EOD_REFETCH_DAYS old and its
    result is not in the first FRESH_RESULT_DAYS: no new full download is needed."""
    if age_hours >= EOD_REFETCH_DAYS * 24:
        return False
    if released and result_date is not None and 0 <= (now_ist().date() - result_date).days <= FRESH_RESULT_DAYS:
        return False
    if close_only_range(event):
        return False
    days = load_eod()
    if not days:
        return False
    last = str(((event.get("plus") or {}).get("price") or {}).get("last_session") or "")[:10]
    return bool(last) and last >= days[-1]["date"].isoformat()


def prune_price_raw(store: EventStore, raw_root: Path = RAW_DIR) -> dict[str, int]:
    """Delete superseded saved price histories. Kept: every file a stored value
    points at (rawRef: the trace from a figure back to its source) and, per
    stock folder and source, the history with the latest session (the one
    rebuild_plus_from_raw uses). Each history covers ~420 days, so an older copy
    adds nothing."""
    refs: set[str] = set()
    for e in store.all():
        for fv in (e.get("fields") or {}).values():
            if isinstance(fv, dict):
                if fv.get("rawRef"):
                    refs.add(str(fv["rawRef"]))
                for h in fv.get("history") or []:
                    if isinstance(h, dict) and h.get("rawRef"):
                        refs.add(str(h["rawRef"]))
        for v in (e.get("fetch") or {}).values():
            if isinstance(v, dict) and v.get("rawRef"):
                refs.add(str(v["rawRef"]))
    out = {"deleted": 0, "kept": 0, "bytes": 0}
    for base, kind in ((raw_root / "nse_price", "NSE"), (raw_root / "bse_price", "BSE")):
        if not base.exists():
            continue
        for folder in base.iterdir():
            files = sorted(folder.glob("*.json")) if folder.is_dir() else []
            loose = [f for f in files
                     if (str(f.relative_to(raw_root.parent)) if raw_root.parent in f.parents else str(f)) not in refs]
            if len(loose) <= 1:                    # nothing that could be superseded: no need to read the files
                out["kept"] += len(files)
                continue
            best, best_key = None, None
            for f in files:
                try:
                    payload = json.loads(f.read_text(encoding="utf-8"))
                    fr = nse_history_to_frame(payload) if kind == "NSE" else bse_history_to_frame(payload)
                except Exception:
                    continue
                if fr is None or fr.empty:
                    continue
                key = (fr["Date"].iloc[-1], len(fr), f.name)
                if best_key is None or key > best_key:
                    best, best_key = f, key
            for f in files:
                rel = str(f.relative_to(raw_root.parent)) if raw_root.parent in f.parents else str(f)
                if f == best or rel in refs or best is None:
                    out["kept"] += 1
                    continue
                out["bytes"] += f.stat().st_size
                f.unlink()
                out["deleted"] += 1
    return out


def enrich_price(event: dict[str, Any], store: EventStore, ctx: SourceContext) -> None:
    # Entry/reaction tracking needs fresher prices than valuation/fundamental
    # enrichment. Recently released results are refreshed at most once per hour;
    # upcoming events remain on the lighter 4-hour cadence.
    sec = event.get("security", {})
    filing_ts = parse_datetime(store.value(event, "filing_timestamp"))
    result_date = parse_date(store.value(event, "result_date"))
    released = boolish(store.value(event, "results_released")) is True

    pf = (event.get("fetch") or {}).get("PRICE_HISTORY") or {}
    last_success = parse_datetime(pf.get("lastSuccess"))
    if last_success:
        age_hours = (now_ist() - last_success).total_seconds() / 3600
        recent_released = False
        if released and result_date is not None:
            result_age = (now_ist().date() - result_date).days
            recent_released = 0 <= result_age <= DASHBOARD_RESULT_DAYS
        threshold = RECENT_RESULT_PRICE_REFRESH_HOURS if recent_released else 4
        if age_hours < threshold:
            return
        if eod_keeps_current(event, released=released, result_date=result_date, age_hours=age_hours):
            return
    reaction_date, timing = reaction_session(filing_ts, result_date)
    if reaction_date:
        store.merge_field(event, "reaction_session", reaction_date.isoformat(), source="DERIVED", note=timing)
        store.merge_field(event, "filing_session", timing, source="DERIVED")

    # Upcoming events still benefit from pre-result run-up calculations; use the
    # announced result date as the expected reaction boundary.
    price_boundary = reaction_date or result_date
    window_start = reaction_window_start(filing_ts, timing, reaction_date)
    if window_start and window_start != reaction_date:
        store.merge_field(event, "reaction_window_start", window_start.isoformat(), source="DERIVED", note="intraday filing")
    frame = None
    price_source = None
    raw_ref = None
    errors = []

    # Only a confirmed NSE symbol: a BSE scrip id can be another company's
    # NSE symbol (2.5.4).
    symbol = normalize_symbol(sec.get("nseSymbol"))
    if symbol:
        try:
            start = (price_boundary or now_ist().date()) - timedelta(days=420)
            end = now_ist().date()
            with NSEAdapter(ctx) as nse:
                payload, raw_ref = nse.history(symbol, start, end, event["eventId"], series_hint=sec.get("nseSeries"))
                if getattr(nse, "last_series", None) == "EQ":
                    sec.pop("nseSeries", None)
                elif getattr(nse, "last_series", None):
                    sec["nseSeries"] = nse.last_series
                frame = nse_history_to_frame(payload)
                if frame is not None and not frame.empty:
                    price_source = "NSE_PRICE"
        except Exception as exc:
            errors.append(f"NSE: {type(exc).__name__}: {exc}")

    bse_code = str(sec.get("bseCode") or "").strip()
    if (frame is None or getattr(frame, "empty", True)) and bse_code:
        try:
            with BSEAdapter(ctx) as bse:
                payload, raw_ref = bse.price_history(bse_code, event["eventId"], symbol)
                frame = bse_history_to_frame(payload)
                if frame is not None and not frame.empty:
                    price_source = "BSE_PRICE"
        except Exception as exc:
            errors.append(f"BSE: {type(exc).__name__}: {exc}")

    if frame is None or getattr(frame, "empty", True):
        yf_frame, ticker, err = YahooAdapter(ctx).history(event)
        frame = normalize_yahoo_frame(yf_frame)
        if frame is not None and not frame.empty:
            price_source = "YAHOO_PRICE"
            if ticker:
                sec["yahooTicker"] = ticker
        elif err:
            errors.append(err)

    if frame is None or getattr(frame, "empty", True):
        store.record_fetch(event, "PRICE_HISTORY", ok=False, error="; ".join(errors) or "no price history")
        return

    # 2.9.6: never let an older history replace a newer one (VIJIFIN: an
    # EQ-only fetch ending 18 Mar replaced EQ+BE prices to 9 Oct).
    stored_last = parse_date((((event.get("plus") or {}).get("price") or {}).get("last_session")))
    try:
        new_last = pd.to_datetime(frame["Date"]).max().date() if pd is not None else None
    except Exception:
        new_last = None
    if stored_last and new_last and new_last < stored_last:
        store.record_fetch(event, "PRICE_HISTORY", ok=False, raw_ref=raw_ref,
                           error=f"fetched history ends {new_last}, older than stored {stored_last}; stored prices kept")
        return
    eod_ohlc: set = set()
    if price_source == "BSE_PRICE":                        # 2.9.51: give a close-only history its day ranges
        try:
            frame, _eod = overlay_eod(frame, sec.get("nseSymbol"), sec.get("bseCode"), load_eod(), prefer="bse")
            eod_ohlc = set(_eod.get("ohlc") or ())
        except Exception:
            pass
    metrics = price_metrics(frame, price_boundary, window_start)
    drop_stale_pre_result(store, event, metrics)
    reaction_traded = released and session_closed(reaction_date)
    for field, value in metrics.items():
        if value is None:
            continue
        if field in POST_RESULT_FIELDS and not reaction_traded:
            # Scheduled-only or future sessions must never carry reaction data.
            continue
        src = price_source or "YAHOO_PRICE"
        if field in EOD_RANGE_FIELDS and reaction_date in eod_ohlc:
            src = "EOD_PRICE"                              # 2.9.93: a real range, not BSE closes
        store.merge_field(event, field, value, source=src, raw_ref=raw_ref)
    append_price_snapshot(event, metrics.get("last_price"), price_source)
    try:
        x = pead_plus.extended_features(
            frame, reaction_date, released=reaction_traded,
            q1_reaction_date=previous_quarter_reaction(store, event), q2_boundary=window_start or price_boundary,
            q1_window_start=previous_quarter_window_start(store, event),
            window_start=window_start,
        )
        if x:
            event["plus"] = {
                "price": {k: v for k, v in x.items() if k != "chart"},
                "chart": x.get("chart"),
                "priceSource": price_source,
                "computedAt": iso_now(),
                "plusVersion": PLUS_VERSION,
                "corporateActions": frame.attrs.get("corporateActions"),
                "eodRev": EOD_REPLAY_REV,                  # 2.9.104: built with the current overlay rules
            }
    except Exception as exc:
        store.record_fetch(event, "PLUS_FEATURES", ok=False, error=f"{type(exc).__name__}: {exc}")
    store.record_fetch(event, "PRICE_HISTORY", ok=True, raw_ref=raw_ref)

    if boolish(store.value(event, "results_released")) is True:
        if reaction_date and now_ist().date() < reaction_date:
            store.set_state(event, "REACTION_PENDING", "reaction trading session has not occurred yet")
        elif store.value(event, "result_day_return_pct") is not None or store.value(event, "result_day_rvol") is not None:
            store.set_state(event, "REACTION_READY", "post-result price/volume reaction available")


def enrichment_activity(event: dict[str, Any], today: date | None = None) -> tuple[bool, str]:
    """Select only the live fiscal quarter for hourly network enrichment.

    Older quarters remain permanently stored for quarter memory/backtests, but
    they do not compete with the current result season for NSE/BSE/Yahoo calls.
    """
    today = today or now_ist().date()
    result_date = parse_date(meta_value(event, "result_date"))
    period_end = parse_date(event.get("period", {}).get("end"))

    target = live_reporting_period(today)
    if target is not None:
        if period_end is not None and period_end != target:
            if period_end < target:
                return False, "ARCHIVE_PREVIOUS_QUARTER"
            return False, "DEFER_FUTURE_QUARTER"

        if period_end is None and result_date is not None:
            inferred = expected_period_end(result_date)
            if inferred is not None and inferred != target:
                if inferred < target:
                    return False, "ARCHIVE_PREVIOUS_QUARTER"
                return False, "DEFER_FUTURE_QUARTER"

    if result_date is not None and (result_date - today).days > UPCOMING_DAYS:
        return False, "DEFER_FAR_UPCOMING"

    if result_date is not None:
        age = (today - result_date).days
        if -UPCOMING_DAYS <= age <= ACTIVE_ENRICH_DAYS:
            return True, "ACTIVE_LIVE_QUARTER_RESULT"
        if age > ACTIVE_ENRICH_DAYS:
            return False, "ARCHIVE_OLD_RESULT"

    if period_end is not None and (target is None or period_end == target):
        return True, "ACTIVE_LIVE_QUARTER_PERIOD"

    # Undated legacy rows stay stored but do not consume hourly network calls.
    return False, "DEFER_NO_PERIOD"




def dashboard_activity(event: dict[str, Any], today: date | None = None) -> bool:
    """Current-quarter live dashboard only.

    Q1/Q3/etc. remain in the permanent event store and quarter-memory history,
    but the main live page shows only the active reporting period. This prevents
    the current Q2 FY27 radar from being flooded with Q1 FY27 results.
    """
    today = today or now_ist().date()
    target = live_reporting_period(today)
    period_end = parse_date(event.get("period", {}).get("end"))
    result_date = parse_date(meta_value(event, "result_date"))

    if target is not None:
        if period_end is not None:
            if period_end != target:
                return False
        elif result_date is not None:
            if expected_period_end(result_date) != target:
                return False
        else:
            return False

    if result_date is not None:
        delta = (result_date - today).days
        if -DASHBOARD_RESULT_DAYS <= delta <= DASHBOARD_UPCOMING_DAYS:
            return True
        # 2.9.86 (owner: "keep the whole quarter's results"): a declared result of the live
        # quarter stays on the page until the quarter rolls (TCS 8 Oct, HCLTECH 12 Oct were
        # dropping after 45 days while Q2 FY27 was still live). Older quarters stay archived.
        if delta < 0 and target is not None and KEEP_WHOLE_LIVE_QUARTER:
            return True
        # 2.9.84: an open trade of the live quarter never leaves the page
        # (GROWW / THELEELA aged past the 45-day window on 30 Nov).
        return delta < 0 and bool(event_symbols(event) & held_symbols())

    # If the result date is not known yet, a correctly identified live-quarter
    # event is still useful as an upcoming/current watch row.
    return period_end == target if target is not None else period_end is not None




def should_enrich(event: dict[str, Any]) -> bool:
    return enrichment_activity(event)[0]


def enrich_events(store: EventStore, master: SymbolMaster, ctx: SourceContext) -> dict[str, Any]:
    all_events = store.all()
    classified = [(event, enrichment_activity(event)) for event in all_events]
    candidates = [event for event, (active, _) in classified if active]
    candidates.sort(key=_enrichment_priority)
    overdue_stats = check_overdue_filings(candidates, store, ctx)
    print(f"Overdue filing check: {overdue_stats}", flush=True)

    # Hard cap prevents an unexpectedly noisy exchange response from turning an
    # hourly run into a 60-minute historical backfill. 2.9.19: slots are
    # reserved per group (select_for_enrichment); deferred events stay persisted.
    selected, slot_counts = select_for_enrichment(candidates, MAX_ACTIVE_ENRICH_EVENTS)
    deferred_by_cap = max(0, len(candidates) - len(selected))
    reason_counts: dict[str, int] = {}
    for _, (_, reason) in classified:
        reason_counts[reason] = reason_counts.get(reason, 0) + 1

    stats = {
        "events": 0, "filed": 0, "financials": 0, "reactionReady": 0,
        "deferredUpcoming": 0, "errors": [],
        "eventsTracked": len(all_events),
        "activeCandidates": len(candidates),
        "selectedForEnrichment": len(selected),
        "deferredByCap": deferred_by_cap,
        "slots": slot_counts,
        "overdueFilings": overdue_stats,
        "activityReasons": reason_counts,
        "yahooBudget": _YAHOO_BUDGET_USED,
    }
    active = selected
    total = len(active)
    print(
        f"Enrichment plan: tracked={len(all_events)} active={len(candidates)} "
        f"selected={len(active)} deferred_by_cap={deferred_by_cap} "
        f"archived_old_period={reason_counts.get('ARCHIVE_OLD_PERIOD', 0)}",
        flush=True,
    )

    for idx, event in enumerate(active, 1):
        if RUN_GUARD.elapsed() >= RUN_BUDGET_SEC:
            # Highest-priority events went first; the rest wait for the next run.
            RUN_GUARD.budget_hit = True
            stats["deferredByBudget"] = total - idx + 1
            print(f"[run guard] network budget spent; {total - idx + 1} events wait for the next run", flush=True)
            break
        stats["events"] += 1
        original_event = event
        original_event_id = str(event.get("eventId") or "unknown-event")
        try:
            if idx == 1 or idx % 10 == 0 or idx == total:
                print(f"Enrichment progress {idx}/{total}: {original_event_id}", flush=True)

            identified = fill_security_identity(event, store, master, ctx)
            if not isinstance(identified, dict):
                raise RuntimeError(
                    f"fill_security_identity returned {type(identified).__name__}; "
                    "expected event dictionary"
                )
            event = identified

            released = boolish(store.value(event, "results_released")) is True
            if released:
                stats["filed"] += 1

            # Far-away scheduled events are stored permanently now, but heavy
            # price/Yahoo enrichment waits until they are within the actionable
            # PEAD window. This prevents hundreds of unnecessary API calls.
            if not _heavy_enrichment_due(event, store):
                stats["deferredUpcoming"] += 1
                store.save(event)
                continue

            # Core/authoritative work comes first. Valuation is deliberately
            # last because Yahoo info is optional and historically the slowest
            # fallback.
            if released:
                enrich_financials(event, store, ctx)
                if store.value(event, "revenue_cr") is not None and store.value(event, "pat_cr") is not None:
                    stats["financials"] += 1

            enrich_price(event, store, ctx)
            try:
                enrich_exchange_meta(event, store, ctx)
            except Exception as exc:
                store.record_fetch(event, "EXCHANGE_META", ok=False, error=f"{type(exc).__name__}: {exc}")
            try:
                enrich_concall(event, store, ctx)
            except Exception as exc:
                store.record_fetch(event, "CONCALL", ok=False, error=f"{type(exc).__name__}: {exc}")
            try:
                had_prev = store.value(event, "prev_quarter_result_ts")
                enrich_previous_quarter(event, store, ctx)
                if not had_prev and store.value(event, "prev_quarter_result_ts"):
                    # New Q1 date: rebuild the Q1 replay on the next price pass.
                    (event.get("fetch") or {}).get("PRICE_HISTORY", {}).pop("lastSuccess", None)
            except Exception as exc:
                store.record_fetch(event, "PREV_QUARTER", ok=False, error=f"{type(exc).__name__}: {exc}")

            if _valuation_due(event, store):
                enrich_valuation(event, store, master, ctx)

            if STATE_ORDER.get(event.get("state", "DISCOVERED"), 0) >= STATE_ORDER["REACTION_READY"]:
                stats["reactionReady"] += 1
            store.save(event)
        except Exception as exc:
            safe_event = event if isinstance(event, dict) else original_event
            event_id = (
                str(safe_event.get("eventId"))
                if isinstance(safe_event, dict) and safe_event.get("eventId")
                else original_event_id
            )
            stats["errors"].append(f"{event_id}: {type(exc).__name__}: {exc}")
            if isinstance(safe_event, dict):
                try:
                    store.record_fetch(
                        safe_event,
                        "ENGINE",
                        ok=False,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                    store.save(safe_event)
                except Exception as log_exc:
                    stats["errors"].append(
                        f"{event_id}: error-handler failure: "
                        f"{type(log_exc).__name__}: {log_exc}"
                    )

    master.save()
    _save_yahoo_negative_cache()
    stats["yahooNegativeCached"] = len(_load_yahoo_negative_cache())
    stats["yahooBudget"] = dict(_YAHOO_BUDGET_USED)
    stats["extraCallsUsed"] = _EXTRA_CALLS_USED["n"]
    return stats


# ---------------------------------------------------------------------------
# PEAD scoring and state machine
# ---------------------------------------------------------------------------


EOD_RANGE_FIELDS = {"result_day_low", "result_day_high", "result_day_return_pct", "result_day_rvol",
                    "post_result_hold_5d", "post_result_hold_10d", "box_high", "box_breakout"}   # 2.9.93
CLOSE_ONLY_SOURCES = {"BSE_PRICE"}   # 2.9.44: feeds without a daily high/low
CLOSE_ONLY_WHY = ("Result-day high/low not available yet (the BSE feed has closing prices only): "
                  "entry and stop wait for the NSE day range.")


def close_only_range(event: dict[str, Any]) -> bool:
    """2.9.44: the stored result-day range came from closes, not a day's high/low."""
    return field_source(event, "result_day_low") in CLOSE_ONLY_SOURCES


def field_source(event: dict[str, Any], field: str) -> str | None:
    meta = event.get("fields", {}).get(field)
    return meta.get("source") if isinstance(meta, dict) else None


def core_completeness(store: EventStore, event: dict[str, Any]) -> tuple[int, int, float]:
    released = boolish(store.value(event, "results_released")) is True
    required = ["market_cap_cr", "pre_result_20d_pct"]
    if released:
        required += ["revenue_cr", "pat_cr", "revenue_yoy_pct", "pat_trend", "result_day_return_pct", "result_day_rvol"]
    else:
        required += ["result_date"]
    have = 0
    for field in required:
        value = store.value(event, field)
        if field == "pat_trend":
            okay = value not in (None, "") or store.value(event, "pat_yoy_pct") is not None
        else:
            okay = value is not None and value != ""
        have += int(okay)
    return have, len(required), round(have / len(required) * 100, 1) if required else 100.0


def screener_links(sec: dict[str, Any]) -> dict[str, str | None]:
    nse = normalize_symbol(sec.get("nseSymbol"))
    bse = str(sec.get("bseCode") or "").strip()
    bse_sym = normalize_symbol(sec.get("bseSymbol") or sec.get("symbol"))
    return {
        "screener": f"https://www.screener.in/company/{nse or bse}/" if (nse or bse) else None,
        "tradingview": (f"https://www.tradingview.com/chart/?symbol=NSE%3A{nse}" if nse
                        else f"https://www.tradingview.com/chart/?symbol=BSE%3A{bse_sym}" if bse_sym else None),
        "nse": f"https://www.nseindia.com/get-quotes/equity?symbol={nse}" if nse else None,
        "bse": f"https://www.bseindia.com/stock-share-price/x/{bse_sym or 'x'}/{bse}/" if bse else None,
        # 2.9.5: TradingView's free embed shows BSE (end-of-day) but not NSE
        # ("This symbol is only available on TradingView"); it needs BSE's own
        # ticker (numeric codes don't resolve), so only a stored BSE symbol.
        "tvEmbed": (f"BSE:{normalize_symbol(sec.get('bseSymbol'))}"
                    if bse and normalize_symbol(sec.get("bseSymbol")) else None),
    }


def build_plus(store: EventStore, event: dict[str, Any], *, released: bool, result_label: str, price_label: str,
               sector_info: dict[str, Any] | None, box_high: Any, last_price: Any, result_ret: Any, rvol: Any,
               result_low: Any, result_high: Any) -> dict[str, Any]:
    """Engine 2.4 analytics for one event (buckets, plan, margins, sector, valuation)."""
    px = (event.get("plus") or {}).get("price") or {}
    sec = event.get("security") or {}
    rev_yoy = store.value(event, "revenue_yoy_pct")
    pat_yoy = store.value(event, "pat_yoy_pct")
    margin = store.value(event, "margin_change_bps")
    strength = pead_plus.earnings_strength(rev_yoy, pat_yoy, store.value(event, "pat_trend"), margin) if released else None

    prev = previous_quarter_event(store, event)
    q1_strength = None
    if prev is not None and boolish(store.value(prev, "results_released")) is True:
        q1_strength = pead_plus.earnings_strength(store.value(prev, "revenue_yoy_pct"), store.value(prev, "pat_yoy_pct"),
                                                  store.value(prev, "pat_trend"), store.value(prev, "margin_change_bps"))
    if q1_strength is None:
        # 2.9.2: no archived Q1 event (or one without YoY): use last quarter's
        # own YoY read from the exchange filings (2.7.0 prev_q_* fields).
        q1_strength = pead_plus.earnings_strength(store.value(event, "prev_q_revenue_yoy_pct"),
                                                  store.value(event, "prev_q_pat_yoy_pct"), None)
    setup = pead_plus.q1_setup(px.get("q1_reaction_return_pct"), px.get("q1_reaction_rvol"), q1_strength)
    bucket = pead_plus.classify_bucket(released=released, q2_strength=strength, setup=setup, sustained=px.get("q1_sustained"),
                                       q1_strength=q1_strength, has_figures=store.value(event, "revenue_cr") is not None)

    reaction = parse_date(store.value(event, "reaction_session"))
    reaction_traded = released and session_closed(reaction)
    if price_label == "NEGATIVE" or result_label == "LOW QUALITY" or strength in {"WEAK", "AVERAGE"}:
        quality_ok: bool | None = False
    elif strength in {"STRONG", "AVERAGE+"}:
        quality_ok = True
    else:
        quality_ok = None
    # 2.5.3: a stored "held" verdict from an undated notice (pre-2.5.3 rule)
    # is corrected without waiting for the next announcements fetch.
    if event.get("concall"):
        event["concall"] = pead_plus.recheck_concall(event["concall"], parse_date(store.value(event, "result_date")),
                                                     now_ist().date())
    plan = pead_plus.trade_plan(released=released, reaction_traded=reaction_traded, quality_ok=quality_ok, x=px,
                                last_price=last_price, result_return=result_ret, rvol=rvol,
                                result_low=result_low, result_high=result_high, box_high=box_high,
                                concall=event.get("concall"),
                                red_flags=pead_plus.result_red_flags(
                                    rev_yoy=rev_yoy, pat_yoy=pat_yoy, pat_trend=store.value(event, "pat_trend"),
                                    margin_change_bps=margin,
                                    financial_status=(event.get("financialIntegrity") or {}).get("status")))
    ws = parse_date(store.value(event, "reaction_window_start"))
    if plan.get("signal") == "NO_ENTRY" and quality_ok is False and not plan.get("notTrading"):
        # 2.8.0: say exactly why (was one generic sentence for every stock).
        bits = []
        if price_label == "NEGATIVE":
            bits.append(f"the price moved {safe_num(result_ret):+.1f}% on the result" if safe_num(result_ret) is not None
                        else "the price response was negative")
        if strength in {"WEAK", "AVERAGE"}:
            fmt = lambda v: f"{safe_num(v):+.1f}%" if safe_num(v) is not None else "—"
            bits.append(f"earnings {strength.lower()} (revenue {fmt(rev_yoy)}, "
                        f"profit {fmt(pat_yoy)} YoY; strong needs revenue "
                        f">={pead_plus.STRONG_REV_YOY:.0f}% and profit >={pead_plus.STRONG_PAT_YOY:.0f}%)")
        if result_label == "LOW QUALITY":
            bits.append("result quality flagged")
        if bits:
            why = "; ".join(bits)
            plan["why"] = why[0].upper() + why[1:] + "."
    if plan.get("signal") == "WAIT_REACTION" and ws and reaction and ws < reaction:
        plan["why"] = (f"Result came during market hours, so the reaction is measured over {ws.strftime('%d %b')} and "
                       f"{reaction.strftime('%d %b')}. The plan is ready after the {reaction.strftime('%d %b')} close.")
    last_sess = parse_date(px.get("last_session"))
    if last_sess and (now_ist().date() - last_sess).days > 20:
        # 2.6.2: suspended / untraded scrips (TIAANC, GOLKONDA, ALSTONE last
        # traded Apr-May 2026) can never show a reaction; say so plainly.
        plan = {"signal": "NO_ENTRY", "stage": None, "why": f"No trades since {last_sess.strftime('%d %b %Y')}; "
                "the stock is not trading, so there is no reaction to measure.", "notTrading": True}
    # 2.9.81 (owner: "how was DCI suggested, a 600 Cr company"): below the ₹1,000 Cr rule there is no
    # entry signal and no trigger or stop anywhere on the page; the card says it is not tradable.
    _mc = safe_num(store.value(event, "market_cap_cr"))
    _small = _mc is not None and _mc < MIN_MCAP_CR
    _below = {"signal": "BELOW_MCAP", "stage": None, "belowMcap": True,
              "why": f"Market cap ₹{_mc:,.0f} Cr is below your ₹{MIN_MCAP_CR:,.0f} Cr rule: not tradable, shown for reference only."
              if _small else ""}
    if _small and plan.get("signal") in pead_plus.LIVE_PLAN_SIGNALS:
        plan = dict(_below)
    # 2.9.87: exchange surveillance (GSM / ESM / ASM stage II+ / 2% band / BZ) blocks a new entry
    _surv = surveillance_for(sec.get("nseSymbol"), sec.get("symbol"))
    _blocked = {"signal": "SURVEILLANCE", "stage": None, "surveillance": True, "why": (_surv or {}).get("text") or ""}
    if (_surv or {}).get("level") == "BLOCK" and plan.get("signal") in pead_plus.LIVE_PLAN_SIGNALS:
        plan = dict(_blocked)
    if not close_only_range(event):                                 # 2.9.52: entries logged from a wrong range
        event["tradeLog"] = pead_plus.drop_stale_trade_log(event.get("tradeLog"), result_low)
    event["tradeLog"] = pead_plus.update_trade_log(event.get("tradeLog"), plan, last_price, now_ist().date())
    for t_ in (event["tradeLog"] or {}).values():                    # 2.9.45: the hands label at entry, for a later scorecard
        if isinstance(t_, dict) and t_.get("date") == now_ist().date().isoformat():
            t_["hands"] = (px.get("hands") or {}).get("label")
    # 2.9.21: a triggered entry is held. 2.9.44: not one logged from a close-only
    # range: its stop was a close, not the result-day low (PRINCEPIPE 12 Nov).
    if not plan.get("notTrading") and not close_only_range(event):
        plan = pead_plus.hold_triggered_entry(plan, event.get("tradeLog"), last_price, px,
                                              event.get("concall"), now_ist().date())
    if _small and plan.get("signal") in pead_plus.LIVE_PLAN_SIGNALS:   # 2.9.82: an entry logged before 2.9.81 is not held either
        plan = dict(_below)
    if (_surv or {}).get("level") == "BLOCK" and plan.get("signal") in pead_plus.LIVE_PLAN_SIGNALS:
        plan = dict(_blocked)
    key = sector_key(sec)
    # 2.7.0 earnings acceleration: this quarter's YoY vs last quarter's YoY.
    prev_rev_yoy = store.value(event, "prev_q_revenue_yoy_pct")
    prev_pat_yoy = store.value(event, "prev_q_pat_yoy_pct")
    if prev is not None and prev_rev_yoy is None and prev_pat_yoy is None:
        prev_rev_yoy, prev_pat_yoy = store.value(prev, "revenue_yoy_pct"), store.value(prev, "pat_yoy_pct")
    growth = pead_plus.earnings_acceleration(rev_yoy, pat_yoy, prev_rev_yoy, prev_pat_yoy,
                                             store.value(event, "pat_trend")) if released else None
    # 2.7.0 relative strength vs NIFTY 500 since the result.
    idx = _INDEX_CACHE_MEMO.get("cache")
    if idx is None:
        idx = _INDEX_CACHE_MEMO["cache"] = load_index_cache()
    # 2.9.90 edge score (display only): now for the card, and stamped once on each logged entry as of its day
    _idates = [str(x)[:10] for x in idx.get("dates") or []]
    _icloses = idx.get("closes") or []
    _today = now_ist().date().isoformat()
    edge = pead_plus.edge_score(px.get("ret_21d_pct"), pead_plus.ret_on(_idates, _icloses, _today) if _icloses else None,
                                rvol, plan.get("entry"), plan.get("sl"),
                                stage2=pead_plus.trend_template(px.get("stage"), store.value(event, "last_price"),
                                                                px.get("high_52w"), px.get("low_52w")),       # 2.9.103
                                rev_qoq=store.value(event, "revenue_qoq_pct"), pat_qoq=store.value(event, "pat_qoq_pct"),
                                near=pead_plus.near_high(store.value(event, "last_price"),
                                                         px.get("high_52w_hl") or px.get("high_52w")))      # 2.9.105
    _ch = (event.get("plus") or {}).get("chart") or {}
    for t_ in (event.get("tradeLog") or {}).values():
        if not isinstance(t_, dict) or "edge" in t_ or not t_.get("date"):
            continue
        try:
            s_ret = px.get("ret_21d_pct") if t_["date"] == _today else None
            if s_ret is None and _ch.get("from") and _ch.get("days"):
                d0 = date.fromisoformat(_ch["from"])
                s_ret = pead_plus.ret_on([(d0 + timedelta(days=int(k))).isoformat() for k in _ch["days"]],
                                         [safe_num(x) or 0.0 for x in _ch.get("close") or []], t_["date"])
            e_ = pead_plus.edge_score(s_ret, pead_plus.ret_on(_idates, _icloses, t_["date"]) if _icloses else None,
                                      rvol, t_.get("entry"), t_.get("sl"))
            t_["edge"] = e_["score"] if e_ and e_["known"] == 3 else None
        except Exception:
            t_["edge"] = None
    idx_last = (idx.get("dates") or [None])[-1]
    rs = (pead_plus.relative_strength(px.get("return_since_result_pct"), px.get("pre_result_session"),
                                      px.get("last_session"), idx.get("dates"), idx.get("closes"))
          if px.get("return_since_result_pct") is not None and idx_last and px.get("last_session")
          and idx_last >= px["last_session"] else None)   # 2.8.0: no stale-index "index 0.0%"
    lv = event.get("live") or {}
    lv_at = parse_datetime(lv.get("at"))
    live = (pead_plus.live_entry_status(plan, lv)
            if lv_at and pead_plus.live_quote_current(lv_at, px.get("last_session"), now_ist()) else None)
    return {
        "growth": growth,
        # 2.9.8: QoQ detects the change, YoY confirms it, YTD validates execution.
        "lens": pead_plus.growth_lens(store.value(event, "revenue_qoq_pct"), store.value(event, "revenue_yoy_pct"),
                                      store.value(event, "ytd_revenue_yoy_pct"), store.value(event, "pat_qoq_pct"),
                                      store.value(event, "pat_yoy_pct"), store.value(event, "ytd_pat_yoy_pct"),
                                      store.value(event, "pat_trend")) if released else None,
        "relativeStrength": rs,
        "hands": pead_plus.hands_with_rs(px.get("hands"), rs),   # 2.9.45 strong-hands checklist (display only)
        "live": live,
        "strength": strength,
        "q1Strength": q1_strength,
        "q1Setup": setup,
        "bucket": bucket,
        "plan": plan,
        "liquidity": pead_plus.liquidity(store.value(event, "avg_turnover_20d_cr"), last_price),
        "valuation": pead_plus.valuation_view(store.value(event, "trailing_pe"), store.value(event, "sector_pe"),
                                              store.value(event, "roe_pct"), pat_yoy, store.value(event, "pb")),
        "margins": {
            "opm": pead_plus.plausible_margin(store.value(event, "opm_pct"))[0],
            "opmPrevQ": pead_plus.plausible_margin(store.value(event, "opm_prev_q_pct"))[0],
            "opmPriorYear": pead_plus.plausible_margin(store.value(event, "opm_prior_year_pct"))[0],
            "changeBps": margin if all(pead_plus.plausible_margin(store.value(event, k))[1] is None
                                       for k in ("opm_pct", "opm_prior_year_pct", "opm_prev_q_pct")) else None,
            # 2.9.23: AURUM's exchange OPM 8150% / DLF 193% ranked 1st / 2nd among peers
            "opmTtm": pead_plus.plausible_margin(nonzero(store.value(event, "exchange_opm_ttm_pct")))[0],
            "opmNote": pead_plus.plausible_margin(nonzero(store.value(event, "exchange_opm_ttm_pct")))[1]
                       or pead_plus.plausible_margin(store.value(event, "opm_pct"))[1],
            # 2.5.3: margin change falls back to last quarter when the filing
            # has no prior-year column; say which one it is.
            "basis": ("YoY" if store.value(event, "opm_prior_year_pct") is not None
                      else "QoQ" if margin is not None else None),
            "revenueQoQ": store.value(event, "revenue_qoq_pct"),
            "patQoQ": store.value(event, "pat_qoq_pct"),
            "patQoQStatus": store.value(event, "pat_qoq_trend"),
        },
        "sectorKey": key,
        "sector": (sector_info or {}).get(key) if key else None,
        "identity": {k: sec.get(k) for k in ("macroSector", "exchangeSector", "industry", "basicIndustry", "sectorIndex", "bseGroup")},
        "price": {k: v for k, v in px.items() if k != "hands"},   # 2.9.45: published once, as plus.hands
        "deliveryPct": store.value(event, "delivery_pct"),
        "surveillance": _surv,                                     # 2.9.87
        "edge": edge,                                              # 2.9.90 (display only)
        "concall": event.get("concall"),
        "tradeLog": event.get("tradeLog") or None,
        "links": screener_links(sec),
    }


def score_event(store: EventStore, event: dict[str, Any], sector_info: dict[str, Any] | None = None) -> dict[str, Any]:
    released = boolish(store.value(event, "results_released")) is True
    rev_yoy = safe_num(store.value(event, "revenue_yoy_pct"))
    pat_yoy = safe_num(store.value(event, "pat_yoy_pct"))
    trend = str(store.value(event, "pat_trend") or "").upper() or None
    pre5 = safe_num(store.value(event, "pre_result_5d_pct"))
    pre10 = safe_num(store.value(event, "pre_result_10d_pct"))
    pre20 = safe_num(store.value(event, "pre_result_20d_pct"))
    result_ret = safe_num(store.value(event, "result_day_return_pct"))
    rvol = safe_num(store.value(event, "result_day_rvol"))
    hold5 = boolish(store.value(event, "post_result_hold_5d"))
    hold10 = boolish(store.value(event, "post_result_hold_10d"))
    breakout = boolish(store.value(event, "box_breakout"))
    box_high = safe_num(store.value(event, "box_high"))
    result_low = safe_num(store.value(event, "result_day_low"))
    last_price = safe_num(store.value(event, "last_price"))
    mcap = safe_num(store.value(event, "market_cap_cr"))
    turnover = safe_num(store.value(event, "avg_turnover_20d_cr"))
    trailing_pe = safe_num(store.value(event, "trailing_pe"))
    forward_pe = safe_num(store.value(event, "forward_pe"))
    peg = safe_num(store.value(event, "peg"))
    roe = nonzero(store.value(event, "roe_pct"))   # 2.9.4: BSE 0.00 = missing
    fcf_yield = safe_num(store.value(event, "fcf_yield_pct"))

    reasons: list[str] = []
    risks: list[str] = []
    score = 0

    # Earnings event strength (max ~35)
    if released:
        if rev_yoy is not None:
            if rev_yoy >= 20:
                score += 12
                reasons.append(f"Revenue YoY +{rev_yoy:.1f}%.")
            elif rev_yoy >= REV_YOY_STRONG:
                score += 8
                reasons.append(f"Revenue YoY +{rev_yoy:.1f}%.")
            elif rev_yoy < 0:
                score -= 5
                risks.append(f"Revenue YoY {rev_yoy:.1f}%.")
        if trend == "TURNAROUND":
            score += 18
            reasons.append("PAT turned profitable versus a loss/zero base.")
        elif trend == "PROFIT_GROWTH" and pat_yoy is not None:
            if pat_yoy >= 30:
                score += 18
            elif pat_yoy >= PAT_YOY_STRONG:
                score += 13
            elif pat_yoy >= 0:
                score += 5
            reasons.append(f"PAT YoY +{pat_yoy:.1f}%.")
        elif trend == "LOSS_NARROWING":
            score += 5
            reasons.append("Loss narrowed YoY.")
        elif trend in {"DETERIORATION", "LOSS_WIDENING", "PROFIT_DECLINE"}:
            score -= 10
            risks.append(f"PAT trend: {trend.replace('_', ' ').title()}.")

    # Expectations (max ~15). Missing 20D history is not treated as a zero
    # return. Shorter verified windows may still provide a partial label.
    expectation_has_full_window = pre20 is not None
    if pre20 is not None:
        if pre20 <= LOW_EXPECTATION_RUNUP_PCT:
            score += 15
            reasons.append(f"Low pre-result expectation: 20D move {pre20:+.1f}%.")
            expectation_label = "LOW EXPECTATIONS"
        elif pre20 < PRICED_IN_RUNUP_PCT:
            score += 8
            expectation_label = "PARTLY PRICED"
        else:
            expectation_label = "PRICED IN"
            risks.append(f"20D pre-result run-up {pre20:+.1f}% suggests elevated expectations.")
    elif pre10 is not None or pre5 is not None:
        short_values = [x for x in (pre10, pre5) if x is not None]
        strongest_short = max(short_values) if short_values else None
        if (pre10 is not None and pre10 >= 10) or (pre5 is not None and pre5 >= 7.5):
            expectation_label = "ELEVATED SHORT-TERM"
            if strongest_short is not None:
                risks.append(f"Short-term pre-result run-up reached {strongest_short:+.1f}%; 20D history is still pending.")
        elif short_values and max(short_values) <= LOW_EXPECTATION_RUNUP_PCT:
            score += 5
            expectation_label = "LOW EXPECTATIONS (PARTIAL)"
            reasons.append("Available short-term pre-result history shows limited run-up; 20D history is pending.")
        else:
            expectation_label = "PARTIAL PRICE HISTORY"
    else:
        expectation_label = "AWAITING PRICE HISTORY"

    # Reaction / acceptance (max ~30)
    if result_ret is not None:
        if result_ret >= 5:
            score += 12
            reasons.append(f"Strong reaction: result-session return {result_ret:+.1f}%.")
        elif result_ret >= RESULT_RETURN_CONFIRM:
            score += 8
            reasons.append(f"Positive result-session return {result_ret:+.1f}%.")
        elif result_ret < -3:
            score -= 8
            risks.append(f"Negative result-session return {result_ret:+.1f}%.")
    if rvol is not None:
        if rvol >= 2:
            score += 10
            reasons.append(f"High confirmation volume: {rvol:.2f}x.")
        elif rvol >= RVOL_CONFIRM:
            score += 6
            reasons.append(f"Volume confirmation: {rvol:.2f}x.")
        else:
            risks.append(f"Result-session RVOL only {rvol:.2f}x.")
    if hold5 is True:
        score += 5
        reasons.append("Price held above the result-session low for 5 sessions.")
    if hold10 is True:
        score += 3
        reasons.append("Price held above the result-session low for 10 sessions.")
    if breakout is True:
        score += 8
        reasons.append("Post-result Darvas/box breakout detected.")

    # Tradability / quality modifiers (max ~20)
    if mcap is not None:
        if mcap >= MIN_MCAP_CR:
            score += 8
        else:
            score -= 20
            risks.append(f"Market cap ₹{mcap:,.0f} Cr is below ₹{MIN_MCAP_CR:,.0f} Cr rule.")
    if turnover is not None:
        if turnover >= LIQUIDITY_TURNOVER_CR_MIN:
            score += 5
        elif turnover >= pead_plus.LIQ_TURNOVER_CR:
            pass   # tradeable, just not deep: no bonus, no warning
        else:
            score -= 4
            shown = (f"₹{turnover:.1f} Cr" if turnover >= 0.1
                     else f"₹{turnover * 100:.1f} lakh" if turnover >= 0.01 else "under ₹1 lakh")
            risks.append(f"20D average turnover {shown}/day is thin.")
    if roe is not None and roe >= 15:
        score += 3
    if fcf_yield is not None and fcf_yield > 0:
        score += 2
    if trailing_pe is not None and trailing_pe > 80:
        score -= 3
        risks.append(f"Trailing P/E {trailing_pe:.1f}x is elevated.")

    score = max(0, min(100, int(round(score))))
    have, required, completeness = core_completeness(store, event)

    # Result reality deliberately refuses to label missing data as bad.
    if not released:
        result_label = "AWAITING RESULT"
    else:
        earnings_evidence = int(rev_yoy is not None) + int(trend is not None or pat_yoy is not None)
        bad_trend = trend in {"DETERIORATION", "LOSS_WIDENING"}
        if earnings_evidence < 2:
            result_label = "UNVERIFIED"
        elif bad_trend or (rev_yoy is not None and rev_yoy < 0 and trend == "PROFIT_DECLINE"):
            result_label = "LOW QUALITY"
        elif (rev_yoy is not None and rev_yoy >= REV_YOY_STRONG) and (
            trend == "TURNAROUND" or (trend == "PROFIT_GROWTH" and (pat_yoy or 0) >= PAT_YOY_STRONG)
        ):
            result_label = "GENUINE"
        else:
            result_label = "MIXED"

    if result_ret is None and rvol is None:
        price_label = "UNVERIFIED" if released else "AWAITING RESULT"
    elif (result_ret or 0) >= RESULT_RETURN_CONFIRM and (rvol or 0) >= RVOL_CONFIRM:
        price_label = "CONFIRMED"
    elif result_ret is not None and result_ret < -3:
        price_label = "NEGATIVE"
    else:
        price_label = "MIXED"

    valuation_inputs = [trailing_pe, forward_pe, peg, roe, fcf_yield]
    valuation_input_count = sum(v is not None for v in valuation_inputs)
    exchange_view = pead_plus.valuation_view(trailing_pe, store.value(event, "sector_pe"), roe, pat_yoy, store.value(event, "pb"))
    if valuation_input_count < 3 and exchange_view["label"] not in {"UNVERIFIED"}:
        valuation_label = exchange_view["label"]
    elif valuation_input_count < 3:
        valuation_label = "UNVERIFIED"
    elif trailing_pe is not None and trailing_pe > 80:
        valuation_label = "EXCESSIVE"
    elif (
        peg is not None and 0 < peg <= 1.2
        and roe is not None and roe >= 12
        and (trailing_pe is None or trailing_pe <= 60)
    ):
        valuation_label = "ATTRACTIVE"
    else:
        valuation_label = "FAIR"

    # State and actionable verdict.
    if released and store.value(event, "revenue_cr") is not None and store.value(event, "pat_cr") is not None:
        store.set_state(event, "FINANCIALS_PARSED", "financial statements parsed")
    if released:
        reaction_date = parse_date(store.value(event, "reaction_session"))
        if reaction_date and now_ist().date() < reaction_date:
            store.set_state(event, "REACTION_PENDING", "waiting for reaction session")
        elif result_ret is not None or rvol is not None:
            store.set_state(event, "REACTION_READY", "reaction metrics available")
    if released and result_label != "UNVERIFIED" and price_label != "UNVERIFIED":
        store.set_state(event, "PEAD_SCORED", "core PEAD signals scored")

    high = (
        released
        and result_label == "GENUINE"
        and expectation_has_full_window
        and expectation_label != "PRICED IN"
        and price_label == "CONFIRMED"
        and score >= 70
        and completeness >= 75
        and (mcap is not None and mcap >= MIN_MCAP_CR)
    )
    # Mechanical entry-state model. It identifies a setup/trigger; it never
    # claims the user actually bought the stock.
    mcap_ok = mcap is not None and mcap >= MIN_MCAP_CR
    setup_eligible = (
        released
        and result_label in {"GENUINE", "MIXED"}
        and price_label in {"CONFIRMED", "MIXED"}
        and score >= 55
        and completeness >= 60
        and mcap_ok
    )
    entry_trigger_price = round2(box_high * 1.002) if setup_eligible and box_high is not None else None
    entry_distance_pct = (
        round2(pct_change(last_price, entry_trigger_price))
        if last_price is not None and entry_trigger_price not in (None, 0)
        else None
    )

    if not released:
        entry_signal = "WAIT_RESULT"
    elif result_label == "LOW QUALITY" or price_label == "NEGATIVE":
        entry_signal = "NO_ENTRY"
    elif result_label == "UNVERIFIED" or price_label == "UNVERIFIED":
        entry_signal = "DATA_PENDING"
    elif not setup_eligible:
        entry_signal = "REVIEW_ONLY"
    elif box_high is None:
        entry_signal = "WAIT_BOX"
    elif hold5 is False:
        entry_signal = "WAIT_RECLAIM"
    elif breakout is True and last_price is not None and entry_trigger_price is not None and last_price >= entry_trigger_price:
        entry_signal = "ENTRY_TRIGGERED"
    elif hold5 is True and entry_distance_pct is not None and -2.0 <= entry_distance_pct < 0:
        entry_signal = "NEAR_ENTRY"
    elif hold5 is True:
        entry_signal = "WATCH_BREAKOUT"
    else:
        entry_signal = "WAIT_ACCEPTANCE"

    # Engine 2.4 plan replaces the box-only entry model: early entry on a
    # strong reaction, pullback to the 10/21 EMA, or post-result box breakout,
    # with the SL under the result-day low and TSL on the 21/63 EMA.
    # 2.9.44: BSE's price feed has closes only, so a BSE-sourced result-day
    # "low" and "high" are closes: the stop landed 1% under the entry and the
    # Radar graded it A for "tight risk" (PRINCEPIPE, AUROPHARMA, HARSHA,
    # COSMOFIRST, 12 Nov). No plan until the NSE day range is in.
    close_only = close_only_range(event)
    plus = build_plus(store, event, released=released, result_label=result_label, price_label=price_label,
                      sector_info=sector_info, box_high=box_high, last_price=last_price, result_ret=result_ret,
                      rvol=rvol, result_low=None if close_only else result_low,
                      result_high=None if close_only else store.value(event, "result_day_high"))
    plan = plus["plan"]
    if close_only and plan.get("signal") == "DATA_PENDING":
        plan["why"] = CLOSE_ONLY_WHY
    entry_signal = plan.get("signal") or entry_signal
    entry_trigger_price = plan.get("entry")
    entry_distance_pct = plan.get("distancePct")
    px = plus["price"]
    bonus = 0
    if px.get("hv_label") in {"HVY", "HVE"}:
        bonus += 5
        reasons.append(f"Highest volume of the {'year' if px['hv_label'] == 'HVY' else 'listed history'} on the result session ({px['hv_label']}).")
    elif px.get("hv_label") == "HVQ":
        bonus += 3
        reasons.append("Highest volume of the quarter on the result session (HVQ).")
    mbps = safe_num(plus["margins"].get("changeBps"))
    if mbps is not None:
        if mbps >= 100:
            bonus += 4
            reasons.append(f"Operating margin expanded {mbps:+.0f} bps.")
        elif mbps <= -200:
            bonus -= 3
            risks.append(f"Operating margin contracted {mbps:+.0f} bps.")
    bcode = (plus.get("bucket") or {}).get("code")
    if bcode in {"CONFIRMATION", "RE_PEAD"}:
        bonus += 6
        reasons.append(f"{plus['bucket']['label']}: {plus['bucket']['why']}")
    elif bcode == "FRESH_PEAD":
        bonus += 4
        reasons.append(f"{plus['bucket']['label']}: {plus['bucket']['why']}")
    tail = ((plus.get("sector") or {}).get("tailwind"))
    if tail == "STRONG":
        bonus += 5
        reasons.append(f"Sector tailwind: {plus['sectorKey']} peers are outperforming.")
    elif tail == "POSITIVE":
        bonus += 2
    elif tail == "WEAK":
        bonus -= 3
        risks.append(f"Sector headwind: {plus['sectorKey']} peers are lagging.")
    if px.get("base_broken"):
        risks.append("Closed below the result-day low: post-result base broken.")
    if plus["liquidity"].get("pass") is False:
        risks.append(plus["liquidity"]["label"] + ".")
    score = max(0, min(100, score + bonus))

    entry_watch = entry_signal in pead_plus.ACTIONABLE
    if entry_watch:
        store.set_state(event, "ENTRY_WATCH", f"PEAD entry state: {entry_signal}")

    if not released:
        verdict = "AWAIT RESULT — WATCHLIST"
    elif high:
        verdict = "HIGH-CONVICTION PEAD CANDIDATE"
    elif result_label == "GENUINE" and expectation_label == "PRICED IN":
        verdict = "GOOD RESULT MAY BE PRICED IN — WAIT"
    elif result_label == "LOW QUALITY":
        verdict = "RESULT QUALITY WEAK — AVOID / REVIEW"
    elif result_label == "UNVERIFIED":
        verdict = "DATA PENDING — RESULT VERIFIED"
    elif score >= 55:
        verdict = "PEAD CANDIDATE — REVIEW ENTRY"
    else:
        verdict = "IN REVIEW — NOT ENOUGH EDGE YET"

    derived = {
        "score": score,
        "completenessPct": completeness,
        "completeness": {"present": have, "required": required},
        "resultReality": result_label,
        "expectationReality": expectation_label,
        "priceResponse": price_label,
        "valuationReality": valuation_label,
        "verdict": verdict,
        "highConviction": high,
        "entryWatch": entry_watch,
        "entrySignal": entry_signal,
        "entryTriggerPrice": entry_trigger_price,
        "entryDistancePct": entry_distance_pct,
        "plus": plus,
        "valuationInputCount": valuation_input_count,
        "expectationFullWindow": expectation_has_full_window,
        "reasons": reasons[:8],
        "risks": risks[:8],
    }
    event["derived"] = derived
    return derived


def _raw_folders_for(event: dict[str, Any], base: Path) -> list[Path]:
    sec = event.get("security") or {}
    prefixes = {safe_filename(event["eventId"]).rsplit("_", 1)[0]}
    for oid in event.get("mergedFrom") or []:
        prefixes.add(safe_filename(oid).rsplit("_", 1)[0])
    for alt in sec.get("altIsins") or []:
        prefixes.add(safe_filename(str(alt).upper()))
    if sec.get("isin"):
        prefixes.add(safe_filename(str(sec["isin"]).upper()))
    if sec.get("nseSymbol") or sec.get("symbol"):
        prefixes.add(safe_filename("NSE:" + normalize_symbol(sec.get("nseSymbol") or sec.get("symbol"))))
    if not base.exists():
        return []
    return [f for pre in prefixes for f in base.glob(f"{pre}_*") if f.is_dir()]


# ---------------------------------------------------------------------------
# 2.9.51 Daily end-of-day files (owner-approved, 13 Nov 2026)
#
# Each run refreshed the full price history of only ~46 stocks, so on 12 Nov
# plus.price.last_session was current for 564 of ~1,435 liquid stocks (HDFCBANK
# 5 Nov, INFY / TCS 26 Oct): EMAs, stage, strong hands and plan signals for the
# rest were computed on old closes. NSE and BSE each publish ONE file a day
# with every stock's open / high / low / close / volume. Those files are kept
# for the last sessions (master/eod/) and laid over every stored history, which
# also gives BSE's close-only histories a real day range.
# ---------------------------------------------------------------------------
EOD_DIR = MASTER_DIR / "eod"
EOD_SESSIONS = int(os.getenv("EOD_SESSIONS", "30"))        # sessions kept and backfilled
EOD_FETCH_MAX = int(os.getenv("EOD_FETCH_MAX", "70"))      # files fetched in one run
EOD_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Chrome/126.0 Safari/537.36")
_NSE_SERIES_ORDER = {"EQ": 0, "BE": 1, "BZ": 2, "SM": 3, "ST": 4}
_EOD_CACHE: dict[str, Any] = {}


def _eod_read(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def parse_nse_bhav(text: str) -> dict[str, list[float | None]]:
    """sec_bhavdata_full_DDMMYYYY.csv -> {SYMBOL: [open, high, low, close, prevClose, volume]}.
    One row a stock: EQ before BE / BZ / SM / ST."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return {}
    head = [h.strip().upper() for h in lines[0].split(",")]
    need = ("SYMBOL", "SERIES", "PREV_CLOSE", "OPEN_PRICE", "HIGH_PRICE", "LOW_PRICE", "CLOSE_PRICE", "TTL_TRD_QNTY")
    if any(k not in head for k in need):
        return {}
    ix = {k: head.index(k) for k in need}
    out: dict[str, list[float | None]] = {}
    rank: dict[str, int] = {}
    for ln in lines[1:]:
        c = [x.strip() for x in ln.split(",")]
        if len(c) < len(head):
            continue
        series = c[ix["SERIES"]].upper()
        if series not in _NSE_SERIES_ORDER:
            continue
        sym = normalize_symbol(c[ix["SYMBOL"]])
        close = safe_num(c[ix["CLOSE_PRICE"]])
        if not sym or close is None or close <= 0:
            continue
        if sym in out and rank[sym] <= _NSE_SERIES_ORDER[series]:
            continue
        rank[sym] = _NSE_SERIES_ORDER[series]
        out[sym] = [safe_num(c[ix["OPEN_PRICE"]]), safe_num(c[ix["HIGH_PRICE"]]), safe_num(c[ix["LOW_PRICE"]]), close,
                    safe_num(c[ix["PREV_CLOSE"]]), safe_num(c[ix["TTL_TRD_QNTY"]])]
    return out


def parse_nse_deliv(text: str) -> dict[str, float]:
    """2.9.64: DELIV_PER (delivery % of traded quantity) from the same
    sec_bhavdata_full file, EQ series only (other series settle in full)."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return {}
    head = [h.strip().upper() for h in lines[0].split(",")]
    if "SYMBOL" not in head or "SERIES" not in head or "DELIV_PER" not in head:
        return {}
    i_s, i_r, i_d = head.index("SYMBOL"), head.index("SERIES"), head.index("DELIV_PER")
    out: dict[str, float] = {}
    for ln in lines[1:]:
        c = [x.strip() for x in ln.split(",")]
        if len(c) <= max(i_s, i_r, i_d) or c[i_r].upper() != "EQ":
            continue
        v = safe_num(c[i_d])
        if v is not None and 0 <= v <= 100:
            out[normalize_symbol(c[i_s])] = v
    return out


def parse_bse_bhav(text: str) -> dict[str, list[float | None]]:
    """BhavCopy_BSE_CM_0_0_0_YYYYMMDD_F_0000.CSV -> {scrip code: [open, high, low, close, prevClose, volume]}."""
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return {}
    head = [h.strip().rstrip(".") for h in lines[0].split(",")]
    need = ("FinInstrmTp", "FinInstrmId", "OpnPric", "HghPric", "LwPric", "ClsPric", "PrvsClsgPric", "TtlTradgVol")
    if any(k not in head for k in need):
        return {}
    ix = {k: head.index(k) for k in need}
    out: dict[str, list[float | None]] = {}
    for ln in lines[1:]:
        c = [x.strip() for x in ln.split(",")]
        if len(c) <= max(ix.values()) or c[ix["FinInstrmTp"]] != "STK":
            continue
        code, close = c[ix["FinInstrmId"]], safe_num(c[ix["ClsPric"]])
        if not code or close is None or close <= 0:
            continue
        out[code] = [safe_num(c[ix["OpnPric"]]), safe_num(c[ix["HghPric"]]), safe_num(c[ix["LwPric"]]), close,
                     safe_num(c[ix["PrvsClsgPric"]]), safe_num(c[ix["TtlTradgVol"]])]
    return out


def eod_wanted_sessions(now: datetime, holidays: set[date], n: int = EOD_SESSIONS,
                        special: set[date] | None = None) -> list[date]:
    """The last n trading days whose file can exist: weekdays that are not
    holidays; today only from 18:00 IST (the files appear in the evening).
    2.9.53: special weekend sessions (Muhurat) inside that window are added."""
    out: list[date] = []
    d = now.date()
    if (now.hour, now.minute) < (18, 0):
        d -= timedelta(days=1)
    end = d
    while len(out) < n:
        if d.weekday() < 5 and d not in holidays:
            out.append(d)
        d -= timedelta(days=1)
    if out:
        out += [x for x in (special or set()) if min(out) < x <= end and x not in out]
    return sorted(out)


def eod_signature(days: list[dict[str, Any]]) -> str:
    """What replay_eod stamps as eodTried: the newest file date, plus any
    special session stored, so adding the Muhurat file re-tries the stocks that
    could not be extended without it."""
    if not days:
        return ""
    latest = days[-1]["date"].isoformat() + ("p" if days[-1].get("provisional") else "")   # 2.9.96
    extra = [d["date"].isoformat() for d in days if d["date"].weekday() >= 5]
    rep = eod_repaired_at(days)                                                    # 2.9.161
    return latest + ("+" + ",".join(extra) if extra else "") + (f"r{rep}" if rep else "")


def eod_repaired_at(days: list[dict[str, Any]]) -> str | None:
    """2.9.161: when a full end-of-day file last replaced a cut-off one (None: never)."""
    return max((str(d["repairedAt"]) for d in days if d.get("repairedAt")), default=None)


def _eod_get(url: str) -> str:
    resp = requests.get(url, headers={"User-Agent": EOD_UA, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9",
                                      "Referer": "https://www.nseindia.com/"}, timeout=40)
    resp.raise_for_status()
    return resp.content.decode("utf-8", "replace")


EOD_MIN_SHARE = 0.8        # 2.9.161: a day's file must hold this share of the usual number of stocks


def _eod_typical(counts: list[int]) -> int | None:
    """The usual number of stocks in a full day's file (median), None under 5 days."""
    c = sorted(x for x in counts if x)
    return c[len(c) // 2] if len(c) >= 5 else None


def _eod_counts(root: Path) -> dict[str, dict[str, Any]]:
    out = {}
    for f in sorted(root.glob("*.json")) if root.exists() else []:
        day = _eod_read(f) or {}
        out[f.name] = {"date": day.get("date"), "provisional": bool(day.get("provisional")),
                       "nse": len(day.get("nse") or {}), "bse": len(day.get("bse") or {})}
    return out


def eod_file_health(root: Path | None = None) -> dict[str, Any]:
    """2.9.161, for the self-check: exchange files stored with far fewer stocks than usual."""
    days = [d for d in _eod_counts(root or EOD_DIR).values() if d["nse"] and not d["provisional"]]
    typical = _eod_typical([d["nse"] for d in days])
    short = [d for d in days if typical and d["nse"] < EOD_MIN_SHARE * typical]
    worst = short[-1] if short else (days[-1] if days else {})
    return {"date": worst.get("date"), "nse": worst.get("nse"), "typical": typical, "ok": not short}


def refresh_eod(now: datetime | None = None) -> dict[str, int]:
    """Fetch the missing end-of-day files. A day is stored once NSE's file has
    parsed (1,000+ stocks, and 80% of the usual number: 2.9.161, the 17 Dec file
    was cut off at HEALTHCARE); BSE's is added when it arrives and retried 4
    times. A stored cut-off file is asked for again until the full one replaces it."""
    now = now or now_ist()
    EOD_DIR.mkdir(parents=True, exist_ok=True)
    wanted = eod_wanted_sessions(now, load_holidays(), special=load_special_sessions())
    stats = {"fetched": 0, "failed": 0, "stored": 0}
    budget = EOD_FETCH_MAX
    counts = _eod_counts(EOD_DIR)
    nse_usual = _eod_typical([c["nse"] for c in counts.values() if not c["provisional"]])
    bse_usual = _eod_typical([c["bse"] for c in counts.values()])
    nse_min, bse_min = (max(1000, EOD_MIN_SHARE * (u or 0)) for u in (nse_usual, bse_usual))
    for d in reversed(wanted):                       # newest first
        path = EOD_DIR / f"{d.isoformat()}.json"
        day = _eod_read(path) if path.exists() else None
        if day is None:
            day = {"date": d.isoformat(), "nse": {}, "bse": {}, "bseTries": 0}
        changed = False
        cut_off = bool(nse_usual and day.get("nse") and not day.get("provisional") and len(day["nse"]) < nse_min)   # 2.9.161
        if (not day.get("nse") or "deliv" not in day or cut_off) and budget > 0:   # 2.9.64: older days lack delivery %
            budget -= 1
            try:
                text = _eod_get(f"https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv")
                rows = parse_nse_bhav(text)
                if len(rows) >= nse_min:
                    day["nse"], day["deliv"], changed = rows, parse_nse_deliv(text), True
                    if cut_off:
                        day["repairedAt"] = now.isoformat(timespec="seconds")     # histories built before this are rebuilt
                    day.pop("provisional", None); day.pop("at", None)          # 2.9.96: the exchange file wins
                    stats["fetched"] += 1
                else:
                    stats["failed"] += 1
                    print(f"EOD NSE {d}: only {len(rows)} stocks (usually {nse_usual}): not stored, asked again next run")
            except Exception as exc:
                stats["failed"] += 1
                print(f"EOD NSE {d}: {type(exc).__name__}: {str(exc)[:100]}")
        if day.get("nse") and not day.get("bse") and int(day.get("bseTries") or 0) < 4 and budget > 0:
            budget -= 1
            day["bseTries"] = int(day.get("bseTries") or 0) + 1
            changed = True
            try:
                rows = parse_bse_bhav(_eod_get(f"https://www.bseindia.com/download/BhavCopy/Equity/BhavCopy_BSE_CM_0_0_0_{d:%Y%m%d}_F_0000.CSV"))
                if len(rows) >= bse_min:
                    day["bse"] = rows
                    stats["fetched"] += 1
            except Exception as exc:
                print(f"EOD BSE {d}: {type(exc).__name__}: {str(exc)[:100]}")
        if changed and day.get("nse"):
            path.write_text(json.dumps(day, separators=(",", ":")) + "\n", encoding="utf-8")
        time.sleep(0.25 if changed else 0)
    keep = {f"{d.isoformat()}.json" for d in wanted}
    keep.add(f"{now.date().isoformat()}.json")      # 2.9.96: today's provisional file (Upstox) before 18:00
    for f in EOD_DIR.glob("*.json"):
        if f.name not in keep:
            f.unlink()
    stats["stored"] = len(list(EOD_DIR.glob("*.json")))
    _EOD_CACHE.clear()
    return stats


def load_eod(root: Path | None = None) -> list[dict[str, Any]]:
    """Stored days, oldest first, cut to the newest unbroken run of sessions (a
    missing session inside the run would put a hole in every history)."""
    root = root or EOD_DIR
    key = str(root)
    if key in _EOD_CACHE:
        return _EOD_CACHE[key]
    days = []
    for f in sorted(root.glob("*.json")) if root.exists() else []:
        day = _eod_read(f)
        d = parse_date((day or {}).get("date"))
        if d and (day.get("nse") or day.get("bse")):
            days.append({"date": d, "nse": day.get("nse") or {}, "bse": day.get("bse") or {},
                         "provisional": bool(day.get("provisional")),           # 2.9.96: Upstox 3:30 close
                         "repairedAt": day.get("repairedAt")})                  # 2.9.161: full file replaced a cut-off one
    holidays = load_holidays()
    start = 0
    for i in range(1, len(days)):
        if sessions_between(days[i - 1]["date"], days[i]["date"], holidays):
            start = i
    _EOD_CACHE[key] = days[start:]
    return _EOD_CACHE[key]


def load_delivery(root: Path | None = None) -> dict[str, dict[str, float]]:
    """2.9.64: {date: {SYMBOL: delivery %}} from the stored end-of-day files."""
    out = {}
    root = root or EOD_DIR
    for f in sorted(root.glob("*.json")) if root.exists() else []:
        day = _eod_read(f) or {}
        if day.get("date") and isinstance(day.get("deliv"), dict) and day["deliv"]:
            out[str(day["date"])] = day["deliv"]
    return out


def sessions_between(a: date, b: date, holidays: set[date]) -> int:
    """Trading days strictly between two dates (weekdays that are not holidays)."""
    n, d = 0, a + timedelta(days=1)
    while d < b:
        if d.weekday() < 5 and d not in holidays:
            n += 1
        d += timedelta(days=1)
    return n


def overlay_eod(frame: Any, nse_symbol: str | None, bse_code: str | None, days: list[dict[str, Any]],
                holidays: set[date] | None = None, prefer: str = "nse") -> tuple[Any, dict[str, Any]]:
    """Lay the stored end-of-day rows over one stock's history.
    - A stored date that is already in the frame without a day range (BSE's
      close-only history) gets its open / high / low when the closes agree
      within 1%.
    - Later dates are appended, provided no trading day is missing between the
      frame's last date and the first stored day, and the file's previous close
      agrees with the frame's last close within 2% (otherwise a split or bonus
      happened, or it is another security: the normal refresh handles it).
    Returns (frame, {"appended", "filled", "through", "ohlc": dates with a real range})."""
    info: dict[str, Any] = {"appended": 0, "filled": 0, "through": None, "ohlc": set()}
    if pd is None or frame is None or getattr(frame, "empty", True) or not days:
        return frame, info
    sym, code = normalize_symbol(nse_symbol) if nse_symbol else None, str(bse_code or "").strip() or None

    def row_for(day: dict[str, Any], append: bool = False) -> list[float | None] | None:
        n = (day.get("nse") or {}).get(sym) if sym else None
        b = (day.get("bse") or {}).get(code) if code else None
        if prefer == "bse":
            # 2.9.104: a BSE history is extended with BSE rows only (NSE volume on BSE volume: LALPATHLAB "29x")
            return b if append else (b or n)
        return n or b

    f = frame.sort_values("Date").reset_index(drop=True).copy()
    for col in ("Open", "High", "Low", "Volume"):
        f[col] = pd.to_numeric(f[col], errors="coerce") if col in f else float("nan")
    by_date = {ts.date(): i for i, ts in enumerate(f["Date"])}
    last_date = f["Date"].iloc[-1].date()
    holidays = holidays if holidays is not None else load_holidays()
    for day in days:
        r = row_for(day)
        i = by_date.get(day["date"])
        if r is None or i is None:
            continue
        close = safe_num(f.at[i, "Close"])
        if not close or abs(r[3] / close - 1) > 0.01:
            continue
        if pd.isna(f.at[i, "High"]) or pd.isna(f.at[i, "Low"]):
            if r[1] is not None and r[2] is not None:
                f.at[i, "Open"] = r[0] if r[0] is not None else close
                f.at[i, "High"], f.at[i, "Low"] = max(r[1], close), min(r[2], close)
                if pd.isna(f.at[i, "Volume"]) and r[5] is not None:
                    f.at[i, "Volume"] = r[5]
                info["filled"] += 1
                info["ohlc"].add(day["date"])
        else:
            info["ohlc"].add(day["date"])
    later = [(day["date"], row_for(day, True)) for day in days if day["date"] > last_date]
    if prefer == "bse":                                    # stop at the first day without a BSE row (no holes)
        cut = next((k for k, (_, r) in enumerate(later) if r is None), len(later))
        later = later[:cut]
    later = [(d, r) for d, r in later if r is not None]
    contiguous = bool(days) and sessions_between(last_date, days[0]["date"], holidays) == 0 if days[0]["date"] > last_date else True
    if later and contiguous:
        last_close = safe_num(f["Close"].iloc[-1])
        prev = later[0][1][4]
        if last_close and prev and abs(prev / last_close - 1) <= 0.02:
            add = pd.DataFrame([{"Date": pd.Timestamp(d), "Open": r[0], "High": r[1], "Low": r[2], "Close": r[3], "Volume": r[5]}
                                for d, r in later])
            attrs = dict(getattr(frame, "attrs", {}) or {})
            f = pd.concat([f, add], ignore_index=True)
            f = pead_plus.adjust_corporate_actions(f)          # a split inside the appended days
            new_actions = list((getattr(f, "attrs", {}) or {}).get("corporateActions") or [])
            f.attrs.update(attrs)
            if new_actions:
                f.attrs["corporateActions"] = list(attrs.get("corporateActions") or []) + new_actions
            info["appended"] = len(later)
            info["ohlc"].update(d for d, r in later if r[1] is not None and r[2] is not None)
    if not info["appended"]:
        f.attrs.update(dict(getattr(frame, "attrs", {}) or {}))
    info["through"] = f["Date"].iloc[-1].date()
    return f, info


EOD_REPLAY_SECONDS = int(os.getenv("EOD_REPLAY_SECONDS", "300"))   # a full pass is ~9 minutes: spread over runs


def eod_replay_order(events: list[dict[str, Any]], held: set[str], turnover) -> list[dict[str, Any]]:
    """Who is brought up to date first when the time budget cannot cover all:
    open trades, then declared results by turnover (most traded first), then the rest."""
    def key(e: dict[str, Any]):
        sec = e.get("security") or {}
        sym = normalize_symbol(sec.get("nseSymbol") or sec.get("symbol"))
        released = boolish(((e.get("fields") or {}).get("results_released") or {}).get("value")) is True
        return (0 if sym in held else 1 if released else 2, -(safe_num(turnover(e)) or 0))
    return sorted(events, key=key)


# 2.9.55: bump to try every stock still behind the newest file once more after
# a fix to the replay path (renamed symbols' own NSE prices were rejected).
EOD_REPLAY_REV = "2.9.153"   # 2.9.153: daily range (adr20); 2.9.67: charts carry session dates; 2.9.104: BSE histories rebuilt with BSE-only appended rows;
                             # 2.9.144: one rebuild so every stock gets rs_scores (RS history) without waiting for Monday's file;
                             # 2.9.107: one rebuild for the 50 EMA (+3R trail) and the 52-week high from daily highs


EOD_OFFICIAL_HOUR = 18     # the exchange's end-of-day file is asked for from 18:00 IST


def _built_before(plus: dict[str, Any], when: str | None) -> bool:
    """2.9.161: the stored price analytics were computed before `when` (a repaired end-of-day file)."""
    if not when or not plus.get("computedAt"):
        return False
    try:
        built, ref = (datetime.fromisoformat(str(x).replace("Z", "+00:00")) for x in (plus["computedAt"], when))
        return (built if built.tzinfo else built.replace(tzinfo=timezone.utc)) < (ref if ref.tzinfo else ref.replace(tzinfo=IST))
    except ValueError:
        return False


def _built_before_official(plus: dict[str, Any], latest: str) -> bool:
    """2.9.104: price analytics that cover day `latest` but were built before
    18:00 IST that day used the provisional Upstox file (or an intraday
    history): THELEELA kept the 15:36 last trade 694.00 all evening, the
    exchange close was 690.60. Any builder (enrich_price, rebuild_plus_from_raw)
    replaces plus, so this reads computedAt instead of a stamp."""
    last = str((plus.get("price") or {}).get("last_session") or "")[:10]
    if last != latest:
        return False
    try:
        built = datetime.fromisoformat(str(plus.get("computedAt") or "").replace("Z", "+00:00"))
        if built.tzinfo is None:
            built = built.replace(tzinfo=timezone.utc)
        official = datetime.combine(date.fromisoformat(latest), dtime(EOD_OFFICIAL_HOUR, 0), IST)
    except (TypeError, ValueError):
        return False
    return built < official


def _unadjusted_consolidation(plus: dict[str, Any]) -> bool:
    """2.9.155: the stored chart still has a share-consolidation step in it (built before the adjuster knew them)."""
    closes = (plus.get("chart") or {}).get("close") or []
    return any(pead_plus.consolidation_factor(a, b) for a, b in zip(closes, closes[1:]))


def replay_eod(store: "EventStore", *, budget_seconds: float | None = None) -> dict[str, int]:
    """Rebuild the analytics of every stock whose stored history ends before the
    newest end-of-day file, or whose result-day range is still close-only. Each
    stock is tried once per file date; what does not fit the time budget waits
    for the next run."""
    days = load_eod()
    out = {"rebuilt": 0, "waiting": 0}
    if not days:
        return out
    latest = days[-1]["date"].isoformat()
    signature = eod_signature(days)
    repaired = eod_repaired_at(days)
    todo = []
    for event in store.all():
        if not dashboard_activity(event):
            continue
        plus = event.get("plus") or {}
        if _unadjusted_consolidation(plus):
            todo.append(event)
            continue
        if plus.get("eodTried") == signature and plus.get("eodRev") == EOD_REPLAY_REV:
            continue
        last = str((plus.get("price") or {}).get("last_session") or "")[:10]
        if last >= latest and not close_only_range(event) and not (plus.get("eodProv") and not days[-1].get("provisional")) \
                and not (not days[-1].get("provisional") and _built_before_official(plus, latest)) \
                and not _built_before(plus, repaired) \
                and not (plus.get("priceSource") == "BSE_PRICE" and plus.get("eodRev") != EOD_REPLAY_REV) \
                and "ema50" in (plus.get("price") or {}) \
                and "rs_scores" in (plus.get("price") or {}) \
                and "rsl" in (plus.get("price") or {}) \
                and "adr20" in (plus.get("price") or {}):          # 2.9.153: daily range; 2.9.107: price features from before 2.9.105; 2.9.142: RS history; 2.9.150: RS line
            continue
        todo.append(event)
    try:
        held = {normalize_symbol(x.get("symbol")) for x in (json.loads((MASTER_DIR / "positions.json").read_text(encoding="utf-8")).get("positions") or [])
                if str(x.get("status") or "OPEN").upper() != "CLOSED"}
    except Exception:
        held = set()
    budget = EOD_REPLAY_SECONDS if budget_seconds is None else budget_seconds
    started = time.time()
    for n, event in enumerate(eod_replay_order(todo, held, lambda e: store.value(e, "avg_turnover_20d_cr"))):
        if time.time() - started > budget:
            out["waiting"] = len(todo) - n
            break
        ok = rebuild_plus_from_raw(store, event)
        event.setdefault("plus", {})["eodTried"] = signature
        event["plus"]["eodRev"] = EOD_REPLAY_REV
        event["plus"]["eodProv"] = bool(days[-1].get("provisional"))               # 2.9.96
        store.save(event)
        out["rebuilt"] += 1 if ok else 0
    return out


def _payload_symbol(payload: Any) -> str | None:
    """Symbol of the NEWEST row. 2.9.55: a stock renamed inside the 12-month
    window (GANESHHOUC -> GANESHHOU) has the old symbol on its oldest rows; the
    first row rejected the stock's own prices."""
    rows = payload if isinstance(payload, list) else (payload.get("data") if isinstance(payload, dict) else None)
    if not isinstance(rows, list):
        return None
    best, best_d = None, None
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or not r.get("chSymbol"):
            continue
        raw = str(r.get("mtimestamp") or r.get("CH_TIMESTAMP") or r.get("chTimestamp") or "")[:11]
        d = None
        for fmt in ("%d-%b-%Y", "%Y-%m-%d"):
            try:
                d = datetime.strptime(raw[:11] if fmt == "%d-%b-%Y" else raw[:10], fmt).date()
                break
            except ValueError:
                continue
        key = (d or date.min, i if d is None else 0)
        if best_d is None or key > best_d:
            best, best_d = r["chSymbol"], key
    return normalize_symbol(best) if best else None


def _payload_symbol_ok(payload: Any, sec: dict[str, Any]) -> bool:
    """NSE price rows belong to this event: no symbol on the rows, the current
    NSE symbol, or a former one (2.9.32: NSE still labels ICICILIFE's history
    with the old symbol ICICIPRULI)."""
    got = _payload_symbol(payload)
    if got is None:
        return True
    ok = {normalize_symbol(sec.get("nseSymbol"))} | {normalize_symbol(x) for x in (sec.get("formerSymbols") or [])}
    return got in ok - {None, ""}


def event_nse_frame(event: dict[str, Any], days: list[dict[str, Any]], raw_root: Path = RAW_DIR) -> Any:
    """2.9.78: the stock's saved NSE OHLCV history (latest payload) with the end-of-day files on top."""
    best = None
    for folder in _raw_folders_for(event, raw_root / "nse_price"):
        for f in folder.glob("*.json"):
            try:
                payload = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not _payload_symbol_ok(payload, event.get("security") or {}):
                continue
            fr = nse_history_to_frame(payload)
            if fr is None or fr.empty:
                continue
            if best is None or (fr["Date"].iloc[-1], len(fr)) > (best["Date"].iloc[-1], len(best)):
                best = fr
    if best is None:
        return None
    sec = event.get("security") or {}
    frame, _ = overlay_eod(best, sec.get("nseSymbol"), sec.get("bseCode"), days)
    return frame


def _bars_current(last: str | None, latest: str) -> bool:
    """2.9.162: the history reaches the newest file (10 calendar days of grace for a stock that did not trade)."""
    a, b = parse_date(last), parse_date(latest)
    return bool(a and b) and (b - a).days <= 10


DARVAS_PATH = MASTER_DIR / "darvas.json"
HEAT_LOG_PATH = Path("master/heat_log.json")    # 2.9.133 industries heating up: every spark with its peers
DARVAS_REV = "2.9.168"  # 2.9.168: Setup 2 list; 2.9.165: industry rank trail and trend age; 2.9.162: frozen histories left out; a new rev re-runs the scan on the same close (2.9.89: rules v2; 2.9.96: next-session zone;
                        # 2.9.105: the early-entry paper tests; 2.9.109: market gauge and tomorrow's buy board;
                        # 2.9.112: evidence score; 2.9.127: Humble / Ziddi patterns)
EARLY_PATH = MASTER_DIR / "early_log.json"
BOARD_LOG_PATH = MASTER_DIR / "board_log.json"          # 2.9.112 the buy board's live record
CATALYST_PATH = MASTER_DIR / "catalysts.json"            # 2.9.120 business news from the exchange, last 7 days
DRIVERS_PATH = MASTER_DIR / "drivers.json"               # 2.9.122 global drivers' daily closes (10 years)
DRIVER_LINKS_PATH = MASTER_DIR / "driver_links.json"     # 2.9.122 measured stock <-> driver links
POLICY_PATH = MASTER_DIR / "policy.json"                 # 2.9.136 policy headlines matched to themes, last 21 days
POLICY_LOG_PATH = MASTER_DIR / "policy_log.json"         # 2.9.136 every matched headline with its RS 90+ stocks
NEAR_MISS_PATH = MASTER_DIR / "near_miss_log.json"       # 2.9.143 stocks that missed one buy rule by a little
FOLLOWUP_PATH = MASTER_DIR / "review_followup.json"      # 2.9.143 5/10/20-session returns of logged names vs NIFTY 500
SLIPPAGE_PATH = MASTER_DIR / "slippage_log.json"         # 2.9.143 the signal price of each of your trades


def policy_scan() -> dict[str, Any]:
    """2.9.136: read the policy feeds (pead_plus.POLICY_FEEDS), keep headlines that match a theme. About 8 s a feed at
    most; never stops the run, a failed feed is skipped and the old file kept."""
    try:
        old = json.loads(POLICY_PATH.read_text(encoding="utf-8")) if POLICY_PATH.exists() else {}
    except (OSError, ValueError):
        old = {}
    new, status = [], {}
    for name, url in pead_plus.POLICY_FEEDS:
        try:
            r = requests.get(url, headers={"User-Agent": EOD_UA, "Accept": "application/rss+xml,application/xml,text/xml,*/*"},
                             timeout=(6, 20 if name == "News" else 10))
            got = pead_plus.policy_parse_rss(r.content, name) if r.ok else []
            status[name] = f"{r.status_code}:{len(got)}"
            if r.ok and not got:                                  # what came back, to fix the reader
                status[name] += " " + (r.headers.get("content-type") or "")[:40] + " | " + re.sub(r"\s+", " ", r.text[:160])
            new += got
        except Exception as exc:
            status[name] = type(exc).__name__
    rows = pead_plus.policy_merge(old.get("rows") or [], new, now_ist().date().isoformat())
    out = {"updatedAt": iso_now(), "feeds": status, "rows": rows}
    try:
        POLICY_PATH.write_text(json.dumps(out, separators=(",", ":")) + "\n", encoding="utf-8")
    except OSError:
        pass
    print(f"Policy news: {len(rows)} matched, feeds {status}", flush=True)
    return out


def refresh_drivers() -> dict[str, Any]:
    """2.9.122: daily closes of the global drivers. 10 years once (and when a driver is missing), then the last 15
    days each run, merged by date. Never stops the run; a failure keeps the old file."""
    try:
        doc = json.loads(DRIVERS_PATH.read_text(encoding="utf-8")) if DRIVERS_PATH.exists() else {}
    except (OSError, ValueError):
        doc = {}
    hist = {t: {d: c for d, c in rows} for t, rows in (doc.get("hist") or {}).items()}
    tickers = [t for t, _ in pead_plus.DRIVERS]
    if yf is None:
        return doc
    try:
        missing = [t for t in tickers if len(hist.get(t) or {}) < 500]
        for group, period in ((missing, "10y"), ([t for t in tickers if t not in missing], "15d")):
            if not group:
                continue
            frame = yf.download(group, period=period, interval="1d", auto_adjust=False, progress=False,
                                threads=False, timeout=YAHOO_TIMEOUT_SEC * 3, group_by="ticker")
            if frame is None or getattr(frame, "empty", True):
                continue
            for t in group:
                try:
                    sub = frame[t] if (pd is not None and isinstance(frame.columns, pd.MultiIndex)) else frame
                    for idx, v in sub["Close"].dropna().items():
                        hist.setdefault(t, {})[idx.date().isoformat()] = round(float(v), 4)
                except Exception:
                    continue
    except Exception as exc:
        print(f"Drivers: not refreshed ({type(exc).__name__})", flush=True)
        return doc
    out = {"updatedAt": iso_now(), "names": dict(pead_plus.DRIVERS),
           "hist": {t: sorted([d, c] for d, c in rows.items()) for t, rows in hist.items()}}
    try:
        DRIVERS_PATH.write_text(json.dumps(out, separators=(",", ":")) + "\n", encoding="utf-8")
    except OSError:
        pass
    print("Drivers: " + ", ".join(f"{t} {len(r)}" for t, r in out["hist"].items()), flush=True)
    return out


def catalyst_scan(store: "EventStore", ctx: "SourceContext") -> dict[str, Any]:
    """2.9.120: read the new BSE company announcements and keep the business catalysts (pead_plus.catalyst_kind).
    Never stops the run: any failure keeps the old file."""
    try:
        old = json.loads(CATALYST_PATH.read_text(encoding="utf-8")) if CATALYST_PATH.exists() else {}
    except (OSError, ValueError):
        old = {}
    rows = list(old.get("rows") or [])
    seen = set(old.get("ids") or [])
    code_isin: dict[str, str] = {}
    for ev in store.all():
        sec = ev.get("security") or {}
        code, isin = str(sec.get("bseCode") or "").strip(), str(sec.get("isin") or "").strip().upper()
        if code and isin.startswith("IN"):
            code_isin[code] = isin
    now = now_ist().replace(tzinfo=None)
    new = []
    try:
        with BSEAdapter(ctx) as bse:
            items, _ = bse.all_announcements(now - timedelta(days=2), now, seen)
        for it in items or []:
            if not isinstance(it, dict):
                continue
            nid = str(it.get("NEWSID") or "")
            if not nid or nid in seen:
                continue
            seen.add(nid)
            text = " ".join(str(it.get(k) or "") for k in ("NEWSSUB", "HEADLINE")).strip()
            kind = pead_plus.catalyst_kind(text)
            code = str(it.get("SCRIP_CD") or "").strip()
            at = parse_datetime(first(it, "NEWS_DT", "DT_TM", "NEWS_DATE"))
            if not kind or not code or at is None:
                continue
            att = str(it.get("ATTACHMENTNAME") or "").strip()
            new.append({"id": nid, "at": at.isoformat(timespec="minutes"), "code": code, "isin": code_isin.get(code),
                        "name": str(it.get("SLONGNAME") or "")[:80], "kind": kind, "text": re.sub(r"\s+", " ", text)[:300],
                        "url": f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{att}" if att else None})
    except Exception as exc:
        print(f"Catalysts: not read this run ({type(exc).__name__})", flush=True)
        return {"rows": rows, "new": 0}
    rows = pead_plus.catalyst_merge(rows, new, now.date())
    try:
        CATALYST_PATH.write_text(json.dumps({"updatedAt": now.isoformat(timespec="minutes"), "rows": rows,
                                             "ids": sorted(seen)[-6000:]}, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    except OSError:
        pass
    print(f"Catalysts: {len(new)} new, {len(rows)} kept", flush=True)
    return {"rows": rows, "new": len(new)}


def review_followup_update(days: list[dict[str, Any]], idx: dict[str, Any], near_log: dict[str, Any],
                           heat_log: list[dict[str, Any]]) -> int:
    """2.9.143: 5 / 10 / 20-session returns of the policy log's and heat log's RS 90+ names and of every near miss,
    against NIFTY 500 over the same sessions (master/review_followup.json)."""
    plog = json.loads(POLICY_LOG_PATH.read_text(encoding="utf-8")) if POLICY_LOG_PATH.exists() else []
    cands = pead_plus.followup_candidates(plog, heat_log, near_log)
    store = (_eod_read(FOLLOWUP_PATH) or {}) if FOLLOWUP_PATH.exists() else {}
    sessions = [d["date"].isoformat() for d in days if not d.get("provisional")]
    syms = {c["symbol"] for c in cands if c.get("symbol")}
    bars: dict[str, dict[str, list]] = {}
    for s in syms:
        rr = [(d.get("nse") or {}).get(s) for d in days if not d.get("provisional")]
        if any(rr):
            bars[s] = {"c": [safe_num(r[3]) if r else None for r in rr], "l": [safe_num(r[2]) if r else None for r in rr]}
    ic = {str(d)[:10]: safe_num(c) for d, c in zip(idx.get("dates") or [], idx.get("closes") or [])}
    n = pead_plus.followup_update(store, cands, sessions, bars, {k: v for k, v in ic.items() if v})
    if n or not FOLLOWUP_PATH.exists():
        store["note"] = ("Returns after 5 / 10 / 20 sessions of the names logged for the February review, from the close "
                         "of the logging day, with NIFTY 500 over the same sessions. Display only.")
        json_dump_atomic(FOLLOWUP_PATH, store, compact=True)
    return n


def review_view(items: list[dict[str, Any]], open_views: list[dict[str, Any]], darvas: dict[str, Any] | None) -> dict[str, Any] | None:
    """2.9.143 (owner, 13 Dec: "Do all four"): the February review on the page. Logs the PEAD waiting-entry near
    misses (they need the day's evidence, applied after the scan), stores each trade's signal price, and returns the
    scorecard, slippage, near-miss and follow-up views. Display only."""
    try:
        data = json.loads(POSITIONS_PATH.read_text(encoding="utf-8"))
        raw = (data.get("positions") if isinstance(data, dict) else data) or []
    except Exception:
        raw = []
    out: dict[str, Any] = {}
    asof, prov = (darvas or {}).get("asOf"), bool((darvas or {}).get("provisional"))
    nlog = (_eod_read(NEAR_MISS_PATH) or {}) if NEAR_MISS_PATH.exists() else {}
    try:
        if asof and not prov:
            ok_ = ((darvas or {}).get("market") or {}).get("ok")
            rows = []
            for it in items:
                if not it.get("symbol") or normalize_symbol(it.get("symbol")) in held_symbols():
                    continue
                nm = pead_plus.near_miss_row(asof, it["symbol"], "PEAD", pead_plus.pead_misses(it),
                                             (it.get("priceContext") or {}).get("lastClose"), None, name=it.get("name"),
                                             rs=(it.get("plus") or {}).get("rsRating"), marketOk=ok_,
                                             sector=(it.get("plus") or {}).get("sectorKey") or it.get("sector"))
                if nm:
                    rows.append(nm)
            if pead_plus.near_miss_merge(nlog, rows):
                json_dump_atomic(NEAR_MISS_PATH, nlog, compact=True)
    except Exception as exc:
        print(f"PEAD near misses skipped: {type(exc).__name__}: {exc}")
    try:
        out["scorecard"] = pead_plus.review_scorecard(raw, open_views)
    except Exception as exc:
        print(f"Review scorecard skipped: {type(exc).__name__}: {exc}")
    try:
        slog = (_eod_read(SLIPPAGE_PATH) or {}) if SLIPPAGE_PATH.exists() else {}
        blog = ((_eod_read(BOARD_LOG_PATH) or {}).get("rows") or []) if BOARD_LOG_PATH.exists() else []
        bys = {str(it.get("symbol") or "").upper(): it for it in items if it.get("symbol")}
        if pead_plus.slippage_log_merge(slog, raw, blog, bys, now_ist().date().isoformat()) or not SLIPPAGE_PATH.exists():
            slog["note"] = ("The price each of your buys signalled at (positions.json signalPrice, the buy board's logged "
                            "price, or the PEAD trigger that day), kept so the fill can be compared later. No quantities.")
            json_dump_atomic(SLIPPAGE_PATH, slog)
        out["slippage"] = pead_plus.slippage_view(slog, raw)
    except Exception as exc:
        print(f"Slippage view skipped: {type(exc).__name__}: {exc}")
    try:
        fu = (_eod_read(FOLLOWUP_PATH) or {}) if FOLLOWUP_PATH.exists() else {}
        out["nearMiss"] = pead_plus.near_miss_view(nlog, fu)
        out["followup"] = pead_plus.followup_view(fu)
    except Exception as exc:
        print(f"Follow-up view skipped: {type(exc).__name__}: {exc}")
    return out or None


def darvas_group_views(items: list[dict[str, Any]], tr_ind: dict[str, Any], tr_sec: dict[str, Any], latest: Any) -> dict[str, Any]:
    """2.9.165 (owner, 21 Dec: "All four"): industry rank trail and industry / sector trend age for the page. Display
    only; a failure leaves them out and never stops the scan."""
    out: dict[str, Any] = {}
    for key, fn in (("industryTrail", lambda: pead_plus.industry_rank_trail(items, latest)),
                    ("industryTrend", lambda: pead_plus.group_trend(tr_ind)),
                    ("sectorTrend", lambda: pead_plus.group_trend(tr_sec))):
        try:
            out[key] = fn()
        except Exception as exc:
            print(f"Darvas {key} skipped: {type(exc).__name__}: {exc}")
    return out


def setup2_checks(store: "EventStore", block: Any, today: date) -> dict[str, Any] | None:
    """2.9.168: the Setup 2 block with each stock's exchange caution, price band and next announced result date, read
    every run (the scan itself is cached per close). Display only."""
    if not isinstance(block, dict):
        return None
    rows = [*(block.get("rows") or []), *((block.get("live") or {}).get("cand") or [])]
    bands, nxt = price_bands_map(), next_results_for(store, [r.get("symbol") for r in rows], today)
    for r in rows:
        r["surveillance"], r["nextResult"] = surveillance_for(r.get("symbol")), nxt.get(normalize_symbol(r.get("symbol")))
        r["band"] = bands.get(normalize_symbol(r.get("symbol")))
    d = parse_date(block.get("asOf"))
    if d:                                                  # the session this close's new names are bought in
        d += timedelta(days=1)
        while not is_trading_day(d):
            d += timedelta(days=1)
        block["buyOn"] = d.isoformat()
    return block


# ---------------------------------------------------------------------------
# 2.9.169 New-listing box breakouts (owner-approved 25 Dec 2026: "Go for it"). Rules and backtest: pead_plus.NEWLIST.
# The register (master/new_listings.json) holds every mainboard listing of the last 130 sessions: seeded from the
# 25 Dec full-market history, then any symbol that first appears in a stored end-of-day file. Each candidate is checked
# once against Upstox's own daily history (it must start on the listing day, with a listing-day volume of 3x the next
# sessions, and not be an ETF / fund). Bars: Upstox daily history from the listing, with the end-of-day files on top.
# ---------------------------------------------------------------------------
NEWLIST_PATH = MASTER_DIR / "new_listings.json"
NEWLIST_REV = "2.9.182"
NEWLIST_IPO_PATH = MASTER_DIR / "index_ipo.json"
NEWLIST_IPO_KEY = "NSE_INDEX|Nifty IPO"
UPSTOX_HIST_URL = "https://api.upstox.com/v3/historical-candle/{key}/days/1/{to}/{frm}"
_NEWLIST_FUND = re.compile(r"\b(ETF|FUND|BEES|INDEX|NIFTY|SENSEX|GOLD|SILVER|LIQUID|MUTUAL)\b|ETF$|BEES$|^\w*AMC\s*-\s", re.I)


def upstox_daily(key: str, frm: date, to: date, token: str, timeout: int = 20) -> list[tuple[str, float, float, float, float, float]]:
    """Upstox v3 daily candles, oldest first: [(date, open, high, low, close, volume)]. Raises PermissionError on 401."""
    from urllib.parse import quote
    resp = requests.get(UPSTOX_HIST_URL.format(key=quote(key, safe=""), to=to.isoformat(), frm=frm.isoformat()),
                        headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, timeout=timeout)
    if resp.status_code == 401:
        raise PermissionError("Upstox rejected the token (HTTP 401)")
    resp.raise_for_status()
    out = []
    for c in ((resp.json().get("data") or {}).get("candles") or []):
        try:
            out.append((str(c[0])[:10], float(c[1]), float(c[2]), float(c[3]), float(c[4]), float(c[5] or 0)))
        except (TypeError, ValueError, IndexError):
            continue
    return sorted(out)


def newlist_valid(bars: list[tuple], name: str | None, listed_hint: date | None) -> str | None:
    """None when the history is a real new listing; otherwise the reason it is not."""
    if not bars:
        return "no history"
    if name and _NEWLIST_FUND.search(name):
        return "fund / ETF"
    first = parse_date(bars[0][0])
    if listed_hint and first and first < listed_hint - timedelta(days=10):
        return "older history"
    if bars[0][4] * bars[0][5] / 1e7 < pead_plus.NEWLIST["liqCr"]:
        return "small first day"                                       # new ETFs / funds trade a few lakh on day one
    vols = [b[5] for b in bars[1:21]]
    from statistics import median
    if len(vols) >= 2 and bars[0][5] < 3 * median(vols):
        return "quiet first day"
    return None


# 2.9.180 lock-in dates (display only): NSE's archive holds each IPO's basis-of-allotment notice as ADV_<ISIN>_<date>.pdf,
# dated the session before the listing (RENTOMOJO 16 Sep, FUSIONCX 21 Oct, PRISMOYO 17 Dec 2026).
NEWLIST_NOTICE_URL = "https://nsearchives.nseindia.com/corporate/ADV_{isin}_{day}.pdf"
NEWLIST_NOTICE_SECONDS = 240             # time a run may spend on notices; the rest follow after the next end-of-day file
NEWLIST_NOTICE_TRIES = 5                 # end-of-day files on which a listing without a readable notice is looked up again


def newlist_notice_days(listed: date) -> list[date]:
    """Dates the notice may carry, likeliest first: the session before the listing, the listing day, two and three before."""
    back, d = [], listed
    while len(back) < 3:
        d -= timedelta(days=1)
        if is_trading_day(d):
            back.append(d)
    return [back[0], listed, back[1], back[2]]


def newlist_notices(reg: dict[str, dict[str, Any]], keys: dict[str, Any], latest: date, fetch=None, clock=time.monotonic) -> dict[str, int]:
    """Fill allot / anchor / anchorShares / allotSrc in the register from the notices, newest listings first."""
    fetch, t0, stats = fetch or fetch_filing_pdf, clock(), {"read": 0, "missing": 0, "left": 0}
    by_sym = keys.get("symbol") or {}
    for sym, r in sorted(reg.items(), key=lambda x: x[1].get("listed") or "", reverse=True):
        listed = parse_date(r.get("listed"))
        isin = str(by_sym.get(sym) or "").rsplit("|", 1)[-1]
        if r.get("allot") or not listed or not re.fullmatch(r"IN[A-Z0-9]{10}", isin) \
                or r.get("allotTried") == latest.isoformat() or (r.get("allotTries") or 0) >= NEWLIST_NOTICE_TRIES:
            continue
        if clock() - t0 > NEWLIST_NOTICE_SECONDS:
            stats["left"] += 1
            continue
        got = None
        for d in newlist_notice_days(listed):
            url = NEWLIST_NOTICE_URL.format(isin=isin, day=d.strftime("%d%b%Y").upper())
            try:
                got = pead_plus.newlist_allotment(pdf_to_text(fetch(url)), listed)
            except Exception:
                got = None                                            # not there under this date
            if got:
                r.update({**got, "allotSrc": url})
                break
        stats["read" if got else "missing"] += 1
        if got:
            r.pop("allotTries", None)
            r.pop("allotTried", None)
        else:
            r["allotTried"], r["allotTries"] = latest.isoformat(), (r.get("allotTries") or 0) + 1
    return stats


NEWLIST_SECTOR_PATH = MASTER_DIR / "newlist_sectors.json"     # {SYMBOL: {"sector", "label", "source", "at"}}; "tried" = last look without an answer
NEWLIST_SECTOR_MAX = 25                                       # stocks looked up per run
NEWLIST_SECTOR_RETRY_HOURS = 5
NEWLIST_SECTOR_REV = 2                                        # bump to ask again at once after the lookup changes


def newlist_sector_from(identity: dict[str, Any] | None) -> tuple[str, str] | None:
    """(sector, exchange label) from a quote's identity block, or None."""
    x = identity or {}
    sec = sector_key(x)
    label = next((str(x[k]).strip() for k in ("basicIndustry", "industry", "exchangeSector") if str(x.get(k) or "").strip() not in {"", "-", "—"}), None)
    return (sec, label or sec) if sec else None


def refresh_newlist_sectors(store: EventStore, ctx: SourceContext) -> dict[str, int]:
    """2.9.182: the exchange's own sector for new listings that have no result yet, so the one-trade-per-sector check can
    read them (20 of 114 had none on 1 Jan 2027). BSE first, only when its ISIN is the listing's, then the NSE quote. Kept
    once found; display and alert wording only."""
    stats = {"found": 0, "missing": 0}
    reg = ((_eod_read(NEWLIST_PATH) or {}).get("rows") or {}) if NEWLIST_PATH.exists() else {}
    have = (_eod_read(NEWLIST_SECTOR_PATH) or {}) if NEWLIST_SECTOR_PATH.exists() else {}
    known = {normalize_symbol((e.get("security") or {}).get("nseSymbol")) for e in store.all() if sector_key(e.get("security") or {})}
    now = now_ist()

    def waiting(sym: str) -> bool:
        x = have.get(sym) or {}
        last = parse_datetime(x.get("tried"))
        return not x.get("sector") and not (x.get("rev") == NEWLIST_SECTOR_REV and last and (now - last).total_seconds() < NEWLIST_SECTOR_RETRY_HOURS * 3600)

    todo = [s_ for s_, r in sorted(reg.items(), key=lambda kv: kv[1].get("listed") or "", reverse=True) if s_ not in known and waiting(s_)]
    if not todo:
        return stats
    try:
        keys = upstox_instrument_keys()
    except Exception:
        keys = {}
    for sym in todo[:NEWLIST_SECTOR_MAX]:
        isin = str((keys.get("symbol") or {}).get(sym) or "").rsplit("|", 1)[-1]
        if not re.fullmatch(r"IN[A-Z0-9]{10}", isin):                   # the allotment notice's address carries it too
            m = re.search(r"ADV_(IN[A-Z0-9]{10})_", str(reg[sym].get("allotSrc") or ""))
            isin = m.group(1) if m else ""
        got, src = None, None
        if isin:
            try:
                with BSEAdapter(ctx) as bse:
                    hit, _ = bse.lookup(isin, "NEWLIST_SECTORS")
                    if not (isinstance(hit, dict) and str(hit.get("isin") or "").upper() == isin):
                        hit, _ = bse.lookup(sym, "NEWLIST_SECTORS")
                    if isinstance(hit, dict) and str(hit.get("isin") or "").upper() == isin and hit.get("bse_code"):
                        meta, _ = bse.meta(str(hit["bse_code"]), "NEWLIST_SECTORS", sym)
                        got, src = newlist_sector_from(parse_bse_meta(meta).get("identity")), "BSE"
            except Exception as exc:
                print(f"New-listing sector {sym}: BSE {type(exc).__name__}")
        if not got:
            try:
                with NSEAdapter(ctx) as nse:
                    quote, _ = nse.quote(sym, "NEWLIST_SECTORS", series=(keys.get("etype") or {}).get(sym))
                qid = _quote_identity(quote) or {}
                if qid.get("symbol") == sym and (not isin or not qid.get("isin") or qid["isin"] == isin):
                    ident, named = parse_nse_quote(quote).get("identity") or {}, str(((quote or {}).get("secInfo") or {}).get("sector") or "")
                    got, src = newlist_sector_from({**ident, "exchangeSector": ident.get("exchangeSector") or named}), "NSE"   # 2.9.184 NSE's own sector
            except Exception as exc:
                print(f"New-listing sector {sym}: NSE {type(exc).__name__}")
        have[sym] = {"sector": got[0], "label": got[1], "source": src, "at": iso_now()} if got else {"tried": iso_now(), "rev": NEWLIST_SECTOR_REV}
        stats["found" if got else "missing"] += 1
    json_dump_atomic(NEWLIST_SECTOR_PATH, {k: have[k] for k in sorted(have) if k in reg})
    return stats


def new_listings_scan(now: datetime | None = None) -> dict[str, Any] | None:
    """The page block 'newListings' after the latest end-of-day file (cached once per file)."""
    days = load_eod()
    if not days:
        return None
    latest = days[-1]["date"]
    state = (_eod_read(NEWLIST_PATH) or {}) if NEWLIST_PATH.exists() else {}
    prov = bool(days[-1].get("provisional"))
    if state.get("asOf") == latest.isoformat() and state.get("rev") == NEWLIST_REV and bool(state.get("provisional")) == prov \
            and state.get("eodRepairedAt") == eod_repaired_at(days) and state.get("view"):
        return state["view"]
    reg: dict[str, dict[str, Any]] = dict(state.get("rows") or {})
    bad: dict[str, str] = dict(state.get("notNew") or {})
    token = upstox_token()
    try:
        keys = upstox_instrument_keys() if token else {}
    except Exception as exc:
        print(f"New listings: instrument list unavailable ({type(exc).__name__})")
        keys = {}
    etype, names = keys.get("etype") or {}, keys.get("name") or {}
    first_day = set(days[0]["nse"])
    cands = [s for s in state.get("seed") or [] if s not in reg and s not in bad]
    cands += [s for s in days[-1]["nse"] if s not in first_day and s not in reg and s not in bad and s not in cands]
    hist: dict[str, list[tuple]] = {}
    calls = 0
    for sym in cands:
        if etype and etype.get(sym) not in ("EQ", "BE"):
            bad[sym] = f"series {etype.get(sym) or 'unknown'}"
            continue
        seen = next((d["date"] for d in days if sym in d["nse"]), None)
        key = upstox_key_for(sym, None, keys)
        if not (token and key):
            continue                                                  # checked on a run with a token
        try:
            bars = upstox_daily(key, (seen or latest) - timedelta(days=400) if sym not in (state.get("seed") or []) else date(2026, 5, 1), latest, token)
            calls += 1
            time.sleep(0.15)
        except PermissionError:
            print("New listings: Upstox token rejected; register not updated")
            token = None
            continue
        except Exception as exc:
            print(f"New listings: {sym} history failed ({type(exc).__name__})")
            continue
        why = newlist_valid(bars, names.get(sym), seen if sym not in (state.get("seed") or []) else None)
        if why:
            bad[sym] = why
            continue
        listed = parse_date(bars[0][0])
        issue = None
        for d in days:
            if d["date"] == listed and sym in d["nse"]:
                issue = safe_num(d["nse"][sym][4])                   # the exchange file's previous close on listing day = issue price
        reg[sym] = {"listed": listed.isoformat(), "name": names.get(sym) or None, "issue": issue}
        hist[sym] = bars
    for sym in list(reg):
        if _NEWLIST_FUND.search(reg[sym].get("name") or ""):           # 2.9.182: "RELIGARAMC - IVZSILVER", "EDELAMC - ELMDIV" are ETFs
            bad[sym] = "fund / ETF"
            del reg[sym]
            continue
        if trading_sessions_between(parse_date(reg[sym]["listed"]), latest) >= pead_plus.NEWLIST["keep"]:
            del reg[sym]
    try:
        notes = newlist_notices(reg, keys, latest)
        print(f"New listings: allotment notices read {notes['read']}, not found or unclear {notes['missing']}, left for later {notes['left']}")
    except Exception as exc:                                          # display only: never holds the list back
        print(f"New listings: allotment notices failed ({type(exc).__name__}: {str(exc)[:120]})")
    idx = load_index_cache()
    mk = pead_plus.market_ok_by_date([str(x)[:10] for x in idx.get("dates") or []], idx.get("closes") or [])
    m500 = mk.get(latest.isoformat())
    ipo_hist = (_eod_read(NEWLIST_IPO_PATH) or {}) if NEWLIST_IPO_PATH.exists() else {}
    if token and ipo_hist.get("fetchedFor") != latest.isoformat():             # 2.9.171 NIFTY IPO, once per file
        try:
            bars = upstox_daily(NEWLIST_IPO_KEY, date(2024, 12, 1), latest, token)
            calls += 1
            if len(bars) >= pead_plus.NEWLIST_IPO_EMA:
                ipo_hist = {"fetchedFor": latest.isoformat(), "dates": [b[0] for b in bars], "closes": [b[4] for b in bars]}
                json_dump_atomic(NEWLIST_IPO_PATH, ipo_hist)
        except PermissionError:
            token = None
        except Exception as exc:
            print(f"New listings: NIFTY IPO history failed ({type(exc).__name__}); kept the stored one")
    ipo = pead_plus.newlist_ipo_state(ipo_hist.get("dates") or [], ipo_hist.get("closes") or [], latest.isoformat())
    m_ok = pead_plus.newlist_market_ok(m500, ipo)
    rows, ds_all = [], set()
    for sym, r in reg.items():
        listed = parse_date(r["listed"])
        bars = {b[0]: list(b[1:]) for b in hist.get(sym) or []}
        if sym not in hist and token and listed < days[0]["date"]:
            key = upstox_key_for(sym, None, keys)
            try:
                bars = {b[0]: list(b[1:]) for b in upstox_daily(key, listed, latest, token)} if key else {}
                calls += 1
                time.sleep(0.15)
            except PermissionError:
                token = None
            except Exception as exc:
                print(f"New listings: {sym} history failed ({type(exc).__name__})")
        for d in days:                                                # the exchange files win for their sessions
            x = d["nse"].get(sym)
            if x and all(safe_num(v) for v in x[:4]) and d["date"] >= listed:
                bars[d["date"].isoformat()] = [float(x[0]), float(x[1]), float(x[2]), float(x[3]), float(x[5] or 0)]
        ds = sorted(k for k in bars if k >= r["listed"])
        if not ds or ds[0] != r["listed"]:
            continue                                                  # no bars from the listing day (no token, listed before the files)
        cols = list(zip(*[bars[k] for k in ds]))
        row = pead_plus.newlist_row(sym, ds, *[list(c) for c in cols], market_ok=m_ok, issue=r.get("issue"))
        if row:
            row["name"] = r.get("name")
            row["lockin"] = pead_plus.newlist_lockin(r, trading_day=lambda d: d if is_trading_day(d) else next_trading_day(d))      # 2.9.180
            if r.get("allot") and not row["lockin"]:
                row["noAnchor"] = True                                # the notice was read and names no anchor investors
            row["surveillance"] = surveillance_for(sym)
            # 2.9.172 chart in the row (last 60 sessions); 2.9.176 every row, because a trade typed on the page needs its closes
            k0 = max(0, len(ds) - 60)
            ds_all.update(ds[k0:])
            row["chart"] = {"from": ds[k0], "to": ds[-1], "o": [round(x, 2) for x in cols[0][k0:]], "h": [round(x, 2) for x in cols[1][k0:]],
                            "l": [round(x, 2) for x in cols[2][k0:]], "c": [round(x, 2) for x in cols[3][k0:]], "start": k0}
            if k0:                                               # 2.9.176: EMA 10 / 20 / 50 before the first bar shown, so the page's lines are exact
                row["chart"]["e0"] = [round(pead_plus._ema_series(list(cols[3][:k0]), n)[-1], 3) for n in (10, 20, 50)]
            row["chart"]["_d"] = ds[k0:]
            rows.append(row)
    cal = sorted(ds_all)[-60:]
    for row in rows:                                                 # one shared list of sessions; a row's own dates only when it missed one
        own = row["chart"].pop("_d")
        if own != cal[-len(own):]:
            row["chart"]["d"] = own
    market = {"ok": m_ok, "asOf": latest.isoformat(), "nifty500": m500, "ipo": ipo}
    note = None if token else "No Upstox token on this run: only listings inside the stored end-of-day files are shown."
    view = pead_plus.newlist_view(rows, latest.isoformat(), market, note)
    view["provisional"], view["sessions"] = prov, cal
    json_dump_atomic(NEWLIST_PATH, {"asOf": latest.isoformat(), "rev": NEWLIST_REV, "provisional": prov, "eodRepairedAt": eod_repaired_at(days),
                                    "seed": [s for s in state.get("seed") or [] if s not in reg and s not in bad],
                                    "rows": dict(sorted(reg.items())),
                                    "notNew": dict(sorted((k, w) for k, w in bad.items() if k in days[-1]["nse"])), "view": view})
    print(f"New listings: {len(rows)} tracked ({sum(1 for r in rows if r['status'] == 'today')} crossed today, "
          f"{sum(1 for r in rows if r['status'] == 'waiting')} buy-stops), {calls} history calls")
    return view


def darvas_scan(store: "EventStore", items: list[dict[str, Any]], heat: list[dict[str, Any]]) -> dict[str, Any] | None:
    """2.9.78: the owner's 4% screen + 10 EMA signals over every stock of at least Rs 1,000 Cr,
    once per new end-of-day file (cached in master/darvas.json)."""
    days = load_eod()
    if not days:
        return None
    latest = days[-1]["date"].isoformat()
    state = _eod_read(DARVAS_PATH) or {} if DARVAS_PATH.exists() else {}
    prov = bool(days[-1].get("provisional"))
    if state.get("asOf") == latest and state.get("rev") == DARVAS_REV and bool(state.get("provisional")) == prov \
            and state.get("eodRepairedAt") == eod_repaired_at(days):           # 2.9.161: once more on a repaired file
        return state
    started, rows, scanned, bt_trades, bt_v2 = time.time(), [], 0, [], []
    early_log = (_eod_read(EARLY_PATH) or {}) if EARLY_PATH.exists() else {}     # 2.9.105 paper tests
    early_open = {r.get("symbol") for r in early_log.get("rows") or [] if not r.get("closed")}
    early_sigs, early_bars = [], {}
    breadth, d2s, dv4s, vol50 = pead_plus.breadth_acc(), [], [], {}  # 2.9.109 gauge and buy board
    evid, ev_base = {}, {}                                            # 2.9.112 evidence score
    patterns: dict[str, list[dict[str, Any]]] = {}                    # 2.9.127 Humble / Ziddi (display only)
    ih_states: dict[str, dict[str, Any]] = {}                         # 2.9.133 industries heating up (display only)
    ih_ind: dict[str, str] = {}
    near_rows: list[dict[str, Any]] = []                              # 2.9.143 near misses (review only)
    s2_series: dict[str, dict[str, Any]] = {}                         # 2.9.168 Setup 2 list (display only)

    def nm_extra(it_: dict[str, Any]) -> dict[str, Any]:
        return {"name": it_.get("name"), "rs": (it_.get("plus") or {}).get("rsRating"),
                "sector": (it_.get("plus") or {}).get("sectorKey") or it_.get("sector"), "marketOk": market.get("ok")}
    try:                                                              # 2.9.112: bars needed for the board's live record
        _bl = (_eod_read(BOARD_LOG_PATH) or {}).get("rows") or [] if BOARD_LOG_PATH.exists() else []
        _lv = ((_eod_read(ROOT / "live.json") or {}).get("board") or {}).get("log") or {} if (ROOT / "live.json").exists() else {}
        blog_syms = {r.get("symbol") for r in _bl if not r.get("closed")} | {e.get("symbol") for e in _lv.values() if isinstance(e, dict)}
    except Exception:
        blog_syms = set()
    ind_rank = pead_plus.industry_ranks(items)
    tr_ind: dict[str, list[dict[str, float]]] = {}                    # 2.9.165 industry / sector trend age (display only)
    tr_sec: dict[str, list[dict[str, float]]] = {}
    idx = load_index_cache()                                          # 2.9.89: NIFTY 500 above its 50 EMA
    mk = pead_plus.market_ok_by_date([str(x)[:10] for x in idx.get("dates") or []], idx.get("closes") or [])
    e50 = pead_plus._ema_series(idx.get("closes") or [], 50) if idx.get("closes") else []
    s2_index = {str(d_)[:10]: x for d_, x in zip(idx.get("dates") or [], idx.get("closes") or []) if safe_num(x)}
    market = {"asOf": str((idx.get("dates") or [None])[-1])[:10] if idx.get("dates") else None,
              "close": pead_plus._r2(idx["closes"][-1]) if idx.get("closes") else None, "ema50": pead_plus._r2(e50[-1]) if e50 else None,
              "ok": mk.get(str((idx.get("dates") or [None])[-1])[:10]) if idx.get("dates") else None, "index": idx.get("index")}
    for it in items:
        mc = safe_num(it.get("marketCapCr"))
        if mc is None or mc < pead_plus.DARVAS_MIN_MCAP_CR or not it.get("symbol"):
            continue
        ev = store.load(it.get("eventId"))
        if not ev:
            continue
        fr = event_nse_frame(ev, days)
        if fr is None or len(fr) < 22:
            continue
        scanned += 1
        col = lambda k: [None if x != x else float(x) for x in fr[k].tolist()]
        bars = ([d.date().isoformat() for d in fr["Date"]], col("Open"), col("High"), col("Low"), col("Close"), col("Volume"))
        current = _bars_current(bars[0][-1], latest)                   # 2.9.162: a frozen history says nothing about today
        try:                                                          # 2.9.168 Setup 2 (display only)
            s2_ = pead_plus.setup2_series(*bars, s2_index) if current else None
            if s2_:
                s2_series[it["symbol"]] = {**s2_, "ext": pead_plus.setup2_extremes(bars[0], bars[4], pead_plus.SETUP2["since"])}
        except Exception as exc:
            print(f"Setup 2 {it['symbol']}: {type(exc).__name__}: {exc}")
        row = pead_plus.darvas_radar({"symbol": it["symbol"], "name": it.get("name"),
                                      "sector": (it.get("plus") or {}).get("sectorKey") or it.get("sector"),
                                      "marketCapCr": mc, "eventId": it.get("eventId")}, *bars) if current else None
        if row:
            try:                                                      # 2.9.89 v2 setup on today's candle + tomorrow's live state
                st_ = pead_plus.darvas_v2_state(*bars)
                c_, h_ = bars[4], bars[2]
                n_ = len(c_)
                s50_ = sum(c_[-50:]) / 50 if n_ >= 50 else None
                row["v2"] = pead_plus.darvas_v2_setup(row["ema10"], row["ema20"], s50_, row.get("sma200"),
                                                      max(x for x in h_[-250:-1] if x is not None) if n_ > 1 else None,
                                                      bars[1][-1], h_[-1], bars[3][-1], c_[-1], True, market.get("ok"))
                row["live"] = st_
                if not prov and bars[0][-1] == latest:                # 2.9.143 near miss (review only)
                    nm_ = pead_plus.near_miss_row(latest, it["symbol"], "DARVAS_PB",
                                                  pead_plus.darvas_pb_misses(row, max(x for x in h_[-250:-1] if x is not None) if n_ > 1 else None),
                                                  c_[-1], (row["v2"] or {}).get("stop"), **nm_extra(it))
                    if nm_:
                        near_rows.append(nm_)
            except Exception as exc:
                print(f"Darvas v2 {it['symbol']}: {type(exc).__name__}: {exc}")
            rows.append(row)
        try:                                                          # 2.9.88 / 2.9.89 track records
            bt_trades += pead_plus.darvas_backtest_stock(it["symbol"], *bars)
            bt_v2 += pead_plus.darvas_backtest_v2(it["symbol"], *bars, mk)
        except Exception as exc:
            print(f"Darvas backtest {it['symbol']}: {type(exc).__name__}: {exc}")
        try:                                                          # 2.9.105 early-entry paper tests
            sig_ = pead_plus.early_darvas_signals(it["symbol"], *bars, mk)
            rd_ = str(it.get("reactionSession") or "")[:10]
            if it.get("resultsReleased") and rd_ >= pead_plus.EARLY_SINCE:
                sig_ += pead_plus.early_pead_signals(it["symbol"], *bars, rd_)
            early_sigs += sig_
            if sig_ or it["symbol"] in early_open or it["symbol"] in blog_syms:
                early_bars[it["symbol"]] = bars
        except Exception as exc:
            print(f"Early paper {it['symbol']}: {type(exc).__name__}: {exc}")
        try:                                                          # 2.9.109 gauge and tomorrow's buy board
            if current:
                pead_plus.breadth_add(breadth, *bars)
            d_, c_, v_ = bars[0], bars[4], bars[5]
            to_ = pead_plus._turnover_cr(c_, v_, len(c_) - 1)
            if current and to_ is not None and to_ >= pead_plus.EARLY_MIN_TURNOVER_CR and (c_[-1] or 0) >= 20:
                vs_ = [x for x in v_[-50:] if x]
                if len(vs_) >= 40:
                    vol50[it["symbol"]] = round(sum(vs_) / len(vs_))
            if it["symbol"] in vol50:                                   # 2.9.165 trend age: liquid members' closes by date
                tc_ = {dd: x for dd, x in zip(d_[-pead_plus.TREND_SESSIONS - 1:], c_[-pead_plus.TREND_SESSIONS - 1:]) if x}
                if it.get("industry"):
                    tr_ind.setdefault(str(it["industry"]), []).append(tc_)
                sk_ = (it.get("plus") or {}).get("sectorKey") or it.get("sector")
                if sk_:
                    tr_sec.setdefault(str(sk_), []).append(tc_)
            rd_ = str(it.get("reactionSession") or "")[:10]
            rsr_, ipct_ = (it.get("plus") or {}).get("rsRating"), ind_rank.get(str(it.get("industry") or ""))
            if it.get("resultsReleased") and rd_ in d_:                 # 2.9.112 evidence at the reaction day
                e_ = pead_plus.evidence_parts(d_, bars[2], c_, d_.index(rd_), rsr_, ipct_)
                if e_:
                    evid[str(it["symbol"]).upper()] = e_
            if it["symbol"] in vol50:
                b_ = pead_plus.board_evidence_base(d_, bars[2], c_, rsr_, ipct_)
                if b_:
                    ev_base[it["symbol"]] = b_
            if not prov and d_[-1] == latest and len(c_) > 60:          # 2.9.143 near misses (review only)
                b4_ = pead_plus.dv4_state(it["symbol"], *(x[:-1] for x in bars))
                if b4_:
                    m4_ = pead_plus.dv4_misses(b4_, {"price": c_[-1], "high": bars[2][-1], "low": bars[3][-1], "volume": v_[-1]})
                    nm_ = pead_plus.near_miss_row(latest, it["symbol"], "DARVAS_4", m4_, c_[-1], **nm_extra(it))
                    if nm_:
                        near_rows.append(nm_)
                if it.get("resultsReleased") and rd_ == d_[-1]:
                    va_ = [x for x in v_[-51:-1] if x]
                    ep_ = evid.get(str(it["symbol"]).upper())
                    mp_ = pead_plus.peg_misses({"open": bars[1][-1], "price": c_[-1], "high": bars[2][-1], "low": bars[3][-1],
                                                "volume": v_[-1]}, c_[-2], sum(va_) / len(va_) if len(va_) >= 40 else None,
                                               ep_["score"] if ep_ else None)
                    nm_ = pead_plus.near_miss_row(latest, it["symbol"], "PEG", mp_, c_[-1], **nm_extra(it))
                    if nm_:
                        near_rows.append(nm_)
            if it.get("resultsReleased") and rd_ == d_[-1]:
                d2_ = pead_plus.d2_candidate(it["symbol"], *bars, rd_, latest=latest)
                e2_ = evid.get(str(it["symbol"]).upper())
                if d2_ and (e2_ is None or e2_["score"] >= pead_plus.EVIDENCE_BOARD_MIN):
                    d2s.append({**d2_, "name": it.get("name"), "sector": (it.get("plus") or {}).get("sectorKey") or it.get("sector"),
                                "eventId": it.get("eventId"), "grade": ((it.get("plus") or {}).get("grade") or {}).get("tier"),
                                "evidence": e2_["score"] if e2_ else None})
            if it["symbol"] in vol50 and it.get("industry"):            # 2.9.133 industries heating up
                hs_ = pead_plus.heat_stock_state(*bars)
                if hs_:
                    ih_states[it["symbol"]], ih_ind[it["symbol"]] = hs_, str(it["industry"])
            if it["symbol"] in vol50:                                   # 2.9.127 Humble / Ziddi (display only)
                pt_ = pead_plus.pattern_state(*bars)
                if pt_:
                    patterns[it["symbol"]] = pt_
            st4_ = pead_plus.dv4_state(it["symbol"], *bars) if d_[-1] == latest else None
            if st4_:
                dv4s.append({**st4_, "sector": (it.get("plus") or {}).get("sectorKey") or it.get("sector")})
        except Exception as exc:
            print(f"Buy board {it['symbol']}: {type(exc).__name__}: {exc}")
    rs = pead_plus.darvas_sector_rs(heat)
    out = {"rev": DARVAS_REV, "asOf": latest, "provisional": prov, "eodRepairedAt": eod_repaired_at(days), "at": iso_now(), "scanned": scanned, "seconds": round(time.time() - started),
           "sessions": [d["date"].isoformat() for d in days[-pead_plus.DARVAS_KEEP_SESSIONS:]],
           "sectorRs": rs, "rows": pead_plus.darvas_finish_v2(pead_plus.darvas_finish(rows, rs)), "market": market, "rules": "v2",
           "backtest": pead_plus.darvas_backtest_summary(bt_v2), "patterns": patterns,
           "industryHeat": pead_plus.industry_heat(ih_states, ih_ind),
           **darvas_group_views(items, tr_ind, tr_sec, latest),
           "oldRule": {k: v for k, v in pead_plus.darvas_backtest_summary(bt_trades).items() if k not in ("recent", "open", "byMonth")}}
    try:                                                    # 2.9.168 Setup 2 (display only; cached with the scan)
        out["setup2"] = pead_plus.setup2_view(s2_series, {it["symbol"]: {"name": it.get("name"), "industry": it.get("industry"),
                                              "sector": (it.get("plus") or {}).get("sectorKey") or it.get("sector")}
                                              for it in items if it.get("symbol") in s2_series}, ind_rank, latest, prov)
        print(f"Setup 2: {len(out['setup2']['rows'])} on the list, {sum(1 for r in out['setup2']['rows'] if r['days'] == 1)} new")
    except Exception as exc:
        print(f"Setup 2 skipped: {type(exc).__name__}: {exc}")
    hl_: Any = []
    try:                                                    # 2.9.133 log every spark with its peers (February check)
        hl_ = json.loads(HEAT_LOG_PATH.read_text(encoding="utf-8")) if HEAT_LOG_PATH.exists() else []
        rsm_ = {it["symbol"]: (it.get("plus") or {}).get("rsRating") for it in items if it.get("symbol")}
        ch_, hl_ = pead_plus.heat_log_merge(hl_, out["industryHeat"], rsm_)
        if ch_ or not HEAT_LOG_PATH.exists():
            HEAT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            HEAT_LOG_PATH.write_text(json.dumps(hl_, separators=(",", ":")), encoding="utf-8")
    except Exception as exc:
        print(f"Industry heat log: {type(exc).__name__}: {exc}")
    if not prov:                                            # 2.9.143 February review: near misses + follow-up
        try:
            nlog_ = (_eod_read(NEAR_MISS_PATH) or {}) if NEAR_MISS_PATH.exists() else {}
            added_ = pead_plus.near_miss_merge(nlog_, near_rows)
            if added_ or not NEAR_MISS_PATH.exists():
                nlog_["note"] = ("Stocks that passed every buy rule of a setup at the close but one, and missed that one by a "
                                 "little (pead_plus near-miss bands). Logged for the February review only: no alerts, no trades.")
                json_dump_atomic(NEAR_MISS_PATH, nlog_, compact=True)
            n_fu_ = review_followup_update(days, idx, nlog_, hl_ if isinstance(hl_, list) else [])
            print(f"Review: {added_} near misses logged ({len(near_rows)} today), {n_fu_} follow-up horizons filled")
        except Exception as exc:
            print(f"Review logs skipped: {type(exc).__name__}: {exc}")
    for r in out["rows"]:                                   # 2.9.96: the next session's buy zone from the rule itself
        if r.get("watch"):
            r["next"] = pead_plus.darvas_next_zone(r.get("live") or {}, market.get("ok"))
    try:                                                    # 2.9.105 early-entry paper tests (owner, 5 Dec)
        ch_, out["earlyPaper"] = pead_plus.early_refresh(early_log, early_sigs, early_bars, now_ist().date().isoformat())
        if ch_ or not EARLY_PATH.exists():
            early_log["note"] = ("Paper record of the earlier entries from the 8-year backtest (pead_plus.early_refresh): "
                                 "PEAD result-day / day-2 close near the 52-week high, Darvas 4% day. Display only, no alerts.")
            json_dump_atomic(EARLY_PATH, early_log)
    except Exception as exc:
        print(f"Early paper skipped: {type(exc).__name__}: {exc}")
    try:                                                    # 2.9.109 (owner, 5 Dec: "yes to all")
        out["gauge"] = pead_plus.market_gauge(breadth, [str(x)[:10] for x in idx.get("dates") or []], idx.get("closes") or [])
        out["evidence"] = evid                                        # 2.9.112
        try:                                                          # 2.9.112: the board's live record
            blog_ = _eod_read(BOARD_LOG_PATH) if BOARD_LOG_PATH.exists() else {"since": None, "rows": []}
            blog_ = blog_ or {"rows": []}
            lv_ = _eod_read(ROOT / "live.json") if (ROOT / "live.json").exists() else {}
            added_ = pead_plus.board_log_merge(blog_, (lv_ or {}).get("board"))
            blog_["since"] = blog_.get("since") or ((lv_ or {}).get("board") or {}).get("date")
            out["boardLog"] = pead_plus.board_log_refresh(blog_, early_bars)
            json_dump_atomic(BOARD_LOG_PATH, blog_)
            print(f"Board log: {added_} new, {len(blog_.get('rows') or [])} logged")
        except Exception as exc:
            print(f"Board log skipped: {type(exc).__name__}: {exc}")
        out["buyBoard"] = {"asOf": latest, "d2": sorted(d2s, key=lambda r: (-(r.get("evidence") or 0), r["riskAtClosePct"])),
                           "dv4": dv4s, "vol50": vol50, "evBase": ev_base, "evidenceMin": pead_plus.EVIDENCE_BOARD_MIN,
                           "rules": {"d2MaxRisk": pead_plus.EARLY_PEAD_MAX_RISK_PCT, "dv4MaxRisk": pead_plus.EARLY_DV_MAX_RISK_PCT,
                                     "pegMaxRisk": pead_plus.PEG_MAX_RISK_PCT, "pegGap": pead_plus.PEG_GAP_PCT,
                                     "pegRvol": pead_plus.PEG_RVOL}}
        g_ = out["gauge"] or {}
        print(f"Market gauge: {g_.get('regime')} ({g_.get('above50Pct')}% above the 50-day, 4% ratio {g_.get('ratio10')}); "
              f"buy board: {len(d2s)} day-2, {len(dv4s)} Darvas 4% candidates, {len(vol50)} liquid")
    except Exception as exc:
        print(f"Market gauge skipped: {type(exc).__name__}: {exc}")
    json_dump_atomic(DARVAS_PATH, out)
    print(f"Darvas radar: {len(rows)} stocks from {scanned} scanned in {out['seconds']}s (as of {latest})")
    return out


def rebuild_plus_from_raw(store: EventStore, event: dict[str, Any], raw_root: Path = RAW_DIR,
                          any_source: bool = False) -> bool:
    """Recompute price analytics from the newest saved price payload (NSE OHLC
    preferred, BSE close-only fallback). Used when no fresh fetch happened, so
    stored events get engine-2.4 features without extra network calls."""
    candidates = []
    for base, kind in ((raw_root / "nse_price", "NSE"), (raw_root / "bse_price", "BSE")):
        for folder in _raw_folders_for(event, base):
            for f in folder.glob("*.json"):
                candidates.append((kind == "NSE", f.stat().st_mtime, f, kind))
    # 2.5.4: pick the payload with the LATEST session (file mtimes are all
    # equal after a git checkout, so "newest file" picked a random one).
    frame, source, best_key = None, None, None
    eod_info: dict[str, Any] = {"appended": 0, "filled": 0, "through": None, "ohlc": set()}
    sec_ = event.get("security") or {}
    nse_sym = normalize_symbol((event.get("security") or {}).get("nseSymbol"))
    for is_nse, _, f, kind in candidates:
        try:
            payload = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        if kind == "NSE" and not _payload_symbol_ok(payload, event.get("security") or {}):
            continue   # another company's prices (pre-2.5.4 lookup mix-up)
        if kind == "BSE" and not (event.get("security") or {}).get("bseCode"):
            continue   # BSE code removed as another company's (2.6.1)
        fr = nse_history_to_frame(payload) if kind == "NSE" else bse_history_to_frame(payload)
        if fr is None or fr.empty:
            continue
        # 2.9.93: compare payloads AFTER the end-of-day files extend them, so an NSE history (real
        # day ranges) that the EOD files carry to today beats a newer BSE close-only one. RADICO:
        # BSE ended 27 Nov, NSE 19 Nov; BSE won and its 28 Oct close (4178) differed from NSE's
        # (4135.1) by 1.04%, so the EOD range was not laid on and the plan waited a month.
        try:
            fr_x, info_x = overlay_eod(fr, sec_.get("nseSymbol"), sec_.get("bseCode"), load_eod(),
                                       prefer="bse" if kind == "BSE" else "nse")
        except Exception as exc:
            fr_x, info_x = fr, {"appended": 0, "filled": 0, "through": None, "ohlc": set()}
            print(f"EOD overlay {sec_.get('symbol')}: {type(exc).__name__}: {exc}")
        key = (fr_x["Date"].iloc[-1], is_nse, len(fr_x))
        if best_key is None or key > best_key:
            frame, source, best_key, eod_info = fr_x, f"{kind}_PRICE", key, info_x
    if frame is None or getattr(frame, "empty", True):
        return False
    released = boolish(store.value(event, "results_released")) is True
    reaction = parse_date(store.value(event, "reaction_session"))
    result_date = parse_date(store.value(event, "result_date"))
    wstart = parse_date(store.value(event, "reaction_window_start")) or reaction
    traded = released and session_closed(reaction)
    x = pead_plus.extended_features(frame, reaction, released=traded,
                                    q1_reaction_date=previous_quarter_reaction(store, event),
                                    q1_window_start=previous_quarter_window_start(store, event),
                                    q2_boundary=wstart or result_date, window_start=wstart)
    if not x:
        return False
    event["plus"] = {"price": {k: v for k, v in x.items() if k != "chart"}, "chart": x.get("chart"),
                     "priceSource": source, "computedAt": iso_now(), "replayedFromRaw": True,
                     "plusVersion": PLUS_VERSION, "corporateActions": frame.attrs.get("corporateActions"), "eodRev": EOD_REPLAY_REV,
                     "eod": {"appended": eod_info["appended"], "filled": eod_info["filled"]} if (eod_info["appended"] or eod_info["filled"]) else None}
    # Pre-result context (run-up, 52-week distance, turnover, last price) from
    # the same split-adjusted frame.
    m_all = price_metrics(frame, reaction or result_date, wstart)
    drop_stale_pre_result(store, event, m_all)
    for field in ("pre_result_5d_pct", "pre_result_10d_pct", "pre_result_20d_pct", "distance_52w_high_pct",
                  "last_price", "avg_turnover_20d_cr"):
        if m_all.get(field) is not None:
            store.force_field(event, field, m_all[field], source=source, note="replayed from saved price data")
    # OHLC from NSE fixes result-day high/low that were close-only before.
    range_from_eod = source != "NSE_PRICE" and reaction in eod_info["ohlc"]      # 2.9.51: a real range for a close-only history
    if traded and (source == "NSE_PRICE" or any_source or range_from_eod):
        if range_from_eod:
            source = "EOD_PRICE"
        m = price_metrics(frame, reaction, wstart)
        m.pop("_preResultStale", None)
        m.pop("_preResultGap", None)
        for field in ("result_day_low", "result_day_high", "result_day_return_pct", "result_day_rvol",
                      "post_result_hold_5d", "post_result_hold_10d", "box_high", "box_breakout"):
            if m.get(field) is not None:
                store.merge_field(event, field, m[field], source=source, note=f"replayed from saved {source}")
    return True


PLUS_VERSION = "2.9.48"   # bump to rebuild every stored chart/price analytic once


def replay_plus(store: EventStore) -> int:
    n = 0
    for event in store.all():
        plus = event.get("plus") or {}
        if not dashboard_activity(event):
            continue
        # 2.9.93: a close-only result-day range (BSE history) is re-read every run until the stored
        # end-of-day files give the reaction day's real high / low (ADANIPORTS, RADICO, MAHABANK sat
        # a month without entry levels although master/eod held their ranges).
        if plus.get("price") and plus.get("plusVersion") == PLUS_VERSION and not close_only_range(event):
            continue
        if rebuild_plus_from_raw(store, event):
            store.save(event)
            n += 1
    return n


SPLIT_FIELDS = ("result_day_low", "result_day_high", "box_high")


def rescale_split_levels(store: EventStore) -> int:
    """2.9.182: result-day levels saved before a split or bonus, put on today's price scale. A level read from the end-of-day
    files outranks the price history, so the adjusted history could not replace it (TECHM, 1:1 bonus on 30 Nov 2026: a
    result-day low of 1,690.10 against a price of 914.50). A level saved after the ex-date close is already adjusted."""
    n = 0
    for event in store.all():
        acts = (event.get("plus") or {}).get("corporateActions") or []
        session = parse_date(store.value(event, "reaction_session"))
        if not acts or session is None:
            continue
        changed = False
        for field in SPLIT_FIELDS:
            meta = (event.get("fields") or {}).get(field) or {}
            value, saved = safe_num(meta.get("value")), parse_datetime(meta.get("fetchedAt"))
            if value is None or saved is None or meta.get("status") != "OK":
                continue
            factor, last = 1.0, None
            for a in acts:
                ex, k = parse_date(a.get("date")), safe_num(a.get("factor"))
                if ex and k and ex > session and saved.astimezone(IST) < datetime(ex.year, ex.month, ex.day, 15, 30, tzinfo=IST):
                    factor, last = factor * k, ex
            if last is None:
                continue
            store.force_field(event, field, round2(value * factor), source=str(meta.get("source") or "DERIVED"), raw_ref=meta.get("rawRef"),
                              note=f"saved as {value:g} before the {last.isoformat()} split or bonus (x{factor:g})")
            changed = True
        if changed:
            store.save(event)
            n += 1
    return n


def replay_missing_reactions(store: EventStore, raw_root: Path = RAW_DIR) -> int:
    """2.9.43: measure a missing reaction from prices already saved, without
    waiting for the event's turn in the enrichment queue. Covers a reaction
    revoked after its filing time was corrected (MUTHOOTFIN) and companies
    declared late, whose session passed while they were still "scheduled".
    Tried once per stored last session; never for an undeclared result or a
    session that has not closed."""
    n = 0
    for event in store.all():
        if not dashboard_activity(event) or boolish(store.value(event, "results_released")) is not True:
            continue
        reaction = parse_date(store.value(event, "reaction_session"))
        stored = safe_num(store.value(event, "result_day_return_pct"))
        # An impossible stored reaction is re-measured too (GNRL -88.51%: a 10:1
        # split the adjuster of its day missed).
        if reaction is None or not session_closed(reaction) or (stored is not None and abs(stored) < 40):
            continue
        last = parse_date(((event.get("plus") or {}).get("price") or {}).get("last_session"))
        if last is None or last < reaction or event.get("reactionReplayAt") == last.isoformat():
            continue
        event["reactionReplayAt"] = last.isoformat()
        if rebuild_plus_from_raw(store, event, raw_root=raw_root, any_source=True) \
                and safe_num(store.value(event, "result_day_return_pct")) != stored:
            n += 1
        store.save(event)
    return n


def sector_universe(store: EventStore, events: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for e in events:
        if not dashboard_activity(e):
            continue
        px = (e.get("plus") or {}).get("price") or {}
        released = boolish(store.value(e, "results_released")) is True
        rows.append({
            "sectorKey": sector_key(e.get("security") or {}),
            "ret63": px.get("ret_63d_pct"),
            "released": released,
            "strength": pead_plus.earnings_strength(store.value(e, "revenue_yoy_pct"), store.value(e, "pat_yoy_pct"),
                                                    store.value(e, "pat_trend"), store.value(e, "margin_change_bps")) if released else None,
            "reaction": store.value(e, "result_day_return_pct"),
            "liquid": pead_plus.liquidity(store.value(e, "avg_turnover_20d_cr"), store.value(e, "last_price")).get("pass"),
        })
    return pead_plus.sector_stats(rows)


def score_all(store: EventStore) -> dict[str, Any]:
    stats = {"scored": 0, "highConviction": 0}
    events = store.all()
    sectors = sector_universe(store, events)
    stats["sectors"] = len(sectors)
    for event in events:
        try:
            d = score_event(store, event, sectors)
            stats["scored"] += 1
            stats["highConviction"] += int(d.get("highConviction") is True)
            store.save(event)
        except Exception:
            traceback.print_exc()
    return stats


# ---------------------------------------------------------------------------
# Publishing / compatibility layer
# ---------------------------------------------------------------------------


def meta_value(event: dict[str, Any], field: str) -> Any:
    meta = event.get("fields", {}).get(field)
    return meta.get("value") if isinstance(meta, dict) and meta.get("status") == "OK" else None


def event_to_data_row(event: dict[str, Any]) -> dict[str, Any]:
    sec = event.get("security", {})
    d = event.get("derived", {})
    period = event.get("period", {})
    released = boolish(meta_value(event, "results_released")) is True
    score8 = round((d.get("score") or 0) / 100 * 8, 1)
    result_date = meta_value(event, "result_date")
    pat_trend_value = meta_value(event, "pat_trend")
    rev_yoy = safe_num(meta_value(event, "revenue_yoy_pct"))
    pat_yoy = safe_num(meta_value(event, "pat_yoy_pct"))
    turnover = safe_num(meta_value(event, "avg_turnover_20d_cr"))
    revenue_cr = safe_num(meta_value(event, "revenue_cr"))
    pat_cr = safe_num(meta_value(event, "pat_cr"))

    if not released:
        earnings_accel = None
    else:
        earnings_accel = (
            rev_yoy is not None
            and rev_yoy >= REV_YOY_STRONG
            and (pat_trend_value == "TURNAROUND" or (pat_trend_value == "PROFIT_GROWTH" and pat_yoy is not None and pat_yoy >= PAT_YOY_STRONG))
        ) if (rev_yoy is not None and (pat_trend_value is not None or pat_yoy is not None)) else None

    earnings_quality = None
    if released and revenue_cr is not None and pat_cr is not None:
        earnings_quality = bool(revenue_cr > 0 and pat_cr > 0 and d.get("resultReality") != "LOW QUALITY")

    price_volume_pass = None
    if d.get("priceResponse") == "CONFIRMED":
        price_volume_pass = True
    elif d.get("priceResponse") == "NEGATIVE":
        price_volume_pass = False

    liquidity_pass = None if turnover is None else turnover >= LIQUIDITY_TURNOVER_CR_MIN
    priced_in = d.get("expectationReality") == "PRICED IN"
    allocation = 30 if d.get("highConviction") else (20 if (d.get("score") or 0) >= 55 else (10 if not released else 0))
    entry_signal = str(d.get("entrySignal") or ("WAIT_RESULT" if not released else "REVIEW_ONLY"))
    entry_trigger = entry_signal == "ENTRY_TRIGGERED" if released else None
    box_high = safe_num(meta_value(event, "box_high"))
    plus = d.get("plus") or {}
    plan = plus.get("plan") or {}
    mechanical_entry = safe_num(plan.get("entry"))
    actionable_entry = entry_signal in pead_plus.ACTIONABLE
    mechanical_sl = round2(plan.get("sl")) if actionable_entry else None
    mechanical_tsl = round2(plan.get("tslSwing")) if actionable_entry else None
    tracked_change = price_trail_change(event)
    price_trail = event.get("priceTrail") if isinstance(event.get("priceTrail"), list) else []

    checks = [
        {"label": "Results released", "value": released, "note": f"Persistent event state: {event.get('state')}"},
        {"label": f"Market cap > ₹{MIN_MCAP_CR:,.0f} Cr", "value": (safe_num(meta_value(event, "market_cap_cr")) >= MIN_MCAP_CR) if safe_num(meta_value(event, "market_cap_cr")) is not None else None, "note": f"₹{safe_num(meta_value(event, 'market_cap_cr')):,.0f} Cr" if safe_num(meta_value(event, "market_cap_cr")) is not None else "Unverified"},
        {"label": "Earnings acceleration", "value": earnings_accel, "note": (f"Revenue YoY {rev_yoy:+.1f}%; PAT {str(pat_trend_value or pat_yoy or 'pending')}" if rev_yoy is not None else "Growth data pending")},
        {"label": "Earnings quality", "value": earnings_quality, "note": (f"Revenue ₹{revenue_cr:.2f} Cr; PAT ₹{pat_cr:.2f} Cr" if revenue_cr is not None and pat_cr is not None else "Current-quarter financials pending")},
        {"label": "Cash flow", "value": None, "note": "Not a blocking PEAD v2 core gate; enrich separately when verified"},
        {"label": "Surprise", "value": None, "note": "No consensus feed; v2 uses verified earnings acceleration as the primary event-strength proxy"},
        {"label": "Post-result price/volume confirmation", "value": price_volume_pass, "note": f"Return {round2(meta_value(event, 'result_day_return_pct'))}; RVOL {round2(meta_value(event, 'result_day_rvol'))}"},
        {"label": "Liquidity", "value": liquidity_pass, "note": f"20D average turnover ₹{turnover:.1f} Cr" if turnover is not None else "Turnover pending"},
    ]

    fetch_errors = [
        f"{src}: {meta.get('error')}"
        for src, meta in (event.get("fetch") or {}).items()
        if isinstance(meta, dict) and meta.get("status") == "FAILED" and meta.get("error")
    ]

    return {
        "eventId": event.get("eventId"),
        "symbol": sec.get("symbol") or sec.get("nseSymbol") or sec.get("bseSymbol") or sec.get("bseCode") or "UNKNOWN",
        "sym": sec.get("symbol") or sec.get("nseSymbol"),
        "name": sec.get("name") or sec.get("symbol") or "Unknown",
        "sector": plus.get("sectorKey") or sec.get("sector") or sec.get("industry") or "—",
        "industry": next((v for v in (sec.get("basicIndustry"), sec.get("industry"), sec.get("sector"))
                          if str(v or "").strip() not in {"", "—", "-"} and v != plus.get("sectorKey")), None),
        "isin": sec.get("isin"),
        "bseCode": sec.get("bseCode"),
        "ticker": sec.get("yahooTicker"),
        "quarter": period.get("quarter") or fiscal_quarter(parse_date(period.get("end"))),
        "earningsPeriod": period.get("quarter") or fiscal_quarter(parse_date(period.get("end"))),
        "resultPeriodEnd": period.get("end"),
        "resultDate": result_date,
        "resultsReleased": released,
        "financialSource": (event.get("financialIntegrity") or {}).get("selectedSource") if released else None,
        "financialBasis": (event.get("financialIntegrity") or {}).get("basis") if released else None,
        "financialStatus": (event.get("financialIntegrity") or {}).get("status") if released else None,
        "financialIssues": (event.get("financialIntegrity") or {}).get("issues") if released else None,
        # 2.9.6: the filing carries only the six-month figure (no quarter).
        "halfYearOnly": bool(released and any("HALF_YEAR_ONLY" in ((s.get("validation") or {}).get("issues") or [])
                                              for s in (event.get("financialSnapshots") or {}).values())
                             and (event.get("financialIntegrity") or {}).get("selectedSource") is None),
        "revenueDefinition": (event.get("financialIntegrity") or {}).get("revenueDefinition") if released else None,
        "resultReleased": released,
        "peadStatus": event.get("state"),
        "bucket": "Post-results" if released else "Upcoming",
        "eventState": event.get("state"),
        "dataCompletenessPct": d.get("completenessPct"),
        "marketCapCr": round2(meta_value(event, "market_cap_cr")),
        "marketCapPass": (safe_num(meta_value(event, "market_cap_cr")) >= MIN_MCAP_CR) if safe_num(meta_value(event, "market_cap_cr")) is not None else None,
        "price": round2(meta_value(event, "last_price")),
        "lastPrice": round2(meta_value(event, "last_price")),
        "priceTimestamp": latest_price_timestamp(event) or event.get("updatedAt"),
        "priceTrackChangePct": tracked_change,
        "priceTrail": price_trail[-12:],
        "changePct": tracked_change,
        "revenueYoY": round2(meta_value(event, "revenue_yoy_pct")),
        "patYoY": round2(meta_value(event, "pat_yoy_pct")),
        "patYoYTurnaround": pat_trend_value == "TURNAROUND",
        "patYoYStatus": pat_trend_value,
        "patQoQ": round2(meta_value(event, "pat_qoq_pct")),
        "revenueQoQ": round2(meta_value(event, "revenue_qoq_pct")),
        "latestRevenueCr": round2(meta_value(event, "revenue_cr")),
        "latestPatCr": round2(meta_value(event, "pat_cr")),
        "reportedEps": round2(meta_value(event, "eps")),
        "preResult5dPct": round2(meta_value(event, "pre_result_5d_pct")),
        "preResult10dPct": round2(meta_value(event, "pre_result_10d_pct")),
        "preResultRunupPct": round2(meta_value(event, "pre_result_20d_pct")),
        "resultDayReturnPct": round2(meta_value(event, "result_day_return_pct")),
        "relativeVolume": round2(meta_value(event, "result_day_rvol")),
        "distanceFrom52wHighPct": round2(meta_value(event, "distance_52w_high_pct")),
        "avgTurnover20dCr": round2(meta_value(event, "avg_turnover_20d_cr")),
        "resultDayLow": None if close_only_range(event) else round2(meta_value(event, "result_day_low")),   # 2.9.44
        "resultDayHigh": None if close_only_range(event) else round2(meta_value(event, "result_day_high")),
        "holdAboveResultLow5d": meta_value(event, "post_result_hold_5d"),
        "holdAboveResultLow10d": meta_value(event, "post_result_hold_10d"),
        "darvasBoxHigh": round2(meta_value(event, "box_high")),
        "darvasBreakout": meta_value(event, "box_breakout"),
        "filingSession": meta_value(event, "filing_session"),
        "reactionSession": meta_value(event, "reaction_session"),
        # 2.9.2: NSE quotes P/E 0 for loss-makers; publish null, not 0.0.
        "trailingPE": round2(pe_) if (pe_ := safe_num(meta_value(event, "trailing_pe"))) is not None and pe_ > 0 else None,
        "forwardPE": round2(meta_value(event, "forward_pe")),
        "peg": round2(meta_value(event, "peg")),
        "roePct": round2(nonzero(meta_value(event, "roe_pct"))),
        "fcfYieldPct": round2(meta_value(event, "fcf_yield_pct")),
        "score": score8,
        "scoreText": f"{score8:g}/8",
        "checks": checks,
        "knownChecks": sum(c.get("value") is not None for c in checks),
        "earningsAccelerationPass": earnings_accel,
        "revenuePatPass": earnings_accel,
        "earningsEvidence": checks[2]["note"],
        "earningsQualityPass": earnings_quality,
        "qualityEvidence": checks[3]["note"],
        "cashFlowPass": None,
        "cashFlowEvidence": checks[4]["note"],
        "surprisePass": None,
        "surpriseEvidence": checks[5]["note"],
        "priceVolumePass": price_volume_pass,
        "technicalPass": price_volume_pass,
        "priceVolumeEvidence": checks[6]["note"],
        "liquidityPass": liquidity_pass,
        "liquidityEvidence": checks[7]["note"],
        "sectorTailwind": ((plus.get("sector") or {}).get("tailwind")),
        "pricedIn": priced_in,
        "candidateStatus": event.get("state"),
        "allocationPct": allocation,
        "entryTriggerPass": entry_trigger,
        "entryWatchPass": actionable_entry,
        "entrySignal": entry_signal,
        "entryDistancePct": round2(d.get("entryDistancePct")),
        "entry": round2(mechanical_entry) if actionable_entry else None,
        "entryTriggerPrice": round2(mechanical_entry),
        "sl": mechanical_sl,
        "tsl": mechanical_tsl,
        "liveStatus": event.get("state"),
        "liveError": "; ".join(fetch_errors[:3]) if fetch_errors else None,
        "evidence": f"Persistent v2 event · state {event.get('state')} · completeness {d.get('completenessPct', 0):.0f}%",
        "resultEvidence": f"Persistent v2 event · state {event.get('state')} · completeness {d.get('completenessPct', 0):.0f}%",
        "thesis": d.get("reasons") or [],
        "convictionScore": d.get("score"),
        "verdict": d.get("verdict"),
        "resultReality": d.get("resultReality"),
        "expectationReality": d.get("expectationReality"),
        "priceResponse": d.get("priceResponse"),
        "valuationReality": d.get("valuationReality"),
        "reasons": d.get("reasons") or [],
        "risks": d.get("risks") or [],
        "resultSource": field_source(event, "results_released"),
        "resultDataSource": field_source(event, "revenue_cr") or field_source(event, "pat_cr"),
        # 2.9.4: link the document whose figures are shown.
        "resultSourceUrl": (event.get("financialIntegrity") or {}).get("documentUrl") or meta_value(event, "xbrl_url"),
        "resultsEvidence": f"Persistent v2 event · state {event.get('state')} · completeness {d.get('completenessPct', 0):.0f}%",
        "sourceHealth": event.get("fetch") or {},
    }


def event_to_intelligence(event: dict[str, Any]) -> dict[str, Any]:
    row = event_to_data_row(event)
    d = event.get("derived", {})
    pat_display = row.get("patYoY")
    rr_reasons = list(d.get("reasons") or [])
    rr_risks = list(d.get("risks") or [])
    if row.get("patYoYStatus") == "TURNAROUND" and "PAT turned profitable versus a loss/zero base." not in rr_reasons:
        rr_reasons.insert(0, "PAT turned profitable versus a loss/zero base.")

    return {
        "eventId": row["eventId"],
        "symbol": row["symbol"],
        "name": row["name"],
        "sector": row["sector"],
        "quarter": row["quarter"],
        "resultDate": row["resultDate"],
        "resultsReleased": row["resultsReleased"],
        "financialSource": row.get("financialSource"),
        "financialBasis": row.get("financialBasis"),
        "financialStatus": row.get("financialStatus"),
        "financialIssues": row.get("financialIssues"),
        "halfYearOnly": row.get("halfYearOnly"),
        "resultDayLow": row.get("resultDayLow"),      # 2.9.9: Radar tab (base line)
        "eventState": row["eventState"],
        "dataCompletenessPct": row["dataCompletenessPct"],
        "baseScoreText": row["scoreText"],
        "convictionScore": row["convictionScore"] or 0,
        "verdict": row["verdict"],
        "resultReality": {"label": row["resultReality"], "reasons": rr_reasons, "risks": rr_risks},
        "expectationReality": {"label": row["expectationReality"], "reasons": [], "risks": []},
        "valuationReality": {
            "label": row["valuationReality"],
            "confidence": "NORMAL" if sum(row.get(k) is not None for k in ("trailingPE", "forwardPE", "peg", "roePct", "fcfYieldPct")) >= 3 else "LIMITED",
            "metrics": {
                "trailingPE": row["trailingPE"],
                "forwardPE": row["forwardPE"],
                "peg": row["peg"],
                "roePct": row["roePct"],
                "fcfYieldPct": row["fcfYieldPct"],
            },
            "reasons": [], "risks": [],
        },
        "priceResponse": {"label": row["priceResponse"], "points": 0},
        "priceContext": {
            "pre5dPct": row["preResult5dPct"],
            "pre10dPct": row["preResult10dPct"],
            "pre20dPct": row["preResultRunupPct"],
            "resultDayPct": row["resultDayReturnPct"],
            "relativeVolume": row["relativeVolume"],
            "distanceFrom52wHighPct": row["distanceFrom52wHighPct"],
            "lastClose": row["price"],
            "historyAvailable": any(row.get(k) is not None for k in ("preResult5dPct", "preResult10dPct", "preResultRunupPct", "resultDayReturnPct")),
            "trackedChangePct": row.get("priceTrackChangePct"),
            "updatedAt": row.get("priceTimestamp"),
            "trail": row.get("priceTrail") or [],
        },
        "fundamentalSnapshot": {
            "revenueYoYCalc": row["revenueYoY"],
            "patYoYCalc": pat_display,
            "patYoYTurnaround": row["patYoYTurnaround"],
            "patYoYStatus": row["patYoYStatus"],
            "revenueCr": row["latestRevenueCr"],
            "patCr": row["latestPatCr"],
            "eps": row["reportedEps"],
        },
        "entry": row["entry"],
        "entryTriggerPrice": row["entryTriggerPrice"],
        "entrySignal": row["entrySignal"],
        "entryDistancePct": row["entryDistancePct"],
        "sl": row["sl"],
        "tsl": row["tsl"],
        "revenueYoY": row["revenueYoY"],
        "patYoY": row["patYoY"],
        "patYoYTurnaround": row["patYoYTurnaround"],
        "patYoYStatus": row["patYoYStatus"],
        "patQoQ": row["patQoQ"],
        "reactionSession": row["reactionSession"],
        "reactionWindowStart": meta_value(event, "reaction_window_start"),
        "filingSession": row["filingSession"],
        "darvasBoxHigh": row["darvasBoxHigh"],
        "darvasBreakout": row["darvasBreakout"],
        "holdAboveResultLow5d": row["holdAboveResultLow5d"],
        "holdAboveResultLow10d": row["holdAboveResultLow10d"],
        "reasons": d.get("reasons") or [],
        "risks": d.get("risks") or [],
        "managementCommentary": None,
        "commentaryVerified": False,
        "industry": row.get("industry"),
        "marketCapCr": row.get("marketCapCr"),
        "avgTurnover20dCr": row.get("avgTurnover20dCr"),
        "plus": {k: v for k, v in (d.get("plus") or {}).items() if k != "price"} | {
            "price": {k: v for k, v in ((d.get("plus") or {}).get("price") or {}).items()},
            "chart": (event.get("plus") or {}).get("chart"),
            "priceSource": (event.get("plus") or {}).get("priceSource"),
        },
    }


def aggregate_health(store: EventStore, discovery_stats: dict[str, Any], enrichment_stats: dict[str, Any]) -> dict[str, Any]:
    events = store.all()
    all_rows = [event_to_data_row(e) for e in events]
    all_declared = [r for r in all_rows if r.get("resultsReleased") is True]

    active_events = [e for e in events if dashboard_activity(e)]
    active_rows = [event_to_data_row(e) for e in active_events]
    declared = [r for r in active_rows if r.get("resultsReleased") is True]
    financial = [r for r in declared if r.get("latestRevenueCr") is not None and r.get("latestPatCr") is not None]
    fin_status: dict[str, int] = {}
    for e in active_events:
        if boolish(meta_value(e, "results_released")) is True:
            st = (e.get("financialIntegrity") or {}).get("status") or "NOT_CHECKED"
            fin_status[st] = fin_status.get(st, 0) + 1
    reaction = [r for r in declared if r.get("resultDayReturnPct") is not None or r.get("relativeVolume") is not None]
    fully_scored = [r for r in declared if (r.get("dataCompletenessPct") or 0) >= 75]

    fetch_today = LOG_DIR / f"fetch_{now_ist().date().isoformat()}.jsonl"
    ok = failed = 0
    by_source: dict[str, dict[str, int]] = {}
    if fetch_today.exists():
        for line in fetch_today.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                rec = json.loads(line)
            except Exception:
                continue
            src = str(rec.get("source") or "UNKNOWN")
            by_source.setdefault(src, {"ok": 0, "failed": 0})
            if rec.get("status") == "OK":
                ok += 1
                by_source[src]["ok"] += 1
            else:
                failed += 1
                by_source[src]["failed"] += 1

    completeness_avg = (
        round(sum((r.get("dataCompletenessPct") or 0) for r in declared) / len(declared), 1)
        if declared else 0.0
    )
    live_period = live_reporting_period()
    return {
        "generatedAt": iso_now(),
        "engineVersion": ENGINE_VERSION,
        "livePeriodEnd": live_period.isoformat() if live_period else None,
        "liveQuarter": fiscal_quarter(live_period),
        "eventsTracked": len(all_rows),
        "activeDashboardEvents": len(active_rows),
        "archiveEvents": max(0, len(all_rows) - len(active_rows)),
        "activeResultsFiled": len(declared),
        "storedResultsFiled": len(all_declared),
        "resultsFiled": len(declared),
        "financialsParsed": len(financial),
        "financialsVerified": fin_status.get("VERIFIED", 0),
        "financialsFlagged": fin_status.get("FLAGGED", 0),
        "financialsNoSnapshot": fin_status.get("NO_VERIFIED_SNAPSHOT", 0) + fin_status.get("NOT_CHECKED", 0),
        "reactionReady": len(reaction),
        "fullyScored": len(fully_scored),
        "declaredCompletenessPct": completeness_avg,
        "fetchesOk": ok,
        "fetchesFailed": failed,
        "sources": by_source,
        "discovery": discovery_stats,
        "enrichment": enrichment_stats,
    }




def previous_health() -> dict[str, Any]:
    """Health of the last PUBLISHED feed.

    Regression: run_health.json is rewritten even when a run is blocked, so
    reading it first let the next hourly run compare against the blocked run
    and pass. The published data.json is the only valid baseline.
    """
    for path in (DATA_PATH, INTELLIGENCE_PATH, HEALTH_PATH):
        if not path.exists():
            continue
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            if path == HEALTH_PATH:
                return obj
            if isinstance(obj, dict) and isinstance(obj.get("health"), dict):
                return obj["health"]
        except Exception:
            pass
    return {}


def integrity_signature(revocations: list[dict[str, Any]]) -> str | None:
    """Stable fingerprint of a set of declaration revocations."""
    if not revocations:
        return None
    lines = sorted(
        f"{r.get('eventId')}|{','.join(sorted(x.split(':')[0] for x in r.get('reasons') or []))}" for r in revocations
    )
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:12]


def quality_gate(new_health: dict[str, Any], old_health: dict[str, Any], approved_signature: str | None = None) -> tuple[bool, list[str]]:
    reasons = []
    integrity = new_health.get("integrity") or {}
    signature = integrity.get("signature")
    baseline_approved = bool(signature and approved_signature and signature == approved_signature)
    # Folding a duplicate removes a row but no company: add folds back
    # before comparing with the previous publish.
    current_rows = int(new_health.get("activeDashboardEvents") or 0) + int(integrity.get("duplicatesMerged") or 0)
    current_declared = int(new_health.get("resultsFiled") or 0) + int(integrity.get("declaredMerged") or 0)
    old_rows = int(old_health.get("activeDashboardEvents") or old_health.get("eventsTracked") or 0)
    old_declared = int(old_health.get("resultsFiled") or 0)
    current_comp = float(new_health.get("declaredCompletenessPct") or 0)
    old_comp = float(old_health.get("declaredCompletenessPct") or 0)

    new_quarter = str(new_health.get("liveQuarter") or "")
    old_quarter = str(old_health.get("liveQuarter") or "")
    comparable_quarter = bool(new_quarter and old_quarter and new_quarter == old_quarter)

    if current_rows == 0:
        reasons.append("live current-quarter dashboard contains zero rows")

    # Row-count/completeness collapse checks are meaningful only inside the same
    # fiscal reporting quarter. On the first strict-quarter migration (or when
    # the market rolls from Q2 to Q3), a large count drop is intentional.
    if comparable_quarter:
        if old_rows >= 10 and current_rows < old_rows * 0.80 and not baseline_approved:
            msg = f"event count dropped from {old_rows} to {current_rows} (>20%)"
            if signature:
                msg += (f"; the integrity pass made {integrity.get('revoked', 0)} revocations/duplicate merges. "
                        f"Review logs/integrity_{now_ist().date().isoformat()}.json and re-run with "
                        f"--approve-baseline {signature} if they are correct")
            reasons.append(msg)
        if old_declared >= 5 and current_declared < old_declared * 0.80 and not baseline_approved:
            msg = f"declared-result count dropped from {old_declared} to {current_declared} (>20%)"
            if signature:
                msg += (f"; the integrity pass made {integrity.get('revoked', 0)} revocations/duplicate merges. "
                        f"Review logs/integrity_{now_ist().date().isoformat()}.json and re-run with "
                        f"--approve-baseline {signature} if the revocations are correct")
            reasons.append(msg)
        if old_declared >= 5 and old_comp >= 40 and current_comp < max(20, old_comp - 25) and not baseline_approved:
            reasons.append(f"declared completeness collapsed from {old_comp:.1f}% to {current_comp:.1f}%")
    if approved_signature and not baseline_approved:
        reasons.append(
            f"--approve-baseline {approved_signature} does not match this run's integrity signature "
            f"{signature or '(no revocations)'}; nothing was approved"
        )
    return len(reasons) == 0, reasons


ALERT_STATE_PATH = MASTER_DIR / "alert_state.json"   # 2.9.69: last regime label pushed
SHADOW_LOG_PATH = MASTER_DIR / "shadow_log.json"     # 2.9.71: entries with the grade they had that day


def notify_regime_change(regime: dict[str, Any] | None) -> None:
    """Pushes to ntfy (NTFY_TOPIC secret) when the regime label moves into or out of RISK-OFF.
    The label is remembered in master/alert_state.json; without a topic nothing is sent."""
    label = (regime or {}).get("label")
    if not label:
        return
    state = _eod_read(ALERT_STATE_PATH) or {} if ALERT_STATE_PATH.exists() else {}
    msg = pead_plus.regime_alert(state.get("regime"), regime)
    topic = (os.getenv("NTFY_TOPIC") or "").strip()
    if msg and topic:
        title, body, prio = msg
        r = requests.post("https://ntfy.sh/" + topic, data=body.encode("utf-8"), timeout=15,
                          headers={"Title": title.encode("utf-8"), "Priority": prio, "Tags": "warning" if prio == "high" else "ok"})
        print(f"Regime alert sent: {title} ({r.status_code})")
    if state.get("regime") != label:
        state.update(regime=label, regimeAt=iso_now())
        json_dump_atomic(ALERT_STATE_PATH, state)


def notify_gauge_change(gauge: dict[str, Any] | None) -> None:
    """2.9.109: a phone message when the market gauge moves (bull / mixed / bear); remembered in alert_state.json."""
    if not gauge or not gauge.get("regime"):
        return
    state = _eod_read(ALERT_STATE_PATH) or {} if ALERT_STATE_PATH.exists() else {}
    msg = pead_plus.gauge_alert(state.get("gauge"), gauge)
    if msg:
        print(f"Gauge alert: {msg[0]} (sent: {notify_owner(*msg)})")
    if state.get("gauge") != gauge["regime"]:
        state.update(gauge=gauge["regime"], gaugeAt=iso_now())
        json_dump_atomic(ALERT_STATE_PATH, state)


def notify_system_health(health: dict[str, Any], regime: dict[str, Any] | None) -> None:
    """2.9.87: a phone message when the system breaks (and when it is fixed); see pead_plus.health_alert_step."""
    state = _eod_read(ALERT_STATE_PATH) or {} if ALERT_STATE_PATH.exists() else {}
    msgs, new = pead_plus.health_alert_step(state.get("system"), pead_plus.system_problems(health, regime, now_ist().date()), iso_now())
    for title, body, prio in msgs:
        print(f"Health alert: {title}: {body} (sent: {notify_owner(title, body, prio)})")
    if new != (state.get("system") or {}):
        state["system"] = new
        json_dump_atomic(ALERT_STATE_PATH, state)


def holding_risk_messages(positions: list[dict[str, Any]], sent: list[str] | None) -> tuple[list[tuple[str, str, str, str]], list[str]]:
    """2.9.87, pure: open trades -> ([(key, title, body, prio)] not sent before, keys to keep).
    A held stock newly under surveillance / a tighter band; its result within 5 sessions (and
    again the session before)."""
    sent_set, keep, out = set(sent or []), [], []
    for v in positions or []:
        sym = str(v.get("symbol") or "").upper()
        sv = v.get("surveillance")
        if sv:
            key = f"{sym}:surv:{'|'.join(sv.get('tags') or [])}"
            keep.append(key)
            if key not in sent_set:
                out.append((key, f"{sym}: exchange {'surveillance' if sv.get('level') == 'BLOCK' else 'caution'} on a stock you hold",
                            f"{sv.get('text')} Your stop may not fill on a locked day; decide whether to keep the full position.",
                            "high" if sv.get("level") == "BLOCK" else "default"))
        nr = v.get("nextResult") or {}
        if nr.get("warn"):
            n = nr.get("sessions")
            key = f"{sym}:result:{nr.get('date')}" + (":last" if n is not None and n <= 1 else "")
            keep.append(key)
            if key not in sent_set:
                when = datetime.strptime(nr["date"], "%Y-%m-%d").strftime("%a %d %b")
                out.append((key, f"{sym} results on {when}" + (" (next session)" if n is not None and n <= 1 else f" ({n} sessions away)"),
                            f"You hold {sym}. A bad result can open far below your stop, and the stop cannot protect a gap. "
                            "Decide before then: hold through it, cut half, or exit.", "high" if n is not None and n <= 1 else "default"))
    return out, keep


def notify_holding_risks(positions: list[dict[str, Any]]) -> None:
    state = _eod_read(ALERT_STATE_PATH) or {} if ALERT_STATE_PATH.exists() else {}
    msgs, keep = holding_risk_messages(positions, state.get("holdingAlerts"))
    for key, title, body, prio in msgs:
        print(f"Holding alert {key}: sent {notify_owner(title, body, prio)}")
    keep = sorted(set(keep))
    if keep != (state.get("holdingAlerts") or []):
        state["holdingAlerts"] = keep
        json_dump_atomic(ALERT_STATE_PATH, state)


def publish(store: EventStore, health: dict[str, Any], *, force: bool = False, approved_signature: str | None = None) -> tuple[bool, list[str]]:
    old = previous_health()
    old.pop("qualityGate", None)
    ok, reasons = quality_gate(health, old, approved_signature)
    health["qualityGate"] = {"passed": ok, "reasons": reasons, "previous": old,
                             "approvedBaseline": approved_signature if ok and approved_signature else None}
    json_dump_atomic(HEALTH_PATH, health)
    if not ok and not force:
        return False, reasons

    stored_events = store.all()
    events = sorted(
        [e for e in stored_events if dashboard_activity(e)],
        key=lambda e: (
            parse_date(meta_value(e, "result_date")) or date.min,
            parse_date(e.get("period", {}).get("end")) or date.min,
            str(e.get("security", {}).get("symbol") or ""),
        ),
        reverse=True,
    )
    rows = [event_to_data_row(e) for e in events]
    items = [event_to_intelligence(e) for e in events]
    sectors = sector_universe(store, stored_events)
    index_cache = load_index_cache()
    as_of = (index_cache.get("dates") or [None])[-1]
    stale = not as_of or (now_ist().date() - date.fromisoformat(as_of)).days > 7
    regime = pead_plus.market_regime(None if stale else index_cache.get("closes"))
    if stale and as_of:
        regime["note"] = f"Index data is stale (last {as_of}); market regime not shown."
    regime["index"] = index_cache.get("index")
    regime["asOf"] = as_of
    try:                                                              # 2.9.64 smart money
        deliv = load_delivery()
        radar_deals = (_eod_read(HOLDINGS_WATCH_PATH) or {}).get("radarDeals") or [] if HOLDINGS_WATCH_PATH.exists() else []
        by_sym: dict[str, list] = {}
        for d_ in radar_deals:
            by_sym.setdefault(d_.get("symbol"), []).append(d_)
        for it in items:
            it["plus"]["smartMoney"] = pead_plus.smart_money(it.get("symbol"), it.get("reactionSession"), deliv,
                                                             by_sym.get(str(it.get("symbol") or "").upper()) or [])
        ins_by: dict[str, list] = {}
        for d_ in ((_eod_read(HOLDINGS_WATCH_PATH) or {}).get("insider") or [] if HOLDINGS_WATCH_PATH.exists() else []):
            ins_by.setdefault(d_.get("symbol"), []).append(d_)
        for it in items:                                               # 2.9.72
            it["plus"]["insider"] = pead_plus.insider_view(ins_by.get(str(it.get("symbol") or "").upper()) or [])
    except Exception as exc:
        print(f"Smart money skipped: {type(exc).__name__}: {exc}")
    try:                                                              # 2.9.66 concall verdicts
        notes = (_eod_read(MASTER_DIR / "concall_notes.json") or {}).get("symbols") or {}
        for it in items:
            it["plus"]["concallVerdict"] = pead_plus.concall_verdict(notes.get(str(it.get("symbol") or "").upper()),
                                                                      it.get("resultDate"))
    except Exception as exc:
        print(f"Concall notes skipped: {type(exc).__name__}: {exc}")
    try:                                                              # 2.9.76
        print(f"Earnings quality: {attach_earnings_quality(items)} results checked")
    except Exception as exc:
        print(f"Earnings quality skipped: {type(exc).__name__}: {exc}")
    try:                                                              # 2.9.73
        pead_plus.peer_readthrough(items)
    except Exception as exc:
        print(f"Peer read-through skipped: {type(exc).__name__}: {exc}")
    try:                                                              # 2.9.63
        pead_plus.rs_ratings(items)
        print(f"RS half size (rating under {pead_plus.RS_HALF_BELOW}): "
              f"{pead_plus.rs_size(items, now_ist().date().isoformat())} plans")                 # 2.9.103
        sector_heat = pead_plus.sector_heat(items)
    except Exception as exc:
        print(f"RS rating skipped: {type(exc).__name__}: {exc}")
        sector_heat = []
    timing = pead_plus.entry_timing_scorecard([e.get("tradeLog") for e in stored_events])
    card = pead_plus.scorecard([
        {"q1Return": (it["plus"].get("price") or {}).get("q1_reaction_return_pct"),
         "q1ToQ2": (it["plus"].get("price") or {}).get("q1_return_to_q2_pct"),
         "q1Setup": it["plus"].get("q1Setup")}
        for it in items
    ])
    try:                                                              # 2.9.62
        backtest = pead_plus.backtest_rules(pead_plus.backtest_trades(items))
        if backtest:                                                   # 2.9.67: how many logged entries it covers
            backtest["logged"] = sum(1 for it in items if (it["plus"].get("tradeLog") or {}).get("full")
                                     or (it["plus"].get("tradeLog") or {}).get("starter"))
    except Exception as exc:
        print(f"Backtest skipped: {type(exc).__name__}: {exc}")
        backtest = None
    try:                                                              # 2.9.19
        runup = pead_plus.runup_scorecard([
            {"runup20": (it.get("priceContext") or {}).get("pre20dPct"),
             "reaction": (it.get("priceContext") or {}).get("resultDayPct"),
             "sinceResult": (it["plus"].get("price") or {}).get("return_since_result_pct"),
             "sessions": (it["plus"].get("price") or {}).get("sessions_since_reaction"),
             "liquid": (it["plus"].get("liquidity") or {}).get("pass")}
            for it in items if it.get("resultsReleased")
        ])
    except Exception as exc:
        print(f"Run-up scorecard skipped: {type(exc).__name__}: {exc}")
        runup = None
    health["activeDashboardEvents"] = len(events)
    health["archiveEvents"] = max(0, len(stored_events) - len(events))

    data_payload = {
        "schemaVersion": SCHEMA_VERSION,
        "generatedAt": iso_now(),
        "scannerMode": "persistent-event-store-v2",
        "qualificationVersion": f"pead-core-v2-{ENGINE_VERSION}",
        "minMarketCapCr": MIN_MCAP_CR,
        "health": health,
        "livePeriodEnd": health.get("livePeriodEnd"),
        "liveQuarter": health.get("liveQuarter"),
        "stocks": rows,
    }
    counts = {
        "total": len(items),
        "resultsDeclared": sum(x.get("resultsReleased") is True for x in items),
        "genuineResults": sum(x.get("resultReality", {}).get("label") == "GENUINE" for x in items),
        "pricedIn": sum(x.get("expectationReality", {}).get("label") == "PRICED IN" for x in items),
        "highConviction": sum(x.get("verdict") == "HIGH-CONVICTION PEAD CANDIDATE" for x in items),
        "dataPending": sum(x.get("verdict") == "DATA PENDING — RESULT VERIFIED" for x in items),
        "entryWatch": sum(x.get("entrySignal") in pead_plus.ACTIONABLE for x in items),
        "entryTriggered": sum(str(x.get("entrySignal") or "").startswith("ENTRY_") for x in items),
        "liquid": sum((x["plus"].get("liquidity") or {}).get("pass") is True for x in items),
        "buckets": {code: sum(((x["plus"].get("bucket") or {}).get("code") == code) for x in items) for code in pead_plus.BUCKETS},
        "nearEntry": sum(x.get("entrySignal") == "NEAR_ENTRY" for x in items),
    }
    try:
        internals = json.loads(MARKET_INTERNALS_PATH.read_text(encoding="utf-8"))
    except Exception:
        internals = {}
    regime.update(pead_plus.market_internals(items, internals, now_ist().date()))
    pead_plus.peer_context(items, regime)
    pead_plus.sector_checklists(items, sectors, now_ist().date())   # 2.9.8
    try:                                                              # 2.9.23 RS vs sector index
        sidx = {k: v for k, v in (load_sector_indices().get("series") or {}).items() if v.get("dates")}
        sidx["NIFTY 500"] = {"dates": index_cache.get("dates") or [], "closes": index_cache.get("closes") or []}
        pead_plus.apply_sector_index_rs(items, sectors, sidx)
        regime["index1w"] = (pead_plus.index_returns(sidx["NIFTY 500"]) or {}).get("ret1w")
        _n5 = [safe_num(c) for c in (sidx["NIFTY 500"].get("closes") or []) if safe_num(c) is not None]   # 2.9.163 display
        regime["index1d"] = round((_n5[-1] / _n5[-2] - 1) * 100, 2) if len(_n5) >= 2 and _n5[-2] else None
        regime["strip"] = pead_plus.index_strip(sidx, STRIP_INDICES)                 # 2.9.142: display only
    except Exception as exc:
        print(f"Sector index RS skipped: {type(exc).__name__}: {exc}")
    pead_plus.sector_favour(items, sectors, regime, now_ist().date())   # 2.9.20
    try:                                                              # 2.9.30 theme tags
        themes = json.loads((MASTER_DIR / "themes.json").read_text(encoding="utf-8")).get("themes")
        pead_plus.theme_tags(items, themes)
    except Exception as exc:
        print(f"Theme tags skipped: {type(exc).__name__}: {exc}")
    for it_ in items:                                                 # 2.9.25 Radar grade (display only)
        if it_.get("resultsReleased"):
            try:
                lv = (it_.get("plus") or {}).get("live") or {}
                it_["plus"]["grade"] = pead_plus.radar_grade(it_, min_mcap_cr=MIN_MCAP_CR, last_price=lv.get("price"))
            except Exception as exc:
                print(f"Radar grade {it_.get('symbol')} skipped: {type(exc).__name__}: {exc}")
    industry_movers = None
    try:                                                              # 2.9.102 industry movers (display only)
        industry_movers = pead_plus.industry_movers(items, load_eod())
    except Exception as exc:
        print(f"Industry movers skipped: {type(exc).__name__}: {exc}")
    ep_paper = None
    try:                                                              # 2.9.103 gap-up result day (paper)
        ep_path = MASTER_DIR / "ep_log.json"
        ep_log = (_eod_read(ep_path) or {}) if ep_path.exists() else {}
        ep_changed, ep_paper = pead_plus.ep_refresh(ep_log, items, now_ist().date().isoformat())
        if ep_changed or not ep_path.exists():
            ep_log["note"] = ("Paper record of the gap-up result-day entry (pead_plus.ep_refresh): result day gapped up 5%+ "
                              "on 3x+ volume and closed in the upper half; bought at its close, stop 1% under its low, "
                              "the owner's exit rule, 0.25% costs. Display only.")
            json_dump_atomic(ep_path, ep_log)
    except Exception as exc:
        print(f"Gap-up paper record skipped: {type(exc).__name__}: {exc}")
    shadow = None
    darvas = None
    try:                                                              # 2.9.78 Darvas radar
        darvas = darvas_scan(store, items, sector_heat)
    except Exception as exc:
        print(f"Darvas radar skipped: {type(exc).__name__}: {exc}")
    try:                                                              # 2.9.112 evidence: grade cap, watch-only plans
        print(f"Evidence: {pead_plus.apply_evidence(items, (darvas or {}).get('evidence') or {})}")
        print(f"Weak hands: {pead_plus.apply_hands(items)} waiting plans watch only")          # 2.9.113
    except Exception as exc:
        print(f"Evidence skipped: {type(exc).__name__}: {exc}")
    try:                                                              # 2.9.109 PEAD waiting entries sized by the market
        n_ = pead_plus.regime_size(items, (darvas or {}).get("gauge"))
        print(f"Regime size: {((darvas or {}).get('gauge') or {}).get('regime')}, {n_} plans below full size")
    except Exception as exc:
        print(f"Regime size skipped: {type(exc).__name__}: {exc}")
    try:                                                              # 2.9.88 Darvas safety checks (every run)
        if darvas and darvas.get("rows"):
            nxt_dv = next_results_for(store, [r.get("symbol") for r in darvas["rows"]], now_ist().date())
            for r_ in darvas["rows"]:
                r_["surveillance"] = surveillance_for(r_.get("symbol"))
                r_["nextResult"] = nxt_dv.get(normalize_symbol(r_.get("symbol")))
                r_["noEntry"] = pead_plus.darvas_no_entry(r_) or None
    except Exception as exc:
        print(f"Darvas safety checks skipped: {type(exc).__name__}: {exc}")
    new_listings = None
    try:                                                              # 2.9.169 new-listing box breakouts
        new_listings = new_listings_scan()
        secs = {it.get("symbol"): ((it.get("plus") or {}).get("sectorKey") or it.get("sector")) for it in items}
        secs = {k: v for k, v in secs.items() if str(v or "").strip() not in {"", "—", "-"}}
        own = (_eod_read(NEWLIST_SECTOR_PATH) or {}) if NEWLIST_SECTOR_PATH.exists() else {}
        for r_ in (new_listings or {}).get("rows") or []:                # 2.9.176 for the page's one-trade-per-sector note
            r_["sector"] = secs.get(r_.get("symbol")) or (own.get(r_.get("symbol")) or {}).get("sector")      # 2.9.182 the exchange's own
    except Exception as exc:
        print(f"New listings skipped: {type(exc).__name__}: {exc}")
    setup2 = None
    try:                                                              # 2.9.168 Setup 2 (display only)
        setup2 = setup2_checks(store, (darvas or {}).get("setup2"), now_ist().date())
    except Exception as exc:
        print(f"Setup 2 checks skipped: {type(exc).__name__}: {exc}")
    try:                                                              # 2.9.71 shadow portfolio
        slog = _eod_read(SHADOW_LOG_PATH) or {} if SHADOW_LOG_PATH.exists() else {}
        if pead_plus.shadow_update(slog, items, now_ist().date()):
            json_dump_atomic(SHADOW_LOG_PATH, slog)
        shadow = pead_plus.shadow_view(slog, items)
        print(f"Grade at entry: {pead_plus.grade_at_entry(slog, items)} stocks")      # 2.9.110
    except Exception as exc:
        print(f"Shadow portfolio skipped: {type(exc).__name__}: {exc}")
    try:
        try:
            nxt = held_next_results(store, now_ist().date())           # 2.9.87
        except Exception as exc:
            print(f"Next results skipped: {type(exc).__name__}: {exc}")
            nxt = {}
        positions = position_views(items, now_ist().date(), nxt)    # 2.9.12
    except Exception as exc:
        print(f"Positions skipped: {type(exc).__name__}: {exc}")
        positions = []
    try:
        health["eodFile"] = eod_file_health()                                      # 2.9.161
        health["selfAudit"] = pead_plus.self_audit(items, regime, health, now_ist().date())
        json_dump_atomic(LOG_DIR / "self_audit.json", health["selfAudit"])
    except Exception as exc:   # the audit must never block publishing
        health["selfAudit"] = {"status": "FAIL", "checks": [{"check": "Self-audit ran", "status": "FAIL", "count": 1,
                                                            "examples": [f"{type(exc).__name__}: {exc}"], "note": ""}]}
    policy = {"rows": [], "events": [], "themes": [], "stocks": {}}
    try:                                                                # 2.9.136 policy & events (display + log)
        prow = ((_eod_read(POLICY_PATH) or {}).get("rows") or []) if POLICY_PATH.exists() else []
        pst = pead_plus.policy_theme_stocks(items)
        policy = {"rows": pead_plus.policy_page_rows(prow), "counts": pead_plus.policy_counts(prow), "events": pead_plus.events_view(now_ist().date().isoformat()),
                  "themes": [{k: th[k] for k in ("key", "label", "ind", "note")} for th in pead_plus.POLICY_THEMES],
                  "stocks": {k: [s["symbol"] for s in v[:12]] for k, v in pst.items()},
                  "feeds": ((_eod_read(POLICY_PATH) or {}).get("feeds")) if POLICY_PATH.exists() else None}
        plog = json.loads(POLICY_LOG_PATH.read_text(encoding="utf-8")) if POLICY_LOG_PATH.exists() else []
        ch_, plog = pead_plus.policy_log_merge(plog, prow, pst)
        if ch_ or not POLICY_LOG_PATH.exists():
            POLICY_LOG_PATH.write_text(json.dumps(plog, separators=(",", ":")), encoding="utf-8")
    except Exception as exc:
        print(f"Policy view skipped: {type(exc).__name__}: {exc}")
    try:                                                              # 2.9.157 price bands + next results (display)
        stock_info = stock_info_view(store, items, darvas, now_ist().date())
    except Exception as exc:
        print(f"Stock info skipped: {type(exc).__name__}: {exc}")
        stock_info = None
    intel_payload = {
        "schemaVersion": SCHEMA_VERSION,
        "stockInfo": stock_info,                                       # 2.9.157
        "policy": policy,                                              # 2.9.136
        "generatedAt": iso_now(),
        "version": f"PEAD Intelligence v2 {ENGINE_VERSION}",
        "health": health,
        "livePeriodEnd": health.get("livePeriodEnd"),
        "liveQuarter": health.get("liveQuarter"),
        "counts": counts,
        "regime": regime,
        "sectors": sorted(sectors.values(), key=lambda r: (-(r.get("relativeToMarket") or -999), r["sector"])),
        "scorecard": card | {"timing": timing, "runup": runup, "backtest": backtest},
        "sectorHeat": sector_heat,
        "industryMovers": industry_movers,                             # 2.9.102
        "epPaper": ep_paper,                                           # 2.9.103
        "earlyPaper": (darvas or {}).get("earlyPaper"),                # 2.9.105
        "market": (darvas or {}).get("gauge"),                         # 2.9.109 market gauge
        "buyBoard": (darvas or {}).get("buyBoard"),                    # 2.9.109 tomorrow's buy board (live job checks it)
        "boardLog": (darvas or {}).get("boardLog"),                    # 2.9.112 the board's live record
        "drivers": {"moves": pead_plus.driver_moves(((_eod_read(DRIVERS_PATH) or {}).get("hist") or {}) if DRIVERS_PATH.exists() else {},
                                                    dict(pead_plus.DRIVERS)),
                    "links": ((_eod_read(DRIVER_LINKS_PATH) or {}).get("links") or {}) if DRIVER_LINKS_PATH.exists() else {}},   # 2.9.122
        "catalysts": pead_plus.catalyst_view(
            ((_eod_read(CATALYST_PATH) or {}).get("rows") or []) if CATALYST_PATH.exists() else [],
            {str(it.get("eventId") or "").split("|")[0].upper(): it.get("symbol") for it in items if it.get("symbol")}),   # 2.9.120
        "shadow": shadow,
        "darvas": {k: v for k, v in darvas.items() if k not in ("earlyPaper", "gauge", "buyBoard", "evidence", "boardLog", "setup2")} if isinstance(darvas, dict) else darvas,
        "setup2": setup2,                                              # 2.9.168 trend leaders list (display only)
        "newListings": new_listings,                                   # 2.9.169 new-listing box breakouts
        "positions": positions,
        "closedPositions": (_closed_ := closed_positions()),          # 2.9.28
        "exitsVsRule": pead_plus.add_rule_exits(_closed_, items),       # 2.9.112 your exits vs the rule
        "closedSummary": pead_plus.closed_summary(closed_positions()),
        "closedNoPrice": closed_without_price(),                       # 2.9.182
        "holidays": [d_.isoformat() for d_ in sorted(load_holidays()) if now_ist().date() - timedelta(days=10) <= d_ <= now_ist().date() + timedelta(days=370)],
        "journal": (_journal_ := trade_journal_view(items, positions)),  # 2.9.61
        "discipline": discipline_view_of(_journal_),                     # 2.9.166 decision journal, discipline, skill or luck
        "review": review_view(items, positions, darvas if isinstance(darvas, dict) else None),   # 2.9.143 February review
        "globalMarkets": global_markets_view(),                       # 2.9.15
        "marketNote": holdings_notes(now_ist().date()).get("market"),   # 2.9.18
        "thresholds": {
            "liquidityTurnoverCr": pead_plus.LIQ_TURNOVER_CR, "liquidityMinPrice": pead_plus.LIQ_MIN_PRICE,
            "maxRiskPct": pead_plus.MAX_RISK_PCT, "minMarketCapCr": MIN_MCAP_CR, "strongRevYoY": pead_plus.STRONG_REV_YOY, "strongPatYoY": pead_plus.STRONG_PAT_YOY,
        },
        "items": items,
    }
    json_dump_atomic(DATA_PATH, data_payload)
    # The dashboard feed is compact (no indentation) to keep it light on mobile.
    json_dump_atomic(INTELLIGENCE_PATH, intel_payload, compact=True)
    try:                                                   # 2.9.69: push when the market turns risk-off (or back)
        notify_regime_change(intel_payload.get("regime"))
        notify_gauge_change(intel_payload.get("market"))                # 2.9.109
        notify_system_health(health, intel_payload.get("regime"))        # 2.9.87
        notify_holding_risks(intel_payload.get("positions") or [])     # 2.9.87
    except Exception as exc:
        print(f"Regime alert skipped: {type(exc).__name__}")
    try:                                                   # 2.9.54: the slim copy the page loads
        page_main, page_more = pead_plus.page_payload(intel_payload)
        json_dump_atomic(PAGE_MORE_PATH, page_more, compact=True)      # the rest first: page.json points at it
        json_dump_atomic(PAGE_PATH, page_main, compact=True)
    except Exception as exc:
        print(f"page.json not written: {type(exc).__name__}: {exc}")
    return True, []


# ---------------------------------------------------------------------------
# Self tests
# ---------------------------------------------------------------------------


def self_test() -> int:
    failures = []

    # Non-null merge and source precedence.
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        store = EventStore(Path(td) / "events")
        e = store.ensure_event(security={"symbol": "TEST", "nseSymbol": "TEST"}, period_end=date(2026, 9, 30))
        assert store.merge_field(e, "revenue_cr", 100, source="NSE_RESULTS_COMPARISON") is True
        assert store.merge_field(e, "revenue_cr", None, source="YAHOO_QUARTERLY") is False
        assert store.value(e, "revenue_cr") == 100
        assert store.merge_field(e, "revenue_cr", 90, source="YAHOO_QUARTERLY") is False
        assert store.value(e, "revenue_cr") == 100
        assert store.merge_field(e, "revenue_cr", 105, source="NSE_XBRL") is True
        assert store.value(e, "revenue_cr") == 105

    # Regression: a fully identified event must never become None.
    with tempfile.TemporaryDirectory() as td:
        troot = Path(td)
        store = EventStore(troot / "events")
        master = SymbolMaster(troot / "symbols.json")
        e = store.ensure_event(
            security={
                "symbol": "TESTBSE",
                "bseCode": "500001",
                "isin": "INE000A01001",
                "yahooTicker": "500001.BO",
            },
            period_end=date(2026, 9, 30),
        )
        identified = fill_security_identity(e, store, master, ctx=None)
        if not isinstance(identified, dict):
            failures.append("full-identity enrichment returned None")

        # Also verify malformed legacy fetch metadata is repaired rather than
        # crashing the error/fetch logger.
        identified["fetch"] = None
        store.record_fetch(identified, "ENGINE_TEST", ok=False, error="synthetic")
        if not isinstance(identified.get("fetch"), dict):
            failures.append("fetch metadata repair failed")

    # BSE-only identities must never invent an NSE Yahoo ticker.
    # This regression test must be independent of the persistent Yahoo
    # negative-cache.  A real prior 404 for 523343.BO is allowed to suppress
    # the ticker during normal operation, but it must not make the mapping
    # self-test fail.
    bse_event = {
        "eventId": "TESTBSE|2026-09-30",
        "security": {"symbol": "MICROSE", "bseCode": "523343"},
    }
    test_ticker = "523343.BO"
    negative_cache = _load_yahoo_negative_cache()
    saved_negative = negative_cache.pop(test_ticker, None)
    try:
        candidates = YahooAdapter(ctx=None)._ticker_candidates(bse_event)
        if candidates != [test_ticker]:
            failures.append(f"BSE-only Yahoo mapping wrong: {candidates}")
    finally:
        if saved_negative is not None:
            negative_cache[test_ticker] = saved_negative
        else:
            negative_cache.pop(test_ticker, None)

    # Active/archive selection regression: old periods must never consume
    # hourly network enrichment, while current and near-term events do.
    test_today = date(2026, 10, 7)
    old_event = {
        "eventId": "OLD|2021-03-31",
        "state": "RESULT_FILED",
        "period": {"end": "2021-03-31"},
        "fields": {
            "result_date": {"value": "2026-10-06"},
            "results_released": {"value": True},
        },
    }
    live_event = {
        "eventId": "LIVE|2026-09-30",
        "state": "RESULT_FILED",
        "period": {"end": "2026-09-30"},
        "fields": {
            "result_date": {"value": "2026-10-06"},
            "results_released": {"value": True},
        },
    }
    upcoming_event = {
        "eventId": "NEXT|2026-09-30",
        "state": "SCHEDULED",
        "period": {"end": "2026-09-30"},
        "fields": {"result_date": {"value": "2026-10-20"}},
    }
    if enrichment_activity(old_event, test_today)[0] is not False:
        failures.append("old fiscal period was not archived")
    if enrichment_activity(live_event, test_today)[0] is not True:
        failures.append("current filed result was not active")
    if enrichment_activity(upcoming_event, test_today)[0] is not True:
        failures.append("near-term upcoming event was not active")

    # PAT trend edge cases.
    cases = [
        ((55, -12), "TURNAROUND", None),
        ((-5, 10), "DETERIORATION", None),
        ((-8, -20), "LOSS_NARROWING", None),
        ((-20, -8), "LOSS_WIDENING", None),
        ((20, 10), "PROFIT_GROWTH", 100.0),
    ]
    for args, expected_label, expected_pct in cases:
        label, pct = pat_trend(*args)
        if label != expected_label or (expected_pct is not None and round(pct or 0, 1) != expected_pct):
            failures.append(f"PAT trend failed for {args}: got {(label, pct)}")

    # Reaction-session timing.
    dt_after = datetime(2026, 10, 7, 18, 30, tzinfo=IST)
    reaction, basis = reaction_session(dt_after, dt_after.date())
    if not (reaction > dt_after.date() and basis == "AFTER_CLOSE"):
        failures.append("after-close reaction session failed")

    # Fiscal quarter convention.
    if fiscal_quarter(date(2026, 9, 30)) != "Q2 FY27":
        failures.append("fiscal quarter mapping failed")

    # Quality gate protects against collapse.
    ok, reasons = quality_gate(
        {"eventsTracked": 20, "resultsFiled": 3, "declaredCompletenessPct": 60},
        {"eventsTracked": 30, "resultsFiled": 20, "declaredCompletenessPct": 70},
    )
    if ok or not reasons:
        failures.append("quality gate did not block collapse")

    # Valuation requires at least three genuine inputs; one PEG must not label attractive.
    with tempfile.TemporaryDirectory() as td:
        store = EventStore(Path(td) / "events")
        e = store.ensure_event(security={"symbol": "VALTEST", "nseSymbol": "VALTEST"}, period_end=date(2026, 9, 30))
        store.merge_field(e, "results_released", True, source="NSE_FINANCIAL_RESULTS")
        store.merge_field(e, "result_date", now_ist().date().isoformat(), source="NSE_FINANCIAL_RESULTS")
        store.merge_field(e, "revenue_yoy_pct", 25, source="NSE_RESULTS_COMPARISON")
        store.merge_field(e, "pat_trend", "PROFIT_GROWTH", source="DERIVED")
        store.merge_field(e, "pat_yoy_pct", 30, source="DERIVED")
        store.merge_field(e, "peg", 0.4, source="YAHOO_FUNDAMENTALS")
        d = score_event(store, e)
        if d.get("valuationReality") != "UNVERIFIED":
            failures.append("valuation accepted fewer than 3 genuine inputs")

    # Entry signal exposes a watch/trigger level without claiming a user fill.
    with tempfile.TemporaryDirectory() as td:
        store = EventStore(Path(td) / "events")
        e = store.ensure_event(security={"symbol": "ENTRYTEST", "nseSymbol": "ENTRYTEST"}, period_end=date(2026, 9, 30))
        for field, value, source in (
            ("results_released", True, "NSE_FINANCIAL_RESULTS"),
            ("result_date", now_ist().date().isoformat(), "NSE_FINANCIAL_RESULTS"),
            ("revenue_yoy_pct", 25, "NSE_RESULTS_COMPARISON"),
            ("pat_trend", "PROFIT_GROWTH", "DERIVED"),
            ("pat_yoy_pct", 35, "DERIVED"),
            ("pre_result_20d_pct", 4, "NSE_PRICE"),
            ("result_day_return_pct", 5, "NSE_PRICE"),
            ("result_day_rvol", 2, "NSE_PRICE"),
            ("reaction_session", (now_ist().date() - timedelta(days=7)).isoformat(), "DERIVED"),
            ("result_day_low", 95, "NSE_PRICE"),
            ("result_day_high", 98, "NSE_PRICE"),
            ("post_result_hold_5d", True, "NSE_PRICE"),
            ("box_high", 100, "NSE_PRICE"),
            ("box_breakout", False, "NSE_PRICE"),
            ("last_price", 99.5, "NSE_PRICE"),
            ("market_cap_cr", 5000, "YAHOO_FUNDAMENTALS"),
            ("avg_turnover_20d_cr", 10, "NSE_PRICE"),
            ("revenue_cr", 100, "NSE_RESULTS_COMPARISON"),
            ("pat_cr", 15, "NSE_RESULTS_COMPARISON"),
        ):
            store.merge_field(e, field, value, source=source)
        d = score_event(store, e)
        if d.get("entrySignal") != "NEAR_ENTRY":
            failures.append(f"entry watch signal missing: {d.get('entrySignal')}")
        plan = (d.get("plus") or {}).get("plan") or {}
        if plan.get("sl") != 94.05 or plan.get("entry") != 100:
            failures.append(f"plan levels wrong: {plan}")
        if safe_num(d.get("entryTriggerPrice")) is None:
            failures.append("entry trigger price missing")

    # Live-dashboard quarter isolation regression.
    q2_day = date(2026, 10, 7)
    if live_reporting_period(q2_day) != date(2026, 9, 30):
        failures.append("live reporting period should be Q2 FY27 / 2026-09-30")
    q2_event = {"period": {"end": "2026-09-30"}, "fields": {}, "state": "DISCOVERED"}
    q1_event = {"period": {"end": "2026-06-30"}, "fields": {}, "state": "PEAD_SCORED"}
    if not dashboard_activity(q2_event, q2_day):
        failures.append("Q2 FY27 event missing from live dashboard")
    if dashboard_activity(q1_event, q2_day):
        failures.append("Q1 FY27 leaked into Q2 FY27 live dashboard")
    if enrichment_activity(q1_event, q2_day)[0]:
        failures.append("Q1 FY27 leaked into Q2 FY27 hourly enrichment")

    if failures:
        print("SELF TEST FAILED")
        for x in failures:
            print(" -", x)
        return 1
    print("SELF TEST PASSED")
    print("✓ non-null merge")
    print("✓ source precedence")
    print("✓ full-identity event never becomes None")
    print("✓ malformed fetch metadata is repaired")
    print("✓ BSE-only symbols do not invent .NS tickers")
    print("✓ historical quarters are archived from hourly enrichment")
    print("✓ current/near-term events remain active")
    print("✓ PAT turnaround/deterioration logic")
    print("✓ after-hours reaction session")
    print("✓ Q2 FY27 fiscal-quarter mapping")
    print("✓ publish-collapse quality gate")
    print("✓ valuation requires 3 real inputs")
    print("✓ entry watch/trigger signal model")
    print("✓ active dashboard/archive separation")
    print("✓ strict current-quarter dashboard (Q1 archive / Q2 FY27 live)")
    return 0


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def write_integrity_report(stats: dict[str, Any], signature: str | None, *, dry_run: bool = False) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / f"integrity_{now_ist().date().isoformat()}{'_dryrun' if dry_run else ''}.json"
    json_dump_atomic(path, {"generatedAt": iso_now(), "signature": signature, "dryRun": dry_run, **stats})
    return path


def print_integrity_summary(stats: dict[str, Any], signature: str | None) -> None:
    print(f"Integrity: merged {stats.get('duplicatesMerged', 0)} duplicate events; checked {stats['checked']} declared events, re-verified {stats['reverified']}, "
          f"promoted {stats.get('promoted', 0)}, revoked {stats['revoked']}, post-result purged {stats['postResultPurged']}, "
          f"snapshots replayed {stats['snapshotsReplayed']}, financial snapshots applied {stats['financialsApplied']}")
    for r in stats.get("revocations", []):
        before = r.get("before") or {}
        print(f"  REVOKE {str(r.get('symbol') or ''):<14} {r['eventId']:<32} "
              f"filed={before.get('filing_timestamp')} reasons={','.join(r.get('reasons') or [])}")
    if signature:
        print(f"Integrity signature: {signature}")


def integrity_report(*, today: date | None = None) -> int:
    """Dry run: apply the integrity pass to a COPY of the event store, print the
    projected live counts and the signature needed to approve the baseline."""
    import shutil
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tmp_events = Path(td) / "events"
        shutil.copytree(EVENTS_DIR, tmp_events)
        store = EventStore(tmp_events)
        before = aggregate_health(store, {}, {})
        stats = integrity_pass(store, today=today)
        score_all(store)
        after = aggregate_health(store, {}, {})
    signature = integrity_signature(stats["revocations"])
    print_integrity_summary(stats, signature)
    published = previous_health()
    print("\nLive-quarter counts       published   store-now   after-repair")
    for key in ("resultsFiled", "financialsParsed", "financialsVerified", "financialsFlagged", "reactionReady", "fullyScored"):
        print(f"  {key:<24}{str(published.get(key, '—')):>10}{str(before.get(key, '—')):>12}{str(after.get(key, '—')):>15}")
    path = write_integrity_report(stats | {"projected": after, "storeBefore": before}, signature, dry_run=True)
    print(f"\nReport: {path.relative_to(ROOT)}")
    if signature:
        print(f"If every revocation above is correct, approve with:  python pead_v2.py --approve-baseline {signature}")
    return 0


def validate_xbrl_file(target: str, period_end: date) -> int:
    """Parse one XBRL instance (local path or URL) and print what was used."""
    if re.match(r"^https?://", target):
        ctx = SourceContext(raw=RawCache(), log=FetchLogger())
        blob, _ = XBRLParser(ctx)._fetch(target, "VALIDATE", "NSE_XBRL" if "nse" in target.lower() else "BSE_XBRL")
    else:
        blob = Path(target).read_bytes()
    docs = XBRLParser(SourceContext(raw=RawCache(), log=FetchLogger()))._documents(blob)
    parsed = parse_xbrl_financials(docs, period_end)
    validation = validate_financial_snapshot(parsed, "NSE_XBRL", period_end)
    print(json.dumps({"parsed": parsed, "validation": validation}, indent=2, default=str))
    return 0 if validation["status"] != "REJECTED" else 3


def validate_financials(limit: int = 30) -> int:
    """Live cross-source check (network): for current-quarter declared events,
    fetch XBRL, NSE comparison and BSE snapshot independently into a COPY of the
    store and report agreement. Nothing is published."""
    import shutil
    import tempfile
    rows = []
    with tempfile.TemporaryDirectory() as td:
        tmp_events = Path(td) / "events"
        shutil.copytree(EVENTS_DIR, tmp_events)
        store = EventStore(tmp_events)
        ctx = SourceContext(raw=RawCache(), log=FetchLogger())
        integrity_pass(store)
        events = [e for e in store.all() if dashboard_activity(e) and boolish(store.value(e, "results_released")) is True][:limit]
        for event in events:
            event["financialSnapshots"] = {}
            try:
                enrich_financials(event, store, ctx)
            except Exception as exc:
                event.setdefault("financialIntegrity", {})["error"] = f"{type(exc).__name__}: {exc}"
            integ = event.get("financialIntegrity") or {}
            for src, snap in (event.get("financialSnapshots") or {}).items():
                v = snap.get("values") or {}
                rows.append({
                    "symbol": event.get("security", {}).get("symbol"), "eventId": event["eventId"], "source": src,
                    "selected": src == integ.get("selectedSource"), "basis": snap.get("basis"),
                    "revenueCr": v.get("revenue_cr"), "patCr": v.get("pat_cr"), "revYoY": v.get("revenue_yoy_pct"),
                    "patTrend": v.get("pat_trend"), "status": (snap.get("validation") or {}).get("status"),
                    "issues": (snap.get("validation") or {}).get("issues"), "concepts": snap.get("concepts"),
                })
            if not event.get("financialSnapshots"):
                rows.append({"symbol": event.get("security", {}).get("symbol"), "eventId": event["eventId"],
                             "source": None, "status": "NO_SNAPSHOT", "fetch": event.get("fetch")})
    path = LOG_DIR / f"financial_validation_{now_ist().date().isoformat()}.json"
    json_dump_atomic(path, {"generatedAt": iso_now(), "rows": rows})
    print(f"{'SYMBOL':<14}{'SOURCE':<24}{'SEL':<5}{'BASIS':<14}{'REV CR':>10}{'PAT CR':>10}{'REV YOY':>9}  STATUS / ISSUES")
    for r in rows:
        print(f"{str(r.get('symbol') or ''):<14}{str(r.get('source') or '—'):<24}{('*' if r.get('selected') else ''):<5}"
              f"{str(r.get('basis') or ''):<14}{str(r.get('revenueCr') if r.get('revenueCr') is not None else '—'):>10}"
              f"{str(r.get('patCr') if r.get('patCr') is not None else '—'):>10}{str(r.get('revYoY') if r.get('revYoY') is not None else '—'):>9}"
              f"  {r.get('status')} {','.join(r.get('issues') or [])}")
    print(f"\nReport: {path.relative_to(ROOT)}")
    return 0


def run(*, skip_network: bool = False, force_publish: bool = False, approved_signature: str | None = None) -> int:
    EVENTS_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    MASTER_DIR.mkdir(parents=True, exist_ok=True)

    RUN_GUARD.reset()
    _SERIES_CALLS["n"] = 0
    store = EventStore()
    master = SymbolMaster()
    raw = RawCache()
    fetch_log = FetchLogger()
    ctx = SourceContext(raw=raw, log=fetch_log)

    migrated = bootstrap_from_v1(store, master)
    migrated_intel = bootstrap_from_v1_intelligence(store) if migrated else 0
    print(f"Bootstrap migrated {migrated} v1 data rows; intelligence gaps filled on {migrated_intel} events")

    # Pre-discovery integrity pass: deterministic over committed evidence, so
    # its signature is stable between a blocked run and the approving run.
    integrity_stats = integrity_pass(store, master=master)
    signature = integrity_signature(integrity_stats["revocations"])
    print_integrity_summary(integrity_stats, signature)
    write_integrity_report(integrity_stats, signature)
    # Revocations already written to the store by an earlier (blocked) run stay
    # pending until a publish succeeds, so the approval signature is stable even
    # if the event store was persisted between runs.
    pending: dict[str, Any] = {}
    if PENDING_INTEGRITY_PATH.exists():
        try:
            pending = json.loads(PENDING_INTEGRITY_PATH.read_text(encoding="utf-8"))
        except Exception:
            pending = {}
    if pending.get("signature"):
        if signature and signature != pending["signature"]:
            merged = {r["eventId"]: r for r in (pending.get("revocations") or []) + integrity_stats["revocations"]}
            integrity_stats["revocations"] = list(merged.values())
            signature = integrity_signature(integrity_stats["revocations"])
        elif not signature:
            signature = pending["signature"]
            integrity_stats["revocations"] = pending.get("revocations") or []
        integrity_stats["revoked"] = len(integrity_stats["revocations"])

    discovery_stats = {"skipped": True, "errors": []}
    enrichment_stats = {"skipped": True, "errors": []}
    if not skip_network:
        RUN_GUARD.deadline = DISCOVERY_BUDGET_SEC
        try:
            discovery_stats = discover_events(store, master, ctx)
        finally:
            RUN_GUARD.deadline = None
        print(f"Discovery done at {RUN_GUARD.elapsed() / 60:.1f} min", flush=True)
        try:                                                              # 2.9.122 global drivers
            refresh_drivers()
        except Exception as exc:
            print(f"Drivers: skipped ({type(exc).__name__})", flush=True)
        try:                                                              # 2.9.136 policy headlines
            policy_scan()
        except Exception as exc:
            print(f"Policy news: skipped ({type(exc).__name__})", flush=True)
        try:                                                              # 2.9.120 business news for the page
            RUN_GUARD.deadline = RUN_GUARD.elapsed() + 120          # a phase limit is in run-elapsed seconds
            catalyst_scan(store, ctx)
        except Exception as exc:
            print(f"Catalysts: skipped ({type(exc).__name__})", flush=True)
        finally:
            RUN_GUARD.deadline = None
        print("Discovery:", json.dumps(discovery_stats, default=str))
        enrichment_stats = enrich_events(store, master, ctx)
        print("Enrichment:", json.dumps(enrichment_stats, default=str))
        refresh_index_cache(ctx)
        try:
            refresh_sector_indices(store, ctx)                            # 2.9.23
        except Exception as exc:
            print(f"Sector indices skipped: {type(exc).__name__}: {exc}")
        _INDEX_CACHE_MEMO.clear()
        pead_plus.reset_index_series()                                    # 2.9.150: RS line uses the fresh index
        refresh_market_internals(ctx)
        print(f"Live quotes refreshed: {refresh_live_quotes(store, ctx)}")
        try:
            refresh_holdings_watch(store, ctx)                            # 2.9.15
        except Exception as exc:
            print(f"Holdings watch skipped: {type(exc).__name__}: {exc}")
        try:
            refresh_surveillance(ctx)                                     # 2.9.87
        except Exception as exc:
            print(f"Surveillance skipped: {type(exc).__name__}: {exc}")
        try:
            print("New-listing sectors:", refresh_newlist_sectors(store, ctx))       # 2.9.182
        except Exception as exc:
            print(f"New-listing sectors skipped: {type(exc).__name__}: {exc}")
        post = integrity_pass(store, master=master)
        if post["revoked"] or post["postResultPurged"]:
            print_integrity_summary(post, integrity_signature(post["revocations"]))

    print(f"Market caps repaired from saved quotes: {repair_quote_market_caps(store)}")   # 2.9.16
    if not skip_network:                                   # 2.9.51 daily end-of-day files
        try:
            print("End-of-day files:", refresh_eod())
        except Exception as exc:
            print(f"End-of-day files skipped: {type(exc).__name__}: {exc}")
    try:
        print(f"Histories brought up to date from end-of-day files: {replay_eod(store)}")
    except Exception as exc:
        print(f"End-of-day replay skipped: {type(exc).__name__}: {exc}")
    replayed = replay_plus(store)
    print(f"Analytics replayed from saved price files for {replayed} events")
    try:                                                   # 2.9.57: keep the repository from growing
        print("Superseded price histories removed:", prune_price_raw(store))
    except Exception as exc:
        print(f"Price history pruning skipped: {type(exc).__name__}: {exc}")
    print(f"Reactions measured from saved prices: {replay_missing_reactions(store)}")   # 2.9.43
    try:
        print(f"Result-day levels put on the scale after a split or bonus: {rescale_split_levels(store)}")      # 2.9.182
    except Exception as exc:
        print(f"Split levels skipped: {type(exc).__name__}: {exc}")
    score_stats = score_all(store)
    print("Scoring:", score_stats)

    health = aggregate_health(store, discovery_stats, enrichment_stats)
    health["bootstrapMigrated"] = migrated
    health["bootstrapIntelligenceFilled"] = migrated_intel
    health["scoreStats"] = score_stats
    health["runGuard"] = RUN_GUARD.summary()
    # Install check (2.6.0): every file must come from the same release.
    plus_v = getattr(pead_plus, "MODULE_VERSION", "missing")
    health["installCheck"] = {"engine": ENGINE_VERSION, "pead_plus": plus_v,
                              "ok": plus_v == ENGINE_VERSION,
                              "nseLibrary": nse_library_check(NSE, _nse_version())}   # 2.9.83
    health["integrity"] = {
        "signature": signature,
        "checked": integrity_stats["checked"],
        "reverified": integrity_stats["reverified"],
        # Declaration revocations only; duplicate folds and identity repairs
        # are reported separately (2.5.4) so the health tile is not alarming.
        "revoked": sum(1 for r in integrity_stats["revocations"]
                       if not any(str(x).startswith(("DUPLICATE_MERGED_INTO", "IDENTITY_REPAIRED")) for x in r.get("reasons") or [])),
        "identityRepaired": sum(1 for r in integrity_stats["revocations"]
                                if any(str(x).startswith("IDENTITY_REPAIRED") for x in r.get("reasons") or [])),
        "postResultPurged": integrity_stats["postResultPurged"],
        "financialsApplied": integrity_stats["financialsApplied"],
        # Duplicate folds shrink the row count without losing any company;
        # the quality gate discounts them (2.5.3).
        # Only folds of events that existed before this run (i.e. were in the
        # last published baseline) are added back by the quality gate.
        "duplicatesMerged": int(integrity_stats.get("duplicatesMerged") or 0),
        "declaredMerged": int(integrity_stats.get("declaredMerged") or 0),
    }
    published, reasons = publish(store, health, force=force_publish, approved_signature=approved_signature)
    if published:
        if PENDING_INTEGRITY_PATH.exists():
            PENDING_INTEGRITY_PATH.unlink()
        print("PUBLISHED data.json and intelligence.json")
        print(json.dumps(health, indent=2, default=str))
        return 0
    if signature:
        json_dump_atomic(PENDING_INTEGRITY_PATH, {"signature": signature, "since": iso_now(),
                                                  "revocations": integrity_stats["revocations"]})
    print("PUBLISH BLOCKED — last known good files kept")
    for reason in reasons:
        print(" -", reason)
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description="PEAD persistent event engine v2")
    parser.add_argument("--self-test", action="store_true", help="run deterministic unit-style checks")
    parser.add_argument("--skip-network", action="store_true", help="bootstrap/score/publish without external fetching")
    parser.add_argument("--force-publish", action="store_true", help="override quality gate (manual recovery only)")
    parser.add_argument("--integrity-report", action="store_true",
                        help="dry run: show which declarations the integrity pass would revoke and the approval signature")
    parser.add_argument("--approve-baseline", metavar="SIGNATURE",
                        help="publish even though declared counts drop, ONLY if the revocation set matches this signature")
    parser.add_argument("--validate-financials", action="store_true",
                        help="network: cross-check XBRL / NSE / BSE financials for live declared events (no publish)")
    parser.add_argument("--validate-xbrl", metavar="PATH_OR_URL", help="parse a single XBRL file/URL and print the result")
    parser.add_argument("--period", metavar="YYYY-MM-DD", help="period end for --validate-xbrl (default: live quarter)")
    parser.add_argument("--limit", type=int, default=30, help="max events for --validate-financials")
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if args.integrity_report:
        return integrity_report()
    if args.validate_xbrl:
        return validate_xbrl_file(args.validate_xbrl, parse_date(args.period) or live_reporting_period())
    if args.validate_financials:
        return validate_financials(args.limit)
    return run(skip_network=args.skip_network, force_publish=args.force_publish, approved_signature=args.approve_baseline)


if __name__ == "__main__":
    raise SystemExit(main())
