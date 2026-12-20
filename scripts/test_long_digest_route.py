#!/usr/bin/env python3
"""Probes for the long-digest route (2026-12-20): Qwen4 locally; GLM past its measured band,
in music mode, and by day while Claude's work is in the heavy queue.

In-process main() runs with urlopen faked, the ledger in a temp dir and the music switch in a
temp HEAVY_DIR. No model is called.
    python3 -B scripts/test_long_digest_route.py
GEMINI_PY=path/to/old/gemini.py runs the same probes against another copy.
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="ld-route-")
os.environ["HEAVY_DIR"] = TMP                    # music switch lives here, read at import
os.environ["SMITH_LEDGER"] = os.path.join(TMP, "usage.jsonl")
os.environ.pop("OLLAMA_MODEL", None)
# The Ollama Cloud allowance, as the route reads it: "none" = unknown, so a spill goes to z.ai.
# Probes 8+ set a dollar figure. Never the network.
os.environ["SMITH_OLLAMA_BALANCE"] = "none"
# The Gemini CLI, as fakes: CLI_FAIL exits 1 (quota), so a spill falls through to z.ai, which is
# what probes 1-8 expect; probe 9 swaps in CLI_OK. Each fake logs its calls. Never the real CLI.
CLI_LOG = os.path.join(TMP, "cli-calls")
CLI_FAIL, CLI_OK = os.path.join(TMP, "gemini-fail"), os.path.join(TMP, "gemini-ok")
with open(CLI_FAIL, "w") as f:
    f.write(f'#!/bin/sh\necho fail >> "{CLI_LOG}"\necho "quota exceeded" >&2\nexit 1\n')
with open(CLI_OK, "w") as f:
    f.write(f'#!/bin/sh\necho ok >> "{CLI_LOG}"\n'
            "printf '%s' '{\"response\": \"PONG\", \"stats\": {\"models\": "
            "{\"gemini-2.5-flash\": {\"tokens\": {}}}}}'\n")
os.chmod(CLI_FAIL, 0o755)
os.chmod(CLI_OK, 0o755)
os.environ["GEMINI_CLI"] = CLI_FAIL


def cli_calls():
    try:
        return open(CLI_LOG).read().split()
    except OSError:
        return []


def cli_reset():
    if os.path.exists(CLI_LOG):
        os.remove(CLI_LOG)
sys.path.insert(0, HERE)
SRC = os.environ.get("GEMINI_PY") or os.path.join(HERE, "gemini.py")
spec = importlib.util.spec_from_file_location("gemini_under_test", SRC)
gemini = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gemini)

QWEN4 = "qwen4-smith:35b-a3b"
OLLAMA_OK = {"model": QWEN4, "message": {"role": "assistant", "content": "PONG"},
             "done": True, "prompt_eval_count": 1, "eval_count": 1}
ZAI_OK = {"model": "glm-5.3", "choices": [{"message": {"content": "PONG"},
                                           "finish_reason": "stop"}],
          "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


class _Resp:
    def __init__(self, payload):
        self.b = json.dumps(payload).encode()

    def read(self):
        return self.b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def run(argv, prompt, cwd=None):
    """main() once. Returns (exit code, [(url, body)], stderr)."""
    sent = []

    def fake(req, timeout=None):
        url = req.full_url
        body = json.loads(req.data.decode()) if req.data else {}
        sent.append((url, body))
        return _Resp(OLLAMA_OK if "11434" in url else ZAI_OK)

    real, here = urllib.request.urlopen, os.getcwd()
    urllib.request.urlopen = fake
    saved = sys.argv, sys.stdin
    sys.argv = ["gemini.py", *argv, prompt]
    sys.stdin = io.StringIO("")
    err, code = io.StringIO(), 0
    try:
        if cwd:
            os.chdir(cwd)
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            gemini.main()
    except SystemExit as e:
        code = e.code or 0
    finally:
        os.chdir(here)
        urllib.request.urlopen = real
        sys.argv, sys.stdin = saved
    return code, sent, err.getvalue()


fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f"   [{detail}]" if not ok and detail else ""))


def where(sent):
    if not sent:
        return "nothing sent"
    url, body = sent[-1]
    return f"{'local' if '11434' in url else 'cloud'} {body.get('model')}"


LIMIT = 100_000

# 1. an input inside the measured band goes to Qwen4 on this Mac
code, sent, err = run(["--tag", "long-digest"], "x" * 50_000)
check("50k-character input -> local Qwen4", code == 0 and where(sent) == f"local {QWEN4}",
      f"exit {code}, {where(sent)}")

# 2. exactly at the limit still local; one past it spills to GLM at reasoning_effort low
code, sent, err = run(["--tag", "long-digest"], "x" * LIMIT)
check("input at the limit -> still local", where(sent) == f"local {QWEN4}", where(sent))
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
ok = code == 0 and where(sent) == "cloud glm-5.3" and sent[-1][1].get("reasoning_effort") == "low"
check("input past the limit -> GLM glm-5.3, effort low", ok, f"exit {code}, {where(sent)}")
check("the spill is logged", "spills from" in err and "past the 100,000" in err)
rec = [json.loads(l) for l in open(os.environ["SMITH_LEDGER"])][-1]
check("the ledger names the model that answered", rec.get("model") == "glm-5.3", rec.get("model"))

# 3. music mode: no local model may run, so even a short input goes to GLM, not exit 1
open(os.path.join(TMP, "MUSIC"), "w").close()
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
os.remove(os.path.join(TMP, "MUSIC"))
check("music on -> GLM, not an exit", code == 0 and where(sent) == "cloud glm-5.3",
      f"exit {code}, {where(sent)}")

# 4. an explicit route always wins
code, sent, err = run(["--tag", "long-digest", "--backend", "openai", "--base-url", "zai-coding",
                       "--model", "glm-5.3"], "x" * 1_000)
check("explicit --backend openai stays on GLM", where(sent) == "cloud glm-5.3", where(sent))
code, sent, err = run(["--tag", "long-digest", "--backend", "ollama", "--model", QWEN4],
                      "x" * (LIMIT + 5_000))
check("explicit --backend ollama never spills", where(sent) == f"local {QWEN4}", where(sent))

# 5. SoundCheck material may run locally, but a spill to the cloud must refuse it
sc = os.path.join(TMP, "soundcheck-probe")
os.makedirs(sc, exist_ok=True)
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000, cwd=sc)
check("SoundCheck cwd, short input -> local", code == 0 and where(sent) == f"local {QWEN4}",
      f"exit {code}, {where(sent)}")
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1), cwd=sc)
check("SoundCheck cwd, spill -> refused (exit 2), nothing sent to the cloud",
      code == 2 and not any("11434" not in u for u, _ in sent), f"exit {code}, {where(sent)}")

# 6. other local tags keep their behaviour: classify never spills
code, sent, err = run(["--tag", "classify"], "x" * (LIMIT + 1))
check("classify past 100k stays local", where(sent) == f"local {QWEN4}", where(sent))

# 7. DAYTIME (Josh 2026-12-20): Claude's work in the heavy queue sends a bare call to GLM.
# The queue is a fake HEAVY_DIR/jobs; day or night is forced on the loaded heavy module.
JOBS = os.path.join(TMP, "jobs")


def queue(*jobs):
    import shutil
    shutil.rmtree(JOBS, ignore_errors=True)
    os.makedirs(JOBS)
    for n, j in enumerate(jobs):
        j = dict({"submitted": 1_000 + n, "cmd": "true", "weight": "heavy"}, **j)
        with open(os.path.join(JOBS, j["id"] + ".json"), "w") as f:
            json.dump(j, f)


def daytime(night):
    if not hasattr(gemini, "daytime_claude_work"):
        return
    gemini.daytime_claude_work()                 # loads heavy.py once
    if gemini._heavy_mod is not None:
        gemini._heavy_mod.MODEL_NIGHT = "always" if night else "never"


daytime(night=False)
queue({"id": "c-run", "state": "running"})
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("day, Claude's job running -> GLM", code == 0 and where(sent) == "cloud glm-5.3",
      f"exit {code}, {where(sent)}")
check("the daytime spill is logged with the job", "c-run running" in err and "spills from" in err)

queue({"id": "c-q", "state": "queued"})
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("day, Claude's job waiting -> GLM", where(sent) == "cloud glm-5.3", where(sent))

queue({"id": "m-run", "state": "running", "big_model": True},
      {"id": "r-run", "state": "running", "remote": True})
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("day, only model and remote jobs -> local", where(sent) == f"local {QWEN4}", where(sent))

queue({"id": "m-run", "state": "running", "big_model": True},
      {"id": "c-after", "state": "queued", "after": ["m-run"]})
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("day, Claude's job held by --after -> local", where(sent) == f"local {QWEN4}", where(sent))

queue({"id": "c-run", "state": "running"})
code, sent, err = run(["--tag", "long-digest", "--backend", "ollama", "--model", QWEN4], "x" * 1_000)
check("day, Claude's job running, explicit --backend ollama -> local",
      where(sent) == f"local {QWEN4}", where(sent))
code, sent, err = run(["--tag", "classify"], "x" * 1_000)
check("day, Claude's job running, classify -> local (only long-digest spills)",
      where(sent) == f"local {QWEN4}", where(sent))

daytime(night=True)
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("night, Claude's job running -> local", where(sent) == f"local {QWEN4}", where(sent))

if hasattr(gemini, "daytime_claude_work"):
    gemini._heavy_mod, gemini.HEAVY_PY = None, os.path.join(TMP, "no-such-heavy.py")
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("heavy queue unreadable -> local, and said so",
      where(sent) == f"local {QWEN4}" and "could not read the heavy queue" in err,
      f"{where(sent)}")
queue()

# 8. OLLAMA CLOUD FIRST (Josh 2026-12-20 "let's use everything we can"): a spill goes to
# deepseek-v4.1-flash on Ollama Cloud while the allowance has more than the $5 reserve.
CLOUD = "deepseek-v4.1-flash:1214-cloud"
if hasattr(gemini, "daytime_claude_work"):
    gemini.HEAVY_PY = os.path.join(HERE, "..", "..", "heavy-queue", "scripts", "heavy.py")
    gemini._heavy_mod = None
os.environ["SMITH_OLLAMA_BALANCE"] = "40"
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("past 100k, allowance $40 -> Ollama Cloud deepseek",
      code == 0 and where(sent) == f"local {CLOUD}", f"exit {code}, {where(sent)}")
check("the cloud spill names the allowance left", "$40.00 of the allowance left" in err)
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("short input, allowance $40, queue empty -> still Qwen4", where(sent) == f"local {QWEN4}",
      where(sent))
open(os.path.join(TMP, "MUSIC"), "w").close()
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
os.remove(os.path.join(TMP, "MUSIC"))
check("music on, allowance $40 -> Ollama Cloud (a cloud tag is not a local model)",
      code == 0 and where(sent) == f"local {CLOUD}", f"exit {code}, {where(sent)}")
daytime(night=False)
queue({"id": "c-run", "state": "running"})
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("day, Claude's job running, allowance $40 -> Ollama Cloud", where(sent) == f"local {CLOUD}",
      where(sent))
queue()
code, sent, err = run(["--tag", "long-digest"], "x" * 360_001)
check("past 360k -> z.ai GLM even with allowance (num_ctx cap)", where(sent) == "cloud glm-5.3",
      where(sent))
check("the reason is logged", "past the 360,000 sent to Ollama Cloud" in err)
os.environ["SMITH_OLLAMA_BALANCE"] = "5"
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("allowance at the $5 reserve -> z.ai GLM", where(sent) == "cloud glm-5.3", where(sent))
os.environ["SMITH_OLLAMA_BALANCE"] = "none"
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("allowance unknown -> z.ai GLM, and said so",
      where(sent) == "cloud glm-5.3" and "could not be read" in err, where(sent))
sc = os.path.join(TMP, "soundcheck-probe")
os.environ["SMITH_OLLAMA_BALANCE"] = "40"
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1), cwd=sc)
check("SoundCheck cwd, cloud spill -> refused (exit 2), nothing sent",
      code == 2 and not sent, f"exit {code}, {where(sent)}")
os.environ["SMITH_OLLAMA_BALANCE"] = "none"
daytime(night=True)

# 9. GEMINI CLI BEFORE z.ai (Josh 2026-12-20 "add gemini-cli before GLM too"): when Ollama
# Cloud cannot take a spill, the Pro plan's CLI does; z.ai only when the CLI cannot or fails.
os.environ["GEMINI_CLI"] = CLI_OK
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
rec = [json.loads(l) for l in open(os.environ["SMITH_LEDGER"])][-1]
check("allowance unknown -> Gemini CLI, not z.ai",
      code == 0 and cli_calls() == ["ok"] and not sent and rec.get("backend") == "gemini-cli",
      f"exit {code}, cli {cli_calls()}, {where(sent)}, ledger {rec.get('backend')}")
check("the CLI spill says why Ollama Cloud was skipped", "Ollama Cloud skipped" in err)
os.environ["SMITH_OLLAMA_BALANCE"] = "40"
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * 360_001)
check("past 360k (too long for Ollama Cloud) -> Gemini CLI",
      cli_calls() == ["ok"] and not sent, f"cli {cli_calls()}, {where(sent)}")
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("allowance $40 -> Ollama Cloud still comes first",
      where(sent) == f"local {CLOUD}" and not cli_calls(), f"cli {cli_calls()}, {where(sent)}")
os.environ["SMITH_OLLAMA_BALANCE"] = "none"
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "é" * 300_001)   # 600,002 bytes
check("past 600,000 bytes (argv limit) -> z.ai, CLI not run",
      where(sent) == "cloud glm-5.3" and not cli_calls() and "argv" in err,
      f"cli {cli_calls()}, {where(sent)}")
os.environ["GEMINI_CLI"] = CLI_FAIL
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
rec = [json.loads(l) for l in open(os.environ["SMITH_LEDGER"])][-1]
check("CLI fails -> re-run on z.ai glm-5.3 low, one answer",
      code == 0 and cli_calls() == ["fail"] and where(sent) == "cloud glm-5.3"
      and sent[-1][1].get("reasoning_effort") == "low", f"exit {code}, cli {cli_calls()}, {where(sent)}")
check("the ledger row names z.ai and fallback_from gemini-cli",
      rec.get("model") == "glm-5.3" and rec.get("fallback_from") == "gemini-cli", str(rec.get("fallback_from")))
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1), cwd=sc)
check("SoundCheck cwd -> refused before the CLI runs", code == 2 and not cli_calls() and not sent,
      f"exit {code}, cli {cli_calls()}")
real_which = gemini.shutil.which
os.environ.pop("GEMINI_CLI")
gemini.shutil.which = lambda name, *a, **k: None if name == "gemini" else real_which(name, *a, **k)
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
gemini.shutil.which = real_which
os.environ["GEMINI_CLI"] = CLI_FAIL
check("no gemini CLI installed -> z.ai, and said so",
      where(sent) == "cloud glm-5.3" and "not installed" in err, where(sent))
cli_reset()
code, sent, err = run(["--tag", "long-digest", "--backend", "gemini-cli"], "x" * 1_000)
check("explicit --backend gemini-cli that fails still exits (no silent reroute)",
      code != 0 and not sent and cli_calls() == ["fail"], f"exit {code}, {where(sent)}")

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
