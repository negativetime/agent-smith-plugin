#!/usr/bin/env python3
"""Unit tests for zai_quota.py and the z.ai 429 check in gemini.py and smith_agent.py
(pure stdlib, no network: urlopen, sleep and the quota fetch are all stubbed).

The point of the check: z.ai answers 429 both for its concurrency limit (passes in
seconds, worth the backoff) and for a used-up plan window (lasts hours). Before
2026-12-10 both lanes backed off and retried either way: gemini.py 3 tries, and
smith_agent.py 5 tries over 60 s, for a window that would not reopen for hours.
"""
import contextlib
import importlib.util
import io
import os
import sys
import urllib.error
from datetime import datetime
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


import zai_quota  # noqa: E402  the same module object gemini.py / smith_agent.py import

gemini = _load("gemini")
smith_agent = _load("smith_agent")

all_pass = True


def check(ok, what):
    global all_pass
    all_pass &= bool(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {what}")


RESET_MS = 1765801770999  # a real nextResetTime from the 2026-12-10 probe


def reply(five_h=0, week=0):
    """The quota reply's shape, as probed 2026-12-10 (level lite)."""
    return {"code": 200, "msg": "Operation successful", "success": True, "data": {
        "level": "lite", "limits": [
            {"type": "TOKENS_LIMIT", "unit": 3, "number": 5, "percentage": five_h},
            {"type": "TOKENS_LIMIT", "unit": 6, "number": 1, "percentage": week,
             "nextResetTime": RESET_MS},
            {"type": "TIME_LIMIT", "unit": 5, "number": 1, "percentage": 100,
             "nextResetTime": RESET_MS}]}}


# ---- parse / exhausted -------------------------------------------------------
level, ws = zai_quota.parse(reply())
check(level == "lite", "parse reads the plan level")
check([w["name"] for w in ws] == ["5 hours", "week", "MCP calls (month)"],
      "parse names unit 3 the 5-hour window, unit 6 the week, TIME_LIMIT the MCP count")
check(ws[0]["resets"] is None and isinstance(ws[1]["resets"], datetime),
      "a window with no nextResetTime has no reset; one with it gets a datetime")
check(zai_quota.exhausted(ws) is None,
      "nothing used up at 0% (a FULL MCP-calls count does not stop the models)")
check(zai_quota.exhausted(zai_quota.parse(reply(week=100))[1])["name"] == "week",
      "the week at 100% is used up")
check(zai_quota.exhausted(zai_quota.parse(reply(five_h=99.9))[1]) is None,
      "99.9% is not used up")
try:
    zai_quota.parse({"code": 1001, "msg": "bad key", "success": False})
    check(False, "a refusal envelope raises ValueError")
except ValueError:
    check(True, "a refusal envelope raises ValueError")

# ---- check_429 ---------------------------------------------------------------
msg = zai_quota.check_429("k", fetcher=lambda k: reply(five_h=100))
check(msg and "5 hours" in msg and "used up" in msg, "check_429 names the used-up window")
check(zai_quota.check_429("k", fetcher=lambda k: reply()) is None,
      "check_429 is None when nothing is used up (a concurrency 429)")


def boom(k):
    raise OSError("no network")


check(zai_quota.check_429("k", fetcher=boom) is None,
      "check_429 is None, not an exception, when the quota can't be read")
check(zai_quota.check_429("", fetcher=lambda k: reply(week=100)) is None,
      "check_429 is None with no key")


# ---- the hook in gemini.py and smith_agent.py --------------------------------
class Net:
    """Stub urlopen that always answers 429 like z.ai's concurrency refusal."""

    def __init__(self):
        self.calls = 0

    def __call__(self, req, timeout=None):
        self.calls += 1
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {},
                                     io.BytesIO(b'{"error":{"code":"1302"}}'))


def run_gemini(base, quota):
    net, sleeps, err = Net(), [], io.StringIO()
    with mock.patch("urllib.request.urlopen", net), \
            mock.patch("time.sleep", lambda s: sleeps.append(s)), \
            mock.patch.object(zai_quota, "fetch", lambda k, timeout=15: quota), \
            mock.patch.dict(os.environ, {"ZAI_API_KEY": "k", "GROQ_API_KEY": "k"}), \
            contextlib.redirect_stderr(err):
        try:
            gemini.call_openai_compat("hi", None, None, "glm-5.3", 100, base)
            exited = False
        except SystemExit:
            exited = True
    return net.calls, sleeps, exited, err.getvalue()


calls, sleeps, exited, err = run_gemini("zai-coding", reply(week=100))
check(exited and calls == 1 and not sleeps,
      f"gemini.py: a used-up window stops at the first 429, no backoff (calls={calls}, sleeps={sleeps})")
check("week window is used up" in err, "gemini.py: the error names the window")

calls, sleeps, exited, err = run_gemini("zai-coding", reply())
check(exited and calls == 3 and len(sleeps) == 2,
      f"gemini.py: a concurrency 429 still retries 3 times (calls={calls})")

calls, sleeps, exited, err = run_gemini("groq", reply(week=100))
check(calls == 3 and len(sleeps) == 2,
      f"gemini.py: a non-z.ai endpoint never consults the z.ai quota (calls={calls})")


def run_smith(base, quota):
    net, sleeps, err = Net(), [], io.StringIO()
    with mock.patch("urllib.request.urlopen", net), \
            mock.patch("time.sleep", lambda s: sleeps.append(s)), \
            mock.patch.object(zai_quota, "fetch", lambda k, timeout=15: quota), \
            contextlib.redirect_stderr(err):
        try:
            smith_agent.chat_openai("glm-5.3", [{"role": "user", "content": "hi"}], base,
                                    tools=False, api_key="k", completions_path="/chat/completions")
            raised = None
        except urllib.error.HTTPError as e:
            raised = e
    return net.calls, sleeps, raised, err.getvalue()


ZAI = "https://api.z.ai/api/coding/paas/v4"
calls, sleeps, raised, err = run_smith(ZAI, reply(five_h=100))
check(raised is not None and raised.code == 429 and calls == 1 and not sleeps,
      f"smith_agent.py: a used-up window raises the 429 at once (calls={calls}, sleeps={sleeps})")
check(raised is not None and b"1302" in raised.read(),
      "smith_agent.py: the caller can still read z.ai's body for its stop reason")
check("5 hours window is used up" in err, "smith_agent.py: stderr names the window")

# The waits were 4/8/16/32 s until 2026-12-24; they are RETRY_WAITS now, each jittered x0.5-1.5
# (the cap is the account's, and a minute was too short while siblings held the slots).
smith_agent.RETRY_SCALE = 1.0
calls, sleeps, raised, err = run_smith(ZAI, reply())
W = smith_agent.RETRY_WAITS
check(calls == len(W) + 1 and len(sleeps) == len(W)
      and all(0.5 * w <= s <= 1.5 * w for w, s in zip(W, sleeps)),
      f"smith_agent.py: a concurrency 429 keeps its backoff, every RETRY_WAITS step "
      f"(calls={calls}, sleeps={[round(s, 1) for s in sleeps]})")

print()
print("ALL PASS" if all_pass else "SOME FAILED")
sys.exit(0 if all_pass else 1)
