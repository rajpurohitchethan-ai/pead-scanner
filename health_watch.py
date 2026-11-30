#!/usr/bin/env python3
"""2.9.87 (owner: "alert when the system breaks"): the last step of every scan run.
Sends one phone message when the scan starts failing and one when it works again,
never one per failed run. The previous run's result comes from the GitHub API
(gh CLI with the job's own token); the message goes to Telegram and ntfy."""
from __future__ import annotations

import json
import os
import subprocess
import sys

import telegram_bot as tg

PAGE = "https://rajpurohitchethan-ai.github.io/pead-scanner/"


def transition(job_status: str, previous: str | None, failed_steps: list[str]) -> tuple[str, str, str] | None:
    """Pure: this run's status + the previous finished run's conclusion -> (title, body, prio) or None."""
    now_bad = job_status == "failure"
    was_bad = previous == "failure"
    if now_bad and not was_bad:
        where = f" in '{failed_steps[0]}'" if failed_steps else ""
        return ("PEAD scan failed",
                f"The scan run failed{where}. The page keeps its last good data, but results, plans and stops stop "
                "updating until a run succeeds. You get one more message when it works again.", "high")
    if job_status == "success" and was_bad:
        return ("PEAD scan working again", f"The scan ran successfully again; the page is current. {PAGE}", "default")
    return None


def _gh(path: str) -> dict:
    out = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout or "{}") if out.returncode == 0 else {}


def previous_conclusion(repo: str, run_id: str) -> str | None:
    runs = _gh(f"repos/{repo}/actions/workflows/scan.yml/runs?status=completed&per_page=10").get("workflow_runs") or []
    for r in runs:
        if str(r.get("id")) != str(run_id) and r.get("conclusion") in ("success", "failure"):
            return r["conclusion"]
    return None


def failed_steps(repo: str, run_id: str) -> list[str]:
    jobs = _gh(f"repos/{repo}/actions/runs/{run_id}/jobs").get("jobs") or []
    return [s.get("name") for j in jobs for s in (j.get("steps") or []) if s.get("conclusion") == "failure"]


def send(title: str, body: str, prio: str) -> bool:
    ok = tg.send(title, body)
    topic = (os.getenv("NTFY_TOPIC") or "").strip()
    if topic:
        try:
            import requests
            r = requests.post("https://ntfy.sh/" + topic, data=body.encode("utf-8"), timeout=15,
                              headers={"Title": title.encode("utf-8"), "Priority": prio,
                                       "Tags": "warning" if prio == "high" else "white_check_mark"})
            ok = ok or r.status_code < 300
        except Exception as exc:
            print(f"ntfy not sent: {type(exc).__name__}")
    return ok


def main() -> int:
    repo, run_id = os.getenv("GITHUB_REPOSITORY", ""), os.getenv("GITHUB_RUN_ID", "")
    status = os.getenv("JOB_STATUS", "")
    if not repo or not run_id or status not in ("success", "failure"):
        return 0
    msg = transition(status, previous_conclusion(repo, run_id), failed_steps(repo, run_id) if status == "failure" else [])
    if msg:
        print(f"{msg[0]}: sent {send(*msg)}")
    else:
        print(f"Scan {status}; no change to report.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
