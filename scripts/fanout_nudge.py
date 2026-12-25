#!/usr/bin/env python3
"""PreToolUse nudge: remind Claude that read-only subagent fan-out has a trusted fleet route.

gap_report.py has flagged this the same way since 2026-07-27 — read-only subagent
fan-out (Agent tool calls that just read/search/summarize, no mutation) is 0%
delegated against 735 Claude-side calls (~6M out tokens), while both
`subagent-fanout @ gpt-oss:20b` (local, free) and `subagent-fanout @ glm-5.2`
(z.ai Coding Plan, $18/mo flat, marginal cost $0) are measured good/0 bad.
Same lesson as research_nudge.py: documenting the gap in memory/SKILL.md didn't
move it, because the decision moment is when Claude reaches for the Agent tool,
not when it reads a doc.

REDESIGNED 2026-12-20 (Josh: "make the fan-out nudge actually work"). Measured that day over
30 days of transcripts: 204 Agent calls, and the gap report counted ALL of them as read-only
fan-out (~1.63M "output tokens"). Read by hand, only the 6 Explore calls were read-only
questions; the rest were implementation agents ("Implement Task 9", "Fix review findings",
"Build hifi-comps tasks 4-5") and code reviews, which --explore cannot take (no write access, no
earned trust on review judgment). And this hook's old check let "Implement Task N" through,
because a "do not modify X" anywhere in a prompt counted as declaring the whole job read-only.
Two things were wrong: the measure, and a nudge that only ADDED CONTEXT, so the dispatch it was
about had already started by the time Claude read it. Now:
  * readonly_dispatch() is the one rule, shared with gap_report.py: an Explore agent is
    read-only by construction; a general-purpose one only when its DESCRIPTION opens with a
    question verb (find, map, trace, ...), names no mutating or review work, and its prompt
    declares read-only. Implementation and review dispatches are never touched.
  * A read-only dispatch is DENIED with the exact smith_agent command, so the decision changes
    at the moment it is made. Escape hatch: put [claude] in the description and re-send (the
    question needs Claude's judgment, or --explore failed on it). SoundCheck work is never
    denied: --explore defaults to a cloud model, and Listen's material stays off the cloud.

Never allowed to break a tool call: any failure exits 0 silently.
"""
import json
import os
import sys
import time

STATE_DIR = os.environ.get("SMITH_NUDGE_STATE_DIR") or "/tmp/agent-smith-nudge"

# An explicit read-only DECLARATION outranks everything below it. Measured the
# hard way (twice in one hour, 2026-08-10): keyword matching cannot see negation.
# "Read-only investigation. Do NOT submit, release, or commit" was silenced by the
# `commit` marker, and "Do not modify any files" by `modify` — prohibitions read as
# intent. Any keyword rule over free text needs this precedence, not more keywords.
DECLARED_READONLY = (
    "read-only", "read only", "do not modify", "don't modify", "do not edit",
    "don't edit", "no edits", "without modifying", "do not write", "don't write",
    "do not change", "don't change", "make no changes",
)
def _capacity_suffix():
    """This route's plan (GLM) when it is behind pace or used up, from capacity.py's
    cache; never the network. "" on any failure: a nudge must not break a tool call."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import capacity
        return capacity.nudge_suffix()
    except Exception:
        return ""


def _log_fire(session, n, subagent_type):
    """One line per nudge shown, so a later gap report can tell whether the nudge moved
    anything (the 08-10 measure of 81 fires had to be rebuilt from transcripts)."""
    try:
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.environ.get("SMITH_NUDGE_LOG") or os.path.join(here, "data", "nudges.jsonl")
        with open(path, "a") as fh:
            fh.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "hook": "fanout",
                                 "session": session, "n": n, "type": subagent_type}) + "\n")
    except Exception:
        pass


import re

# A general-purpose description must OPEN like a question to count as read-only.
QUESTION_OPENERS = re.compile(
    r"^\s*(find|map|trace|locate|research|investigate|summari[sz]e|list|survey|enumerate|"
    r"compare|gather|look up|look for|check (?:where|which|whether|how)|which|where|what|how|"
    r"explain|collect|catalog|inventory)\b", re.I)
# Work that is not a read-only question whatever the prompt says: building, and judging.
NOT_FANOUT = re.compile(
    r"\b(implement\w*|fix\w*|build\w*|finish\w*|write|add|create|port|wire|apply|refactor\w*|"
    r"migrat\w*|update|rename|delete|remove|review\w*|task \d|tasks \d|plan \d|phase \d)\b", re.I)
OPT_OUT = "[claude]"
SC_MARKER = "soundcheck"


def readonly_dispatch(tool_input):
    """True when an Agent call is a read-only question --explore can take. The one rule, shared
    with gap_report.py (see the docstring)."""
    ti = tool_input or {}
    if ti.get("isolation"):
        return False
    kind = str(ti.get("subagent_type") or "")
    if kind == "Explore":
        return True
    if kind not in ("general-purpose", ""):
        return False
    desc = str(ti.get("description") or "")
    prompt = str(ti.get("prompt") or "").lower()
    return bool(QUESTION_OPENERS.search(desc) and not NOT_FANOUT.search(desc)
                and any(w in prompt for w in DECLARED_READONLY))


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if payload.get("tool_name") != "Agent":
        return 0
    tool_input = payload.get("tool_input") or {}
    if not readonly_dispatch(tool_input):
        return 0
    description = str(tool_input.get("description") or "")
    text = (description + " " + str(tool_input.get("prompt") or "")).lower()
    if OPT_OUT in description.lower() or SC_MARKER in text:
        return 0                     # asked for Claude, or Listen's material: let it run

    session = str(payload.get("session_id") or "nosession").replace("/", "_")[:80]
    n = 1
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        fp = os.path.join(STATE_DIR, session + ".fanout_count")
        if os.path.isfile(fp) and time.time() - os.path.getmtime(fp) > 86400:
            os.remove(fp)
        if os.path.isfile(fp):
            with open(fp) as fh:
                n = int((fh.read() or "0").strip() or 0) + 1
        with open(fp, "w") as fh:
            fh.write(str(n))
    except Exception:
        pass
    _log_fire(session, n, str(tool_input.get("subagent_type") or ""))

    msg = (
        f"[agent-smith] Not dispatched: \"{description[:100] or 'read-only question'}\" is a "
        f"read-only question, and the fleet answers those at no Claude-token cost (subagent-fanout "
        f"on z.ai glm-5.4, flat-rate). Run it instead:\n"
        f"  python3 ~/.claude/skills/agent-smith/scripts/smith_agent.py --explore <dir> "
        f"--question \"<the prompt>\" < /dev/null\n"
        f"Several independent questions: one file, '---' between them, run in parallel:\n"
        f"  ... --explore <dir> --fanout questions.txt -j 4 < /dev/null\n"
        f"A fan-out writes fanout-brief.md (each answer's own opening): read that first, then "
        f"only the whole answers you need.\n"
        f"Every answer cites path:line and says how many citations resolved; re-check the "
        f"load-bearing ones, then verdict.py good|bad --tag subagent-fanout --script smith_agent.\n"
        f"If this needs Claude's own judgment, or --explore failed on it, re-send the same Agent "
        f"call with {OPT_OUT} in its description and it will run."
    )
    msg += _capacity_suffix()
    # The deny shows in the UI as a failed agent; this line tells Josh why (2026-12-20, "fix
    # failed agent": nothing had failed, the hook had sent the question to the fleet).
    note = (f"agent-smith: \"{description[:60] or 'read-only question'}\" goes to the fleet "
            f"(smith_agent --explore), not a Claude subagent. Expected, not an error.")
    print(json.dumps({"systemMessage": note, "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": msg,
    }}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
