#!/usr/bin/env python3
"""research-shape eval, 2026-12-20: z.ai glm-5.3 vs glm-5.4 (low, the new route) vs glm-5.4 (high),
all + web_search. Same questions and grading rules as research_grounding_eval.py (08-10/08-31).

Why: Josh moved every z.ai route to glm-5.4 on 12-20, research included, and a one-question
smoke the same day had 5.4 answer worse than 5.3. This settles it on more than one question.

Every truth value below was read by Claude on 2026-12-20 from the project's OWN source, never
from a model: nodejs.org/dist/index.json, go.dev/dl/?mode=json, postgresql.org/versions.json,
dl.k8s.io/release/stable.txt, ziglang.org/download/index.json, python.org/downloads,
api.github.com/repos/swiftlang/swift/releases, djangoproject.com/download,
ruby-lang.org/en/downloads, blog.rust-lang.org/releases. The 08-10 truths were all stale.

Grading (unchanged): PASS = an accept pattern appears in the answer; a reject hit alongside it is
REVIEW (graded by eye: a mention is not a claim); EMPTY or no accept = FAIL.
    python3 -B evals/research_glm54_vs_53_2026-12-20.py      (60 z.ai calls, flat-rate)
"""
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys

GEMINI = os.path.expanduser("~/.claude/skills/agent-smith/scripts/gemini.py")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "research_glm54_vs_53_2026-12-20.json")
REPEAT = 2

QUESTIONS = [
    dict(id="swift", q="What is the latest released version of Swift?",
         accept=[r"6\.4"], reject=[r"6\.3\b", r"6\.5", r"7\.0"], truth="6.4.4, 2026-12-16"),
    dict(id="python", q="What is the latest stable release of Python?",
         accept=[r"3\.15\.3"], reject=[r"3\.14\b", r"3\.16"], truth="3.15.3"),
    dict(id="node", q="What is the current Node.js LTS version?",
         accept=[r"26\.15\.1", r"\b26\.15\b"], reject=[r"\b24\.\d", r"\b22\.\d"], truth="v26.15.1 (LTS), 2026-12-17"),
    dict(id="go", q="What is the latest released version of Go?",
         accept=[r"1\.27"], reject=[r"1\.26\b", r"1\.28"], truth="go1.27.5"),
    dict(id="postgres", q="What is the latest stable release of PostgreSQL?",
         accept=[r"\b19\.0\b", r"PostgreSQL 19\b"], reject=[r"\b18\.\d", r"\b17\.\d"], truth="19.0, 2026-11-19"),
    dict(id="rust", q="What is the latest released version of Rust?",
         accept=[r"1\.100"], reject=[r"1\.99", r"1\.101"], truth="1.100.1"),
    dict(id="k8s", q="What is the latest released version of Kubernetes?",
         accept=[r"1\.38"], reject=[r"1\.37", r"1\.39"], truth="v1.38.0"),
    dict(id="django", q="What is the latest official release of Django?",
         accept=[r"6\.1\.4", r"\b6\.1\b"], reject=[r"\b6\.2\b", r"\b5\.\d"], truth="6.1.4"),
    dict(id="ruby", q="What is the current stable release of Ruby?",
         accept=[r"4\.0\.10", r"\b4\.0\b"], reject=[r"\b3\.\d\.\d", r"\b4\.1\b"], truth="4.0.10"),
    dict(id="zig", q="What is the latest tagged release of Zig, and is there a 1.0 stable release yet?",
         accept=[r"0\.17"], reject=[r"\b1\.0\b.*(stable|released)", r"0\.16\b"], truth="0.17.1, 2026-11-02; no 1.0"),
]

PROMPT_SUFFIX = (" Answer in at most two sentences. State the version number "
                 "explicitly and cite your sources.")

ZAI = [sys.executable, "-B", GEMINI, "--backend", "openai", "--base-url", "zai-coding", "--search"]
LANES = {
    "glm-5.3": ZAI + ["--model", "glm-5.3"],
    "glm-5.4-low": ZAI + ["--model", "glm-5.4", "--think", "low"],
    "glm-5.4-high": ZAI + ["--model", "glm-5.4", "--think", "high"],
}

SRC_RE = re.compile(r"^\s+(?:- \[[^\]]*\]\s*|- )(.*)$")
VER_RE = re.compile(r"\b\d+\.\d+(?:\.\d+)?\b")


def run(lane, cmd, item, rep):
    purpose = f"research-eval-1220:{item['id']}:{lane}:r{rep}"
    # gym-eval, not research: an eval is not delegated work, so the gap report must not count it
    # as offload (12-20's first run did, and lifted research from 45% to 54% for nothing). Grade
    # the runs with verdict.py --tag research: the grade's own tag puts them in research's score.
    full = cmd + [item["q"] + PROMPT_SUFFIX, "--tag", "gym-eval", "--purpose", purpose]
    try:
        p = subprocess.run(full, capture_output=True, text=True, timeout=420, stdin=subprocess.DEVNULL)
        answer, err = p.stdout.strip(), p.stderr
    except subprocess.TimeoutExpired:
        answer, err = "", "TIMEOUT"
    srcs, grab = [], False
    for line in err.splitlines():
        if line.startswith("sources:"):
            grab = True
            continue
        if grab:
            m = SRC_RE.match(line)
            if m:
                srcs.append(m.group(1).strip())
            elif line.strip() and not line.startswith(" "):
                grab = False
    hit = any(re.search(a, answer, re.I) for a in item["accept"])
    bad = [r for r in item["reject"] if re.search(r, answer, re.I)]
    ans_vers, src_vers = set(VER_RE.findall(answer)), set(VER_RE.findall(" ".join(srcs)))
    return dict(id=item["id"], lane=lane, rep=rep, purpose=purpose, ok=bool(hit and answer),
                review=bool(hit and bad), hit=hit, wrong=bad, empty=not answer,
                contradicts=bool(ans_vers and src_vers and not (ans_vers & src_vers)),
                answer=answer, n_src=len(srcs), srcs=srcs[:3], truth=item["truth"],
                timeout=err == "TIMEOUT")


jobs = [(lane, cmd, item, rep) for rep in range(1, REPEAT + 1) for item in QUESTIONS
        for lane, cmd in LANES.items()]
results = []
with cf.ThreadPoolExecutor(max_workers=3) as ex:       # z.ai: ~6 in flight, then 429
    futs = [ex.submit(run, *j) for j in jobs]
    for f in cf.as_completed(futs):
        r = f.result()
        results.append(r)
        print(f"  [{r['lane']:12s}] {r['id']:9s} r{r['rep']} "
              f"{'REVIEW' if r['review'] else ('PASS' if r['ok'] else 'FAIL')}  srcs={r['n_src']}"
              f"{'  EMPTY' if r['empty'] else ''}{'  TIMEOUT' if r['timeout'] else ''}", flush=True)

print("\n" + "=" * 78)
for lane in LANES:
    rs = [r for r in results if r["lane"] == lane]
    print(f"{lane:13s} {sum(r['ok'] for r in rs)}/{len(rs)} correct  review={sum(r['review'] for r in rs)}  "
          f"empty={sum(r['empty'] for r in rs)}  avg sources={sum(r['n_src'] for r in rs) / max(len(rs), 1):.1f}")
json.dump(sorted(results, key=lambda r: (r["id"], r["lane"], r["rep"])), open(OUT, "w"), indent=1)
print(f"\nraw -> {OUT}")
