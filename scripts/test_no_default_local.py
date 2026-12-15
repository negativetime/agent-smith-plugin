#!/usr/bin/env python3
"""Regression test: no silent default local model after the 2026-11-28 removal.

UPDATED 2026-12-13: Qwen4 (gemini.QWEN4_LOCAL) passed agent-gym and is the default again, so
section 1 now pins "a bare call asks for Qwen4, never a removed model" instead of "refuses".

gpt-oss:20b, qwen3-vl:4b and llama3.1:8b were deleted from Ollama on 2026-11-28. Before
that, a bare `--backend ollama` call defaulted to gpt-oss:20b, the witness defaulted to it
too, and two tags routed to the removed models. Every one of those would now ask Ollama
for a model that is not there. This pins the replacement behaviour:
  - call_ollama with no model and no OLLAMA_MODEL exits 2 BEFORE any network call
  - the witness does nothing unless SMITH_WITNESS_MODEL names a model
  - no tag default and no default cascade ladder points at a removed model
Pure stdlib, no model calls.
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
# qwen3-vl:4b left this set 2026-12-14: Josh had it pulled back (scanned clean) for local
# vision, and DEFAULT_LOCAL_FOR_TAG["vision-prescreen"] names it again on purpose.
REMOVED = {"gpt-oss:20b", "llama3.1:8b"}
FAIL = []


def check(ok, label):
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        FAIL.append(label)


def _load(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_HERE, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gemini = _load("gemini")
cascade = _load("cascade")

calls = []


def _no_network(*a, **k):
    calls.append(a)
    raise AssertionError("network call made")


urllib.request.urlopen = _no_network
gemini.urllib.request.urlopen = _no_network
os.environ.pop("OLLAMA_MODEL", None)
os.environ.pop("SMITH_WITNESS_MODEL", None)

# 1. a bare call_ollama uses the gym-gated default (Qwen4 since 2026-12-13; it refused from
#    11-28 to 12-13 because only the 3B was left) and never a removed model
sent = []


def _capture(req, *a, **k):
    sent.append(json.loads(req.data.decode()))
    raise AssertionError("network call made")


gemini.urllib.request.urlopen = _capture
with contextlib.redirect_stderr(io.StringIO()):
    try:
        gemini.call_ollama("hi", None, 0.0, None, None)
    except (AssertionError, SystemExit, Exception):
        pass
check(len(sent) == 1 and sent[0]["model"] == gemini.QWEN4_LOCAL,
      f"bare call_ollama asks for {gemini.QWEN4_LOCAL} ({[s.get('model') for s in sent]})")
check(gemini.QWEN4_LOCAL not in REMOVED, "the default is not a removed model")
gemini.urllib.request.urlopen = _no_network

# 2. OLLAMA_MODEL still works as the model source (it reaches the network = our fake)
os.environ["OLLAMA_MODEL"] = "llama3.2:3b"
calls.clear()
try:
    with contextlib.redirect_stderr(io.StringIO()):
        gemini.call_ollama("hi", None, 0.0, None, None)
except (AssertionError, SystemExit, Exception):
    pass
check(len(calls) == 1, "OLLAMA_MODEL is still honoured (one request attempted)")
os.environ.pop("OLLAMA_MODEL", None)

# 3. witness: no env -> no call at all
calls.clear()
gemini._witness_due = lambda m: True
gemini._witness("p", None, "llama3.2:3b", "short answer", None, "test")
check(calls == [], "witness with no SMITH_WITNESS_MODEL makes no call")

# 4. no tag default / no default ladder names a removed model
local_models = {v if isinstance(v, str) else v.get("model")
                for v in gemini.DEFAULT_LOCAL_FOR_TAG.values()}
check(not (local_models & REMOVED), f"DEFAULT_LOCAL_FOR_TAG has no removed model ({local_models})")
paid_models = {v.get("model") for v in gemini.DEFAULT_PAID_FOR_TAG.values()}
check(not (paid_models & REMOVED), "DEFAULT_PAID_FOR_TAG has no removed model")
check("subagent-fanout" in gemini.DEFAULT_PAID_FOR_TAG,
      "subagent-fanout still has a default route (moved to paid glm)")
ladder_models = {cascade.RUNGS[r]["model"] for t in cascade.LADDER_BY_TAG
                 for r in cascade.build_ladder(t)}
ladder_models |= {cascade.RUNGS[r]["model"] for r in cascade.DEFAULT_LADDER}
check(not (ladder_models & REMOVED), f"no default cascade ladder uses a removed model ({ladder_models})")

print(f"\n{'FAILED ' + str(len(FAIL)) if FAIL else 'ALL PASS'}")
sys.exit(1 if FAIL else 0)
