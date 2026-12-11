#!/usr/bin/env python3
"""Paid fleet capacity at a glance: what is left of the z.ai GLM Coding Plan and the
Ollama Cloud allowance, and whether we are BEHIND pace (paid-for capacity that lapses
unused at the reset).

    python3 capacity.py           # both plans, read fresh
    python3 capacity.py brief     # SessionStart hook: one line when a plan is behind
                                  # pace or a GLM window is used up; silent otherwise
    python3 capacity.py --json

Why (2026-12-10): both plans sat near idle. 30 days of the ledger held ~30 GLM calls
(3 in the last week, 0% of the week used) and no Ollama Cloud run since September,
while each is paid monthly. GLM was already the default route for code-draft,
long-digest, doc-format and fan-outs; nothing showed the numbers at the moment of
choosing, so nothing changed. Same lesson as research_nudge.py: a doc does not move
the habit, a line at the right moment might.

The cache (~/Library/Caches/agent-smith/capacity.json, AGENT_SMITH_CAPACITY_CACHE
overrides) holds one read of both plans and when it was made. `brief` reads again once
it is an hour old. nudge_suffix() is for PreToolUse hooks: it reads the cache ONLY,
never the network, and says nothing once the cache is 6 hours old.
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ollama_budget  # noqa: E402
import zai_quota  # noqa: E402

CACHE = os.environ.get("AGENT_SMITH_CAPACITY_CACHE") or os.path.expanduser(
    "~/Library/Caches/agent-smith/capacity.json")
FRESH = 3600                 # brief reads again after this
NUDGE_MAX_AGE = 6 * 3600     # nudges stay quiet past this rather than quote old numbers
SCHEMA = 1
GLM_SLACK = 10.0             # percentage points of the week behind pace before we say so
OLLAMA_SLACK = 5.0           # dollars behind pace before we say so
WEEK = timedelta(days=7)


# ---- reading ------------------------------------------------------------------
def read_glm(timeout=5):
    key = os.environ.get("ZAI_API_KEY", "")
    if not key:
        return {"error": "ZAI_API_KEY not set"}
    level, windows = zai_quota.parse(zai_quota.fetch(key, timeout=timeout))
    return {"level": level, "windows": [
        {**w, "resets": w["resets"].astimezone().isoformat() if w["resets"] else None}
        for w in windows]}


def read_ollama(timeout=5):
    key = os.environ.get("OLLAMA_API_KEY", "")
    if not key:
        return {"error": "OLLAMA_API_KEY not set"}
    inc = (ollama_budget.fetch(ollama_budget.BALANCE_URL, key, timeout=timeout)
           .get("included") or {})
    period = inc.get("period") or {}
    return {"allowance": float(inc["allowance_usd"]), "left": float(inc["balance_usd"]),
            "from": period.get("from"), "until": period.get("until")}


def refresh(now):
    snap = {"schema": SCHEMA, "fetched_at": now.isoformat()}
    for name, reader in (("glm", read_glm), ("ollama", read_ollama)):
        try:
            snap[name] = reader()
        except Exception as e:  # noqa: BLE001 — shown in the line, never raised
            snap[name] = {"error": f"{type(e).__name__}: {e}"[:100]}
    return snap


def load():
    try:
        with open(CACHE) as f:
            snap = json.load(f)
        if snap.get("schema") == SCHEMA and _time(snap.get("fetched_at")):
            return snap
    except Exception:  # noqa: BLE001 — missing or torn: read again
        pass
    return None


def save(snap):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(CACHE), suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(snap, f)
    os.replace(tmp, CACHE)   # atomic: a parallel session never reads half a file


def age(snap, now):
    return (now - _time(snap["fetched_at"])).total_seconds()


def snapshot(now, max_age=FRESH):
    snap = load()
    if snap and 0 <= age(snap, now) <= max_age:
        return snap
    snap = refresh(now)
    try:
        save(snap)
    except OSError:
        pass
    return snap


# ---- judging ------------------------------------------------------------------
def _time(s):
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return t if t.tzinfo else t.astimezone()
    except (TypeError, ValueError):
        return None


def _day(t):
    return t.astimezone().strftime("%a %m-%d") if t else "?"


def glm_state(glm, now):
    """('out', window) | ('behind', week) | ('ok', None) | ('error', msg)."""
    if not glm or "error" in glm:
        return "error", (glm or {}).get("error", "not read")
    for w in glm["windows"]:
        if w["tokens"] and w["used"] >= 100:
            return "out", w
    week = next((w for w in glm["windows"] if w["name"] == "week"), None)
    if not week:
        return "ok", None
    resets = _time(week["resets"])
    if resets is None:
        return ("behind", week) if week["used"] < 1 else ("ok", None)
    gone = min(max((now - (resets - WEEK)) / WEEK, 0.0), 1.0) * 100
    return ("behind", week) if week["used"] + GLM_SLACK < gone else ("ok", None)


def ollama_state(oll, now):
    """('behind', info) | ('ok', None) | ('error', msg)."""
    if not oll or "error" in oll:
        return "error", (oll or {}).get("error", "not read")
    start, end = _time(oll.get("from")), _time(oll.get("until"))
    used = max(0.0, oll["allowance"] - oll["left"])
    if not (start and end and end > start):
        return "ok", None
    expected = oll["allowance"] * min(max((now - start) / (end - start), 0.0), 1.0)
    return ("behind", {**oll, "used": used, "end": end}) if used + OLLAMA_SLACK < expected \
        else ("ok", None)


def _glm_week_text(week, now):
    resets = _time(week["resets"])
    if resets is None:
        return f"week {week['used']:.0f}% used"
    gone = min(max((now - (resets - WEEK)).total_seconds() / 86400, 0.0), 7.0)
    return (f"week {week['used']:.0f}% used with {gone:.1f} of 7 days gone, "
            f"resets {_day(resets)}")


def brief(snap, now):
    """The SessionStart line, or "" when there is nothing worth saying."""
    parts = []
    gs, g = glm_state(snap.get("glm"), now)
    if gs == "out":
        parts.append(f"⚠ GLM Coding Plan: the {g['name']} window is USED UP until "
                     f"{_day(_time(g['resets']))} {(_time(g['resets']) or now).astimezone():%H:%M}"
                     f". GLM routes will refuse; send bulk to --backend gemini meanwhile.")
    elif gs == "behind":
        parts.append(f"GLM Coding Plan {_glm_week_text(g, now)}. Paid for, so delegating "
                     f"costs nothing extra: gemini.py --tag code-draft|long-digest|doc-format, "
                     f"smith_agent.py --explore for read-only fan-outs.")
    elif gs == "error":
        parts.append(f"GLM Coding Plan quota unreadable ({g}).")
    os_, o = ollama_state(snap.get("ollama"), now)
    if os_ == "behind":
        parts.append(f"Ollama Cloud ${o['left']:.2f} of ${o['allowance']:.0f} left, "
                     f"cycle ends {_day(o['end'])}: spend it on agent-gym runs before then.")
    elif os_ == "error":
        parts.append(f"Ollama Cloud allowance unreadable ({o}).")
    if not parts:
        return ""
    read = _time(snap["fetched_at"]).astimezone()
    return ("PAID CAPACITY (agent-smith, read " + f"{read:%H:%M}" + "): "
            + "\n  ".join(parts) + "\n  Details: python3 ~/.claude/skills/agent-smith/scripts/capacity.py")


def nudge_suffix(now=None):
    """For the nudges whose route is GLM. Cache only; "" when stale, missing or on pace."""
    try:
        now = now or datetime.now(timezone.utc)
        snap = load()
        if not snap or not (0 <= age(snap, now) <= NUDGE_MAX_AGE):
            return ""
        gs, g = glm_state(snap.get("glm"), now)
        if gs == "out":
            return (f" ⚠ But the GLM Coding Plan's {g['name']} window is used up until "
                    f"{_day(_time(g['resets']))}: z.ai will refuse; use --backend gemini.")
        if gs == "behind":
            return (f" GLM Coding Plan: {_glm_week_text(g, now)}; it's paid for, so this "
                    f"costs nothing extra.")
    except Exception:  # noqa: BLE001 — a nudge must never break a tool call
        pass
    return ""


# ---- CLI ----------------------------------------------------------------------
def main(argv):
    now = datetime.now(timezone.utc)
    if argv[:1] == ["brief"]:
        try:
            line = brief(snapshot(now), now)
        except Exception:  # noqa: BLE001 — a SessionStart hook must never fail the session
            return 0
        if line:
            print(line)
        return 0
    snap = snapshot(now, max_age=0)
    if "--json" in argv:
        print(json.dumps(snap, indent=2))
        return 0
    glm = snap["glm"]
    if "error" in glm:
        print(f"GLM Coding Plan: unreadable ({glm['error']})")
    else:
        print(f"GLM Coding Plan ({glm['level']})")
        for w in glm["windows"]:
            r = _time(w["resets"])
            print(f"  {w['name']:<18} {w['used']:5.1f}% used"
                  + (f"   resets {_day(r)} {r:%H:%M}" if r else ""))
    oll = snap["ollama"]
    if "error" in oll:
        print(f"Ollama Cloud: unreadable ({oll['error']})")
    else:
        end = _time(oll["until"])
        print(f"Ollama Cloud: ${oll['left']:.2f} of ${oll['allowance']:.0f} left"
              + (f", cycle ends {_day(end)}" if end else ""))
    line = brief(snap, now)
    print("\n" + (line or "On pace: nothing lapsing unused."))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
