#!/usr/bin/env python3
"""Probes for fanout_nudge.py, the Agent-tool PreToolUse hook (redesigned 2026-12-20: a read-only
question is DENIED with the smith_agent command; everything else runs untouched), and for
smith_agent's SoundCheck cloud guard that came with it.

The hook runs as a subprocess with its state dir and fire log in a temp dir, so it never touches
the real /tmp state or data/nudges.jsonl. No model is called: the one smith_agent run that would
reach a local model stops at music mode, after the SoundCheck guard has passed.
    python3 -B scripts/test_fanout_nudge.py
FANOUT_HOOK / SMITH_AGENT point at other copies (revert checks).
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.environ.get("FANOUT_HOOK") or os.path.join(HERE, "fanout_nudge.py")
SMITH = os.environ.get("SMITH_AGENT") or os.path.join(HERE, "smith_agent.py")
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"   [{detail}]" if not ok and detail else ""))
    if not ok:
        FAILS.append(name)


TMP = tempfile.mkdtemp(prefix="fanout-")
LAST = {}
LOG = os.path.join(TMP, "nudges.jsonl")


def hook(subagent_type, description, prompt, session="s1", **extra):
    env = dict(os.environ, SMITH_NUDGE_STATE_DIR=os.path.join(TMP, "state"), SMITH_NUDGE_LOG=LOG)
    ti = {"description": description, "prompt": prompt, "subagent_type": subagent_type}
    ti.update(extra)
    r = subprocess.run([sys.executable, "-B", HOOK], input=json.dumps(
        {"tool_name": "Agent", "session_id": session, "tool_input": ti}),
        capture_output=True, text=True, timeout=30, env=env)
    out = json.loads(r.stdout) if r.stdout.strip() else {}
    LAST["system"] = out.get("systemMessage")
    return r.returncode, out.get("hookSpecificOutput") or {}


def denied(h):
    return h.get("permissionDecision") == "deny"


# 1. read-only questions are denied, with the command and the way out
rc, h = hook("Explore", "Map Player code for Part 3 plan", "Find where the Player saves presets.")
check("Explore question -> denied", rc == 0 and denied(h), str(h)[:200])
reason = h.get("permissionDecisionReason", "")
check("...the reason gives the smith_agent --explore command",
      "smith_agent.py --explore" in reason and "--question" in reason)
check("...and how to send it to Claude anyway ([claude])", "[claude]" in reason)
check("...and never says allow", h.get("permissionDecision") != "allow")
check("...and tells the user the failed agent is expected (systemMessage)",
      "fleet" in (LAST.get("system") or "") and "not an error" in (LAST.get("system") or ""),
      str(LAST.get("system")))
rc, h = hook("general-purpose", "Find where the cache is invalidated",
             "Read-only: list every call site that clears the thumbnail cache, with path:line.")
check("general-purpose question declared read-only -> denied", denied(h), str(h)[:160])

# 2. everything that is not a read-only question runs untouched (real descriptions, 12-20 corpus)
DO_NOT_TOUCH = [
    ("general-purpose", "Implement Task 9: the Orbit page",
     "You are implementing Task 9. Do not modify files outside Sources/Orbit."),
    ("general-purpose", "Fix review findings in shared preset kit", "Do not change the public API."),
    ("general-purpose", "Build hifi-comps tasks 4-5", "Read-only checks first, then write the code."),
    ("general-purpose", "Review plan 4b Task 4", "Read-only review. Do not modify anything."),
    ("general-purpose", "Final review of the ui-kit branch", "Read only. Report findings."),
    ("general-purpose", "Plan 4b Task 2: processor helpers", "Do not edit the engine."),
    ("", "Spec review of Task 3 move", "Read-only."),
    ("general-purpose", "Sampler: selected mapped-key card clips at right", "Do not modify tests."),
    ("general-purpose", "Find where the cache is invalidated", "List every call site."),   # no read-only
    ("code-reviewer", "Find bugs in the diff", "Read-only."),
]
for kind, desc, prompt in DO_NOT_TOUCH:
    rc, h = hook(kind, desc, prompt)
    check(f"untouched: {kind or 'default'} \"{desc}\"", rc == 0 and h == {}, str(h)[:120])
rc, h = hook("Explore", "Map the store", "Find it.", isolation="worktree")
check("untouched: Explore with isolation", h == {})

# 3. the ways out
rc, h = hook("Explore", "Map Player code [claude]", "Find where the Player saves presets.")
check("[claude] in the description -> runs", h == {}, str(h)[:120])
rc, h = hook("Explore", "Map the bench scripts", "Look in ~/Documents/SoundCheck.nosync for X.")
check("SoundCheck material -> runs (never pushed to a cloud model)", h == {}, str(h)[:120])

# 4. bookkeeping
rows = [json.loads(l) for l in open(LOG)] if os.path.exists(LOG) else []
check("fire log has one row per denial (2)", len(rows) == 2, str(len(rows)))
check("fire log rows name hook, session, n, type",
      bool(rows) and all({"hook", "session", "n", "type"} <= set(r) for r in rows))
r = subprocess.run([sys.executable, "-B", HOOK], input="not json", capture_output=True, text=True)
check("bad payload exits 0 silently", r.returncode == 0 and not r.stdout.strip())
r = subprocess.run([sys.executable, "-B", HOOK], input=json.dumps({"tool_name": "Bash"}),
                   capture_output=True, text=True)
check("other tools exit 0 silently", r.returncode == 0 and not r.stdout.strip())

# 5. smith_agent refuses to read a SoundCheck tree with a cloud model
sc = os.path.join(TMP, "SoundCheck-probe")
os.makedirs(sc, exist_ok=True)
heavy = os.path.join(TMP, "heavy")
os.makedirs(heavy, exist_ok=True)
env = dict(os.environ, HEAVY_DIR=heavy, ZAI_API_KEY="x")
open(os.path.join(heavy, "MUSIC"), "w").close()       # a guard miss stops here, never a model call
r = subprocess.run([sys.executable, "-B", SMITH, "--explore", sc, "--question", "q"],
                   capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
out = r.stderr + r.stdout
check("smith_agent --explore on a SoundCheck dir, default (cloud) -> refused",
      r.returncode != 0 and "refusing to send SoundCheck" in out, out[-200:])
r = subprocess.run([sys.executable, "-B", SMITH, "--explore", sc, "--question", "q", "--backend",
                    "ollama", "--model", "qwen4-smith:35b-a3b"],
                   capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
out = r.stderr + r.stdout
check("...with the local Qwen4 it passes the guard (stopped here by music mode)",
      "refusing to send SoundCheck" not in out and "music mode is on" in out, out[-200:])

print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
