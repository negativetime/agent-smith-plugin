#!/usr/bin/env python3
"""Probes for fanout_nudge.py, the Agent-tool PreToolUse hook (redesigned 2026-12-20: a read-only
question is DENIED with the smith_agent command), for its plan-task stop (2026-12-30: one build's
"You are implementing Task N" agents go to GLM), and for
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


LEDGER = os.path.join(TMP, "usage.jsonl")
CAPACITY = os.path.join(TMP, "capacity.json")       # absent unless a check writes it


def hook(subagent_type, description, prompt, session="s1", log=LOG, top=None, **extra):
    env = dict(os.environ, SMITH_NUDGE_STATE_DIR=os.path.join(TMP, "state"), SMITH_NUDGE_LOG=log,
               SMITH_LEDGER=LEDGER, AGENT_SMITH_CAPACITY_CACHE=CAPACITY)
    ti = {"description": description, "prompt": prompt, "subagent_type": subagent_type}
    ti.update(extra)
    r = subprocess.run([sys.executable, "-B", HOOK], input=json.dumps(
        {"tool_name": "Agent", "session_id": session, "tool_input": ti, **(top or {})}),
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
    ("general-purpose", "Fix review findings in shared preset kit", "Do not change the public API."),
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

# 6. plan tasks go to GLM for ONE build. Openings are real ones (transcripts, 11-28 to 12-30).
import shutil
import subprocess as sp
import time

PLOG = os.path.join(TMP, "plan.jsonl")
PLAIN, NESTED = os.path.join(TMP, "Offgrid.store2"), os.path.join(TMP, "Player.ui-sound")
for d in (PLAIN, NESTED):
    os.makedirs(d)
    sp.run(["git", "init", "-q", d], check=True)
open(os.path.join(NESTED, ".gitmodules"), "w").close()
TASK = f"You are implementing Task F1 of Offgrid store step 2.\n\nWorktree {PLAIN}/Sources (branch x)."


def stamp(hours_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - hours_ago * 3600))


def world(log=(), ledger=(), capacity=None):
    """Start again from exactly these log rows, ledger rows and quota cache."""
    for path, rows in ((PLOG, log), (LEDGER, ledger)):
        with open(path, "w") as fh:
            fh.writelines(json.dumps(r) + "\n" for r in rows)
    if os.path.exists(CAPACITY):
        os.remove(CAPACITY)
    if capacity:
        with open(CAPACITY, "w") as fh:
            json.dump(capacity, fh)


def plan(session="A", desc="Implement F1: llama-server", prompt=TASK, kind="general-purpose", **kw):
    return hook(kind, desc, prompt, session=session, log=PLOG, **kw)[1]


def row(session, action, hours_ago):
    return {"ts": stamp(hours_ago), "hook": "plan-task", "session": session, "action": action}


def run(hours_ago, tag="plan-task", script="smith_agent", **kw):
    return {"ts": stamp(hours_ago), "script": script, "tag": tag, **kw}


def quota(used, read_hours_ago):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    return {"schema": 1, "fetched_at": (now - timedelta(hours=read_hours_ago)).isoformat(),
            "glm": {"windows": [{"name": "week", "tokens": True, "used": used,
                                 "resets": (now + timedelta(days=3)).isoformat()}]}}


world()
h = plan()
why = h.get("permissionDecisionReason", "")
check("plan task -> denied", denied(h), str(h)[:200])
check("...with the GLM command on the prompt's own repo", f"--repo {PLAIN} --contract" in why, why[-900:])
check("...tagged plan-task, with the way out", "tag: plan-task" in why and "[claude]" in why)
check("...and the user is told it is expected", "not an error" in (LAST.get("system") or ""))
check("the same build's next task -> denied too",
      denied(plan(desc="Implement F2", prompt=TASK.replace("F1", "F2"))))
for desc, prompt in (("Plan 5 tasks 1-2", "You are implementing Tasks 1 and 2 of an implementation plan."),
                     ("Implement kit Task 8 files", "You are implementing the file-writing part of Task 8 of a UI plan"),
                     ("Implement Task 9: the Orbit page", "Read the plan and do it."),
                     ("Build hifi-comps tasks 4-5", "Read-only checks first, then write the code.")):
    check(f"denied: \"{desc}\"", denied(plan(desc=desc, prompt=prompt)))
for kind in ("claude", ""):
    check(f"denied: agent type {kind or 'default'}", denied(plan(kind=kind)))
world()
for kind, desc, prompt in (
        ("general-purpose", "Review 2a Task 1", "Read-only review of one commit of Task 1."),
        ("general-purpose", "Fix Task 1 review items", "You are fixing code review findings on Task 1."),
        ("general-purpose", "Implement review fixes + places gap", "You are implementing review fixes and one design gap."),
        ("general-purpose", "Write 2a mutants and shot test", "You are doing the helper part of Task 8 of a plan"),
        ("code-reviewer", "Implement Task 1", "You are implementing Task 1 of a plan"),
        ("general-purpose", "Implement Task 3 [claude]", TASK),
        ("general-purpose", "Implement Task 3", TASK + " Bench: ~/Documents/SoundCheck.nosync")):
    h = plan(kind=kind, desc=desc, prompt=prompt)
    check(f"untouched: {kind} \"{desc}\"", h == {}, str(h)[:120])
check("untouched: a subagent's own dispatch", plan(top={"agent_id": "a1"}) == {})

# one build only: the trial belongs to the first session refused
world()
plan("A")
h = plan("B")
check("another session while A holds the trial -> runs, and is told once",
      not denied(h) and "another session" in h.get("additionalContext", ""), str(h)[:200])
check("...and only once", plan("B") == {})
check("...while A is still refused", denied(plan("A")))
time.sleep(1.1)                          # the log has whole seconds; an opt-out must come after
plan("A", desc="Implement F1 [claude]")
check("A sent its task to Claude and never ran GLM -> the trial is free for C", denied(plan("C")))
world(log=[row("A", "refuse", 13)])
check("a 13 h old refusal with no GLM run no longer holds the trial", denied(plan("B")))
world(log=[row("A", "refuse", 11)])
check("...an 11 h old one still does", not denied(plan("B")))
world(log=[row("A", "refuse", 80), row("A", "opt_out", 70)], ledger=[run(79)])
check("days later the build that ran on GLM is still the trial, fallbacks and all", denied(plan("A")))
check("...and the NEXT build is not stopped", not denied(plan("D")))
world(ledger=[run(5)])
check("a GLM build nobody was refused for also uses up the trial", not denied(plan("A")))
world(ledger=[run(5, tag="gym-eval", purpose="plan-task"), run(5, script="verdict")])
check("a gym replay or a grade is not a build", denied(plan("A")))

# where GLM cannot do it
world()
h = plan(prompt=TASK.replace(PLAIN, NESTED))
check("a repo with submodules (Cratekeeper Player) -> denied like any other",
      denied(h) and f"--repo {NESTED} --contract" in h.get("permissionDecisionReason", ""), str(h)[:200])
check("...and the command says how to bring the Create bridge",
      'carry_ignored: ["path"]' in h.get("permissionDecisionReason", "")
      and "third_party/create-bridge" in h.get("permissionDecisionReason", ""))
world(capacity=quota(100, 1))
check("GLM window used up -> runs on Claude", not denied(plan()))
world(capacity=quota(100, 7))
check("...a 7 h old reading is not trusted -> denied", denied(plan()))
world(capacity=quota(1, 1))
check("...room left -> denied", denied(plan()))
h = hook("general-purpose", "Implement F1", TASK, log=os.path.join(TMP, "no-such-dir", "n.jsonl"))[1]
check("a refusal that cannot be recorded is not made", h == {}, str(h)[:120])
shutil.rmtree(TMP, ignore_errors=True)

print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
