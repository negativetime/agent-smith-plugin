#!/usr/bin/env python3
"""Probes for the local vision lane (2026-12-14: qwen3-vl:4b back as VISION_LOCAL). Pure
stdlib, no model calls: gemini.main() runs in-process with urlopen replaced by a recorder that
stops at the first request and notes where it was going and which model it asked for.

    python3 -B scripts/test_vision_local.py

Pins: vision-prescreen stays on the Gemini default (its local route was taken back off by the
12-14 recheck: 92%/9 invented); if an images_only local entry is added again, it goes local only
when EVERY --file is an image (checked by patching one in); an image on a bare --backend ollama
picks VISION_LOCAL while a text call keeps QWEN4_LOCAL; OLLAMA_MODEL and --model still win;
--batch with images picks VISION_LOCAL, a text batch still needs --model.
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
FAIL = []


def check(ok, label, detail=""):
    print(("PASS " if ok else "FAIL ") + label + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        FAIL.append(label)


spec = importlib.util.spec_from_file_location("gemini", os.path.join(_HERE, "gemini.py"))
gemini = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gemini)
V, Q = gemini.VISION_LOCAL, gemini.QWEN4_LOCAL


class Stop(Exception):
    pass


def route(argv, env=None):
    """Run gemini.main(argv); return (host, model, n_images) of the first request, or None."""
    seen = []

    def rec(req, *a, **k):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        body = {}
        try:
            body = json.loads(req.data.decode()) if getattr(req, "data", None) else {}
        except Exception:
            pass
        imgs = sum(len(m.get("images") or []) for m in body.get("messages", []) if isinstance(m, dict))
        seen.append((url.split("/")[2], body.get("model"), imgs))
        raise Stop()

    old_env = dict(os.environ)
    os.environ.update({"GEMINI_API_KEY": "x", "SMITH_NO_ARCHIVE": "1",
                       "SMITH_LEDGER": os.path.join(TMP, "ledger.jsonl")})
    os.environ.pop("OLLAMA_MODEL", None)
    os.environ.update(env or {})
    gemini.urllib.request.urlopen = rec
    old_argv, old_stdin = sys.argv, sys.stdin
    sys.argv, sys.stdin = ["gemini.py", *argv], io.StringIO("")
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            gemini.main()
    except (Stop, SystemExit, Exception):
        pass
    finally:
        sys.argv, sys.stdin = old_argv, old_stdin
        os.environ.clear()
        os.environ.update(old_env)
    return seen[0] if seen else None


with tempfile.TemporaryDirectory() as TMP:
    png = os.path.join(TMP, "shot.png")
    png2 = os.path.join(TMP, "other.PNG")
    pdf = os.path.join(TMP, "doc.pdf")
    for p in (png, png2):
        open(p, "wb").write(b"\x89PNG\r\n\x1a\nfake")
    open(pdf, "wb").write(b"%PDF-1.4 fake")

    check("vision-prescreen" not in gemini.DEFAULT_LOCAL_FOR_TAG,
          "vision-prescreen has no local default (taken off by the 12-14 recheck)")
    r = route(["--tag", "vision-prescreen", "--file", png, "describe this"])
    check(r is not None and r[0] != "localhost:11434", "vision-prescreen + an image -> Gemini default", r)

    # the images_only mechanism, with a local entry patched in for the test
    gemini.DEFAULT_LOCAL_FOR_TAG["vision-prescreen"] = {"model": V, "images_only": True}
    try:
        r = route(["--tag", "vision-prescreen", "--file", png, "describe this"])
        check(r and r[0] == "localhost:11434" and r[1] == V and r[2] == 1,
              f"[patched] images_only route + one image -> local {V} with the image attached", r)
        r = route(["--tag", "vision-prescreen", "--file", png, "--file", png2, "compare"])
        check(r and r[1] == V and r[2] == 2, "[patched] two images (upper-case ext) -> local, both attached", r)
        for files, what in (([pdf], "a PDF"), ([png, pdf], "an image and a PDF"), ([], "no file")):
            args = ["--tag", "vision-prescreen"] + sum((["--file", f] for f in files), []) + ["read it"]
            r = route(args)
            check(r is not None and r[0] != "localhost:11434", f"[patched] {what} -> stays off Ollama (Gemini)", r)
    finally:
        del gemini.DEFAULT_LOCAL_FOR_TAG["vision-prescreen"]

    r = route(["--backend", "ollama", "--tag", "smoke", "--file", png, "what screen is this?"])
    check(r and r[1] == V, f"bare --backend ollama + image -> {V}", r)
    r = route(["--backend", "ollama", "--tag", "smoke", "hello"])
    check(r and r[1] == Q, f"bare --backend ollama, text -> {Q} (unchanged)", r)
    r = route(["--backend", "ollama", "--tag", "smoke", "--file", png, "x"], env={"OLLAMA_MODEL": "llama3.2:3b"})
    check(r and r[1] == "llama3.2:3b", "OLLAMA_MODEL still wins over the image auto-pick", r)
    r = route(["--backend", "ollama", "--model", "qwen4-smith:35b-a3b", "--tag", "smoke", "--file", png, "x"])
    check(r and r[1] == "qwen4-smith:35b-a3b", "--model still wins over the image auto-pick", r)

    # --batch: images auto-pick VISION_LOCAL; a text-only batch still refuses without --model
    man = os.path.join(TMP, "m.txt")
    open(man, "w").write(png + "\n")
    out = os.path.join(TMP, "out")
    r = route(["--backend", "ollama", "--tag", "smoke", "--batch", man, "--out-dir", out, "what is it?"])
    check(r and r[1] == V and r[2] == 1, f"--batch with an image -> {V}", r)
    txt = os.path.join(TMP, "a.txt")
    open(txt, "w").write("hello")
    open(man, "w").write(txt + "\n")
    err = io.StringIO()
    # stdin swapped too: gemini.py reads piped stdin, and a caller's stdin that never closes (a
    # background shell) hung this case for minutes on 12-14 (reproduced with `sleep 40 |`).
    old_argv, old_stdin = sys.argv, sys.stdin
    sys.argv = ["gemini.py", "--backend", "ollama", "--tag", "smoke", "--batch", man, "--out-dir", out, "x"]
    sys.stdin = io.StringIO("")
    code = None
    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
        try:
            gemini.main()
        except SystemExit as e:
            code = e.code
        finally:
            sys.argv, sys.stdin = old_argv, old_stdin
    check(code == 2 and "--model" in err.getvalue(), "text-only --batch on ollama still needs --model", (code, err.getvalue()[-160:]))

    # the helper itself
    f = gemini._local_needs_images_but_has_none
    with contextlib.redirect_stderr(io.StringIO()):
        check(f(gemini.DEFAULT_LOCAL_FOR_TAG["classify"], None) is False, "classify (no images_only) is never held back")
        check(f({"model": V, "images_only": True}, ["a.jpeg", "b.webp"]) is False, "all images -> local allowed")
        check(f({"model": V, "images_only": True}, ["a.jpeg", "b.txt"]) is True, "one non-image -> held back")

print(f"\n{'ALL PASS' if not FAIL else str(len(FAIL)) + ' FAILED'}")
sys.exit(1 if FAIL else 0)
