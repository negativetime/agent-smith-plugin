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


def busy_row(y):
    """Every row differs from the last (B flips 0/255) and carries its number in R and G."""
    return (y % 256, y // 256, 0 if y % 2 else 255)


BLANK = (200, 200, 200)
BLANK_ID = 200 + 256 * 200


def lines_row(y):
    """'Text lines': 14 busy rows, then a 10-row blank band, repeating."""
    return busy_row(y) if y % 24 < 14 else BLANK


def write_png(path, w, h, row=busy_row):
    """RGB; every pixel of row y = row(y)."""
    raw = b"".join(b"\x00" + bytes(row(y)) * w for y in range(h))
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

def row_id(row):
    return row[0] + 256 * row[1]


with tempfile.TemporaryDirectory() as tmp:
    # 1. busy on every row (a photo-like page): no blank band, fixed cuts that overlap
    tall = os.path.join(tmp, "tall.png")
    W, H = 200, 1300                          # ratio 6.5: tall
    write_png(tall, W, H)
    (b64, tok, note), err = tiles([tall])
    plan, fixed = g._cut_plan(W, H, None)
    th = round(W * g.TILE_ASPECT)
    check(fixed and len(b64) == len(plan) >= 3, f"busy page {W}x{H} -> {len(plan)} fixed parts", (len(b64), plan))
    got = [read_rows(base64.b64decode(x)) for x in b64]
    check(all(w == W for w, _ in got), "every part keeps the full width")
    exact = all(rows == list(range(y, y + ph)) for (_, rows), (y, ph) in zip(got, plan))
    check(exact, "every part holds exactly the source rows of its offset (row by row)",
          [(y, rows[0], rows[-1]) for (_, rows), (y, _) in zip(got, plan)])
    covered = set()
    for (_, rows) in got:
        covered |= set(rows)
    check(covered >= set(range(1, H - 1)), "the parts cover every row except the first and last",
          sorted(set(range(H)) - covered)[:5])
    overlaps = [plan[k][0] + plan[k][1] - plan[k + 1][0] for k in range(len(plan) - 1)]
    check(all(o >= round(th * g.TILE_OVERLAP) for o in overlaps), "fixed cuts overlap their neighbour", overlaps)
    check("one tall page" in note and "overlap" in note, "the note says the parts overlap")
    check(tok == sum(W * ph for _, ph in plan) // 784, "token estimate counts every part", tok)

    # 2. text lines and blank bands: every cut in a blank band, no line split, no overlap
    lined = os.path.join(tmp, "lined.png")
    write_png(lined, W, H, lines_row)
    (b64, tok, note), err = tiles([lined])
    got = [read_rows(base64.b64decode(x))[1] for x in b64]
    tops = []
    for rows in got:                           # where does each part start? (its first busy row tells)
        k = next(i for i, r in enumerate(rows) if r != BLANK_ID)
        tops.append(rows[k] - k)
    exact2 = all(rows == [row_id(lines_row(y)) for y in range(t, t + len(rows))] for rows, t in zip(got, tops))
    check(len(b64) >= 3 and exact2, f"lined page -> {len(b64)} parts, each exactly the source rows",
          [(t, len(r)) for t, r in zip(tops, got)])
    cuts = tops[1:]
    check(all(lines_row(c - 2) == lines_row(c - 1) == lines_row(c) == lines_row(c + 1) == BLANK for c in cuts),
          "every cut lies inside a blank band", cuts)
    check(all(t + len(r) == n for t, r, n in zip(tops, got, cuts)), "parts meet at the cut: no overlap, no gap")
    check(all(len(r) <= th for r in got), "no part is taller than a page")
    bands = [[y for y in range(b, b + 14) if 1 <= y < H - 1] for b in range(0, H, 24)]
    split = [b[0] for b in bands if b and not any(set(b) <= set(range(t, t + len(r))) for t, r in zip(tops, got))]
    check(not split, "no text line is split across two parts", split)
    check("along blank rows" in note and "overlap" not in note, "the note says the cuts follow blank rows")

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
    check(len(b64) == 1 + len(plan) and base64.b64decode(b64[0]) == open(page, "rb").read(),
          "several files keep their order")

    # too tall: more than TILE_MAX parts -> whole, with a warning
    huge = os.path.join(tmp, "huge.png")
    write_png(huge, 20, 20 * 40)
    hplan, _ = g._cut_plan(20, 800, None)
    (b64, _, note), err = tiles([huge])
    check(len(hplan) > g.TILE_MAX and len(b64) == 1 and "crop it by hand" in err,
          f"over {g.TILE_MAX} parts: sent whole with a warning", (len(hplan), len(b64)))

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
    eplan, _ = g._cut_plan(TW, TH, None)
    body = first_request(["--backend", "ollama", "--tag", "smoke", "--file", tall, "read the page"])
    msg = (body.get("messages") or [{}])[-1]
    check(len(msg.get("images") or []) == len(eplan), f"main path sends all {len(eplan)} parts",
          len(msg.get("images") or []))
    check(msg.get("content", "").startswith("Note: tall.png is one tall page") and "read the page" in msg.get("content", ""),
          "main path puts the note in front of the prompt", msg.get("content", "")[:80])
    want = sum(TW * ph for _, ph in eplan) // 784
    check((body.get("options") or {}).get("num_ctx", 0) >= want + 4096,
          "main path sizes num_ctx for the image tokens", (body.get("options"), want))
    body = first_request(["--backend", "ollama", "--tag", "smoke", "--no-tile", "--file", tall, "x"])
    check(len(((body.get("messages") or [{}])[-1]).get("images") or []) == 1, "--no-tile sends the tall image whole")
    man = os.path.join(tmp, "m.txt")
    open(man, "w").write(tall + "\n")
    body = first_request(["--backend", "ollama", "--tag", "smoke", "--batch", man, "--out-dir",
                          os.path.join(tmp, "o"), "read it"])
    msg = (body.get("messages") or [{}])[-1]
    check(len(msg.get("images") or []) == len(eplan) and msg.get("content", "").startswith("Note:")
          and (body.get("options") or {}).get("num_ctx", 0) >= want + 4096,
          "--batch sends the parts, the note and a big enough window")

# the plan itself: first part never at 0, last never reaching the bottom (sips quirks)
for w, h in ((1275, 5625), (200, 1300), (100, 250), (640, 4000)):
    for ch, what in ((None, "fixed"), ([0] * h, "all blank")):
        pl, fx = g._cut_plan(w, h, ch)
        check(pl and pl[0][0] == 1 and pl[-1][0] + pl[-1][1] == h - 1 and all(ph > 0 for _, ph in pl),
              f"plan {w}x{h} ({what}): starts at row 1, ends one row above the bottom", pl)
pl, fx = g._cut_plan(200, 1300, [0] * 1300)
check(not fx and all(ph == round(200 * g.TILE_ASPECT) for _, ph in pl[:-1]),
      "an all-blank page is cut at full page height, no overlap", pl)
pl, fx = g._cut_plan(200, 1300, [99] * 1300)
check(fx, "a page with no blank row falls back to fixed cuts", pl)
check(g._cut_plan(300, 500, None) == ([], False), "not tall: no plan")

print(f"\n{'ALL PASS' if not FAIL else str(len(FAIL)) + ' FAILED'}")
sys.exit(1 if FAIL else 0)
