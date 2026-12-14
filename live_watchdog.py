#!/usr/bin/env python3
"""2.9.150 (owner, 14 Dec 2026: "Top 3 and the check"): one look at the live prices at about 2:50 pm IST on
trading days. If live.json was not updated in the last 15 minutes, one phone message (Telegram and ntfy) says
so before the 3:15-3:25 pm buy window, so a stale page is not trusted. Reads only the checked-out live.json and
master/nse_holidays.json; never commits or pushes. Secrets come only from the job's environment."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
STALE_MIN = 15                     # live.json is written every 5 minutes in market hours
WINDOW = (14 * 60 + 40, 15 * 60 + 28)   # only judge between 2:40 and 3:28 pm IST (a late GitHub start after that is useless)


def _ts(v) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def check(live: dict, now: datetime, holidays: set[str]) -> tuple[str, str] | None:
    """Pure: live.json + the time now -> (title, body) when the live prices are stale, else None.
    None also on a weekend, an NSE holiday, or outside the 2:40-3:28 pm window."""
    n = now.astimezone(IST)
    if n.weekday() >= 5 or n.date().isoformat() in holidays:
        return None
    hm = n.hour * 60 + n.minute
    if not WINDOW[0] <= hm <= WINDOW[1]:
        return None
    t = _ts((live or {}).get("generatedAt"))
    count = len((live or {}).get("prices") or {})
    if t is not None and (n - t) <= timedelta(minutes=STALE_MIN) and count > 0:
        return None
    if t is None:
        when = "has no update time"
    elif t.astimezone(IST).date() != n.date():
        when = f"was last updated {t.astimezone(IST):%a %d %b %H:%M} IST, not today"
    else:
        when = f"was last updated at {t.astimezone(IST):%H:%M} IST, {int((n - t).total_seconds() // 60)} minutes ago"
    if t is not None and count == 0:
        when += ", with no prices"
    body = (f"The page's live prices {when}. The 3 pm buy board, the 'if it closes here' lines and the price alerts "
            "may be out of date. Check the price in your broker app before any 3:15-3:25 pm order.")
    return "PEAD live prices are stale", body


def send(title: str, body: str) -> bool:
    import telegram_bot as tg
    ok = tg.send(title, body)
    topic = (os.getenv("NTFY_TOPIC") or "").strip()
    if topic:
        try:
            import requests
            r = requests.post("https://ntfy.sh/" + topic, data=body.encode("utf-8"), timeout=15,
                              headers={"Title": title.encode("utf-8"), "Priority": "high", "Tags": "warning"})
            ok = ok or r.status_code < 300
        except Exception as exc:
            print(f"ntfy not sent: {type(exc).__name__}")
    return ok


def main() -> int:
    root = Path(__file__).resolve().parent
    try:
        live = json.loads((root / "live.json").read_text(encoding="utf-8"))
    except Exception:
        live = {}
    try:
        hol = set(json.loads((root / "master" / "nse_holidays.json").read_text(encoding="utf-8")).get("holidays") or [])
    except Exception:
        hol = set()
    msg = check(live, datetime.now(timezone.utc), hol)
    if msg:
        print(f"{msg[0]}: sent {send(*msg)}")
    else:
        print("Live prices fresh, or not a check time; nothing sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
