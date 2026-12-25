#!/usr/bin/env python3
"""Where is the fleet NOT being used that it could be? — the offload gap report.

    python3 gap_report.py                 # the gap table + ranked actions
    python3 gap_report.py --audit PATH    # a different token_audit.json
    python3 gap_report.py --refresh       # re-run token_audit.py first

The usage ledger (usage.jsonl) answers "what did the fleet do." It is
structurally blind to the more useful question — "what did Claude do that the
fleet should have done" — because work that was never delegated never reaches
it. That half lives in the Claude transcripts. token_audit.py mines them into
token_audit.json, which counts the web research row; the fan-out, screenshot and
long-document rows are read from the transcripts directly (readonly_dispatches,
claude_reads), because the audit measures something else for those: every Agent
call, each image's base64 length, every Read character.

This joins the two: per task shape, how much ran on Claude vs on the fleet, and
what the fleet's measured trust for that shape currently is. Two distinct kinds
of gap fall out —

  UNUSED     Claude did the work itself while a trusted fleet route sat idle.
  MISROUTED  the work was delegated, to a model the ledger says is bad at it.

Neither is visible from either dataset alone.
"""
import argparse
import json
import os
import re
import subprocess
import time
import sys
from collections import Counter

import grades

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER = os.environ.get("SMITH_LEDGER") or os.path.join(SKILL, "data", "usage.jsonl")
AUDIT = "/Users/joshualangberg/Python/docs/token_audit.json"
AUDIT_SCRIPT = os.environ.get("SMITH_AUDIT_SCRIPT") or "/Users/joshualangberg/Python/docs/token_audit.py"
#: Past this many days the audit's window has moved far enough that the report says so.
AUDIT_STALE_DAYS = 7
#: Where Claude Code keeps its transcripts (SMITH_TRANSCRIPTS: the tests point this at a tree).
TRANSCRIPTS = os.environ.get("SMITH_TRANSCRIPTS") or os.path.expanduser("~/.claude/projects")

# Claude-side signals -> the offloadable shape they represent.
#   tools:    token_audit tool_calls names that indicate this shape
#   counter:  counted from the transcripts instead (readonly_dispatches, claude_reads)
#   tag:      the ledger tag the fleet uses for the same shape
#   route:    what it should be delegated to
SHAPES = [
    {"name": "web research",
     "tools": ["WebSearch", "WebFetch", "mcp__claude_ai_Exa__web_search_exa",
               "mcp__claude_ai_Exa__web_fetch_exa"],
     "tag": "research",
     "route": "gemini.py --search --tag research"},
    {"name": "screenshot / vision triage",
     # Counted from transcripts (claude_reads), NOT the audit: until 2026-12-24 this row summed
     # the audit's "Read [images]", which is the base64 LENGTH of every image, as if it were
     # text: 164.7M "characters", ~41M "tokens", where five days of transcripts held 77 images.
     "counter": "images",
     "tag": "vision-prescreen",
     "route": "gemini.py --tag vision-prescreen --file shot.png (local qwen3-vl:4b)"},
    {"name": "read-only subagent fan-out",
     "tools": ["Agent"],
     # Counted from transcripts with fanout_nudge.readonly_dispatch, NOT the audit's Agent
     # total: until 2026-12-20 all 204 Agent calls counted, 198 of them implementation agents
     # and reviews that --explore cannot take, so the row claimed ~1.63M tokens for ~6 calls.
     "counter": "readonly_agent",
     "tag": "subagent-fanout",
     "route": "smith_agent.py --explore (z.ai glm-5.4, the subagent-fanout route)"},
    {"name": "long-document digest",
     # Counted from transcripts too: until 2026-12-24 this row was every Read character, source
     # code included (181M in 30 days). Reading code is engineering; what the fleet could have
     # digested is a long Read of something else (15 of those in the same five days).
     "counter": "long_reads",
     "tag": "long-digest",
     "route": "gemini.py --tag long-digest (local qwen4-smith; spills: Ollama Cloud "
              "deepseek-v4.1-flash, then z.ai glm-5.4; the Gemini CLI only once its hold ends)"},
]

# Rough cost of one avoided Claude call, for ORDERING only — not a billing
# figure. Kept deliberately crude; the point is which row is biggest, not how big.
EST_OUT_TOKENS_PER_CALL = {"web research": 1200, "read-only subagent fan-out": 8000}
CHARS_PER_TOKEN = 4
#: The MOST one image can cost in context: ceil(width/28) x ceil(height/28) visual tokens,
#: capped at 4,784 on the high-resolution tier (1,568 on the standard tier), whatever the
#: file's size. platform.claude.com, "Resolution and token cost", read 2026-12-24. An upper
#: bound, for ordering only.
EST_TOKENS_PER_IMAGE = 4784
#: A Read result this long, of a file that is not source code, is a document read whole.
LONG_READ_CHARS = 30_000
#: Source, build and project files, and diffs of them (the five longest "documents" on the
#: first real run were Claude's own review diffs). A long Read of one is engineering, not a digest.
CODE_EXT = frozenset("""
    .swift .m .mm .h .hh .hpp .c .cc .cpp .cxx .py .pyi .js .jsx .mjs .cjs .ts .tsx .go .rs
    .java .kt .rb .php .cs .sh .zsh .bash .lean .sql .css .scss .metal .glsl .cmake .gradle
    .pbxproj .xcconfig .plist .entitlements .strings .xcstrings .storyboard .xib .jucer
    .yml .yaml .toml .cfg .ini .lock .diff .patch
""".split())
#: The fleet's own answers (a fan-out report, a digest). Reading one is the delegation working.
FLEET_OUTPUT = "/agent-smith/data/outputs/"

# Legacy fleet-side detection. Tags only exist on runs since 2026-07-18, so
# counting tags alone reports "0 delegated" for shapes with years of history —
# research shows 6 good verdicts on gemini-pro yet zero tagged runs. These
# per-shape predicates recover the untagged history from fields the ledger has
# always written, so the ratios aren't fiction.
def _is_research(r):
    return bool(r.get("search"))


def _is_vision(r):
    return bool(r.get("images"))


def _is_digest(r):
    files = r.get("files") or r.get("file_names")
    n = files if isinstance(files, int) else len(files or [])
    return bool(n) or (r.get("prompt_chars") or 0) > 20000


LEGACY = {"research": _is_research,
          "vision-prescreen": _is_vision,
          "long-digest": _is_digest}


def is_benchmark(r):
    """agent-gym eval traffic or routing smoke tests, not real delegated work.

    The gym drives the same gemini.py, so its evals land in this ledger. Counting
    them as fleet usage overstates delegation and shrinks the apparent gap — the
    error flatters us, which is the worst direction for it to run (2026-07-20:
    6 of the 8 most recent rows were evals). `gym-eval` tags new rows; the project
    name catches those logged before that tag existed. `smoke` covers the "say hi"
    routing checks, which would otherwise pad the research/doc-format lanes with
    runs that delegated no actual work (2026-07-28). A head-to-head names itself in
    `purpose` ("h2h-1218 glm long-digest d07"): the 12-18/19 one left 630 rows tagged
    long-digest and doc-format that were being read as fleet usage (2026-12-24).
    """
    return (r.get("tag") in ("gym-eval", "smoke") or r.get("project") == "agent-gym"
            or r.get("script") == "cascade-attempt"
            or bool(re.match(r"h2h-\d{4}\b", str(r.get("purpose") or ""))))


def load_ledger():
    """(runs, grades). Counting goes through grades.py, the rule usage_report.py uses too."""
    rows, grade_rows, _ = grades.read(LEDGER)
    return rows, grade_rows


def trust_for(tag, rows, grade_rows):
    """Measured quality per model for a shape: {model: (good, bad)}, one per incident."""
    out = {}
    routes, _ = grades.routes(grades.judged(rows, grade_rows))
    for (t, model), chain in routes.items():
        if t == tag:
            g = sum(1 for _, verdict in chain if verdict == "good")
            out[model] = (g, len(chain) - g)
    return out


# A misroute is "being sent" only if it happened lately: the same ~30 days the Claude-side
# counts cover. Without it, two claim-check prompts tagged research on 2026-08-08 kept
# gpt-oss:20b flagged long after the model was removed (2026-11-28).
LIVE_DAYS = 30


def still_routed(tag, model, rows, grade_rows, graded=None, now=None):
    """True if `tag` work was sent to `model` again AFTER the last bad verdict on it, and
    within the last LIVE_DAYS.

    Distinguishes a live misroute (keep warning) from one already closed in code or
    habit (stop warning). Timestamps are ISO-8601, so string compare is chronological.
    `rows` are real delegations (what counts as "sent again"); `graded` are the runs a
    grade may name, gym evals included, the same rows trust_for() scores. Reading the bad
    grade from `rows` alone missed every bad on a gym run, and a model with no bad found
    read as live: glm-5.4 stayed flagged on long-digest for a gym grade (fixed 2026-12-20).
    """
    from datetime import datetime, timedelta
    graded = rows if graded is None else graded
    cutoff = ((now or datetime.now()) - timedelta(days=LIVE_DAYS)).isoformat(timespec="seconds")
    last_bad = ""
    for r, v in grades.judged(graded, grade_rows):
        if v["verdict"] != "bad":
            continue
        if grades.default_route(r, v) != (tag, model):
            continue
        last_bad = max(last_bad, r.get("ts") or "")
    since = max(last_bad, cutoff)
    return any(r.get("model") == model and r.get("tag") == tag
               and (r.get("ts") or "") > since for r in rows)


#: How fanout_nudge's refusal reads in a transcript: that call never ran, so it is no Claude work.
REFUSED_PREFIX = "[agent-smith] Not dispatched"


def readonly_dispatches(days=30, root=None):
    """Claude-side Agent calls in the last `days` that fanout_nudge.readonly_dispatch calls a
    read-only question (the one rule the hook uses too), less the ones the hook refused: a refused
    call never ran (2026-12-20, the first refusal was counted as Claude work). Reads transcripts;
    no network."""
    import glob
    import fanout_nudge
    root = root or TRANSCRIPTS
    cut = time.time() - days * 86400
    n = 0
    for f in glob.glob(os.path.join(root, "*", "*.jsonl")):
        try:
            if os.path.getmtime(f) < cut:
                continue
            asked, refused = set(), set()
            with open(f, errors="ignore") as fh:
                for line in fh:
                    if '"Agent"' not in line and REFUSED_PREFIX not in line:
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    for c in (d.get("message") or {}).get("content") or [] \
                            if isinstance(d.get("message"), dict) else []:
                        if not isinstance(c, dict):
                            continue
                        if c.get("type") == "tool_use" and c.get("name") == "Agent" \
                                and d.get("type") == "assistant" \
                                and fanout_nudge.readonly_dispatch(c.get("input")):
                            # a call with no id still counts once (never merged)
                            asked.add(c.get("id") or f"noid-{len(asked)}")
                        elif c.get("type") == "tool_result":
                            r = c.get("content")
                            text = r if isinstance(r, str) else " ".join(
                                x.get("text", "") for x in r or [] if isinstance(x, dict))
                            if text.lstrip().startswith(REFUSED_PREFIX):
                                refused.add(c.get("tool_use_id"))
            n += len(asked - refused)
        except OSError:
            continue
    return n


def claude_reads(days=30, root=None, floor=LONG_READ_CHARS):
    """What Claude took in itself that the fleet has a route for, from the last `days` of
    transcripts (subagents' files included), in one pass and with no network:

      images       image blocks inside tool results: a screenshot Read, a browser capture.
      long reads   Read results of `floor`+ characters from a file that is neither source code
                   (CODE_EXT) nor the fleet's own output (FLEET_OUTPUT).

    Returns {"images", "image_results", "long_reads", "long_read_chars", "top"}; `top` is the
    five longest reads as (characters, path), for judging the row by eye.

    Each tool call counts once however many files hold it (a resumed session copies its
    history into a new file). A Read whose call is not in the same file is skipped, so the
    counts lean low, never high. Until 2026-12-24 both rows came from token_audit.json, which
    measures something else: see SHAPES."""
    root = root or TRANSCRIPTS
    cut = time.time() - days * 86400
    cut_iso = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(cut))
    seen = set()
    out = {"images": 0, "image_results": 0, "long_reads": 0, "long_read_chars": 0}
    longest = []
    for dirpath, _dirs, names in os.walk(root):
        for name in names:
            if not name.endswith(".jsonl"):
                continue
            f = os.path.join(dirpath, name)
            try:
                if os.path.getmtime(f) < cut:
                    continue
                paths = {}                       # this file's Read calls: tool_use id -> path
                with open(f, errors="ignore") as fh:
                    for line in fh:
                        # Cheap tests first: a result worth parsing holds an image or is at
                        # least `floor` characters long, and a Read call names the tool.
                        if not ('"Read"' in line or ('"tool_result"' in line and (
                                '"image"' in line or len(line) >= floor))):
                            continue
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        ts = d.get("timestamp")
                        if isinstance(ts, str) and ts[:19] < cut_iso:
                            continue             # an old turn in a file still being written
                        msg = d.get("message")
                        for c in (msg.get("content") or []) if isinstance(msg, dict) else []:
                            if not isinstance(c, dict):
                                continue
                            if c.get("type") == "tool_use" and c.get("name") == "Read":
                                paths[c.get("id")] = str((c.get("input") or {}).get("file_path") or "")
                            elif c.get("type") == "tool_result":
                                tid, r = c.get("tool_use_id"), c.get("content")
                                parts = r if isinstance(r, list) else []
                                n_img = sum(1 for x in parts
                                            if isinstance(x, dict) and x.get("type") == "image")
                                chars = len(r) if isinstance(r, str) else sum(
                                    len(x.get("text") or "") for x in parts if isinstance(x, dict))
                                if not n_img and (chars < floor or tid not in paths):
                                    continue
                                if tid is not None:
                                    if tid in seen:
                                        continue
                                    seen.add(tid)
                                if n_img:
                                    out["images"] += n_img
                                    out["image_results"] += 1
                                    continue
                                path = paths[tid]
                                if os.path.splitext(path)[1].lower() in CODE_EXT \
                                        or FLEET_OUTPUT in path:
                                    continue
                                out["long_reads"] += 1
                                out["long_read_chars"] += chars
                                longest.append((chars, path))
            except OSError:
                continue
    out["top"] = sorted(longest, reverse=True)[:5]
    return out


def _mag(tokens):
    """A token estimate as text: ~3.7M above two million, ~599k below."""
    return f"~{tokens / 1e6:.1f}M" if tokens > 2e6 else f"~{tokens // 1000}k"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit", default=AUDIT, help="path to token_audit.json")
    ap.add_argument("--refresh", action="store_true", help="re-run token_audit.py first")
    args = ap.parse_args()

    if args.refresh:
        # Say what happened either way. On 2026-12-24 the audit script could not write its
        # file, exited 1, and this report went on with the old audit without a word.
        if not os.path.isfile(AUDIT_SCRIPT):
            print(f"⚠ --refresh: no token audit script at {AUDIT_SCRIPT}; not refreshed.",
                  file=sys.stderr)
        else:
            print("refreshing token audit (reads all transcripts, ~1 min)...", file=sys.stderr)
            done = subprocess.run([sys.executable, AUDIT_SCRIPT], capture_output=True, text=True)
            if done.returncode != 0:
                last = ((done.stderr or done.stdout or "").strip().splitlines() or ["no output"])[-1]
                print(f"⚠ token audit refresh FAILED (exit {done.returncode}): {last[:300]}\n"
                      f"  The report below uses the audit as it was.", file=sys.stderr)

    if not os.path.isfile(args.audit):
        print(f"No token audit at {args.audit}.\n"
              f"Run: python3 {AUDIT_SCRIPT}   (then re-run this)")
        return 1
    audit = json.load(open(args.audit))
    audit_days = (time.time() - os.path.getmtime(args.audit)) / 86400
    calls = dict(audit.get("tool_calls") or [])

    all_rows, grade_rows = load_ledger()
    # Benchmark runs are excluded from fleet-usage counts: an eval is not a
    # delegation. Their VERDICTS still stand as graded evidence for routing.
    bench = [r for r in all_rows if is_benchmark(r)]
    rows = [r for r in all_rows if not is_benchmark(r)]
    by_tag = Counter(r.get("tag") for r in rows if r.get("tag"))
    tagged = sum(by_tag.values())
    # The fleet side of every ratio is the same window as the Claude side. Until 2026-12-24
    # it was the ledger's LIFETIME against Claude's 30 days, so a ratio climbed by itself as
    # a busy month aged out.
    from datetime import datetime, timedelta
    since = (datetime.now() - timedelta(days=LIVE_DAYS)).isoformat(timespec="seconds")
    recent = [r for r in rows if (r.get("ts") or "") >= since]

    print("OFFLOAD GAP — Claude-side work vs fleet-side work, by task shape")
    print("=" * 78)
    print(f"ledger: {len(rows)} delegated runs ({tagged} tagged)"
          + (f", {len(bench)} gym-eval and head-to-head runs excluded" if bench else "")
          + f"   audit: {args.audit} ({audit_days:.0f} days old)")
    print(f"Both sides of a ratio are the last {LIVE_DAYS} days; the fleet's lifetime count is")
    print("beside it. Web research is counted by the token audit, the other rows from the")
    print("transcripts as they are now. Only runs since 2026-07-18 carry tags.")
    if audit_days > AUDIT_STALE_DAYS:
        print(f"⚠ The token audit is {audit_days:.0f} days old, so the web research row is that "
              f"far behind. Re-run with --refresh.")
    print()

    actions = []
    reads = None
    for s in SHAPES:
        counter = s.get("counter")
        tagged_n = by_tag.get(s["tag"], 0)
        legacy_pred = LEGACY.get(s["tag"])
        legacy_rows = [r for r in rows if not r.get("tag") and legacy_pred(r)] \
            if legacy_pred else []
        legacy_n = len(legacy_rows)
        shape_recent = [r for r in recent if r.get("tag") == s["tag"]]
        # all_rows on purpose: a gym eval is not fleet USAGE, but a verdict on one
        # is still graded evidence of how a model performs at that shape — often
        # better evidence than production review, since a hidden grader scored it.
        trust = trust_for(s["tag"], all_rows, grade_rows)

        # Each side in the SAME unit, so every row has a ratio. `seen` is a second line under
        # "Claude did" for the rows whose count needs looking at.
        fleet_unit, fleet, fleet_30, seen = "run(s)", tagged_n + legacy_n, len(shape_recent), ""
        at_most = ""
        if counter in ("images", "long_reads") and reads is None:
            reads = claude_reads()
        if counter == "images":
            def n_images(rs):
                return sum(int(r.get("images") or 0) for r in rs)
            claude_val, claude_unit, short_unit = reads["images"], "images", "images"
            # An image in a tool result lands in context and is carried every turn after.
            est, est_kind = claude_val * EST_TOKENS_PER_IMAGE, "context"
            at_most = "at most "             # EST_TOKENS_PER_IMAGE is the cap, not a mean
            fleet_unit = "image(s)"
            fleet_30 = n_images(shape_recent)
            fleet = n_images(legacy_rows) + n_images(r for r in rows if r.get("tag") == s["tag"])
        elif counter == "long_reads":
            claude_val, short_unit = reads["long_reads"], "long reads"
            claude_unit = (f"reads of {LONG_READ_CHARS:,}+ characters outside source code "
                           f"({reads['long_read_chars']:,} chars)")
            est, est_kind = reads["long_read_chars"] // CHARS_PER_TOKEN, "context"
            seen = "longest: " + " · ".join(f"{n:,} {p}" for n, p in reads["top"])
        else:
            claude_val = (readonly_dispatches() if counter == "readonly_agent"
                          else sum(calls.get(t, 0) for t in s.get("tools", [])))
            claude_unit = short_unit = "calls"
            est, est_kind = claude_val * EST_OUT_TOKENS_PER_CALL.get(s["name"], 1000), "out"
        if not claude_val and not fleet:
            continue

        total = claude_val + fleet_30
        ratio = f"{fleet_30/total:.0%}" if total else "n/a"

        print(f"── {s['name']}")
        print(f"     Claude did : {claude_val} {claude_unit}  ({at_most}{_mag(est)} {est_kind} tokens)")
        if seen and claude_val:
            print(f"                  {seen}")
        detail = f"{tagged_n} tagged run(s)" + (f" + {legacy_n} untagged-legacy" if legacy_n else "")
        print(f"     fleet did  : {fleet_30} {fleet_unit} in the last {LIVE_DAYS} days "
              f"({fleet} lifetime: {detail})   offload ratio: {ratio}")
        if trust:
            bits = []
            for m, (g, b) in sorted(trust.items(), key=lambda kv: -kv[1][0]):
                mark = "OK" if g and not b else ("BAD" if b and not g else "mixed")
                bits.append(f"{m} {g}g/{b}b {mark}")
            print(f"     measured   : {'; '.join(bits)}")
            # Only flag a misroute that is STILL LIVE. A model can score 0-good on a
            # shape and then be routed away from in code (gemini.py DEFAULT_MODEL_BY_TAG),
            # at which point the warning is a permanent false alarm that teaches you to
            # ignore the report. Live == the shape was actually sent there again after
            # the verdict that condemned it (2026-07-28).
            bad = [m for m, (g, b) in trust.items() if b and not g
                   if still_routed(s["tag"], m, rows, grade_rows, graded=all_rows)]
            if bad:
                actions.append((0, f"MISROUTED: {s['name']} is being sent to "
                                   f"{', '.join(bad)}, which the ledger scores 0-good. "
                                   f"Reroute, don't just delegate more."))
        else:
            print(f"     measured   : no verdicts yet for this shape")
        print(f"     route      : {s['route']}")
        mag = f"{at_most}{_mag(est)} {est_kind}"
        if claude_val and fleet_30 == 0:
            actions.append((est, f"UNUSED: {claude_val} {short_unit} of {s['name']} ran on "
                                 f"Claude, none delegated in {LIVE_DAYS} days ({mag} tokens). "
                                 f"{s['route']}"))
        elif claude_val and fleet_30 / total < 0.25:
            actions.append((est, f"UNDERUSED: {s['name']} only {ratio} delegated "
                                 f"({mag} tokens on Claude). {s['route']}"))
        print()

    print("RANKED ACTIONS")
    print("=" * 78)
    if not actions:
        print("  none — every mapped shape is being routed to the fleet.")
    for _, msg in sorted(actions, key=lambda a: -a[0]):
        print(f"  • {msg}")

    untracked = [t for t in by_tag if t not in {s["tag"] for s in SHAPES}]
    if untracked:
        print(f"\n  fleet shapes with no Claude-side signal mapped "
              f"(can't compute a gap for these): {', '.join(sorted(untracked))}")
    print("\n  Re-run after a token audit refresh: gap_report.py --refresh")
    return 0


if __name__ == "__main__":
    sys.exit(main())
