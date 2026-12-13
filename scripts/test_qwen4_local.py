#!/usr/bin/env python3
"""Probes for the Qwen4 local lane (2026-12-13). Pure stdlib, no model calls: urlopen is a fake
that records the request body.

    python3 -B scripts/test_qwen4_local.py

Pins: classify defaults to Qwen4; call_ollama never asks Qwen4 for a SMALLER window than its
tag's num_ctx (that would reload the 35 GB model and can cut a thinking answer short) but does
ask for a bigger one; other models keep the old 8192 floor; the known-weak shapes warn; a
missing tag says how to rebuild it; the Modelfile in the repo matches the constants.
"""
import contextlib
import importlib.util
import inspect
import io
import json
import os
import sys
import urllib.error

_HERE = os.path.dirname(os.path.abspath(__file__))
FAIL = []


def check(ok, label):
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        FAIL.append(label)


spec = importlib.util.spec_from_file_location("gemini", os.path.join(_HERE, "gemini.py"))
gemini = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gemini)
Q = gemini.QWEN4_LOCAL
sent = []


def capture(req, *a, **k):
    sent.append(json.loads(req.data.decode()))
    raise AssertionError("stop here")


def body_for(model, prompt, max_tokens=None):
    sent.clear()
    gemini.urllib.request.urlopen = capture
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            gemini.call_ollama(prompt, None, None, model, max_tokens)
        except (AssertionError, SystemExit, Exception):
            pass
    return sent[0] if sent else {}


# 1. classify routes to the local Qwen4 tag
check(gemini.DEFAULT_LOCAL_FOR_TAG.get("classify") == Q, f"classify defaults to {Q}")

# 2. context window
mid = "x" * (3 * 30000)                       # ~30k tokens: over 8192, under the tag's 65536
big = "x" * (3 * 90000)                       # ~90k tokens: over the tag's window
b = body_for(Q, mid)
check("num_ctx" not in (b.get("options") or {}), "Qwen4, 30k-token input: no num_ctx sent (tag's 65536 stands)")
b = body_for(Q, big)
check((b.get("options") or {}).get("num_ctx") == 131072, "Qwen4, 90k-token input: asks for 131072")
b = body_for("llama3.2:3b", mid)
n = (b.get("options") or {}).get("num_ctx")
check(n is not None and 16384 <= n < gemini.QWEN4_CTX * 2, f"other model, 30k-token input: auto-sized ({n})")
b = body_for(Q, "hi", max_tokens=32000)
check((b.get("options") or {}).get("num_predict") == 32000 and "num_ctx" not in b.get("options", {}),
      "Qwen4 with a 32000 budget: num_predict set, window left to the tag")

# 3. route warnings for the measured-weak shapes, none for a good one
for tag, want in (("translate", True), ("subagent-fanout", True), ("code-draft", False), ("classify", False)):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        gemini.tailor_system(None, Q, tag)
    got = "WARNING: [route]" in err.getvalue()
    check(got == want, f"route warning for ({Q}, {tag}): {'yes' if want else 'no'}")

# 4. a missing tag explains the rebuild, not a plain `ollama pull` of a tag that is not in the library
def http404(req, *a, **k):
    raise urllib.error.HTTPError("http://x", 404, "nf", {}, io.BytesIO(b'{"error":"model not found"}'))


gemini.urllib.request.urlopen = http404
err = io.StringIO()
with contextlib.redirect_stderr(err):
    try:
        gemini.call_ollama("hi", None, None, Q, None)
    except SystemExit:
        pass
msg = err.getvalue()
check("ollama create" in msg and gemini.QWEN4_MODELFILE in msg and "ollama pull qwen4:35b-a3b" in msg,
      "missing Qwen4 tag: error gives pull + create with the repo's Modelfile")

# 5. the Modelfile in the repo is the one the constants describe
try:
    mf = open(gemini.QWEN4_MODELFILE).read()
except OSError:
    mf = ""
check("FROM qwen4:35b-a3b" in mf, "Modelfile builds FROM qwen4:35b-a3b")
check(f"num_ctx {gemini.QWEN4_CTX}" in mf, f"Modelfile num_ctx equals QWEN4_CTX ({gemini.QWEN4_CTX})")

# 6. the SoundCheck refusal names the strong local route
check("QWEN4_LOCAL" in inspect.getsource(gemini.enforce_soundcheck_guard),
      "SoundCheck refusal points at the Qwen4 local route")

# 7. a read timeout is a clear exit 1, not a traceback (2026-12-13: Ollama held the Qwen4 load
# for 20 min waiting to unload the claude-mem observer, which never went idle, and the real
# smoke call died at 600 s with a raw TimeoutError traceback)
def read_timeout(req, *a, **k):
    raise TimeoutError("timed out")


gemini.urllib.request.urlopen = read_timeout
err = io.StringIO()
code, escaped = None, None
with contextlib.redirect_stderr(err):
    try:
        gemini.call_ollama("hi", None, None, Q, None)
    except SystemExit as e:
        code = e.code
    except BaseException as e:      # anything else is the traceback this test exists to stop
        escaped = type(e).__name__
msg = err.getvalue()
check(escaped is None and code == 1, f"Qwen4 read timeout: exit 1, no traceback (code={code}, escaped={escaped})")
check("ollama ps" in msg and "Stopping" in msg and str(gemini.GEN_HTTP_TIMEOUT) in msg,
      "Qwen4 read timeout: error names the wait, the seconds and `ollama ps`")
err = io.StringIO()
code = None
with contextlib.redirect_stderr(err):
    try:
        gemini.call_ollama("hi", None, None, "llama3.2:3b", None)
    except SystemExit as e:
        code = e.code
    except BaseException:
        code = "escaped"
check(code == 1 and "ollama ps" in err.getvalue(), "other model read timeout: exit 1 and `ollama ps` too")

print(f"\n{'FAILED ' + str(len(FAIL)) if FAIL else 'ALL PASS'}")
sys.exit(1 if FAIL else 0)
