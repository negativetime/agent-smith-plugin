#!/usr/bin/env python3
"""How much of the z.ai GLM Coding Plan is left, read from z.ai itself.

    python3 zai_quota.py          # level, each window's use and reset time
    python3 zai_quota.py --json   # the same, as JSON

GET https://api.z.ai/api/monitor/usage/quota/limit with the BARE key as the
Authorization header (no "Bearer"). It is the call z.ai's own usage page makes;
found in yetone/magpie (internal/provider/planquota.go) and probed with
ZAI_API_KEY on 2026-12-10:

    {"code":200,"success":true,"data":{"level":"lite","limits":[
      {"type":"TOKENS_LIMIT","unit":3,"number":5,"percentage":0},
      {"type":"TOKENS_LIMIT","unit":6,"number":1,"percentage":0,"nextResetTime":<ms>},
      {"type":"TIME_LIMIT","unit":5,"number":1,"percentage":0,"nextResetTime":<ms>}]}}

unit 3 is hours (the 5-hour window), unit 6 is the week, TIME_LIMIT is the
month's MCP tool calls (it does not stop the models). percentage is the share
USED. A window with nothing used yet has no nextResetTime. What a FULL window
reads (100? more?) has not been seen yet: exhausted() takes >= 100.

gemini.py and smith_agent.py call check_429() when z.ai answers 429. z.ai sends
429 both for its concurrency limit (code 1302, ~6 in flight) and, presumably,
for a used-up window. The first passes in seconds and is worth a retry; the
second lasts hours, so retrying only wastes the backoff.
"""
import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime

QUOTA_URL = "https://api.z.ai/api/monitor/usage/quota/limit"


def fetch(key, timeout=15):
    req = urllib.request.Request(QUOTA_URL, headers={
        "Authorization": key, "Accept": "application/json",
        "User-Agent": "agent-smith/1.4"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _name(limit):
    if str(limit.get("type", "")).upper() == "TIME_LIMIT":
        return "MCP calls (month)"
    unit, n = limit.get("unit"), limit.get("number") or 0
    if unit == 3:
        return f"{n if n > 0 else 5} hours"
    if unit == 6:
        return "week"
    return "allowance"


def parse(d):
    """(level, windows) from the reply. Each window: name, used (percent, float),
    resets (datetime or None), tokens (False for the MCP-calls count).
    Raises ValueError when the reply is z.ai's refusal envelope, not a plan."""
    if not isinstance(d, dict) or d.get("success") is False or not d.get("data"):
        raise ValueError(f"no plan in the reply: code {d.get('code') if isinstance(d, dict) else '?'}"
                         f" {d.get('msg', '') if isinstance(d, dict) else ''}".rstrip())
    data = d["data"]
    out = []
    for lim in data.get("limits") or []:
        ms = lim.get("nextResetTime") or 0
        out.append({"name": _name(lim),
                    "used": float(lim.get("percentage") or 0),
                    "resets": datetime.fromtimestamp(ms / 1000) if ms > 0 else None,
                    "tokens": str(lim.get("type", "")).upper() != "TIME_LIMIT"})
    return data.get("level") or "?", out


def exhausted(windows):
    """The first token window that is used up, or None."""
    for w in windows:
        if w["tokens"] and w["used"] >= 100:
            return w
    return None


def _when(dt):
    return dt.strftime("%a %m-%d %H:%M") if dt else "?"


def check_429(key, fetcher=None):
    """Called on a z.ai 429. A message naming the used-up window and its reset
    when the plan is out; None when it is not (a concurrency 429: retry as before)
    or when the quota can't be read. Never raises: a failed look changes nothing."""
    if not key:
        return None
    try:
        level, windows = parse((fetcher or fetch)(key))
    except Exception:  # noqa: BLE001
        return None
    w = exhausted(windows)
    if not w:
        return None
    return (f"GLM Coding Plan ({level}): the {w['name']} window is used up "
            f"({w['used']:.0f}%), resets {_when(w['resets'])}. Retrying won't help "
            f"until then; run zai_quota.py to see every window.")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    key = os.environ.get("ZAI_API_KEY", "")
    if not key:
        sys.exit("ZAI_API_KEY is not set (it lives in ~/.zshrc)")
    try:
        level, windows = parse(fetch(key))
    except Exception as e:  # noqa: BLE001
        sys.exit(f"couldn't read the GLM Coding Plan quota: {e}")
    if a.json:
        print(json.dumps({"level": level, "windows": [
            {**w, "resets": w["resets"].isoformat() if w["resets"] else None}
            for w in windows]}, indent=2))
        return
    print(f"GLM Coding Plan ({level})")
    for w in windows:
        resets = f"   resets {_when(w['resets'])}" if w["resets"] else ""
        flag = "   ⚠ USED UP" if w["tokens"] and w["used"] >= 100 else ""
        print(f"  {w['name']:<18} {w['used']:5.1f}% used{resets}{flag}")


if __name__ == "__main__":
    main()
