#!/usr/bin/env python3
"""Probes for smith_agent.py --explore and --fanout (read-only fleet investigation).

Pure stdlib, no real model: the end-to-end half runs the REAL fan-out (real child
processes, real loop, real tools) against a fake OpenAI-compatible server on localhost
that scripts each conversation by its question. Lifecycle probes, not a compile check:
  E2  a model that tries write_file must not change the tree, and the run still answers
  E3  finish with an empty report is a FAILURE, never a quiet ok
  E5  out of turns -> the last-call turn still gets the report out
  E6  a 429 from z.ai's concurrency cap is retried, not fatal
  E8  the parallel children really overlap (the point of a fan-out)
  U5  a file deleted from the tree but still in the git index is not offered
"""
import http.server
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
SMITH = os.path.join(_HERE, "smith_agent.py")
spec = importlib.util.spec_from_file_location("smith_agent", SMITH)
sm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sm)

all_pass = True


def check(ok, what):
    global all_pass
    print(("PASS  " if ok else "FAIL  ") + what)
    all_pass = all_pass and bool(ok)


GITENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
              GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


def make_repo():
    root = tempfile.mkdtemp(prefix="explore-")
    files = {
        "pkg/mod.py": "import os\ndef alpha(x):\n    return x + 1\n\ndef beta():\n    pass\n",
        "pkg/other.py": "from pkg.mod import alpha\nprint(alpha(2))\n",
        "README.md": "# demo\nalpha does things\n",
        "big.txt": "".join(f"line {i} filler filler filler filler\n" for i in range(1, 2001)),
        "build/out.py": "def alpha(): pass  # ignored build output\n",
        ".gitignore": "build/\n",
        "gone.py": "def alpha(): pass\n",
    }
    for rel, body in files.items():
        os.makedirs(os.path.dirname(os.path.join(root, rel)) or root, exist_ok=True)
        with open(os.path.join(root, rel), "w") as f:
            f.write(body)
    with open(os.path.join(root, "blob.bin"), "wb") as f:
        f.write(b"alpha\0\x01\x02")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=root, check=True, env=GITENV)
    os.remove(os.path.join(root, "gone.py"))   # still in the index, gone from the tree
    return os.path.realpath(root)


# ---------------------------------------------------------------- unit probes

root = make_repo()
sm._INDEX.clear()
idx = sm.explore_index(root)
check("pkg/mod.py" in idx and "README.md" in idx, "U1 index lists tracked files")
check(not any(f.startswith("build/") for f in idx), "U2 index honours .gitignore")
check("gone.py" not in idx, "U5 a file deleted from the tree is not offered (stale index)")

g = sm.t_x_grep(root, r"def alpha")
check("pkg/mod.py:2:" in g, "U3 grep finds path:line")
check("build/out.py" not in g and "gone.py" not in g, "U3 grep skips ignored + deleted files")
check("blob.bin" not in sm.t_x_grep(root, "alpha"), "U3 grep skips binary files")
check("pkg/other.py" not in sm.t_x_grep(root, "alpha", glob="mod.py"), "U3 grep glob filter")
check("README.md" not in sm.t_x_grep(root, "alpha", path="pkg"), "U3 grep path filter")
check("invalid regex" in sm.t_x_grep(root, "alpha("), "U3 bad regex falls back to literal")
check(sm.t_x_grep(root, "ALPHA").startswith("(no matches"), "U3 case-sensitive by default")
check("pkg/mod.py:2" in sm.t_x_grep(root, "ALPHA", ignore_case=True), "U3 ignore_case works")
check("escapes" in sm.t_x_grep(root, "x", path="../"), "U4 grep refuses a path outside root")

r = sm.t_x_read(root, "pkg/mod.py", 2, 3)
check(r.splitlines()[0].strip().startswith("2|") and len(r.splitlines()) == 2,
      "U6 read_file returns the numbered range")
big = sm.t_x_read(root, "big.txt")
check("start_line=" in big.splitlines()[-1], "U6 truncated read names the line to continue at")
check("escapes" in sm.t_x_read(root, "/etc/passwd"), "U4 read refuses an absolute path")
check("escapes" in sm.t_x_read(root, "../x"), "U4 read refuses ..")
check("no lines in range" in sm.t_x_read(root, "pkg/mod.py", 50), "U6 out-of-range read says so")
check("pkg/mod.py" in sm.t_x_list(root, "pkg") and "README" not in sm.t_x_list(root, "pkg"),
      "U7 list_files scoped to a directory")

c = sm.check_citations(root, "see pkg/mod.py:2 and mod.py:5 and pkg/mod.py:2-3, "
                             "but also nope.py:9 and pkg/mod.py:99")
check(c["valid"] == 3 and c["invalid"] == 2, f"U8 citation check counts real vs fake ({c})")

check(sm.parse_questions("a?\n# skip\n\nb?\n") == ["a?", "b?"], "U9 one question per line")
check(sm.parse_questions("multi\nline\n---\nsecond\n") == ["multi\nline", "second"],
      "U9 '---' separates multi-line questions")


class A:
    pass


def metered(backend, model, base_url="http://localhost:8080"):
    a = A()
    a.backend, a.model, a.base_url = backend, model, base_url
    return sm._is_metered(a)


check(not metered("ollama", "gpt-oss:20b"), "U10 local ollama is free")
check(metered("ollama", "glm-5.3:cloud") and metered("ollama", "gpt-oss:20b-cloud"),
      "U10 both Ollama Cloud spellings are metered")
check(not metered("openai", "glm-5.3", sm.ZAI_CODING_URL), "U10 z.ai Coding Plan is free")
check(metered("gemini", "pro") and metered("openai", "x", "https://api.example.com/v1"),
      "U10 Gemini API and unknown hosts are metered")

# U11 the brief's two helpers (2026-12-24). A fan-out's answers are long because the questions
# ask for inventories (measured 12-22/23: 9k-27k characters each, no code dumps, 11-94 checked
# citations), so nothing is cut or summarised again: the brief holds each answer's own opening.
lead = getattr(sm, "report_lead", lambda *a, **k: None)
opening = getattr(sm, "shared_opening", lambda *a, **k: None)
HEAD = ("**Headline:** the rack switches and the Add buttons are plain TextButtons, not "
        "PushSwitches. None of the rack or fx glyph keys is used by the FX page; its drawings "
        "come from drawEffectPicture. No Sound page knob writes busShare or mainShare.")
PARA = ("A child that ended on HTTP 429 is asked again alone once its siblings are done, and "
        "the summary lists it under retried. RETRY_WAITS is (3, 6, 12, 24, 30, 30, 30, 30) "
        "and ZAI_MAX_JOBS is 4, both set near the top of scripts/smith_agent.py.")
check(lead(f"# FX tab frame\n\n{HEAD}\n\n## 1. Members\n\n| a | b |\n") == HEAD,
      "U11 the lead is the answer's first block after the title, and stops there")
check(lead(f"## Answer\n\n{PARA}\n\nMore.") == PARA,
      "U11 a section heading before the first block is skipped too")
# Both shapes below came back from glm-5.4 on the first live run (12-24): a bare label as the
# whole first block, and a line ending in a colon with the content under it.
check(lead(f"**Direct answer**\n\n{PARA}\n\n## Evidence\n\n- x\n") == f"**Direct answer**\n\n{PARA}",
      "U11 a first block that is only a label takes the next block with it")
got = lead("**What it returns** — a string, or `None`:\n\n- a string naming the date\n"
           "- `None` when the lanes may be used\n\n## Callers\n\n" + PARA) or ""
check("- `None` when the lanes may be used" in got and not got.rstrip().endswith(":"),
      f"U11 a block that ends in a colon takes what it introduces ({got[-60:]!r})")
INTRO = ("Everything below was read in the source and nothing is inferred. The rack row is built "
         "in the page's constructor and laid out in resized(); its three switches are plain "
         "TextButtons in one radio group, and the members that hold them are these:")
got = lead(f"{INTRO}\n\n- `rackButtons` at EffectsPage.h:90\n- `rackLabel` at EffectsPage.h:91\n\n## 2. Layout\n\nMore.") or ""
check(len(INTRO) >= 200 and got.endswith("- `rackLabel` at EffectsPage.h:91"),
      f"U11 ...also when that block is long enough to stand alone ({got[-50:]!r})")
check(lead("y" * 195 + "\n\n## 1. Evidence") == "y" * 195
      and lead(f"short label\n\n## 1. Evidence\n\n{PARA}\n\nMore.") == f"short label\n\n## 1. Evidence\n\n{PARA}",
      "U11 the lead never ends on a heading with nothing under it")
check(lead("plain one line") == "plain one line" and lead("# T\n\nshort.\n\nalso short.") ==
      "short.\n\nalso short." and lead("  \n\n") == "",
      "U11 a short report is its own lead; an empty one has none")
long_lead = lead("word " * 400, limit=100) or ""
check(len(long_lead) <= 102 and long_lead.endswith(" …") and not long_lead[:-2].endswith("wor"),
      f"U11 a long opening is cut at a word boundary and marked ({len(long_lead)})")
# Code in an opening keeps its shape, and a cut never leaves a fence open (review 12-24: the
# first line after a blank line lost its indent, and an open fence swallowed the rest of the brief).
got = lead("The answer is below.\n\n```python\ndef f():\n\n    return 1\n```\n\nThat is all.") or ""
check("\n    return 1\n```" in got and got.count("```") == 2,
      f"U11 code in the lead keeps its indentation ({got[-40:]!r})")
got = lead("Short intro.\n\n```python\n" + "x = 1\n\n" * 300 + "```\n\nAfter.", limit=300) or ""
check(got.count("```") % 2 == 0 and got.rstrip().endswith("```") and len(got) <= 310,
      f"U11 a lead cut inside a code fence closes it ({got[-30:]!r})")
got = lead("Intro.\n\n```\na\n\nb\n```\n\n" + PARA) or ""
check(got.count("```") == 2, "U11 a fence that is not cut is left as it is")
got = lead("i" * 190 + "\n\n```python\na = 1\n\nz = 26\n```\n\nAfter.") or ""
check("z = 26\n```" in got and got.count("```") == 2,
      f"U11 the lead never stops inside an open fence, however long it already is ({got[-30:]!r})")
listy = lead("Members:\n\n" + "".join(f"- item number {i} of the list\n" for i in range(80)), limit=300) or ""
check(listy.endswith(" …") and listy[:-2].rstrip().endswith("of the list") and len(listy) <= 302,
      f"U11 a long list is cut at the end of a line ({listy[-40:]!r})")
pre = "JUCE plugin, C++. Main files source/PluginEditor.h and source/PluginEditor.cpp. "
check(opening([pre + "Where is the rack row?", pre + "What draws the feed line?"]) == pre,
      "U11 the text every question opens with is found, whole words only")
check(opening([pre + "Where?"]) == "" and opening(["Where is alpha?", "Where is beta?"]) == "",
      "U11 one question, or a short shared start, shares nothing worth cutting")
check(opening([pre + "same", pre + "same"]) == pre,
      "U11 identical questions still keep their last word as their own text")

# U12/U13 z.ai's cap of about 6 requests in flight is the ACCOUNT's, so another session's
# pipeline counts (measured 12-24: 5 at once -> 1 refused, 8 -> 2). The old waits of
# 4+8+16+32 s gave up while five siblings still ran (12-22: one question of six lost).
import io
import urllib.error

waits = getattr(sm, "RETRY_WAITS", None)
check(sm.ZAI_MAX_JOBS == 4, f"U12 a z.ai fan-out leaves two of the ~6 slots free ({sm.ZAI_MAX_JOBS})")
check(bool(waits) and sum(waits) >= 120 and max(waits) <= 30,
      f"U12 a refused request keeps trying for two minutes or more, no wait over 30 s ({waits})")


class _Ok:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps({"choices": [{"message": {"content": "hi"}}]}).encode()


def backoff_probe(n_429):
    """chat_openai against a host that answers 429 n times, then 200. No real sleep."""
    calls, sleeps = [], []

    def fake_open(req, timeout=None):
        calls.append(1)
        if len(calls) <= n_429:
            raise urllib.error.HTTPError(req.full_url, 429, "busy", {},
                                         io.BytesIO(b'{"error":{"code":"1302"}}'))
        return _Ok()

    real_open, real_sleep = sm.urllib.request.urlopen, sm.time.sleep
    sm.urllib.request.urlopen, sm.time.sleep = fake_open, sleeps.append
    sm.RETRY_SCALE = 1.0
    try:
        try:
            sm.chat_openai("fake", [{"role": "user", "content": "x"}], "http://localhost:9",
                           tools=False)
            ok = True
        except urllib.error.HTTPError:
            ok = False
    finally:
        sm.urllib.request.urlopen, sm.time.sleep = real_open, real_sleep
    return ok, len(calls), sleeps


ok8, n8, sleeps8 = backoff_probe(8)
check(ok8 and n8 == 9, f"U13 eight refusals in a row are outlasted (ok {ok8}, {n8} requests)")
check(bool(waits) and len(sleeps8) == 8 and all(0.5 * w <= s <= 1.5 * w for w, s in zip(waits, sleeps8)),
      f"U13 each wait is its step, within the jitter band ({[round(s, 1) for s in sleeps8]})")
check(bool(waits) and len({round(s / w, 4) for w, s in zip(waits, sleeps8)}) > 1,
      "U13 the waits are jittered, so siblings do not wake together")
okx, nx, _ = backoff_probe(99)
check(not okx and bool(waits) and nx == len(waits) + 1,
      f"U13 a host that never clears still ends in an error ({nx} requests)")

# ---------------------------------------------------------------- fake server

state = {"inflight": 0, "max_inflight": 0, "tools_seen": set(), "busy_429": 0, "starved_429": 0}
lock = threading.Lock()
# "starved": refused once more than one agent will try, so its first run dies on the 429 and
# only the fan-out's retry pass can answer it. Its report is long, with a lead worth keeping.
STARVE_N = len(getattr(sm, "RETRY_WAITS", (4, 8, 16, 32))) + 1
LONG_REPORT = ("# Beta: factual inventory\n\n**Headline:** beta is defined once and never called.\n\n"
               "## 1. Evidence\n\n"
               + "".join(f"- pkg/mod.py:5 `def beta():` (detail {i})\n" for i in range(60))
               + "\nLAST LINE OF THE FULL ANSWER\n")


def call(name, args):
    return {"id": "c" + str(time.time_ns()), "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def script(messages):
    """Scripted assistant reply, chosen by the question and how far the run has got."""
    q = next(m["content"] for m in messages if m["role"] == "user")
    turn = sum(1 for m in messages if m["role"] == "assistant")
    last = messages[-1].get("content") or ""
    if "alpha" in q:
        steps = [call("grep", {"pattern": "def alpha"}),
                 call("read_file", {"path": "pkg/mod.py", "start_line": 1, "end_line": 4}),
                 call("finish", {"report": "alpha is at pkg/mod.py:2: `def alpha(x):`, "
                                           "used in pkg/other.py:2."})]
        return {"content": "", "tool_calls": [steps[min(turn, 2)]]}
    if "empty" in q:
        return {"content": "", "tool_calls": [call("finish", {"report": "   "})]}
    if "writer" in q:
        if turn == 0:
            return {"content": "", "tool_calls": [call("write_file", {"path": "pwned.txt",
                                                                       "content": "x"})]}
        return {"content": "", "tool_calls": [call("finish", {"report": "nope.py:9 is it"})]}
    if "prose" in q:
        return {"content": "The answer, in prose rather than a finish call. " * 10,
                "tool_calls": []}
    if "loop" in q:
        if "turn budget is used up" in last:
            return {"content": "", "tool_calls": [call("finish", {"report": "partial: "
                                                                   "pkg/mod.py:5 has beta"})]}
        return {"content": "", "tool_calls": [call("grep", {"pattern": "beta"})]}
    if "busy" in q:
        return {"content": "", "tool_calls": [call("finish", {"report": "README.md:1"})]}
    if "starved" in q:
        return {"content": "", "tool_calls": [call("finish", {"report": LONG_REPORT})]}
    return {"content": "", "tool_calls": [call("finish", {"report": "?"})]}


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        q = next(m["content"] for m in body["messages"] if m["role"] == "user")
        with lock:
            for t in body.get("tools") or []:
                state["tools_seen"].add(t["function"]["name"])
            if "busy" in q and state["busy_429"] == 0:
                state["busy_429"] += 1
                self.send_response(429)
                self.end_headers()
                self.wfile.write(b'{"error":{"code":"1302","message":"Rate limit"}}')
                return
            if "starved" in q and state["starved_429"] < STARVE_N:
                state["starved_429"] += 1
                self.send_response(429)
                self.end_headers()
                self.wfile.write(b'{"error":{"code":"1302","message":"Rate limit"}}')
                return
            state["inflight"] += 1
            state["max_inflight"] = max(state["max_inflight"], state["inflight"])
        time.sleep(0.4)   # long enough for parallel children to overlap
        msg = script(body["messages"])
        with lock:
            state["inflight"] -= 1
        out = json.dumps({"choices": [{"message": {"role": "assistant", **msg}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_address[1]}"

work = tempfile.mkdtemp(prefix="fanout-")
ledger = os.path.join(work, "usage.jsonl")
qfile = os.path.join(work, "q.txt")
with open(qfile, "w") as f:
    f.write("Where is alpha defined?\n---\nempty please\n---\nwriter test\n---\n"
            "prose answer\n---\nloop forever\n---\nbusy server\n")
out = os.path.join(work, "out")
env = dict(os.environ, SMITH_LEDGER=ledger)
p = subprocess.run([sys.executable, "-B", SMITH, "--explore", root, "--fanout", qfile,
                    "--backend", "openai", "--base-url", URL, "--model", "fake",
                    "--max-turns", "2", "-j", "4", "--out-dir", out],
                   capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL,
                   timeout=180)
try:
    summ = json.loads(p.stdout.strip().splitlines()[-1])
except (ValueError, IndexError):
    summ = {}
    print(p.stdout, p.stderr)
failed = {f["q"]: f["stop"] for f in summ.get("failed", [])}

check(summ.get("fanout") == 6 and summ.get("ok") == 5, f"E1 6 questions, 5 ok ({summ})")
check(p.returncode == 1, "E1 a fan-out with a failure exits 1, not 0")
check(os.path.getsize(os.path.join(out, "q01-where-is-alpha-defined.md")) > 0,
      "E1 the real-tool conversation produced its report file")
check("write_file" not in state["tools_seen"] and "run_command" not in state["tools_seen"]
      and "grep" in state["tools_seen"], "E2 explore sends no write/shell tool to the model")
check(not os.path.exists(os.path.join(root, "pwned.txt")),
      "E2 a write_file attempt changed nothing on disk")
check(failed.get("q02-empty-please") == "finish_empty_report",
      "E3 finish with an empty report is a failure")
combined = open(summ.get("combined") or os.devnull).read()
check("nope.py:9" in combined and "0 valid / 1 invalid" in combined,
      "E4 an invented citation is flagged in fanout.md")
check("q04-prose-answer" not in failed, "E4 a substantive prose answer counts as the report")
check("q05-loop-forever" not in failed and "partial: pkg/mod.py:5" in combined,
      "E5 out of turns -> last-call turn still returns the report")
check("q06-busy-server" not in failed and state["busy_429"] == 1,
      "E6 a 429 is retried, not fatal")
check(state["max_inflight"] >= 2, f"E8 children overlapped (max in flight "
                                  f"{state['max_inflight']})")

rows = [json.loads(ln) for ln in open(ledger)] if os.path.exists(ledger) else []
check(len(rows) == 6 and all(r.get("tag") == "subagent-fanout" for r in rows),
      "E7 one ledger row per agent, tagged subagent-fanout")
check(all(r.get("fanout") == "out" for r in rows), "E7 ledger rows carry the fan-out id")
keys = [(r.get("ts"), r.get("script"), r.get("model")) for r in rows]
check(len(set(keys)) == len(keys), "E10 every agent's ledger key (ts, script, model) is unique, "
                                   "so a verdict grades exactly one run")
good = [r for r in rows if r.get("finished")]
check(good and all(r.get("output_file") and os.path.isfile(r["output_file"]) for r in good),
      "E7 every finished row points at a report that exists (verdictable)")

# ---- a second fan-out: the retry pass and the brief (2026-12-24) ----------------------
# Both questions open with the same pasted preamble, as real ones do; the second is refused
# (429) for longer than one agent keeps trying.
PRE = "Demo repo, Python sources under pkg, read every file before answering. "
qfile2 = os.path.join(work, "q2.txt")
with open(qfile2, "w") as f:
    f.write(PRE + "Where is alpha defined?\n---\n" + PRE + "Is beta starved of callers?\n")
n2 = [f"q{i:02d}-{sm._slug(q)}" for i, q in enumerate(sm.parse_questions(open(qfile2).read()), 1)]
out2, ledger2 = os.path.join(work, "out2"), os.path.join(work, "usage2.jsonl")
p = subprocess.run([sys.executable, "-B", SMITH, "--explore", root, "--fanout", qfile2,
                    "--backend", "openai", "--base-url", URL, "--model", "fake",
                    "--max-turns", "4", "-j", "2", "--out-dir", out2],
                   capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300,
                   env=dict(os.environ, SMITH_LEDGER=ledger2, SMITH_RETRY_SCALE="0.001"))
try:
    summ2 = json.loads(p.stdout.strip().splitlines()[-1])
except (ValueError, IndexError):
    summ2 = {}
    print(p.stdout, p.stderr)
retried = summ2.get("retried") or [{}]
check(summ2.get("ok") == 2 and p.returncode == 0 and state["starved_429"] == STARVE_N,
      f"E11 a question starved by 429s is asked again once its siblings are done "
      f"(ok {summ2.get('ok')}, exit {p.returncode}, refusals {state['starved_429']})")
check(len(retried) == 1 and retried[0].get("q") == n2[1] and retried[0].get("ok") is True
      and str(retried[0].get("first_stop")).startswith("error:http-429"),
      f"E11 the summary says which question was retried and why ({summ2.get('retried')})")
rows2 = [json.loads(ln) for ln in open(ledger2)] if os.path.exists(ledger2) else []
check(len(rows2) == 3 and sorted(bool(r.get("finished")) for r in rows2) == [False, True, True],
      f"E11 the lost first try keeps its own ledger row ({len(rows2)} rows)")
combined2 = open(summ2.get("combined") or os.devnull).read()
check("second try" in combined2 and "LAST LINE OF THE FULL ANSWER" in combined2,
      "E11 fanout.md holds the retried answer whole and says it took a second try")
brief_path = summ2.get("brief") or os.devnull
brief = open(brief_path).read()
check(os.path.basename(brief_path) == "fanout-brief.md"
      and "**Headline:** beta is defined once and never called." in brief
      and "alpha is at pkg/mod.py:2" in brief,
      "E12 the brief holds each answer's own opening")
check("LAST LINE OF THE FULL ANSWER" not in brief and "(detail 59)" not in brief,
      "E12 the brief leaves the body in the full answer")
check(os.path.join(out2, n2[1] + ".md") in brief and f"{len(LONG_REPORT.strip()):,} characters" in brief,
      "E12 the brief names each full answer's file and size")
check(brief.count("Demo repo, Python sources") == 1 and "Where is alpha defined?" in brief
      and "Is beta starved of callers?" in brief,
      "E12 the shared preamble is shown once; each question keeps its own words")
reps = summ2.get("reports") or []
check(len(reps) == 2 and all(r.get("ok") and os.path.isfile(r.get("path") or "") for r in reps)
      and reps[1].get("chars") == len(LONG_REPORT.strip()),
      f"E12 the summary lists every answer with its size ({reps})")
check(0 < (summ2.get("brief_chars") or 0) < (summ2.get("combined_chars") or 0)
      and summ2.get("combined_chars") == len(combined2),
      f"E12 the summary gives both sizes, and the brief is the smaller "
      f"({summ2.get('brief_chars')} / {summ2.get('combined_chars')})")
check("fanout-brief.md" in p.stderr and "read first" in p.stderr,
      "E12 the run says which file to read first")

# Cost gate: a metered route never starts a fan-out without --allow-metered.
p = subprocess.run([sys.executable, "-B", SMITH, "--explore", root, "--fanout", qfile,
                    "--backend", "gemini", "--model", "pro"],
                   capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
                   env=dict(env, GEMINI_API_KEY=""))
check(p.returncode == 2 and "allow-metered" in p.stderr,
      "E9 a metered fan-out is refused before any call")
p = subprocess.run([sys.executable, "-B", SMITH, "--workdir", work, "--fanout", qfile,
                    "--model", "x"], capture_output=True, text=True, timeout=30)
check(p.returncode == 2 and "only apply to --explore" in p.stderr,
      "E9 --fanout without --explore is refused")

srv.shutdown()
print("\nALL PASS" if all_pass else "\nSOME FAILED")
sys.exit(0 if all_pass else 1)
