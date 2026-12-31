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

PLAN TASKS, 2026-12-30 (Josh: "yes" to a stop here). On 12-26 he decided that the next plan-driven
build sends its implementation tasks to smith_agent --repo on glm-5.4, as a trial on ONE build (10
of 10 on the 12-25 replay). A memory note was the only thing saying so, and the next three plan
builds all went to Haiku subagents. So plan_task_dispatch() recognises "You are implementing Task N
..." and that dispatch is DENIED with the GLM command. The bounds, each checked on every call:
  * One build. The trial belongs to the first session refused; once a plan-task run is in the
    ledger, every other session's plan tasks run untouched (trial_owner). No flag to clear.
  * Not a repo with submodules (Cratekeeper Player) until a real Player build has passed in
    smith_agent's worktree. Not SoundCheck. Not while the GLM plan is used up.
  * [claude] in the description runs it: a task whose code is not in the plan (the replay never
    tried one), or a task that failed on GLM.
Every refusal and pass is a line in data/nudges.jsonl, hook "plan-task".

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


# How every plan implementer of 11-28..12-30 opened ("You are implementing Tasks A2 to A6 and B1
# of ..."), or a description that says the same. Fixers and reviewers open differently.
PLAN_TASK_PROMPT = re.compile(
    r"^\s*you are implementing\b[^\n]{0,220}?\btasks?\s+[a-z]{0,2}\d", re.I)
PLAN_TASK_DESC = re.compile(r"^\s*(?:implement|build)\b.*\btasks?\s+[a-z]{0,2}\d", re.I)
CLAIM_S = 12 * 3600              # a refusal with no GLM run after it holds the trial this long
STAMP = "%Y-%m-%dT%H:%M:%S"


def plan_task_dispatch(tool_input):
    """True when an Agent call hands a written plan's task to an implementer subagent."""
    ti = tool_input or {}
    if str(ti.get("subagent_type") or "") not in ("general-purpose", "claude", ""):
        return False
    return bool(PLAN_TASK_PROMPT.search(str(ti.get("prompt") or ""))
                or PLAN_TASK_DESC.search(str(ti.get("description") or "")))


def _data(name, env):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.environ.get(env) or os.path.join(here, "data", name)


def _rows(path, needle):
    """The JSON lines of `path` that contain `needle`; [] when the file is not there."""
    out = []
    try:
        with open(path, errors="ignore") as fh:
            for line in fh:
                if needle in line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def trial_owner():
    """(session holding the one-build trial or None, whether a GLM plan-task run exists).
    Read from the ledger and the nudge log each time, so there is no state to go stale."""
    log = [r for r in _rows(_data("nudges.jsonl", "SMITH_NUDGE_LOG"), '"plan-task"')
           if r.get("hook") == "plan-task"]
    refused = [r for r in log if r.get("action") == "refuse"]
    runs = sorted(str(r.get("ts")) for r in _rows(_data("usage.jsonl", "SMITH_LEDGER"), '"plan-task"')
                  if r.get("tag") == "plan-task" and r.get("script") == "smith_agent")
    if runs:
        before = [r for r in refused if str(r.get("ts")) <= runs[0]]
        return (before[-1].get("session") if before else None), True
    fresh = time.strftime(STAMP, time.localtime(time.time() - CLAIM_S))
    gone = {r.get("session"): str(r.get("ts")) for r in log if r.get("action") == "opt_out"}
    for r in refused:                   # a session that opted out since then has let the trial go
        if str(r.get("ts")) >= fresh and gone.get(r.get("session"), "") < str(r.get("ts")):
            return r.get("session"), False
    return None, False


def _repos_in(text):
    """Every git checkout named by an absolute path in the prompt, in order."""
    found = []
    for path in re.findall(r"/(?:Users|private|tmp|var)/[^\s`'\"),;]+", text)[:40]:
        path = path.rstrip(".:")
        while len(path) > 1:
            if os.path.exists(os.path.join(path, ".git")):
                if path not in found:
                    found.append(path)
                break
            path = os.path.dirname(path)
    return found


def _glm_out():
    """True only when the cached quota says a GLM window is used up; unknown is not used up."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import capacity
        from datetime import datetime, timezone
        now, snap = datetime.now(timezone.utc), capacity.load()
        return bool(snap and 0 <= capacity.age(snap, now) <= capacity.NUDGE_MAX_AGE
                    and capacity.glm_state(snap.get("glm"), now)[0] == "out")
    except Exception:
        return False


def _log_plan(session, action, description):
    try:
        with open(_data("nudges.jsonl", "SMITH_NUDGE_LOG"), "a") as fh:
            fh.write(json.dumps({"ts": time.strftime(STAMP), "hook": "plan-task",
                                 "session": session, "action": action,
                                 "desc": description[:80]}) + "\n")
        return True
    except Exception:
        return False


def _said_before(session, action):
    return any(r.get("hook") == "plan-task" and r.get("session") == session
               and r.get("action") == action
               for r in _rows(_data("nudges.jsonl", "SMITH_NUDGE_LOG"), '"plan-task"'))


def plan_task(payload, tool_input):
    """The hook's answer for a plan-task dispatch: a dict to print, or None to let it run."""
    description = str(tool_input.get("description") or "")
    prompt = str(tool_input.get("prompt") or "")
    if payload.get("agent_id") or SC_MARKER in (description + " " + prompt).lower():
        return None
    session = str(payload.get("session_id") or "nosession").replace("/", "_")[:80]
    if OPT_OUT in description.lower():
        _log_plan(session, "opt_out", description)
        return None
    repos = _repos_in(prompt)
    nested = next((r for r in repos if os.path.exists(os.path.join(r, ".gitmodules"))), None)
    owner, ran = trial_owner()
    if (ran or owner) and owner != session:
        action, why = "trial_taken", (
            "the one-build GLM trial for plan tasks belongs to another session, so this one runs on "
            "Claude. If you are carrying on that same build in a new window, keep its tasks on "
            "smith_agent --repo (tag plan-task).")
    elif nested:
        action, why = "submodules", (
            f"{nested} has submodules, and no real build of such a repo has passed on smith_agent "
            f"--repo yet, so the GLM trial for plan tasks skips it and this runs on Claude.")
    elif _glm_out():
        action, why = "glm_out", ("the GLM Coding Plan window is used up, so this plan task runs on "
                                  "Claude.")
    else:
        action = "refuse"
    told = action != "refuse" and _said_before(session, action)
    logged = _log_plan(session, action, description)
    if action != "refuse":
        return None if told else {"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "additionalContext": "[agent-smith] " + why}}
    if not logged:
        return None                      # an unrecorded refusal cannot be bounded: never refuse blind
    label = description[:80] or "plan task"
    msg = (
        f"[agent-smith] Not dispatched: \"{label}\" is a task from a written plan. Josh's trial "
        f"(12-26, 12-30) sends ONE build's plan tasks to glm-5.4 instead of a subagent, and this "
        f"session's build is it. For each task, in plan order (one contract per task):\n"
        f"1. Commit the task before it: --repo starts from HEAD.\n"
        f"2. Write a contract file: front matter between --- lines (model: glm-5.4, backend: openai, "
        f"base_url: zai-coding, tag: plan-task, write_scope: [\"the exact files\"], verify: the "
        f"task's own test command, max_turns: 60, max_gen_tokens: 12000, num_ctx: 131072), then the "
        f"task's text word for word, plus: follow the steps in order, do not commit or run git.\n"
        f"3. Run it in the background:\n"
        f"  heavy run --weight light --name \"plan-task <id> glm\" -- 'SMITH_CMD_TIMEOUT=600 "
        f"SMITH_VERIFY_TIMEOUT=900 python3 -B ~/.claude/skills/agent-smith/scripts/smith_agent.py "
        f"--repo {repos[0] if repos else '<worktree>'} --contract <file> --settle patch < /dev/null'\n"
        f"4. Read the whole patch, git apply it, run the tests yourself, review, commit. Then "
        f"verdict.py good|bad \"why\" --run-id <id> --tag plan-task --script smith_agent "
        f"--model glm-5.4.\n"
        f"Use a subagent instead, by re-sending with {OPT_OUT} in the description, when the plan does "
        f"not already hold the task's code (untested on GLM), or the GLM run failed or its patch "
        f"failed review.\n"
        f"When the build is done, tell Josh: tasks GLM did, tasks that fell back and why, and that he "
        f"decides whether this becomes the default.")
    return {"systemMessage": f"agent-smith: \"{label[:60]}\" goes to GLM (the one-build trial), not a "
                             f"Claude subagent. Expected, not an error.",
            "hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": msg + _capacity_suffix()}}


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if payload.get("tool_name") != "Agent":
        return 0
    tool_input = payload.get("tool_input") or {}
    if plan_task_dispatch(tool_input):
        answer = plan_task(payload, tool_input)
        if answer:
            print(json.dumps(answer))
        return 0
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
