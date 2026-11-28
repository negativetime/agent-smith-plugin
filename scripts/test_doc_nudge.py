#!/usr/bin/env python3
"""Test for doc_nudge.py (pure stdlib, no model calls).

Runs the hook as a subprocess, the way Claude Code does, against a temp state dir.
Covers: which Writes are doc-shaped, the once-per-file and per-session caps, that the
output never carries a permission decision, and that bad input fails silent.
"""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "doc_nudge.py")
T = tempfile.mkdtemp(prefix="doc_nudge_test_")
ENV = {**os.environ, "SMITH_NUDGE_STATE_DIR": os.path.join(T, "state"),
       "SMITH_DOC_NUDGE_MIN_CHARS": "6000", "SMITH_DOC_NUDGE_MAX": "2"}
FAILS = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def run(payload, raw=None):
    r = subprocess.run([sys.executable, "-B", HOOK], input=raw if raw is not None else json.dumps(payload),
                       capture_output=True, text=True, env=ENV)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def doc(headings=4, size=8000, script=False):
    body = "".join(f"<h2>Section {i}</h2>\n" for i in range(headings))
    body += "<p>" + "plain prose about the project. " * (size // 30) + "</p>\n"
    if script:
        body += "<script>console.log(1)</script>\n"
    return f"<!DOCTYPE html><html><head><title>x</title></head><body>{body}</body></html>"


def write(path, content, session="s1", tool="Write"):
    return {"tool_name": tool, "session_id": session,
            "tool_input": {"file_path": path, "content": content}}


# --- what counts as a doc -----------------------------------------------------
out = run(write("/Users/x/Developer/App/PROJECT.html", doc(), session="a"))
check("a large headed HTML doc nudges", "[agent-smith]" in out and "doc-format" in out)
if out:
    hso = json.loads(out)["hookSpecificOutput"]
    check("the nudge carries no permission decision", "permissionDecision" not in hso)
    check("the nudge names the prompt file and the proof step",
          "doc-format-prompt.txt" in hso["additionalContext"] and "proof_doc.py" in hso["additionalContext"])
else:
    check("the nudge carries no permission decision", False)
    check("the nudge names the prompt file and the proof step", False)

check("a small doc is quiet", run(write("/p/x.html", doc(size=1000), session="b")) == "")
check("a page with a script is quiet (app, artifact or site)",
      run(write("/p/x.html", doc(script=True), session="c")) == "")
check("a page with under 3 headings is quiet", run(write("/p/x.html", doc(headings=2), session="d")) == "")
check("a markdown draft is quiet: drafting is the right half",
      run(write("/p/draft.md", "# t\n## a\n## b\n## c\n" + "words " * 2000, session="e")) == "")
check("skill machinery under ~/.claude is quiet",
      run(write(os.path.expanduser("~/.claude/skills/x/doc.html"), doc(), session="f")) == "")
check("an Edit is never touched", run(write("/p/x.html", doc(), session="g", tool="Edit")) == "")

# --- rate limits --------------------------------------------------------------
check("first write of a file nudges", run(write("/p/one.html", doc(), session="h")) != "")
check("the same file again is quiet", run(write("/p/one.html", doc(), session="h")) == "")
check("a second file nudges", run(write("/p/two.html", doc(), session="h")) != "")
check("a third file in the session is quiet (cap 2)", run(write("/p/three.html", doc(), session="h")) == "")
check("a new session nudges again", run(write("/p/three.html", doc(), session="i")) != "")

# --- never breaks a tool call ------------------------------------------------
check("garbage on stdin exits 0 silently", run(None, raw="not json") == "")
check("a missing content field is quiet", run({"tool_name": "Write", "tool_input": {"file_path": "/p/x.html"}}) == "")

print(f"\n{len(FAILS)} failed" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
