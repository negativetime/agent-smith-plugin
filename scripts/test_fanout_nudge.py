#!/usr/bin/env python3
"""Probes for fanout_nudge.py (the Agent-tool PreToolUse nudge toward smith_agent --explore).

Runs the hook as a subprocess with its state dir and fire log in a temp dir, so it never
touches the real /tmp state or data/nudges.jsonl. No model calls.
    python3 -B scripts/test_fanout_nudge.py
"""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.environ.get("FANOUT_HOOK") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "fanout_nudge.py")
FAILS = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        FAILS.append(name)


def run(tmp, session, subagent_type, prompt, **extra):
    env = dict(os.environ, SMITH_NUDGE_STATE_DIR=os.path.join(tmp, "state"),
               SMITH_NUDGE_LOG=os.path.join(tmp, "nudges.jsonl"))
    env.pop("SMITH_FANOUT_NUDGE_AFTER", None)
    env.pop("SMITH_FANOUT_NUDGE_EVERY", None)
    ti = {"description": "d", "prompt": prompt, "subagent_type": subagent_type}
    ti.update(extra)
    payload = {"tool_name": "Agent", "session_id": "probe-" + os.path.basename(tmp) + session, "tool_input": ti}
    p = subprocess.run([sys.executable, "-B", HOOK], input=json.dumps(payload),
                       capture_output=True, text=True, env=env, timeout=20)
    out = p.stdout.strip()
    return p.returncode, (json.loads(out) if out else None)


def fired(r):
    return r[1] is not None


def main():
    with tempfile.TemporaryDirectory() as tmp:
        # 1. Explore fires on its FIRST call in a session, even with a write-ish verb.
        r = run(tmp, "s1", "Explore", "Find where we fix the cache key and cite file:line")
        check("Explore: first call fires", fired(r))
        check("Explore: 'fix the' in the prompt does not silence it", fired(r))
        hso = (r[1] or {}).get("hookSpecificOutput", {})
        check("nudge carries NO permissionDecision (never skips a permission check)",
              fired(r) and "permissionDecision" not in hso
              and "permissionDecisionReason" not in hso)
        check("nudge names smith_agent.py --explore", "--explore" in hso.get("additionalContext", ""))
        # 2. Then every 3rd: calls 2, 3 quiet, 4 fires.
        seq = [fired(run(tmp, "s1", "Explore", "where is X")) for _ in range(3)]
        check("Explore: calls 2,3 quiet, 4 fires", seq == [False, False, True])
        # 3. general-purpose keeps the quiet first call and the verb guard.
        g1 = run(tmp, "s2", "general-purpose", "Investigate and summarize the sync code")
        g2 = run(tmp, "s2", "general-purpose", "Investigate and summarize the sync code")
        check("general-purpose: first call quiet", not fired(g1))
        check("general-purpose: second read-only call fires", fired(g2))
        g3 = run(tmp, "s3", "general-purpose", "Implement Task 2: add the cache")
        g4 = run(tmp, "s3", "general-purpose", "Implement Task 3: add the index")
        check("general-purpose: implementation dispatch never fires", not fired(g3) and not fired(g4))
        # 4. Other types and worktree isolation stay silent.
        check("code-reviewer silent", not fired(run(tmp, "s4", "code-reviewer", "review it")))
        check("isolation=worktree silent",
              not fired(run(tmp, "s5", "Explore", "find X", isolation="worktree")))
        # 5. Every fire is logged; quiet calls are not.
        log = os.path.join(tmp, "nudges.jsonl")
        lines = [json.loads(l) for l in open(log)] if os.path.exists(log) else []
        check("fire log has exactly the 3 fires", len(lines) == 3)
        check("fire log rows name hook, session, n, type",
              all({"hook", "session", "n", "type", "ts"} <= set(l) for l in lines))
        # 6. A broken payload never breaks the tool call.
        p = subprocess.run([sys.executable, "-B", HOOK], input="not json",
                           capture_output=True, text=True, timeout=20)
        check("bad payload exits 0 silently", p.returncode == 0 and not p.stdout.strip())
    print(f"\n{'ALL PASS' if not FAILS else str(len(FAILS)) + ' FAILED'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
