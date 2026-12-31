#!/usr/bin/env python3
"""Lifecycle probes for smith_agent.py --repo on a repo with git submodules (2026-12-30, for
Cratekeeper Player: JUCE and five more, two of them nested).

No model and no network: the backend is a scripted queue of tool calls, the submodules are local
repos in a temp folder, and the REAL preflight, checkout, settlement and teardown run.
    python3 -B scripts/test_submodules.py
SMITH_AGENT points at another copy (mutant checks).
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SMITH = os.environ.get("SMITH_AGENT") or os.path.join(HERE, "smith_agent.py")
spec = importlib.util.spec_from_file_location("smith_agent", SMITH)
sm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sm)

FAILS = []
TMP = os.path.realpath(tempfile.mkdtemp(prefix="smith-sub-"))
ENV = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
           GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_COUNT="1",
           GIT_CONFIG_KEY_0="protocol.file.allow", GIT_CONFIG_VALUE_0="always")


def check(ok, what, detail=""):
    print(("PASS  " if ok else "FAIL  ") + what + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        FAILS.append(what)


def sh(cwd, *args):
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=ENV)
    assert p.returncode == 0, f"{args}: {p.stderr}"
    return p.stdout.strip()


def put(root, rel, text):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)


def new_repo(name, files):
    d = os.path.join(TMP, name)
    os.makedirs(d)
    sh(d, "git", "init", "-q", "-b", "main")
    for rel, text in files.items():
        put(d, rel, text)
    sh(d, "git", "add", "-A")
    sh(d, "git", "commit", "-qm", "base")
    return d


# deep <- lib <- app, the Player's shape. app records lib's FIRST commit; its checkout sits on a
# later one, so a run that took whatever is checked out would build with the wrong library.
DEEP = new_repo("deep-src", {"deep.h": "#define DEEP 1\n"})
LIB = new_repo("lib-src", {"lib.h": "#define LIB 1\n", ".gitignore": "out/\n"})
sh(LIB, "git", "submodule", "add", "-q", DEEP, "vendor/deep")
sh(LIB, "git", "commit", "-qm", "deep")
_n = 0


def make_app():
    global _n
    _n += 1
    d = new_repo(f"app{_n}", {"src/a.h": "VALUE 1\n", ".gitignore": "third_party/\n"})
    sh(d, "git", "submodule", "add", "-q", "--name", "the/lib", LIB, "modules/lib")
    sh(d, "git", "submodule", "update", "-q", "--init", "--recursive")
    sh(d, "git", "commit", "-qm", "with lib")
    put(d, "third_party/bridge.dylib", "bridge")
    lib = os.path.join(d, "modules/lib")
    put(lib, "lib.h", "#define LIB 2\n")
    sh(lib, "git", "commit", "-qam", "newer, not recorded by app")
    return d


def run(calls, repo, extra=("--write-scope", "src/**"), contract=None):
    """Drive main() with scripted tool calls. Returns (summary, what the model was sent, wt root)."""
    queue, sent = list(calls), []

    def fake_chat(model, messages, num_ctx, tools=True):
        sent[:] = [dict(m) for m in messages]
        name, args = queue.pop(0)
        return {"message": {"role": "assistant", "content": "",
                            "tool_calls": [{"function": {"name": name, "arguments": args}}]}}

    root = tempfile.mkdtemp(prefix="wt-", dir=TMP)
    task = os.path.join(root, "task.md")
    with open(task, "w") as fh:
        fh.write(contract or "do the thing")
    os.environ.update(SMITH_WORKTREES=os.path.join(root, "w"),
                      SMITH_LEDGER=os.path.join(root, "usage.jsonl"))
    argv = ["smith_agent", "--model", "fake", "--repo", repo, "--max-turns", "12",
            "--contract" if contract else "--prompt-file", task, *extra]
    old, sm.chat, sys.argv = (sm.chat, sys.argv), fake_chat, argv
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.suppress(SystemExit):
            sm.main()
    finally:
        sm.chat, sys.argv = old
    made = os.path.join(root, "w")
    return (json.loads(buf.getvalue().strip().splitlines()[-1]), sent,
            [d for d in (os.listdir(made) if os.path.isdir(made) else [])
             if os.path.isdir(os.path.join(made, d))])


EDIT = ("write_file", {"path": "src/a.h", "content": "VALUE 2\n"})
DONE = ("finish", {"summary": "done"})


def cmd(c):
    return ("run_command", {"command": c})


def tool_text(sent):
    return "\n".join(str(m.get("content")) for m in sent if m.get("role") == "tool")


def why(summary):
    return [(v["path"], v["why"]) for v in summary.get("violations") or []]


# ---- a clean run: right commits, nested included, nothing left behind, source untouched
app = make_app()


def source_state(d):
    return [sh(d, "git", "status", "--porcelain"), sh(d, "git", "config", "--local", "--list"),
            sh(d, "git", "worktree", "list"), sh(d, "git", "submodule", "status", "--recursive"),
            sh(os.path.join(d, "modules/lib"), "git", "config", "--local", "--list")]


before = source_state(app)
s, sent, left = run([cmd("cat modules/lib/lib.h modules/lib/vendor/deep/deep.h; "
                         "git -C modules/lib remote; echo end"), EDIT, DONE], app)
seen = tool_text(sent)
check(s["settled"] and s["files"] == ["M\tsrc/a.h"], "a run on a repo with submodules settles", str(s))
check("LIB 1" in seen and "LIB 2" not in seen, "the submodule is at the RECORDED commit", seen)
check("DEEP 1" in seen, "the nested submodule is there too", seen)
check("origin" not in seen, "no remote leads back to the source's git dir", seen)
check(sh(app, "git", "apply", "--check", s["patch"]) == "", "the patch applies to the source")
check(left == [], "the worktree is removed", str(left))
check(source_state(app) == before, "the source repo, its config and its submodules are unchanged",
      str(source_state(app)))
first = next(m for m in sent if m["role"] == "user")["content"]
check("modules/lib, modules/lib/vendor/deep" in first and "Never change" in first,
      "the model is told which folders are submodules")

# ---- a change inside a submodule can never settle: the patch could not carry it
for name, command, path, reason in (
        ("an edit", "echo x >> modules/lib/lib.h", "modules/lib/lib.h", "cannot carry"),
        ("an edit in the nested one", "echo x >> modules/lib/vendor/deep/deep.h",
         "modules/lib/vendor/deep/deep.h", "cannot carry"),
        ("a new file", "touch modules/lib/new.h", "modules/lib/new.h", "cannot carry"),
        ("an edit, committed there", "cd modules/lib && echo x >> lib.h && git -c user.name=m "
         "-c user.email=m@m commit -qam x", "modules/lib", "another commit"),
        ("an edit after deleting its .git", "rm -rf modules/lib/.git && echo x >> modules/lib/lib.h",
         "modules/lib", "gone")):
    s, _, left = run([cmd(command), EDIT, DONE], app)
    check(not s["settled"] and s["stop"] == "scope_violation"
          and any(p == path and reason in w for p, w in why(s)), f"{name} in a submodule fails the run",
          str((s["stop"], why(s))))
    check(left != [] and s["patch"] is None, f"...no patch, worktree kept ({name})")
s, _, _ = run([cmd("mkdir -p modules/lib/__pycache__ modules/lib/out && touch "
                   "modules/lib/__pycache__/x.pyc modules/lib/out/o.o"), EDIT, DONE], app)
check(s["settled"] and s.get("artifacts") == ["modules/lib/__pycache__/x.pyc"],
      "what a build leaves in a submodule is reported, not a violation", str(s))
s, sent, _ = run([("write_file", {"path": "modules/lib/lib.h", "content": "x"}), EDIT, DONE], app,
                 ("--write-scope", "**/*.h"))
check("is a git submodule" in tool_text(sent) and s["settled"] and s["files"] == ["M\tsrc/a.h"],
      "write_file into a submodule is refused even when the scope's glob matches", str(s))

# ---- listing
s, sent, _ = run([("list_files", {"path": "."}), ("list_files", {"path": "modules/lib"}), EDIT, DONE], app)
root_list, lib_list = [m["content"] for m in sent if m["role"] == "tool"][:2]
check("modules/lib/  (submodule" in root_list and "lib.h" not in root_list,
      "list_files names a submodule and does not pour it out", root_list)
check("modules/lib/lib.h" in lib_list and "vendor/deep/  (submodule" in lib_list,
      "...and lists it when asked for by path", lib_list)

# ---- refused before a worktree exists
for scope in ("modules/lib/**", "modules/lib"):
    s, _, left = run([], app, ("--write-scope", scope))
    check(s["stop"] == "preflight" and "inside the submodule" in s["error"] and left == [],
          f"a write scope of {scope} is refused at launch", str(s))
s, _, _ = run([EDIT, DONE], app, ("--write-scope", "src/**", "--write-scope", "modules/library.txt"))
check(s["settled"], "a scope that only starts like a submodule's name is fine", str(s))
bare = os.path.join(TMP, "never-initialised")
sh(TMP, "git", "clone", "-q", app, bare)
s, _, left = run([], bare)
check(s["stop"] == "preflight" and "submodule update --init --recursive" in s["error"] and left == [],
      "a submodule that is not on this disk refuses the run and says how to get it", str(s))
check(len(sh(bare, "git", "worktree", "list").splitlines()) == 1,
      "...and leaves no worktree behind")

# ---- odd states of the source
linked = os.path.join(TMP, "linked")
sh(app, "git", "worktree", "add", "-q", "--detach", linked, "HEAD")
s, sent, _ = run([cmd("cat modules/lib/lib.h modules/lib/vendor/deep/deep.h"), EDIT, DONE], linked)
check(s["settled"] and "LIB 1" in tool_text(sent) and "DEEP 1" in tool_text(sent),
      "a linked worktree whose submodules were never checked out uses the main checkout's", str(s))
gone = make_app()
shutil.rmtree(os.path.join(gone, "modules"))
s, sent, _ = run([cmd("cat modules/lib/lib.h modules/lib/vendor/deep/deep.h"), EDIT, DONE], gone)
check(s["settled"] and "DEEP 1" in tool_text(sent),
      "the source's submodule folders deleted by hand: still built from its git dir", str(s))
behind = make_app()
put(LIB, "lib.h", "#define LIB 3\n")
sh(LIB, "git", "commit", "-qam", "newer than any copy the app has")
sh(behind, "git", "update-index", "--cacheinfo", f"160000,{sh(LIB, 'git', 'rev-parse', 'HEAD')},modules/lib")
sh(behind, "git", "commit", "-qm", "records a commit nobody fetched")
s, _, left = run([], behind)
check(s["stop"] == "preflight" and "submodule update --init --recursive" in s["error"] and left == [],
      "a submodule that is here but lacks the recorded commit is refused at launch", str(s))
plain = new_repo("plain", {"src/a.h": "VALUE 1\n"})
s, sent, _ = run([EDIT, DONE], plain)
check(s["settled"] and "ubmodule" not in next(m for m in sent if m["role"] == "user")["content"],
      "a repo with no submodules is told nothing about them", str(s))
stray = new_repo("stray", {"src/a.h": "VALUE 1\n"})
sh(stray, "git", "clone", "-q", DEEP, "inner")
sh(stray, "git", "-c", "advice.addEmbeddedRepo=false", "add", "inner")
sh(stray, "git", "commit", "-qm", "a repo added by mistake")
s, _, _ = run([EDIT, DONE], stray)
check(s["settled"], "a gitlink that .gitmodules does not name does not stop a run", str(s))

# ---- a contract can carry the gitignored files a build needs
FRONT = '---\\nmodel: fake\\nwrite_scope: ["src/**"]\\ncarry_ignored: %s\\nverify: test -f third_party/bridge.dylib\\n---\\ndo it'
for value in ('["third_party"]', "third_party"):
    s, _, _ = run([EDIT, DONE], app, (), contract=FRONT.replace("\\n", "\n") % value)
    check(s["settled"] and s.get("verified") is True and "teardown_warning" not in s,
          f"contract carry_ignored: {value} copies the folder in", str(s))
check(os.path.exists(os.path.join(app, "third_party/bridge.dylib")), "...and the source keeps its own")

shutil.rmtree(TMP, ignore_errors=True)
print("\nALL PASS" if not FAILS else f"\n{len(FAILS)} FAILED")
sys.exit(1 if FAILS else 0)
