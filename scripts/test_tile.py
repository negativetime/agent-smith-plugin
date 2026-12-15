#!/usr/bin/env python3
"""Probes for gemini.local_images, the tall-image tiling for local vision (2026-12-14).
Pure stdlib plus macOS `sips`: synthetic PNGs whose every row carries its own row number, so
each part sent to the model can be checked row by row against the source. No model calls.

    python3 -B scripts/test_tile.py

Why row by row: sips has two silent quirks (an offset of 0,0 crops the MIDDLE, a crop reaching
the bottom edge returns the whole image), and the first of them was only caught by comparing a
part's pixels with the source, not by its size.
"""
import base64
import contextlib
import importlib.util
import io
import os
import shutil
import struct
import sys
import tempfile
import zlib

_HERE = os.path.dirname(os.path.abspath(__file__))
FAIL = []


def check(ok, label, detail=""):
    print(("PASS " if ok else "FAIL ") + label + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        FAIL.append(label)


spec = importlib.util.spec_from_file_location("gemini", os.path.join(_HERE, "gemini.py"))
g = importlib.util.module_from_spec(spec)
spec.loader.exec_module(g)


def write_png(path, w, h):
    """RGB; every pixel of row y = (y % 256, y // 256, 0): the row number is in R and G."""
    raw = b"".join(b"\x00" + bytes((y % 256, y // 256, 0)) * w for y in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    open(path, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def read_rows(data):
    """Row numbers (from R, G of column 0) of an 8-bit PNG: gray, RGB or RGBA, any filter."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w = 8, b"", None
    while pos < len(data):
        n = struct.unpack(">I", data[pos:pos + 4])[0]
        t, d = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        if t == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", d[:10])
            assert depth == 8 and ctype in (2, 6), (depth, ctype)
            bpp = 3 if ctype == 2 else 4
        elif t == b"IDAT":
            idat += d
        pos += 12 + n
    raw, stride, prev, rows, i = zlib.decompress(idat), w * bpp, None, [], 0
    for _ in range(h):
        f, line = raw[i], bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x] if prev else 0
            c = prev[x - bpp] if prev and x >= bpp else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(line[0] + 256 * line[1])
        prev = line
    return w, rows


def tiles(paths, **kw):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        out = g.local_images(paths, **kw)
    return out, err.getvalue()


if not shutil.which("sips"):
    print("SKIP: no sips (macOS only)")
    sys.exit(0)

with tempfile.TemporaryDirectory() as tmp:
    tall = os.path.join(tmp, "tall.png")
    W, H = 200, 1300                          # ratio 6.5: tall
    write_png(tall, W, H)
    (b64, tok, note), err = tiles([tall])
    th, starts = g._tile_plan(W, H)
    check(len(b64) == len(starts) >= 3, f"tall {W}x{H} -> {len(starts)} parts", (len(b64), starts))
    got = [read_rows(base64.b64decode(x)) for x in b64]
    check(all(w == W for w, _ in got), "every part keeps the full width")
    exact = all(rows == list(range(y, y + th)) for (_, rows), y in zip(got, starts))
    check(exact, "every part holds exactly the source rows of its offset (row by row)",
          [(y, rows[0], rows[-1]) for (_, rows), y in zip(got, starts)])
    covered = set()
    for (_, rows) in got:
        covered |= set(rows)
    check(covered >= set(range(1, H - 1)), "the parts cover every row except the first and last",
          sorted(set(range(H)) - covered)[:5])
    overlaps = [starts[k] + th - starts[k + 1] for k in range(len(starts) - 1)]
    check(all(o >= round(th * g.TILE_OVERLAP) for o in overlaps), "neighbouring parts overlap", overlaps)
    check("one tall page" in note and f"{len(starts)} overlapping parts" in note, "the note names the parts")
    check(tok == len(starts) * W * th // 784, "token estimate counts every part", tok)

    # not tall: sent whole, unchanged, no note
    page = os.path.join(tmp, "page.png")
    write_png(page, 300, 420)
    (b64, tok, note), _ = tiles([page])
    check(len(b64) == 1 and base64.b64decode(b64[0]) == open(page, "rb").read() and note == "",
          "page-sized image: sent whole, byte for byte, no note")
    wide = os.path.join(tmp, "wide.png")
    write_png(wide, 500, 120)
    (b64, _, note), _ = tiles([wide])
    check(len(b64) == 1 and note == "", "wide image: sent whole")

    # --no-tile: tall image whole
    (b64, tok, note), _ = tiles([tall], tile=False)
    check(len(b64) == 1 and base64.b64decode(b64[0]) == open(tall, "rb").read() and note == "",
          "tile=False: tall image sent whole")

    # two files, order kept: page first, then the tall one's parts
    (b64, _, note), _ = tiles([page, tall])
    check(len(b64) == 1 + len(starts) and base64.b64decode(b64[0]) == open(page, "rb").read(),
          "several files keep their order")

    # too tall: more than TILE_MAX parts -> whole, with a warning
    huge = os.path.join(tmp, "huge.png")
    write_png(huge, 20, 20 * 40)
    hth, hstarts = g._tile_plan(20, 800)
    (b64, _, note), err = tiles([huge])
    check(len(hstarts) > g.TILE_MAX and len(b64) == 1 and "crop it by hand" in err,
          f"over {g.TILE_MAX} parts: sent whole with a warning", (len(hstarts), len(b64)))

    # sips missing: whole, said so
    old = os.environ["PATH"]
    os.environ["PATH"] = tmp
    try:
        (b64, tok, note), err = tiles([tall])
    finally:
        os.environ["PATH"] = old
    check(len(b64) == 1 and "could not read the size" in err and tok == g.IMG_TOKENS_UNKNOWN,
          "no sips: sent whole, logged, default token estimate")

# end to end through gemini.main: the request carries every part, the note, and a window
# sized for the images (urlopen replaced by a recorder; stdin swapped so nothing waits on it)
class Stop(Exception):
    pass


def first_request(argv):
    seen = []

    def rec(req, *a, **k):
        import json
        seen.append(json.loads(req.data.decode()))
        raise Stop()
    g.urllib.request.urlopen = rec
    old = (sys.argv, sys.stdin, dict(os.environ))
    sys.argv, sys.stdin = ["gemini.py", *argv], io.StringIO("")
    os.environ.update({"SMITH_NO_ARCHIVE": "1", "SMITH_LEDGER": os.path.join(tempfile.gettempdir(), "tile-ledger.jsonl")})
    os.environ.pop("OLLAMA_MODEL", None)
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            g.main()
    except (Stop, SystemExit, Exception):
        pass
    finally:
        sys.argv, sys.stdin = old[0], old[1]
        os.environ.clear()
        os.environ.update(old[2])
    return seen[0] if seen else {}


with tempfile.TemporaryDirectory() as tmp:
    tall = os.path.join(tmp, "tall.png")
    TW, TH = 1000, 6000                     # big enough that the image tokens pass the 8192 floor
    write_png(tall, TW, TH)
    th, starts = g._tile_plan(TW, TH)
    body = first_request(["--backend", "ollama", "--tag", "smoke", "--file", tall, "read the page"])
    msg = (body.get("messages") or [{}])[-1]
    check(len(msg.get("images") or []) == len(starts), f"main path sends all {len(starts)} parts",
          len(msg.get("images") or []))
    check(msg.get("content", "").startswith("Note: tall.png is one tall page") and "read the page" in msg.get("content", ""),
          "main path puts the note in front of the prompt", msg.get("content", "")[:80])
    want = len(starts) * TW * th // 784
    check((body.get("options") or {}).get("num_ctx", 0) >= want + 4096,
          "main path sizes num_ctx for the image tokens", (body.get("options"), want))
    body = first_request(["--backend", "ollama", "--tag", "smoke", "--no-tile", "--file", tall, "x"])
    check(len(((body.get("messages") or [{}])[-1]).get("images") or []) == 1, "--no-tile sends the tall image whole")
    man = os.path.join(tmp, "m.txt")
    open(man, "w").write(tall + "\n")
    body = first_request(["--backend", "ollama", "--tag", "smoke", "--batch", man, "--out-dir",
                          os.path.join(tmp, "o"), "read it"])
    msg = (body.get("messages") or [{}])[-1]
    check(len(msg.get("images") or []) == len(starts) and msg.get("content", "").startswith("Note:")
          and (body.get("options") or {}).get("num_ctx", 0) >= want + 4096,
          "--batch sends the parts, the note and a big enough window")

# the plan itself: first part never at 0, last never reaching the bottom (sips quirks)
for w, h in ((1275, 5625), (200, 1300), (100, 250), (640, 4000)):
    th, st = g._tile_plan(w, h)
    check(st and st[0] == 1 and st[-1] + th == h - 1 and st == sorted(set(st)),
          f"plan {w}x{h}: starts at row 1, ends one row above the bottom", (th, st))

print(f"\n{'ALL PASS' if not FAIL else str(len(FAIL)) + ' FAILED'}")
sys.exit(1 if FAIL else 0)
