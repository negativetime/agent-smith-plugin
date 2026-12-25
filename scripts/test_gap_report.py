#!/usr/bin/env python3
"""Probes for gap_report.still_routed: when a 0-good model is flagged MISROUTED.

Synthetic rows only, no ledger, no model calls.
    python3 -B scripts/test_gap_report.py
GAP_REPORT=path/to/old/gap_report.py runs the same probes against another copy.
"""
import importlib.util
import inspect
import os
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
SRC = os.environ.get("GAP_REPORT") or os.path.join(HERE, "gap_report.py")
spec = importlib.util.spec_from_file_location("gap_report_under_test", SRC)
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)

NOW = datetime(2026, 12, 20, 12, 0, 0)
NEW_API = "graded" in inspect.signature(G.still_routed).parameters


def run(rid, ts, model, tag, project="Developer"):
    return {"run_id": rid, "ts": ts, "script": "gemini", "model": model, "tag": tag,
            "project": project}


def bad(rid, tag):
    return {"script": "verdict", "verdict": "bad", "ref_run_id": rid, "tag": tag,
            "ts": "2026-12-01T00:00:00", "note": "probe bad " + rid}


def live(tag, model, all_rows, grade_rows):
    """Call it the way main() does: delegations exclude gym evals, grades see them all."""
    rows = [r for r in all_rows if not G.is_benchmark(r)]
    if NEW_API:
        return G.still_routed(tag, model, rows, grade_rows, graded=all_rows, now=NOW)
    return G.still_routed(tag, model, rows, grade_rows)


fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name} (got {got}, want {want})")


# 1. The only bad grade is on a gym eval, and the model was never delegated the shape since.
rows = [run("g1", "2026-11-27T17:52:44", "m-gym", "long-digest", project="agent-gym")]
check("bad on a gym run, no delegation since: not live",
      live("long-digest", "m-gym", rows, [bad("g1", "long-digest")]), False)

# 2. A delegation after the bad, but four months ago (model since removed).
rows = [run("a1", "2026-07-30T11:02:46", "m-old", "research"),
        run("a2", "2026-08-08T18:51:53", "m-old", "research")]
check("re-sent after the bad but 4 months ago: not live",
      live("research", "m-old", rows, [bad("a1", "research")]), False)

# 3. A delegation after the bad, 5 days ago: a real live misroute must still fire.
rows = [run("b1", "2026-12-01T10:00:00", "m-live", "research"),
        run("b2", "2026-12-15T10:00:00", "m-live", "research")]
check("re-sent after the bad, 5 days ago: live",
      live("research", "m-live", rows, [bad("b1", "research")]), True)

# 4. Bad, and nothing sent there since: closed.
rows = [run("c1", "2026-12-18T10:00:00", "m-closed", "research")]
check("nothing sent after the bad: not live",
      live("research", "m-closed", rows, [bad("c1", "research")]), False)

# 5. A recent run of the same model on ANOTHER shape does not keep this shape live.
rows = [run("d1", "2026-12-01T10:00:00", "m-other", "long-digest"),
        run("d2", "2026-12-18T10:00:00", "m-other", "doc-format")]
check("recent run on another shape: not live",
      live("long-digest", "m-other", rows, [bad("d1", "long-digest")]), False)

# 6. the fan-out row counts read-only questions only (2026-12-20), not every Agent call
if hasattr(G, "readonly_dispatches"):
    import json as _j, tempfile as _t
    root = _t.mkdtemp(prefix="gap-tx-")
    os.makedirs(os.path.join(root, "proj"))
    calls = [("Explore", "Map Player code", "Find X."),
             ("general-purpose", "Implement Task 9: the Orbit page", "Do not modify other files."),
             ("general-purpose", "Review plan 4 Task 3", "Read-only review."),
             ("general-purpose", "Find where the cache is cleared", "Read-only: list call sites."),
             ("code-reviewer", "Find bugs", "Read-only.")]
    with open(os.path.join(root, "proj", "s.jsonl"), "w") as f:
        for kind, desc, prompt in calls:
            f.write(_j.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use",
                     "name": "Agent", "input": {"subagent_type": kind, "description": desc,
                                                "prompt": prompt}}]}}) + "\n")
    check("fan-out row counts the 2 read-only questions of 5 Agent calls",
          G.readonly_dispatches(30, root), 2)
    # ...and a read-only question the hook refused never ran: it is no Claude work
    with open(os.path.join(root, "proj", "s.jsonl"), "a") as f:
        f.write(_j.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use",
                 "id": "toolu_refused", "name": "Agent", "input": {"subagent_type": "Explore",
                 "description": "Map the store", "prompt": "Find X."}}]}}) + "\n")
        f.write(_j.dumps({"type": "user", "message": {"content": [{"type": "tool_result",
                 "tool_use_id": "toolu_refused", "is_error": True,
                 "content": "[agent-smith] Not dispatched: \"Map the store\" is a read-only question"}]}}) + "\n")
        f.write(_j.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use",
                 "id": "toolu_ran", "name": "Agent", "input": {"subagent_type": "Explore",
                 "description": "Map the queue", "prompt": "Find Y."}}]}}) + "\n")
    check("...a refused call is not counted, the one that ran is (2 + 1)",
          G.readonly_dispatches(30, root), 3)
else:
    check("fan-out row counts the 2 read-only questions of 5 Agent calls", "no readonly_dispatches", 2)

# 7. Every Claude-side count is read from the transcripts (2026-12-24), in one pass, with one
# window. Until then the screenshot and long-document rows came from token_audit.json: every
# Read character, code included (181M claimed in 30 days), and each image's base64 LENGTH as
# if it were text (164.7M "characters", ~41M "tokens"; an image costs at most 4,784 tokens
# whatever its file size). The web research row came from it too, and its tool counts cover
# every transcript on disk, not 30 days.
import json as _j
import subprocess as _sp
import tempfile as _t
import time as _time
from datetime import timedelta as _td

tx = _t.mkdtemp(prefix="gap-reads-")
os.makedirs(os.path.join(tx, "proj", "sess", "subagents"))


def _use(tid, name, path=None):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": tid, "name": name,
         "input": {"file_path": path} if path else {"command": "cat big.log"}}]}}


def _res(tid, text=None, images=0):
    content = ([{"type": "text", "text": text}] if text is not None else []) + [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                     "data": "A" * 200_000}} for _ in range(images)]
    return {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": tid, "content": content}]}}


FLEET_OUT = "/Users/x/.claude/skills/agent-smith/data/outputs/2026-12-23/fanout-1/fanout.md"
main_lines = [
    _use("r1", "Read", "/x/notes.md"), _res("r1", "n" * 40_000),          # a long document
    _use("r2", "Read", "/x/Big.cpp"), _res("r2", "c" * 50_000),           # source code: not a digest
    _use("r3", "Read", "/x/small.md"), _res("r3", "s" * 5_000),           # short
    _use("r4", "Read", FLEET_OUT), _res("r4", "f" * 45_000),              # the fleet's own answer
    _use("r5", "Read", "/x/shot.png"), _res("r5", images=1),              # one screenshot
    _use("s1", "mcp__browser__screenshot"), _res("s1", "two views", images=2),
    _use("b1", "Bash"), _res("b1", "b" * 60_000),                         # not a Read
    _use("d1", "Read", "/x/review.diff"), _res("d1", "d" * 50_000),       # a diff is code too
    # 29,700 characters of text, but a line of 39,000+ once every newline is escaped: the
    # line passes the cheap length test, so only the count of its TEXT keeps it out.
    _use("r6", "Read", "/x/nearly.md"), _res("r6", "ab\n" * 9_900),
    _use("w1", "WebSearch"), _res("w1", "ten results"),                   # three web calls
    _use("w2", "WebFetch"), _res("w2", "a page"),
    _use("w3", "mcp__claude_ai_Exa__web_search_exa"), _res("w3", "hits"),
    # the word in prose is not a call
    {"type": "assistant", "message": {"content": [{"type": "text", "text": 'I will run "WebSearch" next.'}]}},
]
with open(os.path.join(tx, "proj", "sess.jsonl"), "w") as f:
    f.write("".join(_j.dumps(d) + "\n" for d in main_lines))
with open(os.path.join(tx, "proj", "resumed.jsonl"), "w") as f:           # a resumed session
    f.write("".join(_j.dumps(d) + "\n" for d in main_lines[:2] + main_lines[8:10] + main_lines[18:20]))  # copies r1, r5, w1
with open(os.path.join(tx, "proj", "sess", "subagents", "agent-1.jsonl"), "w") as f:
    f.write(_j.dumps(_use("a1", "Read", "/x/build.log")) + "\n"
            + _j.dumps(_res("a1", "l" * 31_000)) + "\n"
            + _j.dumps(_use("w4", "WebSearch")) + "\n")                    # a subagent's search
old = os.path.join(tx, "proj", "old.jsonl")
with open(old, "w") as f:
    f.write(_j.dumps(_use("o1", "Read", "/x/ancient.md")) + "\n"
            + _j.dumps(_res("o1", "o" * 90_000)) + "\n"
            + _j.dumps(_use("o2", "WebSearch")) + "\n")
os.utime(old, (_time.time() - 40 * 86400,) * 2)
# A file still being written whose early turns are older than the window: only its new turn counts.
stamped = dict(_use("t1", "WebSearch"), timestamp="2020-01-01T00:00:00.000Z")
with open(os.path.join(tx, "proj", "long-lived.jsonl"), "w") as f:
    f.write(_j.dumps(stamped) + "\n")

if hasattr(G, "claude_side"):
    got = G.claude_side(30, tx)
    check("long reads: the document and the subagent's log; not code, a diff, short, just "
          "under the floor, fleet output, Bash, a resumed copy or a 40-day-old file",
          (got.get("long_reads"), got.get("long_read_chars")), (2, 71_000))
    check("the longest reads are listed for judging by eye",
          (got.get("top") or [None])[0], (40_000, "/x/notes.md"))
    check("images: 3 in 2 tool results, a resumed copy counted once",
          (got.get("images"), got.get("image_results")), (3, 2))
    check("web calls: 4 (search, fetch, Exa, a subagent's search); not a resumed copy, an old "
          "file, a turn from before the window, or the word in prose", got.get("web_calls"), 4)
    check("...and how many of them a subagent made", got.get("web_calls_sub"), 1)
else:
    check("gap_report has claude_side", "missing", "present")

# 8. A head-to-head is a benchmark, not delegated work: its purpose STARTS with "h2h-MMDD"
# (630 rows on 12-18/19 would otherwise read as fleet long-digest and doc-format usage).
check("a head-to-head run is a benchmark",
      G.is_benchmark({"tag": "long-digest", "purpose": "h2h-1218 glm long-digest d01"}), True)
check("a real digest is not", G.is_benchmark({"tag": "long-digest", "purpose": "h2h notes for Josh"}), False)

# 9. The whole report on that tree: both sides count the same 30 days, in the same unit.
now = datetime.now()


def ago(days):
    return (now - _td(days=days)).isoformat(timespec="seconds")


led = os.path.join(tx, "usage.jsonl")
with open(led, "w") as f:
    for row in [
        {"ts": ago(2), "script": "gemini", "tag": "vision-prescreen", "model": "qwen3-vl:4b", "images": 1},
        # one tall screenshot, cut into 4 parts for the local model: still ONE image
        {"ts": ago(2), "script": "gemini", "tag": "vision-prescreen", "model": "qwen3-vl:4b",
         "images": 4, "files": ["tall.png"]},
        # a run from before tags, classed by what it carried; recent, so it is in the 30 days
        {"ts": ago(1), "script": "gemini", "model": "qwen3-vl:4b", "images": 1},
        {"ts": ago(200), "script": "gemini", "tag": "vision-prescreen", "model": "qwen3-vl:4b",
         "images": 5, "batch": 5},
        {"ts": ago(3), "script": "gemini", "tag": "long-digest", "model": "qwen4-smith:35b-a3b"},
        {"ts": ago(3), "script": "gemini", "tag": "long-digest", "model": "glm-5.4"},
        # one run that took three documents: three documents
        {"ts": ago(2), "script": "gemini", "tag": "long-digest", "model": "glm-5.4",
         "files": ["a.md", "b.md", "c.md"]},
        {"ts": ago(5), "script": "gemini", "tag": "long-digest", "model": "glm-5.4",
         "purpose": "h2h-1218 glm long-digest d07"},
        {"ts": ago(90), "script": "gemini", "tag": "long-digest", "model": "glm-5.3"},
        {"ts": ago(2), "script": "gemini", "tag": "research", "model": "glm-5.4", "search": True},
        {"ts": ago(120), "script": "gemini", "tag": "research", "model": "glm-5.3", "search": True},
    ]:
        f.write(_j.dumps(row) + "\n")
ENV = dict(os.environ, SMITH_LEDGER=led, SMITH_TRANSCRIPTS=tx)
p = _sp.run([sys.executable, "-B", SRC], capture_output=True, text=True, env=ENV, timeout=120)
out = p.stdout


def row(name):
    """The printed lines of one shape's block."""
    part = out.split("── " + name, 1)
    return part[1].split("──", 1)[0] if len(part) == 2 else ""


web, shot, doc = row("web research"), row("screenshot / vision triage"), row("long-document digest")
check("web research row: 4 calls from the transcripts (1 by a subagent), 1 fleet run in 30 "
      "days (2 lifetime), 20%",
      ("4 calls (1 by subagents)" in web, "1 run(s) in the last 30 days" in web, "2 lifetime" in web,
       "20%" in web), (True, True, True, True))
check("screenshot row counts images, never characters, and calls its estimate a ceiling",
      ("3 images" in shot, "M chars" in shot, "at most ~14k" in shot), (True, False, True))
check("screenshot row: 3 fleet images in 30 days (a tall one cut in 4 is one; a recent untagged "
      "run counts) against 3 on Claude is 50%",
      ("3 image(s) in the last 30 days" in shot, "8 lifetime" in shot, "50%" in shot), (True, True, True))
check("long-document row counts the 2 long reads and their size",
      ("2 reads" in doc, "71,000" in doc, "181" in doc), (True, True, False))
check("long-document row: 5 fleet documents in 30 days (a run of three files is three; the "
      "head-to-head and the old run are not among them) is 71%",
      ("5 document(s) in the last 30 days" in doc, "6 lifetime" in doc, "71%" in doc), (True, True, True))
check("long-document row lists the longest read", "/x/notes.md" in doc, True)
check("the report says nothing of a token audit", "audit" in out.lower(), False)

# 10. The report reads no token_audit.json any more, so the flags that pointed at one are
# refused, not ignored.
for flag in (["--refresh"], ["--audit", "x.json"]):
    p = _sp.run([sys.executable, "-B", SRC] + flag, capture_output=True, text=True, env=ENV, timeout=120)
    check(f"{flag[0]} is refused", (p.returncode, "unrecognized arguments" in p.stderr), (2, True))

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
