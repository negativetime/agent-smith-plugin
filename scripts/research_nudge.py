#!/usr/bin/env python3
"""PreToolUse nudge: remind Claude that web research has a trusted fleet route.

The offload gap report has said the same thing since 2026-07-19 — web research is
~3% delegated while `research @ gemini-pro` sits at an 11-good/1-bad measured trust.
Documenting the habit in SKILL.md and memory did not change it, because the moment
of decision is when Claude reaches for WebSearch, not when it reads a doc.

Design constraints (Josh has ADHD — nudges must be sparse and actionable):
  * NEVER block. A blocked lookup is worse than an undelegated one.
  * Stay quiet for the first few searches in a session: one or two quick lookups
    are legitimately faster inline. A BURST is what signals real research.
  * Say the specific command, not "consider delegating".

REWRITTEN 2026-12-24 (Josh: "Use Ollama Cloud for web", then "do these next: subagent
searches"). Measured that day over 30 days: 509 web calls on Claude against 7 fleet runs, and
the nudge HAD reached subagents all along (its text is in their transcripts about 200 times).
It was ignored because it was true: it pointed at z.ai GLM (5 to 6 of 20 on release
questions) and offered Gemini, now out. The route is now Ollama Cloud's own web search plus
gpt-oss:120b-cloud (20 of 20, 2 to 4 s), so the text says that, and it speaks on the FIRST
search and every second one after, since one fleet call replaces the search and the reading.
Still never blocks: the route is one search and one answer, and a question that needs
several searches or a page read closely is rightly Claude's.

Never allowed to break a tool call: any failure exits 0 silently.
"""
import json
import os
import sys
import time

# Quiet for this many WebSearch calls per session, then nudge on each Nth after.
QUIET_BEFORE = int(os.environ.get("SMITH_NUDGE_AFTER", "1"))
REPEAT_EVERY = max(1, int(os.environ.get("SMITH_NUDGE_EVERY", "2")))
STATE_DIR = os.environ.get("SMITH_NUDGE_STATE_DIR") or "/tmp/agent-smith-nudge"


#: Every tool Claude does web work with, the same four gap_report.py counts (2026-12-24, Josh:
#: "wire the nudge to WebFetch and Exa too"): of 509 web calls in 30 days about 230 were these
#: three. One count a session across all four.
WEB_TOOLS = ("WebSearch", "WebFetch", "mcp__claude_ai_Exa__web_search_exa",
             "mcp__claude_ai_Exa__web_fetch_exa")


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    tool = str(payload.get("tool_name") or "")
    if tool not in WEB_TOOLS:
        return 0

    session = str(payload.get("session_id") or "nosession").replace("/", "_")[:80]
    n = 1
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        fp = os.path.join(STATE_DIR, session + ".count")
        # Stale sessions shouldn't inherit an old count.
        if os.path.isfile(fp) and time.time() - os.path.getmtime(fp) > 86400:
            os.remove(fp)
        if os.path.isfile(fp):
            with open(fp) as fh:
                n = int((fh.read() or "0").strip() or 0) + 1
        with open(fp, "w") as fh:
            fh.write(str(n))
    except Exception:
        pass

    if n < QUIET_BEFORE or (n - QUIET_BEFORE) % REPEAT_EVERY != 0:
        return 0

    query = ""
    try:
        ti = payload.get("tool_input") or {}
        # A search has a query. A fetch has the question it wants answered from the page.
        query = str(ti.get("query") or ti.get("prompt") or "")[:160].replace('"', "'")
    except Exception:
        pass

    msg = (
        f"[agent-smith] Web call #{n} this session ({tool.rsplit('__', 1)[-1]}). A factual lookup (a version, a date, a "
        f"price, what a doc says, what changed in X) is answered by the fleet in 2 to 4 seconds "
        f"at no Claude-token cost, search and reading included:\n"
        f'  python3 ~/.claude/skills/agent-smith/scripts/gemini.py --tag research "{query}" < /dev/null\n'
        f"It runs ollama.com's web search and has gpt-oss:120b-cloud answer from the pages "
        f"(20 of 20 on the 2026-12-24 release questions); the URLs it read are the 'source:' "
        f"lines it prints. It searches for the answer; it does not open one URL you name. One "
        f"search, one answer: keep going yourself when the question needs several searches, a "
        f"given page, or a page read closely. Then verdict.py good|bad --tag research. "
        f"This applies to subagents too. A nudge, not a rule: this search still runs."
    )
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": msg,
        }
    }))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
