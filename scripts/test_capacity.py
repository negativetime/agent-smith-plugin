#!/usr/bin/env python3
"""Unit and lifecycle tests for capacity.py and the GLM line in fanout/doc nudges
(pure stdlib, no network: the two plan readers are stubbed and counted).

Lifecycle probes, per the house rule on cached state: the cache must be read again when
it is missing, stale, torn or from another schema, and the nudges must never quote a
cache older than 6 hours or reach for the network themselves.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import capacity  # noqa: E402  the module the nudges import

TMP = tempfile.mkdtemp(prefix="capacity-test-")
capacity.CACHE = os.path.join(TMP, "capacity.json")


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


all_pass = True


def check(ok, what):
    global all_pass
    all_pass &= bool(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {what}")


NOW = datetime(2026, 12, 10, 23, 0, tzinfo=timezone.utc)


def glm(week_used=0, five_h=0, days_gone=2.3, now=NOW):
    resets = now - timedelta(days=days_gone) + timedelta(days=7)
    return {"level": "lite", "windows": [
        {"name": "5 hours", "used": five_h, "tokens": True,
         "resets": (now + timedelta(hours=3)).isoformat() if five_h else None},
        {"name": "week", "used": week_used, "tokens": True, "resets": resets.isoformat()},
        {"name": "MCP calls (month)", "used": 100, "tokens": False,
         "resets": (now + timedelta(days=18)).isoformat()}]}


def ollama(left=60, days_in=0.1, now=NOW):
    start = now - timedelta(days=days_in)
    return {"allowance": 60.0, "left": float(left), "from": start.isoformat(),
            "until": (start + timedelta(days=31)).isoformat()}


def snap(g, o, fetched=NOW):
    return {"schema": capacity.SCHEMA, "fetched_at": fetched.isoformat(), "glm": g, "ollama": o}


# ---- pace ---------------------------------------------------------------------
line = capacity.brief(snap(glm(), ollama()), NOW)
check("week 0% used with 2.3 of 7 days gone" in line, "GLM idle 2.3 days into the week is behind pace")
check("Ollama" not in line, "Ollama on day 0 of its cycle is on pace, so not mentioned")
check(capacity.brief(snap(glm(week_used=40), ollama()), NOW) == "",
      "silent when both plans are on pace")
check(capacity.brief(snap(glm(week_used=25), ollama()), NOW) == "",
      "25% used at 33% of the week is within the 10-point slack")
check("USED UP" in capacity.brief(snap(glm(week_used=40, five_h=100), ollama()), NOW),
      "a used-up 5-hour window is said even when the week is on pace")
check("MCP" not in capacity.brief(snap(glm(week_used=40), ollama()), NOW),
      "a full MCP-calls count does not count as GLM used up")
line = capacity.brief(snap(glm(week_used=40), ollama(left=60, days_in=10)), NOW)
check("Ollama Cloud $60.00 of $60 left" in line and "agent-gym" in line,
      "Ollama untouched 10 days into the cycle is behind pace, and says what to spend it on")
check(capacity.brief(snap(glm(week_used=40), ollama(left=42, days_in=10)), NOW) == "",
      "Ollama $18 spent by day 10 (~$19 due) is within the $5 slack")
line = capacity.brief(snap({"error": "HTTPError: 401"}, {"error": "OLLAMA_API_KEY not set"}), NOW)
check("GLM Coding Plan quota unreadable (HTTPError: 401)" in line
      and "Ollama Cloud allowance unreadable" in line,
      "an unreadable plan is said out loud, not dropped")

# ---- the cache's lifecycle ----------------------------------------------------
calls = {"glm": 0, "ollama": 0}


def r_glm(timeout=5):
    calls["glm"] += 1
    return glm()


def r_oll(timeout=5):
    calls["ollama"] += 1
    return ollama()


def reads():
    return calls["glm"]


with mock.patch.object(capacity, "read_glm", r_glm), mock.patch.object(capacity, "read_ollama", r_oll):
    if os.path.exists(capacity.CACHE):
        os.remove(capacity.CACHE)
    capacity.snapshot(NOW)
    check(reads() == 1 and os.path.isfile(capacity.CACHE), "no cache: read both plans once and write it")
    capacity.snapshot(NOW + timedelta(minutes=30))
    check(reads() == 1, "a 30-minute-old cache is used as it is")
    capacity.snapshot(NOW + timedelta(hours=2))
    check(reads() == 2, "a 2-hour-old cache is read again")
    with open(capacity.CACHE, "w") as f:
        f.write('{"schema": 1, "fetched_at": "2026-12')       # torn mid-write
    s = capacity.snapshot(NOW)
    check(reads() == 3 and s["glm"]["level"] == "lite", "a torn cache is read again, not trusted")
    with open(capacity.CACHE) as f:
        check(json.load(f)["schema"] == capacity.SCHEMA, "and the file is whole again afterwards")
    with open(capacity.CACHE, "w") as f:
        json.dump({**snap(glm(), ollama()), "schema": 0}, f)
    capacity.snapshot(NOW)
    check(reads() == 4, "a cache from another schema is read again")
    os.remove(capacity.CACHE)
    capacity.snapshot(NOW)
    check(reads() == 5, "a deleted cache is read again")
    capacity.snapshot(NOW - timedelta(hours=1))
    check(reads() == 6, "a cache stamped in the future (clock moved back) is read again")

    # ---- the nudge suffix: cache only, never the network ----------------------
    os.remove(capacity.CACHE)
    check(capacity.nudge_suffix(NOW) == "" and reads() == 6,
          "nudge with no cache: says nothing and reads nothing")
    capacity.save(snap(glm(), ollama(), fetched=NOW))
    check("GLM Coding Plan: week 0% used" in capacity.nudge_suffix(NOW + timedelta(hours=1)),
          "nudge quotes a fresh behind-pace GLM week")
    check(capacity.nudge_suffix(NOW + timedelta(hours=7)) == "" and reads() == 6,
          "nudge stays quiet on a 7-hour-old cache, and still reads nothing")
    capacity.save(snap(glm(week_used=40, five_h=100), ollama(), fetched=NOW))
    check("used up" in capacity.nudge_suffix(NOW), "nudge warns when a GLM window is used up")
    capacity.save(snap(glm(week_used=40), ollama(), fetched=NOW))
    check(capacity.nudge_suffix(NOW) == "", "nudge adds nothing when GLM is on pace")

    check(reads() == 6, "no nudge check above read a plan")


# ---- the two nudge hooks, run as Claude Code runs them --------------------------
def hook(script, payload, extra_env):
    env = dict(os.environ, AGENT_SMITH_CAPACITY_CACHE=capacity.CACHE, **extra_env)
    r = subprocess.run([sys.executable, "-B", os.path.join(_HERE, script)],
                       input=json.dumps(payload), capture_output=True, text=True, env=env, timeout=30)
    try:
        h = json.loads(r.stdout)["hookSpecificOutput"]
        # fanout_nudge denies with a reason since 2026-12-20; doc_nudge adds context
        return h.get("permissionDecisionReason") or h.get("additionalContext") or ""
    except Exception:  # noqa: BLE001
        return ""


real_now = datetime.now(timezone.utc)
capacity.save(snap(glm(now=real_now), ollama(now=real_now), fetched=real_now))
session = f"capacity-test-{os.getpid()}"
# The hook's state and fire log go to the temp dir: until 2026-12-20 this test wrote
# "capacity-test" rows into the real data/nudges.jsonl.
fanout_env = {"SMITH_NUDGE_STATE_DIR": os.path.join(TMP, "fanout-state"),
              "SMITH_NUDGE_LOG": os.path.join(TMP, "nudges.jsonl")}
ctx = hook("fanout_nudge.py", {"tool_name": "Agent", "session_id": session, "tool_input": {
    "subagent_type": "Explore", "description": "find callers",
    "prompt": "Read-only: find every caller of fetch() and summarize."}}, fanout_env)
check("smith_agent.py --explore" in ctx and "GLM Coding Plan: week 0% used" in ctx,
      "fanout_nudge: the live nudge carries the GLM line")
doc_env = {"SMITH_NUDGE_STATE_DIR": os.path.join(TMP, "state"), "SMITH_DOC_NUDGE_MIN_CHARS": "6000"}
page = ("<!DOCTYPE html><html><head><title>x</title></head><body>"
        + "".join(f"<h2>Section {i}</h2>\n" for i in range(4))
        + "<p>" + "plain prose about the project. " * 300 + "</p></body></html>")
ctx = hook("doc_nudge.py", {"tool_name": "Write", "session_id": session, "tool_input": {
    "file_path": os.path.join(TMP, "report.html"), "content": page}}, doc_env)
check("doc-format" in ctx and "GLM Coding Plan: week 0% used" in ctx,
      "doc_nudge: the live nudge carries the GLM line")
capacity.save(snap(glm(week_used=40, now=real_now), ollama(now=real_now), fetched=real_now))
ctx = hook("fanout_nudge.py", {"tool_name": "Agent", "session_id": session, "tool_input": {
    "subagent_type": "Explore", "description": "find callers",
    "prompt": "Read-only: find every caller of fetch() and summarize."}}, fanout_env)
check("smith_agent.py --explore" in ctx and "GLM Coding Plan" not in ctx,
      "fanout_nudge: no GLM line when GLM is on pace")


# ---- the SessionStart CLI, end to end ------------------------------------------
env = dict(os.environ, AGENT_SMITH_CAPACITY_CACHE=capacity.CACHE)
real_now = datetime.now(timezone.utc)
capacity.save(snap(glm(now=real_now), ollama(now=real_now), fetched=real_now))
out = subprocess.run([sys.executable, "-B", os.path.join(_HERE, "capacity.py"), "brief"],
                     capture_output=True, text=True, env=env, timeout=30)
check(out.returncode == 0 and out.stdout.startswith("PAID CAPACITY (agent-smith"),
      "capacity.py brief prints the line from a fresh cache and exits 0")
capacity.save(snap(glm(week_used=40, now=real_now), ollama(now=real_now), fetched=real_now))
out = subprocess.run([sys.executable, "-B", os.path.join(_HERE, "capacity.py"), "brief"],
                     capture_output=True, text=True, env=env, timeout=30)
check(out.returncode == 0 and out.stdout == "", "capacity.py brief is silent when on pace")

print()
print("ALL PASS" if all_pass else "SOME FAILED")
sys.exit(0 if all_pass else 1)
