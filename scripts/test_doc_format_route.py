#!/usr/bin/env python3
"""Probes for the doc-format route (2026-12-20): Qwen4 locally; past its measured band (20,000
characters) or in music mode it spills straight to z.ai glm-5.4 at reasoning_effort low, its
default until then. No Ollama Cloud or Gemini CLI lane for this tag.

In-process main() runs with urlopen faked, the ledger in a temp dir and the music switch in a
temp HEAVY_DIR. No model is called.
    python3 -B scripts/test_doc_format_route.py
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
TMP = tempfile.mkdtemp(prefix="df-route-")
os.environ["HEAVY_DIR"] = TMP                    # music switch lives here, read at import
os.environ["SMITH_LEDGER"] = os.path.join(TMP, "usage.jsonl")
os.environ.pop("OLLAMA_MODEL", None)
# An Ollama Cloud allowance with plenty left: doc-format must still NOT take that lane.
os.environ["SMITH_OLLAMA_BALANCE"] = "55"
# A Gemini CLI that answers: doc-format must not take that lane either. It logs any call.
CLI_LOG = os.path.join(TMP, "cli-calls")
CLI_OK = os.path.join(TMP, "gemini-ok")
with open(CLI_OK, "w") as f:
    f.write(f'#!/bin/sh\necho ok >> "{CLI_LOG}"\n'
            "printf '%s' '{\"response\": \"PONG\", \"stats\": {\"models\": "
            "{\"gemini-2.5-flash\": {\"tokens\": {}}}}}'\n")
os.chmod(CLI_OK, 0o755)
os.environ["GEMINI_CLI"] = CLI_OK
sys.path.insert(0, HERE)
SRC = os.environ.get("GEMINI_PY") or os.path.join(HERE, "gemini.py")
spec = importlib.util.spec_from_file_location("gemini_under_test", SRC)
gemini = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gemini)

QWEN4 = "qwen4-smith:35b-a3b"
OLLAMA_OK = {"model": QWEN4, "message": {"role": "assistant", "content": "PONG"},
             "done": True, "prompt_eval_count": 1, "eval_count": 1}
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
    if "11434" in url:
        return f"{'cloud' if str(body.get('model', '')).endswith('cloud') else 'local'} {body.get('model')}"
    return f"cloud {body.get('model')}"


LIMIT = 20_000

# 1. a draft inside the measured band goes to Qwen4 on this Mac
code, sent, err = run(["--tag", "doc-format"], "x" * 10_000)
check("10k-character draft -> local Qwen4", code == 0 and where(sent) == f"local {QWEN4}",
      f"exit {code}, {where(sent)}")

# 2. at the limit still local; one past it spills to glm-5.4 at reasoning_effort low, with the
#    32000-token floor it always had
code, sent, err = run(["--tag", "doc-format"], "x" * LIMIT)
check("draft at the limit -> still local", where(sent) == f"local {QWEN4}", where(sent))
code, sent, err = run(["--tag", "doc-format"], "x" * (LIMIT + 1))
body = sent[-1][1] if sent else {}
ok = (code == 0 and where(sent) == "cloud glm-5.4" and body.get("reasoning_effort") == "low"
      and body.get("max_tokens", 0) >= 32000)
check("draft past the limit -> glm-5.4, effort low, max_tokens >= 32000", ok,
      f"exit {code}, {where(sent)}, {body.get('reasoning_effort')}, {body.get('max_tokens')}")
check("the spill is logged", "spills from" in err and "past the 20,000" in err)
check("no Ollama Cloud or Gemini CLI lane for doc-format",
      not os.path.exists(CLI_LOG) and not any(str(b.get("model", "")).endswith("cloud")
                                               for _, b in sent), where(sent))
rec = [json.loads(l) for l in open(os.environ["SMITH_LEDGER"])][-1]
check("the ledger names the model that answered", rec.get("model") == "glm-5.4", rec.get("model"))

# 3. music mode: no local model may run, so even a short draft goes to GLM, not exit 1
open(os.path.join(TMP, "MUSIC"), "w").close()
code, sent, err = run(["--tag", "doc-format"], "x" * 1_000)
os.remove(os.path.join(TMP, "MUSIC"))
check("music on -> glm-5.4, not an exit", code == 0 and where(sent) == "cloud glm-5.4",
      f"exit {code}, {where(sent)}")

# 4. an explicit route always wins
code, sent, err = run(["--tag", "doc-format", "--backend", "openai", "--base-url", "zai-coding",
                       "--model", "glm-5.4"], "x" * 1_000)
check("explicit --backend openai stays on GLM", where(sent) == "cloud glm-5.4", where(sent))
code, sent, err = run(["--tag", "doc-format", "--backend", "ollama", "--model", QWEN4],
                      "x" * (LIMIT + 5_000))
check("explicit --backend ollama never spills", where(sent) == f"local {QWEN4}", where(sent))

# 5. SoundCheck material may run locally, but a spill to the cloud must refuse it
sc = os.path.join(TMP, "soundcheck-probe")
os.makedirs(sc, exist_ok=True)
code, sent, err = run(["--tag", "doc-format"], "x" * 1_000, cwd=sc)
check("SoundCheck cwd, short draft -> local", code == 0 and where(sent) == f"local {QWEN4}",
      f"exit {code}, {where(sent)}")
code, sent, err = run(["--tag", "doc-format"], "x" * (LIMIT + 1), cwd=sc)
check("SoundCheck cwd, spill -> refused (exit 2), nothing sent to the cloud",
      code == 2 and not any("11434" not in u for u, _ in sent), f"exit {code}, {where(sent)}")

# 6. long-digest keeps its own band: 50k stays local there
code, sent, err = run(["--tag", "long-digest"], "x" * 50_000)
check("long-digest 50k still local", where(sent) == f"local {QWEN4}", where(sent))

print(f"\n{'ALL PASS' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
