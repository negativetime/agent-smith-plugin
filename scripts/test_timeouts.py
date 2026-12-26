#!/usr/bin/env python3
"""smith_agent.py's two time limits can be raised from the environment (pure stdlib, no model).

Why: a model's run_command gets 90 s and the harness's verify 300 s. A cold Swift or Xcode
build outlasts both, so the 2026-12-25 plan-task replay had to patch the module per process.
SMITH_CMD_TIMEOUT and SMITH_VERIFY_TIMEOUT set them; anything that is not a whole number of
seconds above 0 keeps the default, so a typo can neither remove a limit nor stop a run.
"""
import importlib.util
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
all_pass = True


def check(ok, what):
    global all_pass
    all_pass = all_pass and bool(ok)
    print(("PASS  " if ok else "FAIL  ") + what)


def load(env):
    """A fresh smith_agent module, loaded with exactly these two variables set (or unset)."""
    saved = {k: os.environ.pop(k, None) for k in ("SMITH_CMD_TIMEOUT", "SMITH_VERIFY_TIMEOUT")}
    os.environ.update(env)
    try:
        spec = importlib.util.spec_from_file_location("smith_agent_t", os.path.join(_HERE, "smith_agent.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        for k in ("SMITH_CMD_TIMEOUT", "SMITH_VERIFY_TIMEOUT"):
            os.environ.pop(k, None)
            if saved[k] is not None:
                os.environ[k] = saved[k]


m = load({})
check((m.CMD_TIMEOUT, m.VERIFY_TIMEOUT) == (90, 300),
      f"nothing set: a command gets 90 s and verify 300 s (got {m.CMD_TIMEOUT}, {m.VERIFY_TIMEOUT})")

m = load({"SMITH_CMD_TIMEOUT": "600", "SMITH_VERIFY_TIMEOUT": "900"})
check((m.CMD_TIMEOUT, m.VERIFY_TIMEOUT) == (600, 900),
      f"both set: 600 and 900 are used (got {m.CMD_TIMEOUT}, {m.VERIFY_TIMEOUT})")

m = load({"SMITH_CMD_TIMEOUT": " 45 "})
check((m.CMD_TIMEOUT, m.VERIFY_TIMEOUT) == (45, 300),
      f"one set, with spaces round it: only that one changes (got {m.CMD_TIMEOUT}, {m.VERIFY_TIMEOUT})")

for bad in ("abc", "0", "-5", "12.5", "", "1e3", "\u00b2", "10s"):
    m = load({"SMITH_CMD_TIMEOUT": bad, "SMITH_VERIFY_TIMEOUT": bad})
    check((m.CMD_TIMEOUT, m.VERIFY_TIMEOUT) == (90, 300),
          f"{bad!r} is not a whole number of seconds above 0: the defaults stay "
          f"(got {m.CMD_TIMEOUT}, {m.VERIFY_TIMEOUT})")

# The limits are the ones the tools really use, not just module values.
with tempfile.TemporaryDirectory() as work:
    m = load({"SMITH_CMD_TIMEOUT": "1", "SMITH_VERIFY_TIMEOUT": "1"})
    out = m.t_run_command(work, "sleep 4")
    check(out == "ERROR: command timed out after 1s", f"run_command stops at the set limit ({out!r})")
    v = m.run_verify(work, "sleep 4")
    check(v["timed_out"] is True and v["rc"] is None and v["tail"] == "timed out after 1s",
          f"verify stops at the set limit and counts as a failure ({v})")
    m = load({"SMITH_CMD_TIMEOUT": "20", "SMITH_VERIFY_TIMEOUT": "20"})
    out = m.t_run_command(work, "sleep 2; echo done")
    check(out.startswith("exit code: 0") and "done" in out,
          "a 2 s command finishes under a 20 s limit (the limit was raised, not ignored)")
    v = m.run_verify(work, "sleep 2; true")
    check(v["rc"] == 0 and v["timed_out"] is False, f"a 2 s verify passes under a 20 s limit ({v})")

print()
print("ALL PASS" if all_pass else "SOME FAILED")
sys.exit(0 if all_pass else 1)
