p='pead_v2.py'; s=open(p).read()
anchor = 'HOLDINGS_WATCH_PATH = MASTER_DIR / "holdings_watch.json"   # 2.9.15'
add = '''SURVEILLANCE_PATH = MASTER_DIR / "surveillance.json"   # 2.9.87: NSE ASM / GSM / ESM lists and price bands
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
    if not _due(cache.get("checkedAt"), SURVEILLANCE_EVERY_MIN) and cache.get("date") == now_ist().date().isoformat():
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
    held = held_symbols()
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


'''
assert s.count(anchor)==1; s=s.replace(anchor, add+anchor,1)

a = '''    if _small and plan.get("signal") in pead_plus.LIVE_PLAN_SIGNALS:
        plan = dict(_below)
    if not close_only_range(event):'''
b = '''    if _small and plan.get("signal") in pead_plus.LIVE_PLAN_SIGNALS:
        plan = dict(_below)
    # 2.9.87: exchange surveillance (GSM / ESM / ASM stage II+ / 2% band / BZ) blocks a new entry
    _surv = surveillance_for(sec.get("nseSymbol"), sec.get("symbol"))
    _blocked = {"signal": "SURVEILLANCE", "stage": None, "surveillance": True, "why": (_surv or {}).get("text") or ""}
    if (_surv or {}).get("level") == "BLOCK" and plan.get("signal") in pead_plus.LIVE_PLAN_SIGNALS:
        plan = dict(_blocked)
    if not close_only_range(event):'''
assert s.count(a)==1; s=s.replace(a,b,1)
a = '''    if _small and plan.get("signal") in pead_plus.LIVE_PLAN_SIGNALS:   # 2.9.82: an entry logged before 2.9.81 is not held either
        plan = dict(_below)
'''
assert s.count(a)==1; s=s.replace(a, a + '''    if (_surv or {}).get("level") == "BLOCK" and plan.get("signal") in pead_plus.LIVE_PLAN_SIGNALS:
        plan = dict(_blocked)
''',1)
a = '''        "deliveryPct": store.value(event, "delivery_pct"),
        "concall": event.get("concall"),'''
assert s.count(a)==1; s=s.replace(a, '''        "deliveryPct": store.value(event, "delivery_pct"),
        "surveillance": _surv,                                     # 2.9.87
        "concall": event.get("concall"),''',1)

a = "def position_views(items: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:"
assert s.count(a)==1; s=s.replace(a, "def position_views(items: list[dict[str, Any]], today: date, next_results: dict[str, Any] | None = None) -> list[dict[str, Any]]:",1)
a = '''        view["rsSector"] = ((it or {}).get("plus") or {}).get("rsSector")     # 2.9.23
        views.append(view)'''
assert s.count(a)==1; s=s.replace(a, '''        view["rsSector"] = ((it or {}).get("plus") or {}).get("rsSector")     # 2.9.23
        view["surveillance"] = surveillance_for(p_["symbol"])                 # 2.9.87
        view["nextResult"] = (next_results or {}).get(normalize_symbol(p_["symbol"]))
        views.append(view)''',1)
a = '''        positions = position_views(items, now_ist().date())         # 2.9.12'''
assert s.count(a)==1; s=s.replace(a, '''        try:
            nxt = held_next_results(store, now_ist().date())           # 2.9.87
        except Exception as exc:
            print(f"Next results skipped: {type(exc).__name__}: {exc}")
            nxt = {}
        positions = position_views(items, now_ist().date(), nxt)    # 2.9.12''',1)

a = '''        try:
            refresh_holdings_watch(store, ctx)                            # 2.9.15
        except Exception as exc:
            print(f"Holdings watch skipped: {type(exc).__name__}: {exc}")'''
assert s.count(a)==1; s=s.replace(a, a + '''
        try:
            refresh_surveillance(ctx)                                     # 2.9.87
        except Exception as exc:
            print(f"Surveillance skipped: {type(exc).__name__}: {exc}")''',1)

a = '''        notify_regime_change(intel_payload.get("regime"))'''
assert s.count(a)==1; s=s.replace(a, a + '''
        notify_system_health(health, intel_payload.get("regime"))        # 2.9.87
        notify_holding_risks(intel_payload.get("positions") or [])     # 2.9.87''',1)
a = "def publish(store: EventStore, health: dict[str, Any], *, force: bool = False, approved_signature: str | None = None) -> tuple[bool, list[str]]:"
b = '''def notify_system_health(health: dict[str, Any], regime: dict[str, Any] | None) -> None:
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


''' + a
assert s.count(a)==1; s=s.replace(a,b,1)
open(p,'w').write(s)

# live_prices
p='live_prices.py'; s=open(p).read()
a='''    if ((page.get("regime") or {}).get("label")) == "RISK-OFF":'''
assert s.count(a)==1; s=s.replace(a, '''    sv = plus.get("surveillance") or {}                                   # 2.9.87
    if sv.get("tags"):
        out.append(("exchange surveillance: " if sv.get("level") == "BLOCK" else "exchange caution: ") + ", ".join(sv["tags"]))
''' + a,1)
a='''def main() -> int:
    if not p.upstox_token():
        print("UPSTOX_TOKEN is not set: no live prices.")
        return 0'''
b='''# ---------------------------------------------------------------------------
# 2.9.87 (owner: "alert when the system breaks"): the live job reports its own
# failures and a page that stopped updating. Each health key is sent once a day.
# ---------------------------------------------------------------------------
PAGE_STALE_MIN = int(os.getenv("PAGE_STALE_MIN", "90"))
FAIL_ROUNDS = 3


def page_age_min(page: dict, now: datetime) -> float | None:
    try:
        t = datetime.fromisoformat(str(page.get("generatedAt")).replace("Z", "+00:00"))
        return (now - t).total_seconds() / 60
    except (TypeError, ValueError):
        return None


def health_messages(now: datetime, page: dict, fails: int, last_error: str = "") -> list[tuple[str, str, str, str]]:
    """Pure: (key, title, body, prio) for the live job's own health."""
    out = []
    age = page_age_min(page, now)
    if age is not None and age > PAGE_STALE_MIN and market_open(now):
        out.append(("health:page", "PEAD page not updating",
                    f"The scan last published {age / 60:.1f} hours ago. Results, plans and stops on the page are old; "
                    "check the scan before trading on it.", "high"))
    if fails >= FAIL_ROUNDS:
        out.append(("health:prices", "Live prices failing",
                    f"{fails} price checks in a row failed ({last_error or 'unknown error'}). Exit and entry alerts are not "
                    "running until it recovers.", "high"))
    return out


def _sent_today() -> set[str]:
    try:
        prev = json.loads(LIVE_PATH.read_text(encoding="utf-8")).get("alerts") or {}
        if prev.get("date") == datetime.now(IST).date().isoformat():
            return set(prev.get("sent") or [])
    except (OSError, ValueError, AttributeError):
        pass
    return set()


def report_once(key: str, title: str, body: str, topic: str | None) -> None:
    """A health message outside the price loop, once a day (recorded in live.json)."""
    sent = _sent_today()
    if key in sent or not (topic or tg.configured()):
        return
    if send_alerts([(key, title, body, "high")], sent, topic):
        try:
            doc = json.loads(LIVE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        doc["alerts"] = {"date": datetime.now(IST).date().isoformat(), "sent": sorted(sent | {key})}
        LIVE_PATH.write_text(json.dumps(doc, separators=(",", ":")) + "\\n", encoding="utf-8")
        push(datetime.now(IST))


def main() -> int:
    if not p.upstox_token():
        print("UPSTOX_TOKEN is not set: no live prices.")
        if market_open(datetime.now(IST)):
            report_once("health:upstox-missing", "Live prices off: no Upstox token",
                        "The UPSTOX_TOKEN secret is empty, so live prices and exit / entry alerts are off. "
                        "Add a new token in the repo's Actions secrets.", (os.getenv("NTFY_TOPIC") or "").strip() or None)
        return 0'''
assert s.count(a)==1; s=s.replace(a,b,1)
a='''        try:
            prices = p.upstox_ltp(list(watch.items()))
            if topic or tg.configured():
                new = send_alerts(alerts_for(_PAGE, prices), sent, topic)'''
assert s.count(a)==1; s=s.replace(a, '''        try:
            prices = p.upstox_ltp(list(watch.items()))
            fails, last_error = 0, ""
            if topic or tg.configured():
                new = send_alerts(alerts_for(_PAGE, prices) + health_messages(now, _PAGE, 0), sent, topic)''',1)
a='''        except PermissionError as exc:
            print(f"{exc}. Stopping.")
            return 1
        except Exception as exc:
            print(f"{now:%H:%M} IST: {type(exc).__name__}: {exc}")'''
assert s.count(a)==1; s=s.replace(a, '''        except PermissionError as exc:
            print(f"{exc}. Stopping.")
            report_once("health:upstox-token", "Live prices stopped: Upstox token rejected",
                        "Upstox refused the token (expired or revoked), so live prices and exit / entry alerts stopped. "
                        "Create a new token and update the UPSTOX_TOKEN secret.", topic)
            return 1
        except Exception as exc:
            print(f"{now:%H:%M} IST: {type(exc).__name__}: {exc}")
            fails, last_error = fails + 1, type(exc).__name__
            if topic or tg.configured():
                sent.update(send_alerts(health_messages(now, _PAGE, fails, last_error), sent, topic))''',1)
a='''    print(f"Watching {len(watch)} stocks. Phone alerts: {'on' if topic else 'off (NTFY_TOPIC not set)'}.")'''
assert s.count(a)==1; s=s.replace(a, '''    fails, last_error = 0, ""
''' + a,1)
open(p,'w').write(s)

p='telegram_bot.py'; s=open(p).read()
a='''    sym, _, kind = key.partition(":")
    row = []'''
assert s.count(a)==1; s=s.replace(a, '''    sym, _, kind = key.partition(":")
    if sym == "health":                                        # 2.9.87 system messages: no buttons
        return []
    row = []''',1); open(p,'w').write(s)

p='.github/workflows/scan.yml'; s=open(p).read()
a='''          NTFY_TOPIC: ${{ secrets.NTFY_TOPIC }}       # 2.9.69: market regime push; never printed
        run: |
          APPROVE='''
assert s.count(a)==1; s=s.replace(a, '''          NTFY_TOPIC: ${{ secrets.NTFY_TOPIC }}       # 2.9.69: market regime push; never printed
          TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}   # 2.9.87: system / holding alerts; never printed
          TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID }}
        run: |
          APPROVE=''',1)
s=s.rstrip("\n")+'''

      # 2.9.87: one phone message when the scan starts failing, one when it works again.
      - name: Tell the owner when the scan breaks or recovers
        if: always() && (github.event_name == 'schedule' || github.event.inputs.mode == 'run' || github.event.inputs.mode == '')
        env:
          GH_TOKEN: ${{ github.token }}
          JOB_STATUS: ${{ job.status }}
          NTFY_TOPIC: ${{ secrets.NTFY_TOPIC }}
          TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}
          TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID }}
        run: python health_watch.py || true
'''
open(p,'w').write(s)
print("all edits applied")
