#!/usr/bin/env python3
"""Probes for research_nudge.py, run as a subprocess the way Claude Code runs it.
    python3 -B scripts/test_research_nudge.py
"""
import json, os, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
state = tempfile.mkdtemp(prefix="rnudge-")
fails = 0
def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f"   [{detail}]" if not ok else ""))
def fire(tool="WebSearch", session="s1", query="latest swift version", ti=None):
    p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "research_nudge.py")], capture_output=True, text=True,
                       input=json.dumps({"tool_name": tool, "session_id": session, "tool_input": ti or {"query": query}}),
                       env=dict(os.environ, SMITH_NUDGE_STATE_DIR=state))
    return p.returncode, p.stdout
rc, out = fire()
msg = json.loads(out)["hookSpecificOutput"] if out.strip() else {}
text = msg.get("additionalContext", "")
check("the FIRST search of a session is nudged, and never blocked",
      rc == 0 and "Web call #1" in text and "permissionDecision" not in msg, out[:120])
check("it gives the runnable command with the query and stdin closed",
      '--tag research "latest swift version" < /dev/null' in text)
check("it names the route that is live: Ollama Cloud, not z.ai and not Gemini",
      "gpt-oss:120b-cloud" in text and "z.ai" not in text and "Gemini" not in text and "--model pro" not in text)
check("it says subagents too, and when to keep searching", "subagents too" in text and "several searches" in text)
outs = [fire()[1] for _ in range(4)]          # searches 2..5
check("then every second search: quiet on 2 and 4, speaks on 3 and 5",
      [bool(o.strip()) for o in outs] == [False, True, False, True], str([bool(o.strip()) for o in outs]))
check("another session starts its own count", "Web call #1" in fire(session="s2")[1])
t = fire(tool="WebFetch", session="s3", ti={"url": "https://x.org/r", "prompt": 'What is the "latest" release?'})[1]
check("a WebFetch is nudged with its question (quotes made safe), and told a named URL is not fetched",
      "(WebFetch)" in t and "What is the 'latest' release?" in t and "does not open one URL" in t, t[:200])
check("both Exa tools are its business, on the same count as the session's other web calls",
      fire(tool="mcp__claude_ai_Exa__web_fetch_exa", session="s3", ti={"urls": ["https://x.org"]})[1].strip() == ""
      and "Web call #3" in fire(tool="mcp__claude_ai_Exa__web_search_exa", session="s3")[1])
check("another tool is not its business", fire(tool="Read")[1].strip() == "")
p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "research_nudge.py")], capture_output=True, text=True, input="not json")
check("bad input never breaks the tool call", p.returncode == 0 and not p.stdout.strip())
print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
