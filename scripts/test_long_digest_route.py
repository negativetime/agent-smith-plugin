#!/usr/bin/env python3
"""Probes for the long-digest route (2026-12-20): Qwen4 locally at any hour; past its measured
band or in music mode it spills (Ollama Cloud, then the Gemini CLI, then z.ai GLM).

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
# The Gemini hold (2026-12-24), as the route reads it: lifted for probes 1-9, which test the
# ladder WITH its CLI lane; probe 10 turns it on with its own dates. Never today's clock.
os.environ["SMITH_GEMINI_HOLD_UNTIL"] = "off"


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
GEMINI_OK = {"candidates": [{"content": {"parts": [{"text": "PONG"}]}, "finishReason": "STOP"}],
             "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1}}
ZAI_OK = {"model": "glm-5.4", "choices": [{"message": {"content": "PONG"},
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
        if "generativelanguage" in url:
            return _Resp(GEMINI_OK)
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
ok = code == 0 and where(sent) == "cloud glm-5.4" and sent[-1][1].get("reasoning_effort") == "low"
check("input past the limit -> GLM glm-5.4, effort low", ok, f"exit {code}, {where(sent)}")
check("the spill is logged", "spills from" in err and "past the 100,000" in err)
rec = [json.loads(l) for l in open(os.environ["SMITH_LEDGER"])][-1]
check("the ledger names the model that answered", rec.get("model") == "glm-5.4", rec.get("model"))

# 3. music mode: no local model may run, so even a short input goes to GLM, not exit 1
open(os.path.join(TMP, "MUSIC"), "w").close()
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
os.remove(os.path.join(TMP, "MUSIC"))
check("music on -> GLM, not an exit", code == 0 and where(sent) == "cloud glm-5.4",
      f"exit {code}, {where(sent)}")

# 4. an explicit route always wins
code, sent, err = run(["--tag", "long-digest", "--backend", "openai", "--base-url", "zai-coding",
                       "--model", "glm-5.4"], "x" * 1_000)
check("explicit --backend openai stays on GLM", where(sent) == "cloud glm-5.4", where(sent))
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

# 7. NO DAYTIME RULE (Josh 2026-12-20: "we should remove the daytime restrictions for local
# models"; music mode is the one pause). Claude's work in the heavy queue changes nothing: a bare
# long-digest call stays on Qwen4 by day. The queue is a fake HEAVY_DIR/jobs. Run against a copy
# that still has the daytime spill (GEMINI_PY=...), force_day() makes its clock say day.
JOBS = os.path.join(TMP, "jobs")


def queue(*jobs):
    import shutil
    shutil.rmtree(JOBS, ignore_errors=True)
    os.makedirs(JOBS)
    for n, j in enumerate(jobs):
        j = dict({"submitted": 1_000 + n, "cmd": "true", "weight": "heavy"}, **j)
        with open(os.path.join(JOBS, j["id"] + ".json"), "w") as f:
            json.dump(j, f)


def force_day():
    if hasattr(gemini, "daytime_claude_work"):      # an older copy only
        gemini.daytime_claude_work()
        if gemini._heavy_mod is not None:
            gemini._heavy_mod.MODEL_NIGHT = "never"


force_day()
queue({"id": "c-run", "state": "running"})
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("day, Claude's job running -> still Qwen4", code == 0 and where(sent) == f"local {QWEN4}",
      f"exit {code}, {where(sent)}")
check("nothing about daytime is logged", "daytime" not in err)
queue({"id": "c-q", "state": "queued"})
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("day, Claude's job waiting -> still Qwen4", where(sent) == f"local {QWEN4}", where(sent))
queue()

# 8. OLLAMA CLOUD FIRST (Josh 2026-12-20 "let's use everything we can"): a spill goes to
# deepseek-v4.1-flash on Ollama Cloud while the allowance has more than the $5 reserve.
CLOUD = "deepseek-v4.1-flash:1214-cloud"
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
queue({"id": "c-run", "state": "running"})
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("Claude's job running, allowance $40 -> still Qwen4, no cloud spend",
      where(sent) == f"local {QWEN4}", where(sent))
queue()
code, sent, err = run(["--tag", "long-digest"], "x" * 360_001)
check("past 360k -> z.ai GLM even with allowance (num_ctx cap)", where(sent) == "cloud glm-5.4",
      where(sent))
check("the reason is logged", "past the 360,000 sent to Ollama Cloud" in err)
os.environ["SMITH_OLLAMA_BALANCE"] = "5"
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("allowance at the $5 reserve -> z.ai GLM", where(sent) == "cloud glm-5.4", where(sent))
os.environ["SMITH_OLLAMA_BALANCE"] = "none"
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("allowance unknown -> z.ai GLM, and said so",
      where(sent) == "cloud glm-5.4" and "could not be read" in err, where(sent))
sc = os.path.join(TMP, "soundcheck-probe")
os.environ["SMITH_OLLAMA_BALANCE"] = "40"
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1), cwd=sc)
check("SoundCheck cwd, cloud spill -> refused (exit 2), nothing sent",
      code == 2 and not sent, f"exit {code}, {where(sent)}")
os.environ["SMITH_OLLAMA_BALANCE"] = "none"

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
      where(sent) == "cloud glm-5.4" and not cli_calls() and "argv" in err,
      f"cli {cli_calls()}, {where(sent)}")
os.environ["GEMINI_CLI"] = CLI_FAIL
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
rec = [json.loads(l) for l in open(os.environ["SMITH_LEDGER"])][-1]
check("CLI fails -> re-run on z.ai glm-5.4 low, one answer",
      code == 0 and cli_calls() == ["fail"] and where(sent) == "cloud glm-5.4"
      and sent[-1][1].get("reasoning_effort") == "low", f"exit {code}, cli {cli_calls()}, {where(sent)}")
check("the ledger row names z.ai and fallback_from gemini-cli",
      rec.get("model") == "glm-5.4" and rec.get("fallback_from") == "gemini-cli", str(rec.get("fallback_from")))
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
      where(sent) == "cloud glm-5.4" and "not installed" in err, where(sent))
cli_reset()
code, sent, err = run(["--tag", "long-digest", "--backend", "gemini-cli"], "x" * 1_000)
check("explicit --backend gemini-cli that fails still exits (no silent reroute)",
      code != 0 and not sent and cli_calls() == ["fail"], f"exit {code}, {where(sent)}")

# 10. THE GEMINI HOLD (2026-12-24). Josh 12-23: "Gemini is tapped out for the month"; that day
# the CLI answered 429 and then hung, and a hung CLI costs its whole 600 s timeout before a
# spill reaches z.ai. While the hold is on a spill never picks the CLI, even one that would
# have answered (CLI_OK), so the skip is the hold's doing and not a failure's.
import datetime

_hold = getattr(gemini, "gemini_hold", None)       # absent in a copy from before the hold
os.environ["GEMINI_CLI"] = CLI_OK
os.environ["SMITH_GEMINI_HOLD_UNTIL"] = "2999-01-01"
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("hold on: a spill skips a CLI that would have answered, and goes to z.ai",
      code == 0 and not cli_calls() and where(sent) == "cloud glm-5.4",
      f"exit {code}, cli {cli_calls()}, {where(sent)}")
check("the skip names the hold and its date", "held until 2999-01-01" in err, err[-200:])
os.environ["SMITH_OLLAMA_BALANCE"] = "40"
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("hold on: Ollama Cloud still takes the spill it can",
      where(sent) == f"local {CLOUD}" and not cli_calls(), f"cli {cli_calls()}, {where(sent)}")
os.environ["SMITH_OLLAMA_BALANCE"] = "none"
os.environ["SMITH_GEMINI_HOLD_UNTIL"] = "2000-01-01"
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("hold date passed: the CLI lane is back",
      code == 0 and cli_calls() == ["ok"] and not sent and "held until" not in err,
      f"exit {code}, cli {cli_calls()}, {where(sent)}")
os.environ["SMITH_GEMINI_HOLD_UNTIL"] = "next month"
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
check("a hold date that is not a date KEEPS the hold, and says so",
      not cli_calls() and where(sent) == "cloud glm-5.4" and "not a date" in err,
      f"cli {cli_calls()}, {where(sent)}")
os.environ["SMITH_GEMINI_HOLD_UNTIL"] = ""
_code_date = getattr(gemini, "GEMINI_HOLD_UNTIL", None)
gemini.GEMINI_HOLD_UNTIL = "2999-01-01"            # so this probe never reads today's clock
cli_reset()
code, sent, err = run(["--tag", "long-digest"], "x" * (LIMIT + 1))
gemini.GEMINI_HOLD_UNTIL = _code_date
check("an empty SMITH_GEMINI_HOLD_UNTIL means the date in the code, never 'lifted'",
      not cli_calls() and where(sent) == "cloud glm-5.4", f"cli {cli_calls()}, {where(sent)}")
os.environ["SMITH_GEMINI_HOLD_UNTIL"] = "2999-01-01"
cli_reset()
code, sent, err = run(["--tag", "long-digest", "--backend", "gemini-cli"], "x" * 1_000)
check("hold on: an explicit --backend gemini-cli still runs, behind a warning",
      code == 0 and cli_calls() == ["ok"] and "WARNING" in err and "held until 2999-01-01" in err,
      f"exit {code}, cli {cli_calls()}")
code, sent, err = run(["--tag", "long-digest"], "x" * 1_000)
check("hold on: a call that never goes near Gemini says nothing about it",
      where(sent) == f"local {QWEN4}" and "held until" not in err, where(sent))
# The warning is printed where the request is made (found in review 12-24: printed at routing
# time, it told a call that was then refused that it "still runs").
code, sent, err = run(["--tag", "smoke", "--think", "low"], "x")       # Gemini takes no --think
check("hold on: a call refused before any Gemini request is not told it still runs",
      code == 2 and not sent and "held until" not in err, f"exit {code}, {where(sent)}")
os.environ["GEMINI_API_KEY"] = "test-key"
code, sent, err = run(["--tag", "smoke"], "hello")                     # no table routes this tag
check("hold on: a tag no table routes still reaches the Gemini API, behind the warning",
      any("generativelanguage" in u for u, _ in sent) and "WARNING" in err
      and "held until 2999-01-01" in err, f"exit {code}, {[u[:40] for u, _ in sent]}")
os.environ["SMITH_GEMINI_HOLD_UNTIL"] = "off"
code, sent, err = run(["--tag", "smoke"], "hello")
check("hold off: the same call runs with no warning",
      any("generativelanguage" in u for u, _ in sent) and "held until" not in err, f"exit {code}")
cli_reset()
code, sent, err = run(["--tag", "long-digest", "--backend", "gemini-cli"], "x" * 1_000)
check("hold off: an explicit --backend gemini-cli runs with no warning",
      code == 0 and cli_calls() == ["ok"] and "held until" not in err, f"exit {code}")
# The date written in the code, read against fixed days.
os.environ.pop("SMITH_GEMINI_HOLD_UNTIL")
check("the code holds Gemini for good (Josh 12-24: 'get Gemini out of the running')",
      getattr(gemini, "GEMINI_HOLD_UNTIL", None) == "always",
      str(getattr(gemini, "GEMINI_HOLD_UNTIL", None)))
check("held on any day, 2026 or 2036",
      _hold is not None and bool(_hold(datetime.date(2026, 12, 31))) and bool(_hold(datetime.date(2036, 1, 1))))
os.environ["SMITH_GEMINI_HOLD_UNTIL"] = "2027-01-01"
check("a date still works: held the day before, not on the day",
      _hold is not None and _hold(datetime.date(2026, 12, 31)) == "2027-01-01"
      and _hold(datetime.date(2027, 1, 1)) is None)
os.environ["SMITH_GEMINI_HOLD_UNTIL"] = "off"
check("SMITH_GEMINI_HOLD_UNTIL=off lifts it",
      _hold is not None and _hold(datetime.date(2026, 12, 31)) is None)

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
