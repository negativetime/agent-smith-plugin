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

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
