#!/usr/bin/env python3
"""Track the Ollama Cloud monthly allowance and say whether we are on pace.

    python3 ollama_budget.py

`GET https://ollama.com/api/balance` (Bearer OLLAMA_API_KEY) gives the included
allowance and what is left of it in dollars, and the cycle's dates:

    {"included": {"balance_usd": 60, "allowance_usd": 60,
                  "period": {"from": "2026-12-10T20:52:49Z", "until": "2027-01-10T20:52:49Z"}},
     "purchased": {"balance_usd": 0}}

Found in yetone/magpie (internal/provider/ollama_usage.go) and probed 2026-12-10.
Before that this script read only `/api/usage` (the used share as a fraction, no
dates), logged every poll and guessed the reset from the fraction dropping; that
guessing is gone. `/api/usage` is still read, for the per-model request counts and
`activity.cost`, the out-of-pocket overage beyond the allowance.
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

BALANCE_URL = "https://ollama.com/api/balance"
USAGE_URL = "https://ollama.com/api/usage"


def fetch(url, key, timeout=30):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _time(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def report(bal, usage, now):
    """The report's lines. bal is /api/balance's reply; usage is /api/usage's, or None."""
    inc = (bal or {}).get("included") or {}
    try:
        allowance = float(inc["allowance_usd"])
        left = float(inc["balance_usd"])
    except (KeyError, TypeError, ValueError):
        return ["Ollama Cloud: no included allowance in /api/balance's reply"]
    used = min(allowance, max(0.0, allowance - left))
    pct = used / allowance * 100 if allowance > 0 else 0.0
    lines = [f"Ollama Cloud — {now.astimezone():%Y-%m-%d %H:%M}",
             f"  used     {pct:5.1f}%  = ${used:6.2f} of ${allowance:.2f}",
             f"  left            ${allowance - used:6.2f}"]
    period = inc.get("period") or {}
    start, end = _time(period.get("from")), _time(period.get("until"))
    if start and end and end > start:
        days_in = (now - start).total_seconds() / 86400
        days_left = max((end - now).total_seconds() / 86400, 0.0)
        lines.append(f"  cycle    {start.astimezone():%m-%d} to {end.astimezone():%m-%d}"
                     f"  ({days_left:.1f} days left)")
        if days_in >= 0.5 and used > 0:
            rate = used / days_in
            lines.append(f"  burn     ${rate:.2f}/day over {days_in:.1f}d; at this rate "
                         f"the allowance lasts {(allowance - used) / rate:.1f} more days")
        if days_left > 0:
            lines.append(f"  to finish by {end.astimezone():%m-%d}: spend "
                         f"${(allowance - used) / days_left:.2f}/day")
    bought = ((bal or {}).get("purchased") or {}).get("balance_usd") or 0
    if bought:
        lines.append(f"  bought credit   ${float(bought):.2f} (spent after the allowance)")
    if usage:
        overage = float((usage.get("activity") or {}).get("cost") or 0.0)
        if overage:
            lines.append(f"  ⚠ OVERAGE ${overage:.5f} — past the included allowance")
        models = ((usage.get("limits") or {}).get("monthly") or {}).get("models") or []
        if models:
            reqs = sum(m.get("request_count", 0) for m in models)
            lines.append(f"  requests  {reqs:,} this cycle across {len(models)} models")
            for m in sorted(models, key=lambda x: -x.get("request_count", 0))[:8]:
                lines.append(f"    {m.get('name', ''):28} {m.get('request_count', 0):>5}")
    return lines


def main():
    key = os.environ.get("OLLAMA_API_KEY", "")
    if not key:
        sys.exit("OLLAMA_API_KEY is not set (it lives in ~/.zshrc; a session started "
                 "before it was added will not see it)")
    bal = fetch(BALANCE_URL, key)
    try:
        usage = fetch(USAGE_URL, key)
    except Exception:  # noqa: BLE001 — the counts are extra; the balance is the report
        usage = None
    print("\n".join(report(bal, usage, datetime.now(timezone.utc))))


if __name__ == "__main__":
    main()
