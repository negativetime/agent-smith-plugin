#!/usr/bin/env python3
"""Unit tests for ollama_budget.report() (pure stdlib, no network).

The replies' shapes are the ones probed 2026-12-10: /api/balance carries the allowance,
what is left and the cycle's dates, so nothing has to be guessed from a log any more.
"""
import importlib.util
import os
import sys
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("ollama_budget", os.path.join(_HERE, "ollama_budget.py"))
ob = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ob)

all_pass = True


def check(ok, what):
    global all_pass
    all_pass &= bool(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {what}")


START = datetime(2026, 12, 10, 20, 52, 49, tzinfo=timezone.utc)


def balance(left=60, allowance=60, bought=0):
    return {"included": {"balance_usd": left, "allowance_usd": allowance,
                         "period": {"from": "2026-12-10T20:52:49Z",
                                    "until": "2027-01-10T20:52:49Z"}},
            "purchased": {"balance_usd": bought}}


# a fresh cycle: nothing spent, no burn rate yet
out = "\n".join(ob.report(balance(), None, START + timedelta(hours=1)))
check("$  0.00 of $60.00" in out, "fresh cycle: $0 of $60 used")
check("days left" in out, "the cycle's end comes from the reply's period, not a guess")
check("burn" not in out, "no burn rate with nothing spent")
check("$1.94/day" in out, "pace to finish: $60 over ~31 days")

# five days in, $15 spent: $3/day, the $45 left lasts 15 more days
out = "\n".join(ob.report(balance(left=45), None, START + timedelta(days=5)))
check("25.0%" in out and "$ 15.00 of $60.00" in out, "used share and dollars from balance_usd")
check("$3.00/day over 5.0d" in out and "lasts 15.0 more days" in out,
      "burn rate measured from the cycle's start")

# bought credit and the counts from /api/usage
usage = {"activity": {"cost": 0.0},
         "limits": {"monthly": {"usage": 0.25, "models": [
             {"name": "deepseek-v4.1-flash", "request_count": 40},
             {"name": "glm-5.3", "request_count": 2}]}}}
out = "\n".join(ob.report(balance(left=45, bought=5), usage, START + timedelta(days=5)))
check("bought credit   $5.00" in out, "purchased balance is shown")
check("requests  42 this cycle across 2 models" in out, "per-model counts from /api/usage")
check("OVERAGE" not in out, "cost 0 is no overage")
out = "\n".join(ob.report(balance(left=0), {"activity": {"cost": 1.25}}, START + timedelta(days=20)))
check("OVERAGE $1.25000" in out, "out-of-pocket cost is flagged")

# a reply with no included allowance says so instead of dividing by nothing
check(ob.report({"purchased": {"balance_usd": 0}}, None, START)
      == ["Ollama Cloud: no included allowance in /api/balance's reply"],
      "no included block: one plain line, no traceback")

print()
print("ALL PASS" if all_pass else "SOME FAILED")
sys.exit(0 if all_pass else 1)
