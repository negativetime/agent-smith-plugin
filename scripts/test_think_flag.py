#!/usr/bin/env python3
"""Unit test for --think (Ollama's `think` field) in gemini.py and smith_agent.py.

Pure stdlib, no model calls: urlopen is swapped for a fake that records the request body.
Added 2026-09-11 with the flag. deepseek-v4.1-flash loops forever in its thinking channel at
temperature 0 on a dense spec and passes the same spec in 1.1s with thinking off, and until
then neither script could send the switch on the ollama backend.
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gemini = _load("gemini")
smith = _load("smith_agent")

all_pass = True


def check(ok, what):
    global all_pass
    all_pass &= bool(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {what}")


class _Resp:
    def __init__(self, payload):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _capture(payload):
    """Swap urlopen for a fake answering `payload`; returns the list of request bodies."""
    sent = []

    def fake(req, timeout=None):
        sent.append(json.loads(req.data.decode()))
        return _Resp(payload)

    urllib.request.urlopen = fake
    return sent


_real_urlopen = urllib.request.urlopen
MODEL = "deepseek-v4.1-flash:cloud"
ANSWER = {"model": MODEL, "message": {"role": "assistant", "content": "PONG"},
          "prompt_eval_count": 5, "eval_count": 2}

try:
    # 1. flag value -> wire value
    for choice, want in ((None, None), ("on", True), ("off", False), ("low", "low"),
                         ("max", "max")):
        check(gemini._think_value(choice) == want and type(gemini._think_value(choice)) is type(want),
              f"_think_value({choice!r}) -> {want!r}")

    # 2-4. call_ollama puts it in the body, and leaves the default request untouched
    for think, present in ((None, False), (False, True), ("low", True)):
        sent = _capture(ANSWER)
        with contextlib.redirect_stderr(io.StringIO()):
            out = gemini.call_ollama("hi", None, 0.0, MODEL, None, think=think)
        body = sent[-1]
        ok = ("think" in body) == present and (not present or body["think"] == think)
        check(ok and out == "PONG", f"call_ollama think={think!r} -> body has think={body.get('think', '<absent>')!r}")

    # 5-6. a model that ignores think=false is flagged; an honest one is not
    for thinking, warned in (("hidden reasoning", True), ("", False)):
        _capture({**ANSWER, "message": {**ANSWER["message"], "thinking": thinking}})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            gemini.call_ollama("hi", None, 0.0, MODEL, None, think=False)
        check(("ignored think=false" in err.getvalue()) == warned,
              f"think=false with {len(thinking)} thinking chars -> warning {'fires' if warned else 'silent'}")

    # 7. smith_agent's tool loop sends it too
    for think, present in ((None, False), (False, True)):
        smith.THINK = think
        sent = _capture(ANSWER)
        smith.chat(MODEL, [{"role": "user", "content": "hi"}], 8192, tools=False)
        check(("think" in sent[-1]) == present and sent[-1].get("think", None) == think,
              f"smith_agent.chat THINK={think!r} -> body has think={sent[-1].get('think', '<absent>')!r}")
    smith.THINK = None
finally:
    urllib.request.urlopen = _real_urlopen

# 8a. the temp-0 runaway warning fires for ANY thinking at temperature 0 (low included: it hit
#     the 900s gym timeout in 2 of 4 confirm runs) and stays quiet for the recommended usage,
#     --think low at the default temperature (a warning on correct usage teaches people to
#     ignore it)
DS = "deepseek-v4.1-flash:cloud"
for a, warn in ((("ollama", DS, None, 0, None), True),
                (("ollama", DS, None, 0, "on"), True),
                (("ollama", DS, None, 0, "high"), True),
                (("ollama", DS, None, 0, "low"), True),
                (("ollama", DS, None, 0, "off"), False),
                (("ollama", DS, None, None, "low"), False),         # the recommended usage
                (("ollama", DS, None, None, None), False),          # default temperature ends
                (("ollama", "gpt-oss:20b", DS, None, None), True),  # --consensus forces temp 0
                (("ollama", "gpt-oss:20b", None, 0, None), False)):
    check(bool(gemini._temp0_loop_warning(*a)) == warn,
          f"_temp0_loop_warning{a[1:]} -> {'warns' if warn else 'silent'}")

# 8. the flag is refused where it cannot apply, before any network call
env = dict(os.environ, SMITH_LEDGER=os.devnull)
r = subprocess.run([sys.executable, "-B", os.path.join(_HERE, "gemini.py"), "--backend", "gemini",
                    "--think", "off", "--tag", "smoke", "x"],
                   capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
check(r.returncode == 2 and "--think" in r.stderr, f"gemini.py --backend gemini --think off -> exit {r.returncode}")
r = subprocess.run([sys.executable, "-B", os.path.join(_HERE, "smith_agent.py"), "--backend", "gemini",
                    "--think", "off", "--model", "m", "--workdir", ".", "--prompt-file", os.devnull],
                   capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
check(r.returncode == 2 and "--think" in r.stderr, f"smith_agent.py --backend gemini --think off -> exit {r.returncode}")

# 9. every ollama call site in gemini.py forwards the flag (the witness deliberately does not)
src = open(os.path.join(_HERE, "gemini.py"), encoding="utf-8").read()
check(src.count("think=_think_value(args.think)") == 2,
      "both call_ollama call sites (one-shot + batch/consensus) forward --think")

# 10-14. z.ai: --think low|high|max is sent as `reasoning_effort` (added 2026-11-27). z.ai's
#        default is max, and at max GLM-5.3 spent all 32000 tokens on hidden reasoning and
#        returned EMPTY on 3 of 4 runs from 11-16 to 11-27.
ZAI_ANSWER = {"model": "glm-5.3", "choices": [{"message": {"content": "PONG"},
                                                "finish_reason": "stop"}]}
try:
    for effort, present in ((None, False), ("low", True), ("high", True)):
        sent = _capture(ZAI_ANSWER)
        with contextlib.redirect_stderr(io.StringIO()):
            out = gemini.call_openai_compat("hi", None, None, "glm-5.3", 100, "zai-coding",
                                            reasoning_effort=effort)
        body = sent[-1]
        ok = ("reasoning_effort" in body) == present and body.get("reasoning_effort") == effort
        check(ok and out == "PONG",
              f"call_openai_compat zai-coding effort={effort!r} -> body has "
              f"reasoning_effort={body.get('reasoning_effort', '<absent>')!r}")

    # 11. a non-z.ai host, or a level z.ai does not take, is refused before sending
    for base, effort in (("groq", "low"), ("zai-coding", "medium")):
        sent = _capture(ZAI_ANSWER)
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                gemini.call_openai_compat("hi", None, None, "m", 100, base,
                                          reasoning_effort=effort)
            code = None
        except SystemExit as e:
            code = e.code
        check(code == 2 and not sent, f"call_openai_compat {base} effort={effort!r} -> exit {code}")

    # 12. a tag route that carries reasoning_effort sends it on a real main() run.
    # long-digest is local (Qwen4) since 2026-12-20, so it reaches z.ai only by SPILLING: an
    # input past the local entry's max_chars. The prompt here is one character past it.
    import tempfile
    ROUTE = dict(gemini.DEFAULT_PAID_FOR_TAG, **gemini.PAID_SPILL_FOR_TAG)
    for tag in ("doc-format", "long-digest", "code-draft"):
        want = ROUTE[tag].get("reasoning_effort")
        local = gemini.DEFAULT_LOCAL_FOR_TAG.get(tag)
        prompt = "x" * (local["max_chars"] + 1) if isinstance(local, dict) and local.get("max_chars") else "hi"
        check(want in gemini.ZAI_EFFORTS, f"--tag {tag} route carries reasoning_effort={want!r}")
        sent = _capture(ZAI_ANSWER)
        with tempfile.TemporaryDirectory() as d:
            saved = (sys.argv, sys.stdin, os.environ.get("SMITH_LEDGER"))
            os.environ["SMITH_LEDGER"] = os.path.join(d, "usage.jsonl")
            os.environ["SMITH_OLLAMA_BALANCE"] = "none"   # a long-digest spill -> z.ai
            os.environ["GEMINI_CLI"] = "/usr/bin/false"   # the CLI lane fails -> z.ai, never the real CLI
            sys.argv, sys.stdin = ["gemini.py", "--tag", tag, prompt], io.StringIO("")
            try:
                with contextlib.redirect_stderr(io.StringIO()), \
                        contextlib.redirect_stdout(io.StringIO()):
                    gemini.main()
            except SystemExit:
                pass
            finally:
                sys.argv, sys.stdin = saved[0], saved[1]
                if saved[2] is None:
                    os.environ.pop("SMITH_LEDGER", None)
                else:
                    os.environ["SMITH_LEDGER"] = saved[2]
            led = os.path.join(d, "usage.jsonl")
            rec = json.loads(open(led).readline()) if os.path.exists(led) else {}
        got = sent[-1].get("reasoning_effort") if sent else "<no request>"
        check(bool(sent) and sent[-1].get("model") == ROUTE[tag]["model"],
              f"main() --tag {tag} -> asked for the route's model "
              f"{ROUTE[tag]['model']!r}")
        check(got == want and rec.get("think") == want,
              f"main() --tag {tag} -> sent reasoning_effort={got!r}, ledger think={rec.get('think')!r}")
finally:
    urllib.request.urlopen = _real_urlopen

# 13. CLI: on z.ai, on/off/medium are refused (GLM-5.3 thinking is forced); elsewhere on the
#     openai backend --think is refused outright. All before any network call.
for base, think in (("zai-coding", "off"), ("zai-coding", "medium"), ("groq", "low")):
    r = subprocess.run([sys.executable, "-B", os.path.join(_HERE, "gemini.py"), "--backend",
                        "openai", "--base-url", base, "--model", "glm-5.3", "--think", think,
                        "--tag", "smoke", "x"],
                       capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    check(r.returncode == 2 and "--think" in r.stderr,
          f"gemini.py --base-url {base} --think {think} -> exit {r.returncode}")

# 14. every openai call site forwards it: one-shot, batch, and (2026-12-20) the z.ai re-run
#     after a failed Gemini CLI spill
check(src.count("reasoning_effort=_zai_effort(args)") == 3,
      "all three call_openai_compat call sites (one-shot, batch, CLI fallback) forward --think "
      "as reasoning_effort")

sys.exit(0 if all_pass else 1)
