#!/usr/bin/env python3
"""Probes for the music switch in the local lane (2026-12-13). Pure stdlib, no model calls:
urlopen is a fake that records whether a request was made.

    python3 -B scripts/test_music_switch.py

Pins: with the MUSIC file present neither gemini.call_ollama nor smith_agent.chat sends a request
for a local model, and both say why; a cloud tag still goes out; with the file gone the local
call goes out as before. The file is $HEAVY_DIR/MUSIC, the one heavy.py's `music on` writes.
"""
import contextlib
import importlib.util
import io
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
FAIL = []
QUEUE = tempfile.mkdtemp(prefix="music-switch-test-")
os.environ["HEAVY_DIR"] = QUEUE                   # never the real switch
SWITCH = os.path.join(QUEUE, "MUSIC")


def check(ok, label):
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        FAIL.append(label)


def load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gemini = load("gemini")
smith = load("smith_agent")
sent = []


def capture(req, *a, **k):
    sent.append(req.full_url)
    raise AssertionError("stop here")


def attempt(fn):
    """Run fn with a recording urlopen. Returns (requests made, exit code or None, stderr text)."""
    sent.clear()
    gemini.urllib.request.urlopen = capture
    smith.urllib.request.urlopen = capture
    err = io.StringIO()
    code = None
    with contextlib.redirect_stderr(err):
        try:
            fn()
        except SystemExit as e:
            code = e.code
        except AssertionError:
            pass
    return list(sent), code, err.getvalue() + (code if isinstance(code, str) else "")


def gem(model):
    return attempt(lambda: gemini.call_ollama("hi", None, None, model, None))


def smi(model):
    return attempt(lambda: smith.chat(model, [{"role": "user", "content": "hi"}], 8192))


check(gemini.MUSIC_SWITCH == SWITCH and smith.MUSIC_SWITCH == SWITCH, "both read $HEAVY_DIR/MUSIC")

# 1. switch off: a local call goes out
reqs, code, _ = gem(gemini.QWEN4_LOCAL)
check(len(reqs) == 1, "off: gemini.call_ollama sends the local request")
reqs, code, _ = smi("qwen4-smith:35b-a3b")
check(len(reqs) == 1, "off: smith_agent.chat sends the local request")

# 2. switch on: nothing is sent for a local model, and the message says why and what to do
open(SWITCH, "w").write("2026-12-13 20:00:00\n")
for label, call in (("gemini.call_ollama", gem), ("smith_agent.chat", smi)):
    reqs, code, err = call("qwen4-smith:35b-a3b")
    check(reqs == [], f"on: {label} sends nothing for a local model")
    check(code not in (None, 0), f"on: {label} exits non-zero")
    check("music mode is on" in err and "music off" in err and "zai-coding" in err,
          f"on: {label} says why and names the cloud route")
reqs, code, err = gem(None)
check(reqs == [] and "music mode is on" in err, "on: a bare call (the default local model) is blocked too")

# 3. switch on: a cloud tag is not a local model
for tag in ("glm-5.3:cloud", "gpt-oss:20b-cloud"):
    check(len(gem(tag)[0]) == 1, f"on: gemini.call_ollama still sends {tag}")
    check(len(smi(tag)[0]) == 1, f"on: smith_agent.chat still sends {tag}")

# 4. switch off again: back as before
os.remove(SWITCH)
check(len(gem(gemini.QWEN4_LOCAL)[0]) == 1 and len(smi("qwen4-smith:35b-a3b")[0]) == 1,
      "off again: both send the local request")

print(f"\n{'ALL PASS' if not FAIL else 'FAILED: ' + '; '.join(FAIL)}")
sys.exit(1 if FAIL else 0)
