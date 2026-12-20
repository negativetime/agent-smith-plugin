#!/usr/bin/env python3
"""PreToolUse nudge: a large hand-written HTML info doc has a trusted fleet route.

Found 2026-11-27 (Notesmith "agent-smith quiet since 11-09: why"): the only automatic
nudges were on WebSearch (research_nudge.py) and Agent (fanout_nudge.py), so nothing
spoke up when a session wrote a PROJECT.html, brief or status doc by hand. The house
rule since 2026-07-12 is that Claude drafts the content as tight markdown and the
fleet does the HTML (playbook 5), because styled HTML costs ~3x the tokens of the
same content as markdown and the conversion is mechanical.

Design constraints (Josh has ADHD, nudges must be sparse and actionable):
  * NEVER block. A blocked doc is worse than an undelegated one.
  * Only a Write of an .html/.htm file at least SMITH_DOC_NUDGE_MIN_CHARS long that
    reads like an info doc: several headings, no script. A page with <script> is an
    app, an artifact or a site, not a doc; markdown drafts are the CORRECT half and
    never nudge; anything under ~/.claude is skill machinery.
  * At most SMITH_DOC_NUDGE_MAX nudges per session, once per file.
  * Say the specific command, not "consider delegating".

Never allowed to break a tool call: any failure exits 0 silently.
"""
import json
import os
import re
import sys
import time

MIN_CHARS = int(os.environ.get("SMITH_DOC_NUDGE_MIN_CHARS", "6000"))
MAX_PER_SESSION = max(1, int(os.environ.get("SMITH_DOC_NUDGE_MAX", "2")))
STATE_DIR = os.environ.get("SMITH_NUDGE_STATE_DIR", "/tmp/agent-smith-nudge")
MIN_HEADINGS = 3
SKILL = "~/.claude/skills/agent-smith"

_HEADING = re.compile(r"<h[1-4][\s>]", re.I)
_SCRIPT = re.compile(r"<script[\s>]", re.I)


def doc_shaped(path, content):
    """True when this Write looks like a hand-written HTML info doc."""
    if not path.lower().endswith((".html", ".htm")):
        return False
    if os.path.realpath(path).startswith(os.path.realpath(os.path.expanduser("~/.claude")) + os.sep):
        return False
    if len(content) < MIN_CHARS:
        return False
    if _SCRIPT.search(content):
        return False
    return len(_HEADING.findall(content)) >= MIN_HEADINGS


def _capacity_suffix():
    """This route's plan (GLM) when it is behind pace or used up, from capacity.py's
    cache; never the network. "" on any failure: a nudge must not break a tool call."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import capacity
        return capacity.nudge_suffix()
    except Exception:
        return ""


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if payload.get("tool_name") != "Write":
        return 0
    tool_input = payload.get("tool_input") or {}
    path = str(tool_input.get("file_path") or "")
    content = str(tool_input.get("content") or "")
    if not doc_shaped(path, content):
        return 0

    session = str(payload.get("session_id") or "nosession").replace("/", "_")[:80]
    seen = []
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        fp = os.path.join(STATE_DIR, session + ".doc_paths")
        if os.path.isfile(fp) and time.time() - os.path.getmtime(fp) > 86400:
            os.remove(fp)
        if os.path.isfile(fp):
            with open(fp) as fh:
                seen = [line.strip() for line in fh if line.strip()]
        if path in seen or len(seen) >= MAX_PER_SESSION:
            return 0
        with open(fp, "a") as fh:
            fh.write(path + "\n")
    except Exception:
        return 0  # no state means no rate limit: stay silent rather than spam

    kb = len(content) / 1024
    msg = (
        f"[agent-smith] Writing a {kb:.0f} KB HTML doc by hand ({os.path.basename(path)}). "
        f"House path (playbook 5): write the content as a tight markdown draft, then let the "
        f"fleet build the page, free on local Qwen4 (z.ai glm-5.4 low past 20,000 characters):\n"
        f"  python3 {SKILL}/scripts/gemini.py --tag doc-format \"$(cat {SKILL}/references/doc-format-prompt.txt; "
        f"echo; cat {SKILL}/references/html-doc-shell.html)\" < draft.md > doc.html\n"
        f"Shell in the prompt, draft ALONE on stdin: then `verdict.py good|bad --tag doc-format` runs "
        f"proof_doc.py against the draft and attaches the proof itself (the route is still building "
        f"its record, so grade it). Ignore this for an app page, a site page with its own design, or "
        f"an edit of fleet output; it's a nudge, not a rule."
    )
    msg += _capacity_suffix()
    # Context only, NO permissionDecision: an "allow" here would skip the user's own
    # permission prompt for a file write, which a nudge has no business deciding.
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
