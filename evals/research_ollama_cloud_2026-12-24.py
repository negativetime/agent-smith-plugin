#!/usr/bin/env python3
"""research-shape eval, 2026-12-24: Ollama Cloud models + ollama.com web search (the new
--search on an Ollama Cloud tag), on the ten "latest release" questions of the 12-20 eval.

Why: Josh 12-24, "Use Ollama Cloud for web, get Gemini out of the running". z.ai GLM + its own
web_search scored 5-6 of 20 on these questions on 12-20; Gemini is held. Which cloud model
answers best from the pages ollama.com's search returns?

Questions, truths (read by Claude 12-20 from each project's own source) and grading are the
12-20 file's, unchanged. Runs are tagged gym-eval and named h2h-1224.
    python3 -B evals/research_ollama_cloud_2026-12-24.py      (60 metered calls, cents)
"""
import concurrent.futures as cf
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GEMINI = os.path.join(os.path.dirname(HERE), "scripts", "gemini.py")
OUT = os.path.join(HERE, "research_ollama_cloud_2026-12-24.json")
REPEAT = 2
old = open(os.path.join(HERE, "research_glm54_vs_53_2026-12-20.py")).read()
exec(old[old.index("QUESTIONS = ["):old.index("ZAI = [")])      # QUESTIONS, PROMPT_SUFFIX

BASE = [sys.executable, "-B", GEMINI, "--backend", "ollama", "--search", "--tag", "gym-eval"]
LANES = {
    "gpt-oss:120b-cloud": BASE + ["--model", "gpt-oss:120b-cloud", "--think", "low"],
    "deepseek-v4.1-flash:1214-cloud": BASE + ["--model", "deepseek-v4.1-flash:1214-cloud", "--think", "low"],
    "kimi-k3.1-pro:cloud": BASE + ["--model", "kimi-k3.1-pro:cloud", "--think", "low"],
}


def one(job):
    lane, q, n = job
    p = subprocess.run(LANES[lane] + ["--purpose", f"h2h-1224 research {lane} {q['id']} s{n}", q["q"] + PROMPT_SUFFIX],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=900)
    a = p.stdout.strip()
    ok = any(re.search(x, a) for x in q["accept"])
    bad = any(re.search(x, a) for x in q["reject"])
    grade = "EMPTY" if not a else "PASS" if ok and not bad else "REVIEW" if ok else "FAIL"
    return {"lane": lane, "id": q["id"], "n": n, "grade": grade, "answer": a[:600], "truth": q["truth"]}


jobs = [(lane, q, n) for lane in LANES for q in QUESTIONS for n in range(1, REPEAT + 1)]
with cf.ThreadPoolExecutor(max_workers=4) as pool:
    rows = list(pool.map(one, jobs))
json.dump(rows, open(OUT, "w"), indent=1)
for lane in LANES:
    mine = [r for r in rows if r["lane"] == lane]
    c = {g: sum(r["grade"] == g for r in mine) for g in ("PASS", "REVIEW", "FAIL", "EMPTY")}
    print(f"{lane:34s} {c}  missed: {sorted(set(r['id'] for r in mine if r['grade'] in ('FAIL', 'EMPTY')))}")
