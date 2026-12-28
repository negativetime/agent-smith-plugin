#!/usr/bin/env python3
"""PreToolUse hook on Claude's web tools: main-session web work goes to the fleet.

History. From 2026-07-28 this was a nudge that never blocked: quiet for the first searches of a
session, then the `gemini.py --tag research` command. Rewritten 2026-12-24 (Josh: "Use Ollama
Cloud for web") to name the new route (ollama.com's web search plus gpt-oss:120b-cloud, 20 of 20
on the release questions) and to fire on WebSearch, WebFetch and both Exa tools.

REDESIGNED 2026-12-28 (Josh: "yes, add the page-read route and the main-session refusal").
Measured four days after the rewrite: 226 web calls on Claude from 12-25 to 12-28 against ONE
fleet research run. A nudge is read and ignored. 158 of the 226 read a page the caller already
had, which the search route does not replace, so gemini.py gained `--url` (Ollama Cloud reads
the page, the model answers from it). Now:

  * MAIN SESSION (the hook input has no agent_id): the call is REFUSED, and the refusal carries
    the command that does the same work on the fleet. A search becomes
    `gemini.py --tag research "<query>"`; a page read becomes
    `gemini.py --tag research --url <url> "<question>"`. To run it on Claude anyway (several
    searches that build on each other, a page behind a login or drawn by scripts, a page Claude
    must read closely itself, or the fleet call failed), re-send the IDENTICAL call within
    ESCAPE_WINDOW_S: it runs. A WebFetch whose prompt contains [claude] runs at once.
  * SUBAGENT (agent_id present; the hook docs: "present when the hook fires inside a subagent"):
    never refused, because most subagents doing web work are the web-fetch agent, which has no
    shell, so a refusal would break it rather than reroute it. Other subagents get the nudge as
    before; the web-fetch agent gets nothing, since it cannot act on it.
  * SoundCheck: a call that names it runs untouched.
  * The route known to be down (the cached Ollama balance at or under the reserve): a nudge
    naming nothing, never a refusal.

Every refusal, escape and nudge is a line in data/nudges.jsonl (hook "research"), so the next
check can count them. Never allowed to break a tool call: any failure exits 0 and the call runs.
"""
import hashlib
import json
import os
import shlex
import sys
import time

# Subagent nudge cadence: quiet before this many web calls a session, then every Nth.
QUIET_BEFORE = int(os.environ.get("SMITH_NUDGE_AFTER", "1"))
REPEAT_EVERY = max(1, int(os.environ.get("SMITH_NUDGE_EVERY", "2")))
STATE_DIR = os.environ.get("SMITH_NUDGE_STATE_DIR") or "/tmp/agent-smith-nudge"
ESCAPE_WINDOW_S = 1800          # an identical call within 30 minutes of its refusal runs
OPT_OUT = "[claude]"
SC_MARKERS = ("soundcheck", "listeninc", "listen, inc")
BALANCE_CACHE = os.path.expanduser("~/Library/Caches/agent-smith/ollama_balance.json")
RESERVE_USD = float(os.environ.get("SMITH_OLLAMA_RESERVE_USD") or 5)
GEMINI = "~/.claude/skills/agent-smith/scripts/gemini.py"

#: Every tool Claude does web work with, the same four gap_report.py counts.
WEB_TOOLS = ("WebSearch", "WebFetch", "mcp__claude_ai_Exa__web_search_exa",
             "mcp__claude_ai_Exa__web_fetch_exa")
FETCH_TOOLS = ("WebFetch", "mcp__claude_ai_Exa__web_fetch_exa")
#: Subagents with no shell: a command in a nudge is noise to them.
NO_SHELL_AGENTS = ("web-fetch",)


def _log(session, action, tool, agent_type=""):
    try:
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.environ.get("SMITH_NUDGE_LOG") or os.path.join(here, "data", "nudges.jsonl")
        with open(path, "a") as fh:
            fh.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "hook": "research",
                                 "session": session, "action": action, "tool": tool,
                                 "agent_type": agent_type or None}) + "\n")
    except Exception:
        pass


def _route_down():
    """True only when the cached balance says the allowance is at or under the reserve. A missing
    or unreadable cache is not proof the route is down: gemini.py reads the balance itself."""
    try:
        with open(BALANCE_CACHE) as fh:
            left = json.load(fh).get("left")
        return isinstance(left, (int, float)) and left <= RESERVE_USD
    except Exception:
        return False


def _count(session):
    n = 1
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        fp = os.path.join(STATE_DIR, session + ".count")
        if os.path.isfile(fp) and time.time() - os.path.getmtime(fp) > 86400:
            os.remove(fp)
        if os.path.isfile(fp):
            with open(fp) as fh:
                n = int((fh.read() or "0").strip() or 0) + 1
        with open(fp, "w") as fh:
            fh.write(str(n))
    except Exception:
        pass
    return n


def _escaped(session, key):
    """True when this exact call was refused within ESCAPE_WINDOW_S (the escape is used up);
    otherwise remember it as refused now and return False."""
    fp = os.path.join(STATE_DIR, session + ".web_refused.json")
    now = time.time()
    try:
        with open(fp) as fh:
            seen = {k: v for k, v in json.load(fh).items() if now - v < ESCAPE_WINDOW_S}
    except Exception:
        seen = {}
    hit = key in seen
    if hit:
        seen.pop(key)
    else:
        seen[key] = now
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(fp, "w") as fh:
            json.dump(seen, fh)
    except Exception:
        return True                    # cannot remember a refusal: never refuse blind
    return hit


def _first_url(ti):
    u = ti.get("url") or ti.get("urls") or ""
    if isinstance(u, list):
        u = u[0] if u else ""
    return str(u)


def _command(tool, ti):
    if tool in FETCH_TOOLS:
        url = _first_url(ti) or "<url>"
        question = str(ti.get("prompt") or ti.get("query") or "").strip()[:300] \
            or "<what you want from the page>"
        return (f"python3 {GEMINI} --tag research --url {shlex.quote(url)} "
                f"{shlex.quote(question)} < /dev/null")
    query = str(ti.get("query") or ti.get("prompt") or "").strip()[:300] or "<the question>"
    return f"python3 {GEMINI} --tag research {shlex.quote(query)} < /dev/null"


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    tool = str(payload.get("tool_name") or "")
    if tool not in WEB_TOOLS:
        return 0
    ti = payload.get("tool_input") or {}
    if not isinstance(ti, dict):
        return 0
    session = str(payload.get("session_id") or "nosession").replace("/", "_")[:80]
    agent_id, agent_type = payload.get("agent_id"), str(payload.get("agent_type") or "")
    text = json.dumps(ti).lower()
    if any(m in text for m in SC_MARKERS):
        return 0                                           # Listen's material: let it run
    short = tool.rsplit("__", 1)[-1]
    n = _count(session)

    if not agent_id and OPT_OUT in text:
        _log(session, "opt_out", short)
        return 0
    if not agent_id and not _route_down():
        key = hashlib.sha256((tool + json.dumps(ti, sort_keys=True)).encode()).hexdigest()[:24]
        if _escaped(session, key):
            _log(session, "escape", short)
            return 0
        _log(session, "refuse", short)
        what = "page read" if tool in FETCH_TOOLS else "web search"
        msg = (f"[agent-smith] Not run: this {what} goes to the fleet, at no Claude-token cost "
               f"(Josh 2026-12-28). Run instead:\n  {_command(tool, ti)}\n"
               + ("Ollama Cloud reads the page and gpt-oss:120b-cloud answers from it, quoting "
                  "it; nothing is searched. Add --url again for up to 5 pages.\n"
                  if tool in FETCH_TOOLS else
                  "It runs ollama.com's web search and gpt-oss:120b-cloud answers from the pages "
                  "(20 of 20 on the 2026-12-24 release questions); the pages it read are its "
                  "'source:' lines.\n")
               + "Re-check a version or date you will act on, then verdict.py good|bad --tag "
                 "research.\nIf this needs Claude (searches that build on each other, a page "
                 "behind a login or drawn by scripts, a page you must read closely yourself, or "
                 "the fleet call failed), re-send the IDENTICAL call and it will run.")
        print(json.dumps({
            "systemMessage": f"agent-smith: {what} sent to the fleet (gemini.py --tag research), "
                             f"not Claude. Expected, not an error.",
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": msg}}))
        return 0

    # A subagent, or the route is down: the old nudge, never a refusal.
    if agent_type in NO_SHELL_AGENTS:
        return 0
    if n < QUIET_BEFORE or (n - QUIET_BEFORE) % REPEAT_EVERY != 0:
        return 0
    if _route_down():
        msg = (f"[agent-smith] Web call #{n} this session ({short}). The fleet's web route is "
               f"paused (the Ollama Cloud allowance is at its reserve), so this runs on Claude.")
    else:
        msg = (f"[agent-smith] Web call #{n} this session ({short}). The fleet answers a factual "
               f"lookup at no Claude-token cost:\n  {_command(tool, ti)}\n"
               f"One search (or the pages you name with --url), one answer; keep going yourself "
               f"when the question needs several steps. A nudge, not a rule: this call still runs.")
    _log(session, "nudge", short, agent_type)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                             "additionalContext": msg}}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
