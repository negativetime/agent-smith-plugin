#!/usr/bin/env python3
"""Probes for "every GLM route is glm-5.4" (Josh 2026-12-20: "it should only use GLM 5.4").

In-process, urlopen faked, ledger in a temp dir. No model is called.
    python3 -B scripts/test_glm54_routes.py
GEMINI_PY / SMITH_AGENT_PY / CASCADE_PY point at other copies (revert checks).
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
TMP = tempfile.mkdtemp(prefix="glm54-")
os.environ["SMITH_LEDGER"] = os.path.join(TMP, "usage.jsonl")
os.environ["HEAVY_DIR"] = TMP
os.environ["SMITH_OLLAMA_BALANCE"] = "none"
os.environ["GEMINI_CLI"] = "/usr/bin/false"      # never the real CLI
sys.path.insert(0, HERE)


def load(name, env):
    spec = importlib.util.spec_from_file_location(name + "_under_test",
                                                  os.environ.get(env) or os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gemini = load("gemini", "GEMINI_PY")
cascade = load("cascade", "CASCADE_PY")
WANT = "glm-5.4"
fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f"   [{detail}]" if not ok and detail else ""))


class _Resp:
    def __init__(self, payload):
        self.b = json.dumps(payload).encode()

    def read(self):
        return self.b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def capture():
    sent = []

    def fake(req, timeout=None):
        body = json.loads(req.data.decode()) if req.data else {}
        sent.append((req.full_url, body))
        return _Resp({"model": body.get("model"), "choices": [{"message": {"content": "PONG"},
                                                               "finish_reason": "stop"}],
                      "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
    urllib.request.urlopen = fake
    return sent


real_urlopen = urllib.request.urlopen

# 1. every z.ai table route names glm-5.4
tables = dict(gemini.DEFAULT_PAID_FOR_TAG, **getattr(gemini, "PAID_SPILL_FOR_TAG", {}))
for tag, cfg in sorted(tables.items()):
    if "z.ai" in cfg.get("base_url", ""):
        check(f"--tag {tag} z.ai route is {WANT}", cfg["model"] == WANT, cfg["model"])
        check(f"--tag {tag} z.ai route sends reasoning_effort low", cfg.get("reasoning_effort") == "low",
              str(cfg.get("reasoning_effort")))
check("cascade T2 is glm-5.4", cascade.RUNGS["T2"]["model"] == WANT if hasattr(cascade, "RUNGS")
      else any(r.get("model") == WANT for r in vars(cascade).values() if isinstance(r, dict) and "T2" in r
               for r in [r["T2"]]), "")


def main_run(argv, prompt="hi"):
    sent = capture()
    saved = sys.argv, sys.stdin
    sys.argv, sys.stdin = ["gemini.py", *argv, prompt], io.StringIO("")
    err, code = io.StringIO(), 0
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            gemini.main()
    except SystemExit as e:
        code = e.code or 0
    finally:
        sys.argv, sys.stdin = saved
        urllib.request.urlopen = real_urlopen
    return code, sent, err.getvalue()


# 2. real main() runs: the bare tags that go to z.ai ask for glm-5.4 at effort low
# (research goes to Ollama Cloud since 12-24; with no allowance to read it falls back here)
os.environ["SMITH_OLLAMA_BALANCE"] = "none"
for tag in ("translate", "copy-draft", "subagent-fanout", "research"):
    code, sent, err = main_run(["--tag", tag])
    zai = [b for u, b in sent if "z.ai" in u]
    ok = code == 0 and zai and zai[-1].get("model") == WANT and zai[-1].get("reasoning_effort") == "low"
    check(f"bare --tag {tag} -> z.ai {WANT}, effort low", bool(ok),
          f"exit {code}, {[(b.get('model'), b.get('reasoning_effort')) for b in zai]}")
code, sent, err = main_run(["--tag", "research"])
zai = [b for u, b in sent if "z.ai" in u]
check("bare --tag research keeps web_search on 5.4", bool(zai) and bool(zai[-1].get("tools")),
      str(zai[-1].get("tools") if zai else None))

# 3. the central default: a z.ai glm-5.4 call with no effort sends low; explicit wins; others untouched
Z = "https://api.z.ai/api/coding/paas/v4"
os.environ.setdefault("ZAI_API_KEY", "x")
for model, eff, base, want in ((WANT, None, Z, "low"), (WANT, "high", Z, "high"),
                               ("glm-5.3", None, Z, None),
                               (WANT, None, "http://127.0.0.1:9/v1", None)):
    sent = capture()
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            gemini.call_openai_compat("hi", None, None, model, 100, base, reasoning_effort=eff)
    except SystemExit:
        pass
    finally:
        urllib.request.urlopen = real_urlopen
    got = sent[-1][1].get("reasoning_effort", None) if sent else "<no request>"
    check(f"call_openai_compat {model} effort={eff} at {base.split('/')[2]} -> sends {want}", got == want, str(got))

# 4. smith_agent --explore: defaults to glm-5.4 and its z.ai payload carries effort low
smith = load("smith_agent", "SMITH_AGENT_PY")
src = open(os.environ.get("SMITH_AGENT_PY") or os.path.join(HERE, "smith_agent.py")).read()
check("smith_agent --explore defaults to glm-5.4",
      '"openai", "zai-coding", "glm-5.4"' in src, "")
sent = capture()
try:
    with contextlib.redirect_stderr(io.StringIO()):
        smith.chat_openai(WANT, [{"role": "user", "content": "hi"}], Z, tools=False, api_key="x",
                          completions_path="/chat/completions")
except Exception:
    pass
finally:
    urllib.request.urlopen = real_urlopen
got = sent[-1][1].get("reasoning_effort") if sent else "<no request>"
check("smith_agent z.ai glm-5.4 payload sends reasoning_effort low", got == "low", str(got))

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
