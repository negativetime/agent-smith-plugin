#!/usr/bin/env python3
"""Probes for research_nudge.py, run as a subprocess the way Claude Code runs it.

Since 2026-12-28 (Josh: "add the page-read route and the main-session refusal"): a main-session
web call is refused with the fleet command, an identical re-send runs, subagents are only nudged,
and the web-fetch agent (no shell) gets nothing.
    python3 -B scripts/test_research_nudge.py
"""
import json, os, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
state = tempfile.mkdtemp(prefix="rnudge-")
LOG = os.path.join(state, "nudges.jsonl")
HOME = tempfile.mkdtemp(prefix="rnudge-home-")      # holds the balance cache the hook reads
CACHE = os.path.join(HOME, "Library", "Caches", "agent-smith", "ollama_balance.json")
fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f"   [{detail}]" if not ok else ""))


def fire(tool="WebSearch", session="s1", query="latest swift version", ti=None, agent=None, raw=None):
    payload = {"tool_name": tool, "session_id": session, "tool_input": ti or {"query": query}}
    if agent:
        payload.update(agent_id="a1", agent_type=agent)
    p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "research_nudge.py")], capture_output=True,
                       text=True, input=raw if raw is not None else json.dumps(payload),
                       env=dict(os.environ, SMITH_NUDGE_STATE_DIR=state, SMITH_NUDGE_LOG=LOG, HOME=HOME))
    out = json.loads(p.stdout) if p.stdout.strip() else {}
    return p.returncode, out


def denied(out):
    return (out.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny"


def reason(out):
    h = out.get("hookSpecificOutput") or {}
    return h.get("permissionDecisionReason") or h.get("additionalContext") or ""


def log_actions():
    try:
        return [json.loads(l)["action"] for l in open(LOG)]
    except OSError:
        return []


# --- main session: refused, with the command; the identical re-send runs
rc, out = fire()
check("a main-session WebSearch is refused (and the hook still exits 0)", rc == 0 and denied(out), str(out)[:160])
check("the refusal gives the research command with the query quoted and stdin closed",
      "gemini.py --tag research 'latest swift version' < /dev/null" in reason(out), reason(out)[:300])
check("it says how to run it on Claude anyway: re-send the identical call",
      "re-send the IDENTICAL call" in reason(out))
check("Josh sees why the call shows as failed", "Expected, not an error" in str(out.get("systemMessage")))
rc, out = fire()
check("the identical re-send runs (no output, no refusal)", rc == 0 and not out, str(out)[:120])
rc, out = fire()
check("the escape is used up: the same call a third time is refused again", denied(out))
check("a different query is refused on its own", denied(fire(query="what changed in zig 0.15")[1]))

rc, out = fire(tool="WebFetch", ti={"url": "https://x.org/r", "prompt": "What's the latest release?"})
r = reason(out)
check("a main-session WebFetch is refused with the --url command, URL and question shell-quoted",
      denied(out) and "--tag research --url https://x.org/r 'What'\"'\"'s the latest release?' < /dev/null" in r, r[:300])
check("an Exa fetch takes its first URL from a list",
      "--url https://e.org/a" in reason(fire(tool="mcp__claude_ai_Exa__web_fetch_exa",
                                             ti={"urls": ["https://e.org/a", "https://e.org/b"]})[1]))
check("an Exa search is refused like WebSearch",
      denied(fire(tool="mcp__claude_ai_Exa__web_search_exa", ti={"query": "x y z"})[1]))
check("[claude] in a WebFetch prompt runs at once",
      not fire(tool="WebFetch", ti={"url": "https://x.org", "prompt": "[claude] read the table"})[1])
check("a SoundCheck lookup runs untouched", not fire(query="SoundCheck 25 release notes")[1])

# --- subagents: never refused
rc, out = fire(session="sub1", agent="general-purpose")
check("a subagent's search is nudged, never refused", rc == 0 and not denied(out) and "Web call #1" in reason(out),
      str(out)[:160])
check("the nudge carries the same command", "gemini.py --tag research 'latest swift version'" in reason(out))
seq = [bool(fire(session="sub1", agent="general-purpose")[1]) for _ in range(4)]
check("then every second call: quiet on 2 and 4, speaks on 3 and 5", seq == [False, True, False, True], str(seq))
check("the web-fetch agent (no shell) gets nothing at all",
      not fire(tool="WebFetch", session="wf", ti={"url": "https://x.org", "prompt": "q"}, agent="web-fetch")[1])

# --- the route known to be down: no refusal
os.makedirs(os.path.dirname(CACHE), exist_ok=True)
json.dump({"at": 0, "left": 4.0}, open(CACHE, "w"))
rc, out = fire(session="down")
check("allowance at the reserve: the main-session call runs, told the route is paused",
      not denied(out) and "paused" in reason(out), str(out)[:200])
json.dump({"at": 0, "left": 30.0}, open(CACHE, "w"))
check("allowance above the reserve: refused again", denied(fire(session="down2")[1]))

# --- the log, and the never-break rules
acts = log_actions()
check("refusals, escapes, opt-outs and nudges are logged for the next check",
      {"refuse", "escape", "opt_out", "nudge"} <= set(acts), str(sorted(set(acts))))
check("another tool is not its business", not fire(tool="Read", ti={"file_path": "/x"})[1])
rc, out = fire(raw="not json")
check("bad input never breaks the tool call", rc == 0 and not out)
ro = os.path.join(state, "ro")
os.makedirs(ro)
os.chmod(ro, 0o500)
p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "research_nudge.py")], capture_output=True, text=True,
                   input=json.dumps({"tool_name": "WebSearch", "session_id": "ro", "tool_input": {"query": "q"}}),
                   env=dict(os.environ, SMITH_NUDGE_STATE_DIR=os.path.join(ro, "x"), SMITH_NUDGE_LOG=LOG, HOME=HOME))
os.chmod(ro, 0o700)
check("when it cannot remember a refusal it does not refuse (no call is refused blind)",
      p.returncode == 0 and '"deny"' not in p.stdout, p.stdout[:160])

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
