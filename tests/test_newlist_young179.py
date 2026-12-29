"""2.9.179 (owner, 29 Dec 2026: "why no new IPO is added after listing? e.g. Carlsberg"): listings with fewer than 3
sessions get their own visible group with the next step. Display only."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / "intelligence.js").read_text(encoding="utf-8")


def note(r):
    a = JS.index("  const nlYoungNote ="); b = JS.index("  function viewNewlist()")
    src = ("const num = v => v === null || v === undefined || isNaN(v) ? null : Number(v);\n"
           "const inr = v => 'Rs' + Number(v).toFixed(2);\n" + JS[a:b] + "console.log(JSON.stringify(nlYoungNote(" + json.dumps(r) + ", {})));")
    return json.loads(subprocess.run(["node", "-e", src], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class YoungListing(unittest.TestCase):
    def test_carlsberg_two_sessions(self):
        # CARLINDIA on 28 Dec: listed 24 Dec, 2 sessions, high 526, lows 495.05 and 501.6
        t = note({"age": 2, "high": 526, "chart": {"l": [495.05, 501.6]}})
        self.assertIn("between Rs457.39 and Rs526.00", t)
        self.assertIn("buy-stop at Rs526.00", t)

    def test_too_wide_already(self):
        # HOTELPOLO on 28 Dec: high 264, low 217.8 (21% range)
        self.assertIn("tighter box", note({"age": 2, "high": 264, "chart": {"l": [238.2, 217.8]}}))

    def test_listing_day_only(self):
        self.assertIn("2 more sessions", note({"age": 1, "high": 100, "chart": {"l": [95]}}))

    def test_page_shows_the_group(self):
        self.assertIn("youngHtml + fellHtml", JS)
        self.assertIn("num(r.age) < bm", JS)
