#!/usr/bin/env python3
"""
gemini.py — shell out to Google Gemini using the user's GEMINI_API_KEY.

Purpose: offload bulk / large-context / research work to Gemini so it doesn't
burn Claude tokens. Answer goes to STDOUT; model, token usage, and any grounding
sources go to STDERR (so captured output stays clean).

Pure stdlib — no pip installs required.

Examples:
  python3 gemini.py "Summarize the theory of relativity in 5 bullets" --model flash
  echo "long prompt text..." | python3 gemini.py --model pro
  python3 gemini.py --search "What changed in the latest macOS Tahoe release?"
  python3 gemini.py --file report.pdf "Extract every dollar figure as a markdown table"
  python3 gemini.py --file a.csv --file b.csv --json "Merge these and list duplicate rows"
  python3 gemini.py --list-models
"""
import argparse
import ast
import base64
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

BASE = "https://generativelanguage.googleapis.com"
INLINE_LIMIT = 15 * 1024 * 1024  # files larger than this go through the Files API
SEARCH_MIN_TOKENS = 32000  # floor for z.ai grounded search; see call_openai_compat
# 2026-09-12 — raised 8000 -> 32000: three --tag research runs (the z.ai default route)
# returned EMPTY content at 8000, each spending 28-35k chars in reasoning_content with
# finish_reason=length. Same failure class as the 09-05 paid-tag floors; a ceiling costs nothing.

# Friendly aliases. Pass any real model name through unchanged.
ALIASES = {
    "flash": "gemini-flash-latest",
    "pro": "gemini-pro-latest",
    "flash-lite": "gemini-flash-lite-latest",
}

# Tag-based default overrides for the gemini (cloud API) backend: when --model is
# omitted, the tag can pick a better default than the hardcoded "flash" fallback.
# Source of truth: usage ledger verdicts (see ROUTE_WARNINGS below and
# references/measured-results.md). Only add an entry once a tag has a measured,
# lopsided good/bad split against the plain "flash" default — this is a routing
# fix, not a place to guess.
#   research: flash scored 0 good / 1 bad (MISROUTED); pro scored 9 good / 1 bad.
DEFAULT_MODEL_BY_TAG = {
    "research": "pro",
}

# Cost-driven default: tags with a MEASURED-good local (free/unlimited) model default to
# --backend ollama instead of the paid cloud API, when the caller left BOTH --backend and
# --model unset (an explicit --backend or --model always wins — this only resolves the
# "just a tag + prompt" case). --search forces cloud regardless (web grounding has no local
# equivalent), so it's never in this table. Source: usage ledger verdicts (usage_report.py)
# + SKILL.md gym-trust notes as of 2026-07-27. Add a tag here only once it has a real
# good/bad split backing it — this is a routing fix, not a place to guess.
#: The local model since 2026-12-13: Qwen4-35B-A3B on Ollama (0.40.21+), tag built from
#: agent-smith/ollama/Modelfile.qwen4-smith (FROM qwen4:35b-a3b, num_ctx 65536, Unsloth's
#: thinking sampling). agent-gym: L3 6/6 + 18/18, code-gen 15/15, struct/extract/grounding/
#: docs/doc-format pass; TRANSLATE 10/20 (placeholders 0/4) and REVIEW 0/4 are weak on this
#: Ollama build (two runs 12-13; the 1/15 once quoted here was the Unsloth build's, via llama
#: serve, a different quant). ROUTE_WARNINGS below.
#: ~35 GB on disk; Ollama unloads it after its keep-alive, so it costs memory only while used.
QWEN4_LOCAL = "qwen4-smith:35b-a3b"
#: Local vision since 2026-12-14 (Josh's yes): qwen3-vl:4b from Ollama's own library, re-pulled
#: 12-14 (id a1b29c246319; model blob sha256 02fb4392..., projector ee8b93fa..., both clean on
#: gguf-radar and ggufcheck, no trailing bytes). agent-gym vision suite, THIS pull (12-14,
#: x3): 92% field recall, 9 invented, all on the 1275x5625 tall page (70%: the same three
#: small-text misreads every run); the three page-sized images 60/60 with 0 invented. August's
#: pull scored 98%/3 with the tall page at 100%: the drop is the new pull or today's Ollama, not
#: the harness or the page. Qwen4 scored 91%/12 (tall 87%). With TALL IMAGES TILED (below;
#: 12-15, x3, vision/results/vision-20261215-003548.json): 100% recall, 0 invented, the tall
#: page 100%. On agent-gym's tall web page (web_tall, 12-15): whole 3/8, fixed cuts 6/8 (the two
#: sliced lines), blank-row cuts 7/8 ('1Z' -> '12' in a 23-character tracking code; long codes
#: are this model's known weak spot, see MODEL_PROFILES). Images go here (vision-prescreen and
#: explicit local calls); text stays on QWEN4_LOCAL.
VISION_LOCAL = "qwen3-vl:4b"

#: Tall images are cut into overlapping page-sized parts before a LOCAL vision call (Josh 12-14:
#: "try tiling tall captures for local vision"). Why: the re-pulled qwen3-vl:4b read the vision
#: suite's 1275x5625 page at 70% with three small-text misreads every run, while page-sized
#: images were 60/60; tiled, the same suite read 100% with 0 invented (12-15). Cropping uses
#: macOS `sips` (pixel-identical to a Pillow crop, checked 12-14); without it the image is sent
#: whole and a line says so. --no-tile turns it off.
TILE_RATIO = 2.0      # cut when height > TILE_RATIO x width
TILE_ASPECT = 1.4     # each part is width x round(width * 1.4): about a page
TILE_OVERLAP = 0.12   # share of a part repeated at the top of the next, so no line is cut in two
TILE_MAX = 16         # more parts than this: sent whole, with a warning to crop by hand
TILE_SEARCH = 0.25    # look this far back (share of a part) from a part's full height for a blank row
QUIET_T = 6           # a row "changes" when some strip pixel moves more than this (sum of R+G+B)
IMG_TOKENS_UNKNOWN = 3000   # per image whose size could not be read


def _image_size(path):
    """(width, height) from macOS sips, or None (no sips, unreadable file)."""
    try:
        out = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
                             capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    w = re.search(r"pixelWidth:\s*(\d+)", out)
    h = re.search(r"pixelHeight:\s*(\d+)", out)
    return (int(w.group(1)), int(h.group(1))) if w and h else None


def _row_changes(path, h, tmp):
    """How much each row differs from the row above, from a 64-px-wide strip of the image made
    by sips (BMP, which is plain to read): ch[y] = the largest change of any strip pixel between
    rows y-1 and y, R+G+B summed. A text line changes rows; the blank band between two lines does
    not. None when the strip cannot be made or read (the caller then cuts at fixed heights)."""
    out = os.path.join(tmp, "strip.bmp")
    try:
        r = subprocess.run(["sips", "-s", "format", "bmp", "-z", str(h), "64", path, "--out", out],
                           capture_output=True, timeout=60)
        d = open(out, "rb").read() if r.returncode == 0 and os.path.exists(out) else b""
    except (OSError, subprocess.SubprocessError):
        return None
    if len(d) < 54 or d[:2] != b"BM":
        return None
    import struct
    off = struct.unpack("<I", d[10:14])[0]
    w, hh = struct.unpack("<ii", d[18:26])
    bpp, comp = struct.unpack("<HI", d[28:34])
    if w != 64 or abs(hh) != h or bpp not in (24, 32) or comp not in (0, 3):
        return None
    stride, step = ((bpp * w + 31) // 32) * 4, bpp // 8
    if len(d) < off + stride * h:
        return None
    rows = []
    for y in range(h):
        ry = y if hh < 0 else h - 1 - y          # negative height = top-down
        b = d[off + ry * stride: off + ry * stride + w * step]
        rows.append([b[i] + b[i + 1] + b[i + 2] for i in range(0, w * step, step)])
    return [0] + [max(abs(a - c) for a, c in zip(rows[y], rows[y - 1])) for y in range(1, h)]


def _cut_plan(w, h, ch):
    """[(top, height)] of the parts for a w x h image ([] when it is not tall), and whether any
    cut fell back to a fixed height. Each part is at most round(w * TILE_ASPECT) high and ends in
    a BLANK band (rows y-2..y+1 unchanged in ch) found by looking back up to TILE_SEARCH of a part
    from its full height; the next part starts on that row, so no line of text is split. Why:
    on agent-gym's web_tall page (12-15) fixed cuts sliced two lines and qwen3-vl:4b misread
    exactly those two every run (Q->O, 1Z->12) although the next part showed them whole; with
    the cuts moved clear it read 8/8. Where no blank band is near (a photo, ch None), the part
    is cut at full height and the next one starts TILE_OVERLAP earlier, as before 12-15.
    sips quirks, both silent, measured 12-14 against Pillow: --cropOffset 0 0 crops the MIDDLE,
    and a crop reaching the bottom edge returns the whole image. So the first part starts at
    row 1 and the last ends one row above the bottom (two margin rows are not sent)."""
    if w <= 0 or h <= TILE_RATIO * w:
        return [], False
    th = round(w * TILE_ASPECT)
    ov = round(th * TILE_OVERLAP)
    lo_gap = th - round(th * TILE_SEARCH)

    def quiet(y):
        return ch is not None and 2 <= y < h - 1 and max(ch[y - 1], ch[y], ch[y + 1]) <= QUIET_T

    parts, top, fixed = [], 1, False
    while (h - 1) - top > th:
        cut = next((y for y in range(top + th, top + lo_gap - 1, -1) if quiet(y)), None)
        if cut is None:
            parts.append((top, th))
            top, fixed = top + th - ov, True
        else:
            parts.append((top, cut - top))
            top = cut
    parts.append((top, (h - 1) - top))
    return parts, fixed


def local_images(paths, tile=True):
    """Read image files for a LOCAL vision call. Returns (base64 list, estimated image tokens,
    prompt note). A tall image becomes its parts, top to bottom, as PNG crops; the note tells
    the model they are one page, and must go in front of the prompt. Tokens are estimated at
    one per 28x28 pixels (generous for Qwen-VL's 32x32), so the context window is sized for
    the images too, not just the text."""
    b64, tokens, notes = [], 0, []
    with tempfile.TemporaryDirectory() as tmp:
        for n, fp in enumerate(paths):
            size = _image_size(fp)
            plan, fixed = ([], False)
            if tile and size and size[1] > TILE_RATIO * size[0]:
                plan, fixed = _cut_plan(size[0], size[1], _row_changes(fp, size[1], tmp))
            if len(plan) > TILE_MAX:
                log(f"[vision] {os.path.basename(fp)} would need {len(plan)} parts (> {TILE_MAX}): "
                    f"sent whole; crop it by hand for a reliable read")
                plan = []
            parts = []
            for k, (y, ph) in enumerate(plan):
                out = os.path.join(tmp, f"{n}-{k}.png")
                try:
                    r = subprocess.run(["sips", "-s", "format", "png", "-c", str(ph), str(size[0]),
                                        "--cropOffset", str(y), "0", fp, "--out", out],
                                       capture_output=True, timeout=60)
                except (OSError, subprocess.SubprocessError):
                    r = None
                if r is None or r.returncode != 0 or _image_size(out) != (size[0], ph):
                    log(f"[vision] could not cut {os.path.basename(fp)}: sent whole")
                    parts = []
                    break
                parts.append(out)
            if parts:
                for out in parts:
                    with open(out, "rb") as fh:
                        b64.append(base64.b64encode(fh.read()).decode())
                tokens += sum(size[0] * ph for _, ph in plan) // 784
                how = ("along blank rows" if not fixed else
                       "mostly along blank rows; where none was found the parts overlap, so a line "
                       "near such a cut can appear in two parts: count it once")
                notes.append(f"{os.path.basename(fp)} is one tall page ({size[0]}x{size[1]} px) cut top "
                             f"to bottom into {len(parts)} parts {how}, sent in order. Read them as ONE "
                             f"continuous page.")
                log(f"[vision] {os.path.basename(fp)}: {size[0]}x{size[1]} cut into {len(parts)} parts "
                    f"(heights {', '.join(str(ph) for _, ph in plan)})"
                    + ("; some cuts at fixed heights, no blank row near" if fixed else ""))
                continue
            if tile and size is None:
                log(f"[vision] could not read the size of {os.path.basename(fp)} (no sips?): sent whole")
            with open(fp, "rb") as fh:
                b64.append(base64.b64encode(fh.read()).decode())
            tokens += size[0] * size[1] // 784 if size else IMG_TOKENS_UNKNOWN
    note = ("Note: " + " ".join(notes) + "\n\n") if notes else ""
    return b64, tokens, note
QWEN4_CTX = 65536          # the tag's own num_ctx (Modelfile)
QWEN4_MODELFILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "ollama", "Modelfile.qwen4-smith")

DEFAULT_LOCAL_FOR_TAG = {
    # doc-format REMOVED from this table 2026-09-22: qwen3-coder:30b was its last local
    # route and the weights are gone (Josh, unused since 2026-09-09). gpt-oss:20b is a
    # measured Route BLOCK here (0g/3b) and gemma4:26b went 2026-08-16, so there is no
    # local model left to point at. Falling through to the Gemini default is CORRECT,
    # not a regression: gemini-pro is doc-format's earned route (5-streak, LIGHT REVIEW).
    # Re-add a local entry only after one passes an agent-gym doc-format task.
    # classify: llama3.2:3b (1g/0b in the ledger, but 0.00 on agent-gym struct_classify) until
    # 2026-12-13, now Qwen4-35B-A3B on Ollama: struct_classify 10/10 and struct_invoice OK in
    # every gym run (llama serve sweep + x3, Ollama sweep). Still local and free; its ledger
    # record starts at zero, so verdict its runs.
    "classify": QWEN4_LOCAL,
    # vision-prescreen: qwen3-vl:4b again since 12-15 (Josh 12-14: local vision, then "try
    # tiling tall captures"). Untiled, the re-pull scored 92% / 9 invented (tall page 70%) and
    # came off for a day; with local_images() cutting tall pages it scored 100% / 0 invented
    # over 3 runs of the 4-page suite. images_only: a PDF or mixed call keeps Gemini's --file.
    "vision-prescreen": {"model": VISION_LOCAL, "images_only": True},
    # subagent-fanout (gpt-oss:20b) moved to DEFAULT_PAID_FOR_TAG on glm-5.3 on 11-28.
    # long-digest: Qwen4 since 2026-12-20 (Josh: "route long-digest to qwen4"). The 12-18
    # head-to-head on the 38 gold-v9-depth papers (~/Library/Caches/agent-smith-h2h/2026-12-18):
    # Qwen4 kept 27/38 drafts (173 facts) vs glm-5.3 13/38 (89), every other arm 20-22; median
    # 71 s a run vs GLM's 6 s. Those inputs were 28k-99k characters, so only that band is
    # measured: a longer input SPILLS to the GLM route in PAID_SPILL_FOR_TAG (13 of 188 GLM
    # long-digest calls since 11-20 were over 180k, 7 over 350k, the biggest 868k: past what
    # Qwen4's 65k-131k window holds). Music mode spills too, instead of exiting.
    "long-digest": {"model": QWEN4_LOCAL, "max_chars": 100_000},
    # doc-format: Qwen4 since 2026-12-20 (the 12-18 head-to-head's rule: local where Qwen4 ties
    # or beats GLM). 7 archived drafts x 2 through proof_doc.py (~/Library/Caches/agent-smith-h2h
    # /2026-12-18): Qwen4 14/14 full passes, glm-5.4 low 12/14 (one code fence around the page,
    # one invented word in a .pill label); 28-100 s a run against GLM's 20-58 s. Those prompts
    # were 5,875-18,143 characters, so a longer one spills to glm-5.4 low as before.
    "doc-format": {"model": QWEN4_LOCAL, "max_chars": 20_000},
}
# PRIVACY OVERRIDE (2026-07-28): long-digest moved to DEFAULT_PAID_FOR_TAG below for the
# general case, but content with credentials/PII/anything sensitive must still be sent here
# explicitly: `--backend ollama --model gpt-oss:20b` (131k ctx, zero swap cost, resident).
# Claude verification catches WRONG FACTS in a cloud draft; it does not catch data having
# already left the machine. That's a different axis than speed or accuracy, and the paid
# lane doesn't resolve it — reach for local by hand whenever the content warrants it.

# Paid-subscription default: tags with a MEASURED-good FLAT-RATE cloud lane — the z.ai
# GLM Coding Plan (subscribed 2026-07-28, $18/mo flat; the marginal cost of one more
# call is $0, same shape as a local model but faster on the gym's agentic tasks) —
# default HERE instead of local, when the caller left both --backend and --model unset.
# code-draft moved out of DEFAULT_LOCAL_FOR_TAG to make room; every other local-routed
# tag is untouched. Source: agent-gym 2026-07-28 full-suite sweep (27/27, all 5 agentic
# tasks incl. native tool-calling, beat the local TRUSTED baseline's wall-clock on 4/5)
# + explicit user direction ("I paid for it, I want to use it... reduce tokens for
# Claude") — that intent is itself the routing justification here, same as any other
# measured-good/bad split. Checked BEFORE DEFAULT_LOCAL_FOR_TAG so it takes priority
# for any tag listed in both.
#
# long-digest added 2026-07-28 after a head-to-head vs the local TRUSTED baseline
# (gpt-oss:20b) on the same document + same 5 questions: GLM 4/5 in 25s, gpt-oss:20b
# 5/5 in 4:49 — an 11x wall-clock gap for a one-point accuracy difference. The user's
# call: since Claude verifies every delegated output regardless of which model drafted
# it (standing rule, not new for this tag), a small accuracy gap shouldn't outweigh an
# 11x time cost — verification is the constant, so optimize the other variable. GLM's
# context window (1M, docs-verified) comfortably exceeds gpt-oss:20b's 131k, so this
# isn't a capacity tradeoff either. Ledger's own reasoning-budget finding applies:
# min_max_tokens (a 2000 floor calibrated for code-draft once left long-digest returning
# EMPTY content — reasoning ate the entire budget on a document-grounded task).
#
# 2026-09-05 — floors raised 8000 -> 32000 and the model string corrected to glm-5.3.
# Measured directly against THIS endpoint on a design-shaped prompt: glm-5.3 returned
# finish_reason=length with content="" on SIX of six attempts at max_tokens=8000, spending
# 7994-8000 of its 8000 tokens on the hidden reasoning channel, then wrote a full 19-25KB
# module on THREE of three at 32000 (13.6k-23.2k reasoning tokens first). 8000 was never a
# floor, it was a coin flip that had been landing. Raising a CEILING is free — you are
# billed for what is generated, not for what you allowed — so this is insurance, not spend.
# The model string is corrected because z.ai retired 5.2 in place on 2026-08-14 (see
# _REPORTED_MODEL below): asking for glm-5.2 has been silently running glm-5.3 and logging
# the wrong name into the ledger ever since.
#
# GEMINI IS NO LONGER THE DEFAULT FOR BULK (2026-09-05, user's call). Two facts drive it:
# the consumer Gemini Pro subscription does NOT raise the GEMINI_API_KEY quota — they are
# different products, gemini.google.com vs generativelanguage.googleapis.com — and the user
# declined the paid API tier, so the free tier's rate limits make Gemini the wrong default
# for volume. z.ai is already paid for (marginal cost $0) and on the only head-to-head
# measured it is also the better one. Gemini keeps what ONLY it can do: --search and --file.
# Deliberately NOT moved: `design` stays on flash (flash TIED pro 11.5 on the only task both
# finished, so there is no measured basis to move it) and `research` stays on Gemini because
# --search forces cloud and no other backend has web grounding.
#
# ⚠ z.ai rate-limits CONCURRENCY, not volume: ~6 requests in flight, then HTTP 429
# `code 1302, Rate limit reached for requests` instantly. Fan-outs must stay serial-ish.
# PRIVACY IS NOT COVERED BY THIS ENTRY — see the note above DEFAULT_LOCAL_FOR_TAG.
_ZAI_CODING = "https://api.z.ai/api/coding/paas/v4"
#: THE z.ai model for every route since 2026-12-20 (Josh: "it should only use GLM 5.4", then
#: "every GLM route"). Known against it when he chose: long-digest 0 good / 1 bad on 5.4 (it
#: silently completed 9 identifiers the source truncates, 11-27); translate tied 5/10 with 5.3 in
#: the gym; research, copy-draft and fan-out never graded on 5.4. 5.4 at z.ai's default effort
#: (max) ran away, so every 5.4 call without an explicit effort sends "low" (call_openai_compat).
ZAI_MODEL = "glm-5.4"
DEFAULT_PAID_FOR_TAG = {
    # 2026-11-27 -> glm-5.4 at reasoning_effort low. Same-day agent-gym head-to-head at
    # --repeat 2 (L2): CODE-GEN 10/10 for all three arms; DESIGN zai-glm-5.4-low 4/4 and
    # zai-glm-5.4 (default effort) 4/4 vs zai-glm-5.3 2/3 plus one unmeasured; median 3 s
    # (5.4 low) vs 18 s (5.4 default) vs 61 s (5.3); bloat 1.04x vs 1.50x vs 1.04x.
    # translate stays on glm-5.3: TRANSLATE tied 5/10 on every arm, with different failures.
    "code-draft":  {"model": "glm-5.4", "base_url": _ZAI_CODING, "min_max_tokens": 32000,
                    "reasoning_effort": "low"},
    # reasoning_effort "low" on long-digest and doc-format ADDED 2026-11-27. z.ai's default is
    # max, and gemini.py never sent the field, so every run thought at max: 3 of 4 runs from
    # 11-16 to 11-27 returned EMPTY with all 32000 tokens on hidden reasoning (long-digest on
    # a 115 KB manual chapter, doc-format on a 14 KB markdown spec). Replaying that
    # doc-format input the same day: low = finish stop, 17.3 KB answer, 0 reasoning tokens,
    # 34 s; high = finish length, EMPTY, 31998 reasoning tokens, 512 s. code-draft moved
    # later that day, after its own gym run (see its entry).
    # long-digest moved to DEFAULT_LOCAL_FOR_TAG (Qwen4) on 2026-12-20; its GLM config lives
    # on in PAID_SPILL_FOR_TAG, for inputs past Qwen4's measured band and for music mode.
    "translate":   {"model": ZAI_MODEL, "base_url": _ZAI_CODING, "min_max_tokens": 32000,
                    "reasoning_effort": "low"},       # glm-5.3 until 2026-12-20 (27g/4b)
    "copy-draft":  {"model": ZAI_MODEL, "base_url": _ZAI_CODING, "min_max_tokens": 32000,
                    "reasoning_effort": "low"},       # glm-5.3 until 2026-12-20 (6g/0b)
    # doc-format ADDED 2026-09-22, replacing the local route that died with qwen3-coder:30b.
    # Measured, not assumed — agent-gym, this date: zai-glm-5.3 is **28/28** across
    # doc_fidelity_html + doc_fidelity_html_long + doc_shell_verbatim, including **10/10 on
    # doc_fidelity_html_long**, which is the DISCRIMINATING task: it is where gpt-oss:20b
    # (the 0g/3b Route BLOCK) fails 3 of 16 with the silent Balancer->Baler proper-noun
    # corruption, and where nemotron-3.5-lightning-30b goes 0/4. gemini-pro passes it too
    # but only at n=2, so z.ai is now the better-SAMPLED route, not merely the cheaper one.
    # Three real production doc-format runs (2026-09-08 x2, 09-13) were also re-inspected:
    # complete, well-formed, non-truncated self-contained HTML, no empty-content failures.
    # ⚠ Median bloat_ratio 1.49x vs gemini-pro's 1.32x — above the playbook's 1.15x parity
    # warning. bloat_ratio is output-vs-reference LENGTH, not evidence of invention, but the
    # standing rule still applies: diff proper nouns and figures against the draft before
    # shipping. Revert to gemini-pro on the first bad verdict.
    # 2026-11-27 -> glm-5.4 at reasoning_effort low (5.4 appeared on the Coding Plan catalog,
    # 1.5x 5.3's weekly quota, 128K max output). Gated first: agent-gym zai-glm-5.4-low
    # 12/12 across doc_fidelity_html, doc_fidelity_html_long and doc_shell_verbatim at
    # --repeat 4, median 10 s, bloat 1.25x (5.3 1.49x, gemini-pro 1.32x). On the 14 KB spec
    # 5.3 ran EMPTY on at max: 5.4 low kept every draft word, CSS byte-identical, where 5.3
    # low reshaped one sentence. NOT moved: long-digest (no gym task; on a 115 KB manual
    # chapter 5.4 silently completed 9 identifiers the extracted text truncates, graded bad)
    # and the other glm-5.3 tags, which are gated on 5.3 only.
    # doc-format LEFT this table 2026-12-20 for Qwen4 (DEFAULT_LOCAL_FOR_TAG); glm-5.4 low is
    # now its spill (PAID_SPILL_FOR_TAG), for drafts past Qwen4's measured band and music mode.
    # 2026-11-28: moved here from DEFAULT_LOCAL_FOR_TAG when gpt-oss:20b was removed.
    # glm-5.2 already carried subagent-fanout verdicts (fanout_nudge.py); 5.3 is the bulk tag.
    "subagent-fanout": {"model": ZAI_MODEL, "base_url": _ZAI_CODING, "min_max_tokens": 32000,
                        "reasoning_effort": "low"},   # glm-5.3 until 2026-12-20 (8g/0b)
}

#: Where a local-default tag goes when the local model cannot take the call: an input longer
#: than the entry's max_chars, or music mode on. Same shape as DEFAULT_PAID_FOR_TAG.
PAID_SPILL_FOR_TAG = {
    "long-digest": {"model": ZAI_MODEL, "base_url": _ZAI_CODING, "min_max_tokens": 32000,
                    "reasoning_effort": "low"},       # glm-5.3 until 2026-12-20
    # doc-format's default until 2026-12-20, unchanged (gym 12/12, see DEFAULT_PAID_FOR_TAG).
    # No Ollama Cloud or Gemini CLI lane: a spill goes straight here.
    "doc-format": {"model": "glm-5.4", "base_url": _ZAI_CODING, "min_max_tokens": 32000,
                   "reasoning_effort": "low"},
}

#: Tried BEFORE PAID_SPILL_FOR_TAG (Josh 2026-12-20: "let's use everything we can", which
#: lifts the 2026-09-05 gym-only rule for this lane): an Ollama Cloud model, while the monthly
#: allowance has more than OLLAMA_RESERVE_USD left. deepseek-v4.1-flash kept 22/38 long-digest
#: drafts on 12-18 (median 26 s) vs glm-5.3's 13/38; kimi-k3.1-pro 20/38 at 48 s. Its context is
#: 1,048,576 tokens (`ollama show`, 12-20), but call_ollama caps num_ctx at 131072 and whether
#: Ollama Cloud honours more is unverified, so max_chars keeps an input inside that cap
#: (~3 characters a token plus output room); a longer one goes to GLM, which has taken 868k.
#: A --batch never takes it (the batch cost guard refuses metered cloud tags).
CLOUD_SPILL_FOR_TAG = {
    "long-digest": {"model": "deepseek-v4.1-flash:1214-cloud", "max_chars": 360_000},
}
#: Tried AFTER the Ollama Cloud lane and BEFORE z.ai (Josh 2026-12-20: "add gemini-cli before GLM
#: too"): the Gemini CLI on the Pro plan, flat-paid. 22/38 long-digest drafts on 12-18 (median
#: 41 s), run with no --model, so the CLI got call_gemini_cli's default (`-m gemini-2.5-flash`;
#: the CLI's own stats name gemini-3.6-flash as the model that answered, 12-20); the spill
#: passes none either, to stay on what was measured. The prompt rides the CLI's ARGV
#: (`-p`), and macOS caps argv plus environment at ARG_MAX = 1,048,576 bytes (getconf, 12-20),
#: so max_bytes leaves room for the environment. If the CLI fails (quota, login, timeout) the
#: call is re-run on z.ai in the same process and the ledger row says fallback_from.
GEMINI_CLI_SPILL_FOR_TAG = {
    "long-digest": {"max_bytes": 600_000},
}
#: GEMINI IS OUT OF THE RUNNING (Josh 2026-12-24: "get Gemini out of the running"; 12-23:
#: "Gemini is tapped out for the month", a $20 a month cap he keeps "mostly for experiments").
#: On 12-23 the CLI answered HTTP 429 after about 1,190 judge calls and then HUNG, and a hung
#: CLI costs call_gemini_cli's whole 600 s. No route picks a Gemini lane BY ITSELF any more: a
#: long-digest spill skips the CLI, --cascade skips T3, research never names it. A call that
#: names Gemini, or lands on it because no table routes its tag, still runs, behind a warning
#: printed where the request is made. From 12-24 to this change the hold ended on 2027-01-01.
#: SMITH_GEMINI_HOLD_UNTIL=off brings the lanes back for one call or one shell, and
#: =YYYY-MM-DD holds them until a date; empty means "always", and anything else keeps the hold.
GEMINI_HOLD_UNTIL = "always"
GEMINI_HOLD_WHY = "out of the running since 2026-12-24: a capped experiments budget"


def gemini_hold(today=None):
    """What the Gemini lanes are held until, as text for a message ("2027-01-01"), or None when
    they may be used. `today` is a datetime.date (the tests pass one); default the local date."""
    import datetime
    until = (os.environ.get("SMITH_GEMINI_HOLD_UNTIL") or "").strip() or GEMINI_HOLD_UNTIL
    if until.lower() in ("off", "0", "no", "none"):
        return None
    if until.lower() == "always":
        return "you lift it (SMITH_GEMINI_HOLD_UNTIL=off)"
    try:
        last = datetime.date.fromisoformat(until)
    except ValueError:
        return f"{until!r} (SMITH_GEMINI_HOLD_UNTIL is not a date, so the hold stays)"
    return until if (today or datetime.date.today()) < last else None


def _warn_gemini_hold(backend):
    """Say it BEFORE the wait when a call is about to reach a held Gemini lane. Not a refusal:
    the caller named the lane, or no table routes its tag anywhere else. Called where the
    request is made, never at routing time: a call that is refused first (a --think or a
    --batch the lane cannot take) must not be told that it "still runs"."""
    held = gemini_hold()
    if held:
        log(f"WARNING: the Gemini lanes are held until {held} ({GEMINI_HOLD_WHY}). "
            f"--backend {backend} still runs because this call names it or has no other "
            f"default, and it may fail or hang. Other lanes: z.ai (--backend openai --base-url "
            f"zai-coding --model {ZAI_MODEL}), or Ollama Cloud (--backend ollama --model "
            f"gpt-oss:120b-cloud --think low).")


#: Kept back for agent-gym runs, and so the lane never runs into overage.
OLLAMA_RESERVE_USD = float(os.environ.get("SMITH_OLLAMA_RESERVE_USD") or 5)
OLLAMA_BALANCE_CACHE = os.path.expanduser("~/Library/Caches/agent-smith/ollama_balance.json")
OLLAMA_BALANCE_TTL_S = 600


def ollama_cloud_left():
    """Dollars left in this cycle's Ollama Cloud allowance (GET ollama.com/api/balance, the
    reading ollama_budget.py uses), or None when it cannot be known. Cached for ten minutes,
    with the time of the reading, so a burst of calls asks once. SMITH_OLLAMA_BALANCE=<dollars>
    or =none stands in for the reading (tests)."""
    fake = os.environ.get("SMITH_OLLAMA_BALANCE")
    if fake is not None:
        try:
            return float(fake)
        except ValueError:
            return None
    try:
        with open(OLLAMA_BALANCE_CACHE) as f:
            c = json.load(f)
        if time.time() - float(c["at"]) < OLLAMA_BALANCE_TTL_S:
            return float(c["left"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    key = os.environ.get("OLLAMA_API_KEY")
    if not key:
        return None
    try:
        req = urllib.request.Request("https://ollama.com/api/balance",
                                     headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=8) as r:
            inc = (json.load(r) or {}).get("included") or {}
        left = float(inc["balance_usd"])
    except Exception:           # noqa: BLE001 — unknown balance means "do not spend it"
        return None
    try:
        os.makedirs(os.path.dirname(OLLAMA_BALANCE_CACHE), exist_ok=True)
        with open(OLLAMA_BALANCE_CACHE, "w") as f:
            json.dump({"at": time.time(), "left": left}, f)
    except OSError:
        pass
    return left


#: Web research on Ollama Cloud (Josh 2026-12-24: "Use Ollama Cloud for web"). ollama.com has
#: its own search: POST /api/web_search {query, max_results<=10} -> results[{title,url,content}],
#: Bearer OLLAMA_API_KEY (docs.ollama.com/capabilities/web-search; probed 12-24: 0.6 s, each
#: result carries the page's text, up to 45k characters). The pages go in front of the question
#: and a cloud model answers from them. No tool loop: one search, one answer.
OLLAMA_SEARCH_URL = "https://ollama.com/api/web_search"
RESEARCH_CLOUD_MODEL = "gpt-oss:120b-cloud"
OLLAMA_SEARCH_RESULTS = 8
OLLAMA_SEARCH_PAGE_CHARS = 6000      # of each page; 8 pages stay well inside any cloud window


def ollama_web_context(question):
    """(text to put before the question, [urls]). Exits 1 when the search cannot be made:
    an ungrounded answer passed off as research is worse than none."""
    key = os.environ.get("OLLAMA_API_KEY")
    if not key:
        log("ERROR: --search on Ollama Cloud needs OLLAMA_API_KEY (ollama.com/api/web_search).")
        sys.exit(1)
    query = " ".join(question.split())[:400]
    req = urllib.request.Request(OLLAMA_SEARCH_URL, json.dumps(
        {"query": query, "max_results": OLLAMA_SEARCH_RESULTS}).encode(),
        {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            results = (json.load(r) or {}).get("results") or []
    except Exception as exc:        # noqa: BLE001
        log(f"ERROR: Ollama web search failed: {exc}")
        sys.exit(1)
    if not results:
        log("ERROR: Ollama web search returned no results; not answering from memory.")
        sys.exit(1)
    today = time.strftime("%Y-%m-%d")
    parts = [f"Today is {today}. Web search results for the question below, fetched just now. "
             f"Answer ONLY from these pages, not from memory: where a page and your memory "
             f"disagree, the page is right. Cite the URL of each page you rely on. If the pages "
             f"do not answer the question, say so.\n"]
    for n, x in enumerate(results, 1):
        parts.append(f"[{n}] {x.get('title') or ''}\nURL: {x.get('url') or ''}\n"
                     f"{(x.get('content') or '')[:OLLAMA_SEARCH_PAGE_CHARS]}\n")
    return "\n".join(parts) + "\nQUESTION:\n", [x.get("url") for x in results if x.get("url")]



#: Reading a GIVEN page on Ollama Cloud (2026-12-28, Josh: "add the page-read route"). From
#: 12-25 to 12-28 Claude made 226 web calls against one fleet research run, and 158 of them read
#: a page the caller already had (WebFetch, Exa fetch), which the search route does not replace.
#: ollama.com reads pages too: POST /api/web_fetch {url} -> {title, content, links}, Bearer
#: OLLAMA_API_KEY (probed 12-28: HTTP 200, the page's text). `--url` puts the page(s) before the
#: question and the model answers from them; nothing is searched.
OLLAMA_FETCH_URL = "https://ollama.com/api/web_fetch"
OLLAMA_FETCH_MAX_URLS = 5
OLLAMA_FETCH_TOTAL_CHARS = 90_000    # shared by the pages; well inside gpt-oss:120b-cloud's window


def ollama_page_context(urls):
    """(text to put before the question, [urls read]). Exits 1 when a page cannot be read: an
    answer passed off as coming from a page the model never saw is worse than none."""
    key = os.environ.get("OLLAMA_API_KEY")
    if not key:
        log("ERROR: --url reads pages through ollama.com/api/web_fetch and needs OLLAMA_API_KEY.")
        sys.exit(1)
    per_page = OLLAMA_FETCH_TOTAL_CHARS // len(urls)
    parts = [f"Today is {time.strftime('%Y-%m-%d')}. The page(s) below were fetched just now from "
             f"the URL(s) given. Answer the question ONLY from them, not from memory: where a page "
             f"and your memory disagree, the page is right. Quote the page's own words for any "
             f"figure, version, date or name, and give its URL. If the pages do not answer the "
             f"question, say so.\n"]
    for n, url in enumerate(urls, 1):
        req = urllib.request.Request(OLLAMA_FETCH_URL, json.dumps({"url": url}).encode(),
                                     {"Authorization": f"Bearer {key}",
                                      "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                page = json.load(r) or {}
        except Exception as exc:        # noqa: BLE001
            log(f"ERROR: Ollama could not read {url}: {exc}")
            sys.exit(1)
        content = str(page.get("content") or "")
        if not content.strip():
            log(f"ERROR: Ollama read {url} but found no text (a page drawn by scripts, a login, or "
                f"a file it cannot read); not answering from memory.")
            sys.exit(1)
        if len(content) > per_page:
            log(f"[url] {url}: {len(content):,} characters, cut to the first {per_page:,}")
        parts.append(f"[{n}] {page.get('title') or ''}\nURL: {url}\n{content[:per_page]}\n")
    return "\n".join(parts) + "\nQUESTION:\n", list(urls)


def _spill(args, why, n_chars):
    """Send a local-default call that Qwen4 cannot take to the best cloud route that can:
    CLOUD_SPILL_FOR_TAG while the allowance has room, else PAID_SPILL_FOR_TAG (z.ai, flat)."""
    tag, local = args.tag, args.model
    c = CLOUD_SPILL_FOR_TAG.get(tag)
    if c is None:
        reason = "no Ollama Cloud lane for this tag"
    elif args.batch:
        reason = "a --batch stays off metered cloud"
    elif n_chars > c["max_chars"]:
        reason = f"{n_chars:,} characters is past the {c['max_chars']:,} sent to Ollama Cloud"
    else:
        left = ollama_cloud_left()
        if left is not None and left > OLLAMA_RESERVE_USD:
            args.backend, args.model = "ollama", c["model"]
            log(f"[route] {why}: --tag {tag} spills from {local} to Ollama Cloud {c['model']} "
                f"(${left:.2f} of the allowance left; ${OLLAMA_RESERVE_USD:.0f} kept back)")
            return
        reason = ("the Ollama Cloud allowance could not be read" if left is None
                  else f"the Ollama Cloud allowance is down to ${left:.2f}, the reserve")
    g = GEMINI_CLI_SPILL_FOR_TAG.get(tag)
    n_bytes = getattr(args, "_spill_bytes", n_chars)
    held = gemini_hold() if g is not None else None
    if g is None:
        greason = "no Gemini CLI lane for this tag"
    elif held:
        greason = f"the Gemini lanes are held until {held}"
    elif args.batch:
        greason = "a --batch goes to z.ai"
    elif n_bytes > g["max_bytes"]:
        greason = f"{n_bytes:,} bytes is past the {g['max_bytes']:,} the CLI's argv can take"
    elif not (os.environ.get("GEMINI_CLI") or shutil.which("gemini")):
        greason = "the gemini CLI is not installed"
    else:
        args.backend, args.model = "gemini-cli", None
        args._cli_spill = True
        log(f"[route] {why}: --tag {tag} spills from {local} to the Gemini CLI (capped at $20 "
            f"a month; Ollama Cloud skipped: {reason}); z.ai if the CLI fails")
        return
    log(f"[route] {why}: --tag {tag} spills from {local} to z.ai ({reason}; {greason})")
    args.model = None
    _apply_paid_route(args, PAID_SPILL_FOR_TAG[tag])

# --- SoundCheck egress guard (2026-09-05) ---------------------------------------
#
# Josh's call: nothing here is sensitive EXCEPT SoundCheck material, which is not his
# to leak — it is Listen, Inc.'s IP (SC + hardware manuals, unreleased DEV25 build docs,
# Perforce material, AES papers) plus a protocol capture. A prompt rule is not enough for
# this class; the salem-bus-data lesson was that prompts alone failed and code guards
# fixed it, so this is enforced here rather than described in SKILL.md.
#
# Blocks rather than silently rerouting: a local model may be the wrong tool for the task
# too, and Josh should choose, not discover it after the fact. Path-based by necessity —
# prose pasted into the prompt cannot be detected, so SKILL.md still carries that rule.
SOUNDCHECK_MARKER = "soundcheck"


def _is_ollama_cloud_tag(model):
    """True for BOTH registry spellings of an Ollama Cloud tag: `<name>:cloud`
    (glm-5.3:cloud, deepseek-v4.1-flash:cloud) and `<name>:<size>-cloud` (gpt-oss:120b-cloud,
    gpt-oss:20b-cloud), verified on ollama.com 2026-09-11. Until then only the first was
    matched, so `gpt-oss:20b-cloud` — one suffix away from the trusted LOCAL gpt-oss:20b —
    walked past the SoundCheck guard and the --batch cost guard as if it were on-device."""
    name = str(model or "")
    if ":" not in name:
        return False
    tag = name.rpartition(":")[2]
    return tag == "cloud" or tag.endswith("-cloud")


#: The music switch (2026-12-13): `music on` / `heavy music on` writes this file, and while it
#: exists no local model may run on this Mac. The heavy queue holds its local-model jobs on the
#: same file ($HEAVY_DIR for the tests).
MUSIC_SWITCH = os.path.join(os.environ.get("HEAVY_DIR") or os.path.expanduser("~/.claude/heavy"), "MUSIC")


#: No daytime spill: for part of 2026-12-20 long-digest left Qwen4 by day
#: while Claude's work was in the heavy queue, then Josh removed every daytime restriction on
#: local models ("we should remove the daytime restrictions for local models"; the music switch
#: is the one pause he wants). The heavy queue lost its day rule the same day.


def music_blocks(model):
    """True when music mode is on and this Ollama model would run on this Mac (a cloud tag runs
    on Ollama's servers, so it is not blocked)."""
    return os.path.exists(MUSIC_SWITCH) and not _is_ollama_cloud_tag(model)


def _cloud_route(backend, model):
    """True when the resolved route leaves this machine."""
    if backend in ("gemini", "gemini-cli", "openai"):
        return True
    # ⚠ `--backend ollama` is local ONLY without a cloud tag; a signed-in daemon proxies
    # cloud tags to Ollama's servers through localhost:11434, which looks identical here.
    return backend == "ollama" and _is_ollama_cloud_tag(model)


def _ollama_route_label(model):
    """The meta-line tag for an ollama call. Until 2026-09-11 this was a hardcoded
    "local · free · unlimited", so every `:cloud` call announced itself as the opposite of
    what it was — metered against the Ollama Cloud allowance and off this machine."""
    if _cloud_route("ollama", model):
        return "Ollama Cloud · METERED · leaves this Mac"
    return "local · free · unlimited"


def _soundcheck_paths(args):
    """Every path this run would read, filtered to SoundCheck material."""
    candidates = list(args.file or [])
    if getattr(args, "batch", None):
        candidates.append(args.batch)
        try:
            with open(args.batch) as f:
                candidates += [ln.strip() for ln in f if ln.strip()]
        except OSError:
            pass          # unreadable manifest is reported later, not here
    candidates.append(os.getcwd())
    hits = []
    for c in candidates:
        try:
            real = os.path.realpath(os.path.expanduser(c))
        except (OSError, ValueError):
            continue
        if SOUNDCHECK_MARKER in real.lower():
            hits.append(real)
    return hits


# Cost SHAPE of a batch route, which is what actually matters — the backend NAME is a
# bad proxy for it and used to be the only check. Widened 2026-09-06 after Josh pointed
# out that fan-out can and should include z.ai:
#   ollama + bare tag      free, on this Mac
#   ollama + <name>:cloud  METERED per token against the $60 Ollama Cloud allowance,
#                          and byte-identical to a free call at the call site
#   openai + zai-coding    the flat-rate GLM Coding Plan — already bought, $0 marginal,
#                          and measurably better than local, so the BEST fan-out lane
#   openai + zai           the PAY-PER-TOKEN alias, which this account has no balance on
#   openai + anything else unknown; assume metered
FREE_BATCH_ROUTES = {("ollama", False), ("openai", "zai-coding")}


def _batch_cost_shape(backend, model, base_url):
    """Return (is_free, label) for a --batch route."""
    # A cloud tag (`:cloud` or `:<size>-cloud`) is an Ollama-only concept. On the ollama
    # backend it is metered; on any other backend it is not a real model name, and a caller
    # who typed it almost certainly believes they are on Ollama Cloud. Stop for both, since
    # the second case is exactly the "looks local at the call site" confusion this guard
    # exists for.
    if _is_ollama_cloud_tag(model):
        if backend == "ollama":
            return False, f"{model} (Ollama Cloud, metered per token)"
        return False, (f"{model} — a :cloud tag means nothing on --backend {backend}; "
                       "drop the suffix or switch to --backend ollama")
    if backend == "ollama":
        return True, f"{model} (local, free)"
    if backend == "openai":
        if (base_url or "") == "zai-coding":
            return True, "z.ai GLM Coding Plan (flat-rate, already paid)"
        if (base_url or "") == "zai":
            return False, ("the pay-per-token z.ai alias — this account has no balance "
                           "there; you almost certainly want --base-url zai-coding")
        return False, f"{base_url or 'an OpenAI-compatible host'} (assume metered)"
    return False, backend


def _unique_batch_names(items):
    """Map each manifest path to a UNIQUE output basename.

    ⚠ Measured 2026-09-06: `--batch` named outputs with os.path.basename(path) alone, so
    a sweep over tasks/*/grade/check.py wrote all four results to check.py.out.txt — and
    still reported {"batch": 4, "ok": 4, "failed": []}. Four items in, one file out,
    complete success reported. That is the worst shape a bug can take: exits 0, looks
    right, and silently discards 75% of the work you already paid to generate.

    It bites exactly the fan-out use case this flag exists for, because a codebase sweep
    is full of repeated basenames — check.py, __init__.py, index.ts, main.go, README.md.

    Keeps the plain basename when it is unique (the common case, and readable), and
    otherwise grows the name leftwards along the path until it separates: "check.py"
    becomes "api_contract__grade__check.py". Falls back to a path hash if two manifest
    entries resolve to the same file, which no amount of path suffix can separate.
    """
    def tail(path, n):
        return "__".join(os.path.normpath(path).split(os.sep)[-n:])

    names, used = {}, set()
    for p_ in items:
        parts = os.path.normpath(p_).split(os.sep)
        name = None
        for n in range(1, len(parts) + 1):
            cand = tail(p_, n)
            if not any(q != p_ and tail(q, n) == cand for q in items):
                name = cand
                break
        if name is None or name in used:
            h = hashlib.sha1(os.path.abspath(p_).encode()).hexdigest()[:8]
            stem, ext = os.path.splitext(os.path.basename(p_))
            name = f"{stem}.{h}{ext}"
        used.add(name)
        names[p_] = name
    return names


def _batch_generate(args, prompt, system, temperature, model, images, image_tokens=0):
    """One batch item on whichever backend --batch was pointed at.

    Kept as a single helper so the primary and the --consensus model always take the
    same code path; when they drifted apart the consensus vote silently compared two
    different call shapes.
    """
    if args.backend == "openai":
        return call_openai_compat(prompt, system, temperature, model,
                                  args.max_tokens, args.base_url,
                                  reasoning_effort=_zai_effort(args))
    return call_ollama(prompt, system, temperature, model, args.max_tokens, images,
                       think=_think_value(args.think), image_tokens=image_tokens)


def enforce_batch_cost_guard(items, backend, model, consensus, base_url, allow_metered):
    """Refuse a --batch fan-out over a metered route unless asked explicitly.

    Added 2026-09-06. `--batch` used to be gated to `--backend ollama` on the grounds
    that "free/unlimited is the point" — but that gate is backwards twice over. It let
    through `--backend ollama --model <name>:cloud`, which is NOT free (a signed-in
    daemon proxies it off the machine and bills every manifest item against the $60
    allowance), and it BLOCKED z.ai, which is flat-rate, already bought, and the better
    model besides.

    The cost is per ITEM, which is why this is a hard stop rather than a warning: a
    100-file sweep is 100 metered calls from one command, and --consensus doubles it.
    Blocks rather than silently rerouting, following the SoundCheck guard's precedent.
    """
    shapes = [_batch_cost_shape(backend, m, base_url) for m in (model, consensus) if m]
    metered = [label for ok, label in shapes if not ok]
    if not metered or allow_metered:
        return
    calls = len(items) * len(metered)
    log("ERROR: refusing a --batch fan-out over a metered route: " + "; ".join(metered))
    log(f"  this manifest has {len(items)} item(s), so it would bill about {calls} "
        "call(s)" + (" (--consensus doubles it)" if len(metered) > 1 else "") + ".")
    log("  Free lanes for a fan-out of this shape:")
    log(f"    --backend openai --base-url zai-coding --model {ZAI_MODEL}   (flat-rate, paid for)")
    log("    --backend fm                                    (on-device Apple model, free, private)")
    log("  or pass --allow-metered if spending the allowance here is deliberate.")
    sys.exit(2)


def _apply_paid_route(args, cfg):
    """Point this call at a z.ai GLM route from DEFAULT_PAID_FOR_TAG or PAID_SPILL_FOR_TAG."""
    args.backend = "openai"
    args.base_url = cfg["base_url"]
    args.model = cfg["model"]
    log(f"[paid] --tag {args.tag} defaults to the z.ai GLM Coding Plan "
        f"(--backend openai --model {args.model}) — flat-rate subscription, "
        f"already paid for, marginal cost $0 — pass --backend/--model to override")
    # Reasoning models spend part of the budget on a hidden channel before writing
    # visible content — a floor calibrated for one task shape can leave another
    # shape returning EMPTY (measured: 2000 was fine for code-draft, long-digest
    # needed 8000). Only ever raises the ceiling, never lowers an explicit --max-tokens.
    floor = cfg.get("min_max_tokens")
    if floor and (args.max_tokens is None or args.max_tokens < floor):
        log(f"[paid] --tag {args.tag} raises --max-tokens to {floor} "
            f"(reasoning-budget floor for this shape) — pass --max-tokens to override")
        args.max_tokens = floor
    effort = cfg.get("reasoning_effort")
    if effort and args.think is None:
        args.think = effort
        log(f"[paid] --tag {args.tag} sends reasoning_effort={effort} (z.ai's default "
            f"max ran away on this shape) — pass --think to override")


def enforce_soundcheck_guard(args):
    if not _cloud_route(args.backend, args.model):
        return
    hits = _soundcheck_paths(args)
    if not hits:
        return
    where = "\n  ".join(sorted(set(hits))[:5])
    log("ERROR: refusing to send SoundCheck material to a cloud backend "
        f"(--backend {args.backend}"
        + (f" --model {args.model}" if args.model else "") + ").")
    log(f"  triggered by:\n  {where}")
    log("  SoundCheck material is Listen, Inc.'s IP, not ours to put on someone else's "
        "servers.")
    # ⚠ --file does NOT work for documents on a local backend (images only), so telling
    # the caller to "just use --backend ollama --file" would hand them a route that fails.
    # stdin is the one that actually works: it is appended to the prompt as input data.
    log("  Route it locally instead — pipe the content rather than using --file, which is "
        "images-only on local backends:")
    log(f"    cat <path> | gemini.py --backend ollama --model {QWEN4_LOCAL} 'your instruction'"
        "   (Qwen4 35B on this Mac, the strong local model)")
    log("    cat <path> | gemini.py --backend fm 'your instruction'   (on-device Apple model, small)")
    log("  Use a BARE model tag; a :cloud suffix is NOT local. For questions about the SC "
        "corpus itself, the soundcheck-helper MCP answers on-device.")
    sys.exit(2)


# --- Per-model prompt tailoring --------------------------------------------------
#
# --system carries TASK framing (role/style/constraints); this carries MODEL
# framing (known, MEASURED failure modes for that specific model, so the fix
# lands on every call instead of only the ones where Claude remembers to type
# it in by hand). Source: references/measured-results.md + SKILL.md lane notes.
# Evidence-only: add a clause after a verdict.py bad, not on a hunch. Keep each
# entry to one sentence — extra instruction text competes for attention in a
# 3-20B model's context and can backfire on the small/fast ones.
MODEL_PROFILES = {
    "gpt-oss:20b": (
        "Before returning, strip debug prints, dead or commented-out branches, and any "
        "comment or docstring claiming behavior the code doesn't actually implement "
        "(measured failure mode: this exact residue cost this model a blinded design "
        "review against gemma4:26b). "
        "When reviewing code for bugs: quote the exact line(s) verbatim and restate the "
        "guard/condition in your own words before flagging anything as broken, and check "
        "whether a callee already handles the concern you're about to raise — a prior "
        "review scored 0/4 real findings this way (misread a guard's polarity, called a "
        "non-empty literal 'could be empty', and flagged a path as unexpanded when the "
        "function it called already expanded it); default to CLEAN unless you can quote "
        "the evidence."
    ),
    "gemma4:26b": (
        "If reading a tall or full-page screenshot, do not invent small text you can't "
        "clearly resolve — say 'illegible' rather than fabricate a plausible-looking "
        "label, price, or brand name (measured: this model confidently invented text on "
        "tall captures while getting large headings exactly right)."
    ),
    "qwen3-vl:4b": (
        "For any exact digit string 6+ characters long (ID, serial, phone number, key), "
        "flag it as unverified rather than transcribing it with full confidence unless "
        "you're reading a tight crop of just that field — full-window shots have dropped "
        "a leading digit before."
    ),
    "agents-a1": (
        "Do not let except/catch blocks silently swallow real errors such as validation "
        "failures — a measured miss here let a failing validator pass silently instead "
        "of raising."
    ),
}

# Known (model, tag) combos that scored badly enough to be called out as a routing
# block in SKILL.md. This is a WARNING, not a silent override: "use a different model"
# is a decision that belongs in SKILL.md/Claude's hands, not something to patch over
# with a prompt clause here. Sourced from gap_report.py + verdict history.
ROUTE_WARNINGS = {
    # Qwen4 (2026-12-13): measured weak in agent-gym on both the Unsloth and Ollama quants. Numbers
    # are the Ollama build's (the one routed here), one sample per repeat: sweep 12-13 11:51 x1 +
    # confirm 12-13 14:13 x3 (L2 rows only reuse the L0 answer on these tasks, so not counted).
    (QWEN4_LOCAL, "translate"): (
        "Qwen4 passed 10 of 20 agent-gym TRANSLATE samples (placeholder form 0 of 4, the two "
        "word-sense tasks 3 of 8) — keep translate on its default, z.ai glm-5.4."
    ),
    (QWEN4_LOCAL, "subagent-fanout"): (
        "Qwen4 found 0 of 2 planted bugs in agent-gym review_precision in all 4 runs (no false "
        "positives). Fine for read-only lookups; for a code review or bug hunt use the "
        "default (z.ai glm-5.4) or keep it with Claude."
    ),
    ("gpt-oss:20b", "doc-format"): (
        "gpt-oss:20b scored 0 good / 3 bad on doc-format in the usage ledger — SKILL.md "
        "recommends gemini-pro or gemma4:26b for this shape instead."
    ),
    ("gemini-flash-latest", "research"): (
        "flash scored 0 good / 1 bad on research in the usage ledger (MISROUTED) — "
        "SKILL.md recommends pro for research."
    ),
}


def tailor_system(system, model, tag, no_tailor=False):
    """Return (effective_system, applied_keys): --system with any matching per-model
    corrective clause appended, plus the list of model keys that fired (empty if
    none/--no-tailor). Also logs a one-line stderr warning for a known-bad
    (model, tag) route, independent of --no-tailor — that's a routing decision, not
    a prompt fix, so it isn't suppressed by disabling tailoring."""
    if tag and (model, tag) in ROUTE_WARNINGS:
        log(f"WARNING: [route] {ROUTE_WARNINGS[(model, tag)]}")
    if no_tailor:
        return system, []
    clause = MODEL_PROFILES.get(model)
    if not clause:
        return system, []
    effective = f"{system}\n\n{clause}" if system else clause
    return effective, [model]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def api_key():
    k = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not k:
        log("ERROR: GEMINI_API_KEY is not set. Ask the user to export it, then retry.")
        sys.exit(2)
    return k


# chat-generation HTTP ceiling; local thinking models (qwen3.6) can exceed 600s on
# one-shots — the gym raises this via env for scout runs
GEN_HTTP_TIMEOUT = int(os.environ.get("SMITH_GEN_TIMEOUT", "600"))


def http(url, method="GET", data=None, headers=None, timeout=300):
    req = urllib.request.Request(url, method=method, data=data, headers=headers or {})
    return urllib.request.urlopen(req, timeout=timeout)


class QuotaExhausted(Exception):
    """Gemini refused for quota / monthly-spend-cap reasons (not a transient 429).
    Raised only when the caller passed fallback_ok=True, so it can reroute instead
    of dying. The 2026-07-28 cap outage killed the research lane for four days."""


_CAP_MARKERS = ("RESOURCE_EXHAUSTED", "spending cap", "quota", "billing")


def http_json(url, method="GET", body=None, headers=None, timeout=300, retries=4,
              fallback_ok=False):
    """POST/GET JSON with retry/backoff on 429 + 5xx.

    fallback_ok=True: a quota/spend-cap refusal raises QuotaExhausted IMMEDIATELY
    instead of burning four backoff rounds on a cap that won't lift for days."""
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    payload = json.dumps(body).encode() if body is not None else None
    delay = 2.0
    for attempt in range(retries + 1):
        try:
            with http(url, method, payload, h, timeout) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            err = e.read().decode(errors="replace")
            if fallback_ok and (e.code in (429, 403)
                                and any(m.lower() in err.lower() for m in _CAP_MARKERS)):
                raise QuotaExhausted(f"HTTP {e.code}: {err[:300]}")
            if e.code in (429, 500, 503) and attempt < retries:
                log(f"  [retry] HTTP {e.code} (attempt {attempt + 1}/{retries}); waiting {delay:.0f}s")
                time.sleep(delay)
                delay *= 2
                continue
            log(f"ERROR: HTTP {e.code} from Gemini:\n{err[:2000]}")
            sys.exit(1)
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries:
                log(f"  [retry] network error: {e}; waiting {delay:.0f}s")
                time.sleep(delay)
                delay *= 2
                continue
            log(f"ERROR: network failure talking to Gemini: {e}")
            sys.exit(1)


def guess_mime(path):
    mime, _ = mimetypes.guess_type(path)
    if mime:
        return mime
    # Sniff: treat decodable bytes as plain text, else generic binary.
    try:
        with open(path, "rb") as f:
            f.read(2048).decode("utf-8")
        return "text/plain"
    except Exception:
        return "application/octet-stream"


def upload_file(path, key):
    """Resumable Files API upload for large files. Returns (uri, mime)."""
    with open(path, "rb") as f:
        data = f.read()
    mime = guess_mime(path)
    name = os.path.basename(path)
    start = http(
        f"{BASE}/upload/v1beta/files?key={key}",
        method="POST",
        data=json.dumps({"file": {"display_name": name}}).encode(),
        headers={
            "X-Goog-Upload-Protocol": "resumable",
            "X-Goog-Upload-Command": "start",
            "X-Goog-Upload-Header-Content-Length": str(len(data)),
            "X-Goog-Upload-Header-Content-Type": mime,
            "Content-Type": "application/json",
        },
    )
    upload_url = start.headers.get("X-Goog-Upload-URL")
    if not upload_url:
        log("ERROR: Files API did not return an upload URL.")
        sys.exit(1)
    with http(
        upload_url,
        method="POST",
        data=data,
        headers={
            "X-Goog-Upload-Command": "upload, finalize",
            "X-Goog-Upload-Offset": "0",
            "Content-Length": str(len(data)),
        },
    ) as r:
        info = json.loads(r.read().decode())
    fobj = info["file"]
    fname, uri, state = fobj["name"], fobj["uri"], fobj.get("state", "ACTIVE")
    while state == "PROCESSING":
        time.sleep(2)
        with http(f"{BASE}/v1beta/{fname}?key={key}") as r:
            fobj = json.loads(r.read().decode())
        state = fobj.get("state", "ACTIVE")
    if state == "FAILED":
        log(f"ERROR: Gemini failed to process file {name}.")
        sys.exit(1)
    log(f"  [file] uploaded {name} ({len(data)} bytes) -> {uri}")
    return uri, fobj.get("mimeType", mime)


def make_file_part(path, key):
    size = os.path.getsize(path)
    mime = guess_mime(path)
    if size <= INLINE_LIMIT:
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        return {"inlineData": {"mimeType": mime, "data": b64}}
    uri, mime = upload_file(path, key)
    return {"fileData": {"mimeType": mime, "fileUri": uri}}


def extract_text(candidate):
    parts = candidate.get("content", {}).get("parts", []) or []
    out = []
    for p in parts:
        if p.get("thought"):  # skip internal thinking parts
            continue
        if "text" in p:
            out.append(p["text"])
    return "".join(out)


def grounding_sources(candidate):
    md = candidate.get("groundingMetadata", {})
    chunks = md.get("groundingChunks", []) or []
    srcs = []
    for c in chunks:
        web = c.get("web", {})
        if web.get("uri"):
            srcs.append((web.get("title", "").strip(), web["uri"]))
    return srcs


def resolve_fm_helper():
    """Find the Apple FM sidecar binary: $FM_HELPER, then next to this script, then PATH."""
    env = os.environ.get("FM_HELPER")
    if env and os.path.exists(env):
        return env
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fm_helper")
    if os.path.exists(local):
        return local
    return shutil.which("fm_helper")


def call_fm(prompt, system, temperature):
    """Apple Foundation Models, on-device (macOS 26+). Free, offline, private, no quota."""
    helper = resolve_fm_helper()
    if not helper:
        log("ERROR: Apple FM helper (fm_helper) not found next to this script or on PATH. "
            "Set FM_HELPER=/path/to/fm_helper. Requires macOS 26+ with Apple Intelligence on.")
        sys.exit(2)
    req = {"messages": [{"role": "user", "content": prompt}]}
    if system:
        req["system"] = system
    if temperature is not None:
        req["temperature"] = temperature
    try:
        out = subprocess.run([helper], input=json.dumps(req).encode(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    except Exception as e:
        log(f"ERROR: could not run fm_helper: {e}")
        sys.exit(1)
    if out.returncode != 0:
        log(f"ERROR: fm_helper exited {out.returncode}: {out.stderr.decode('utf-8', 'replace')[:500]}")
        sys.exit(1)
    try:
        d = json.loads(out.stdout.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        log(f"ERROR: unexpected fm_helper output: {out.stdout.decode('utf-8', 'replace')[:500]}")
        sys.exit(1)
    if d.get("error"):
        log(f"ERROR: Apple FM: {d['error']}")
        sys.exit(1)
    log("\n--- fm meta ---")
    log("backend: apple-foundation-models (on-device · free · offline · private)")
    return d.get("answer", "")


# --think values -> Ollama's `think` field. "on"/"off" are booleans; the levels pass through
# as strings (docs/api.md: "Can be a boolean or a thinking level ("low", "medium", "high",
# or "max")"). ⚠ gpt-oss IGNORES false: it burns the budget on hidden reasoning and returns
# empty content (measured 2026-09-08), so it needs a level such as "low" instead.
THINK_CHOICES = ("on", "off", "low", "medium", "high", "max")


def _think_value(choice):
    if choice is None:
        return None
    return {"on": True, "off": False}.get(choice, choice)


# --think on z.ai -> the `reasoning_effort` request field (2026-11-27). Docs-verified that day
# (docs.z.ai/api-reference/llm/chat-completion): "Default is `max` ... For the GLM-5.3
# GLM-5.3-FLASH model, only the low / high / max levels are supported", and GLM-5.3 "uses
# forced thinking and cannot be disabled" (guides/capabilities/thinking-mode), so on/off and
# medium have no z.ai meaning and are refused, not sent. Until this date nothing sent the
# field, so every z.ai call ran at max: 3 of 4 z.ai GLM runs from 11-16 to 11-27 came back
# EMPTY with all 32000 tokens spent on hidden reasoning.
ZAI_EFFORTS = ("low", "high", "max")


def _is_zai_base(base):
    base = base or os.environ.get("OPENAI_BASE_URL") or ""
    return base in ("zai", "zai-coding") or "z.ai" in base or "bigmodel.cn" in base


def _zai_effort(args):
    """The reasoning_effort to send for this run, or None to send nothing."""
    if args.backend == "openai" and args.think and _is_zai_base(args.base_url):
        return args.think
    return None


def _temp0_loop_warning(backend, model, consensus, temperature, think):
    """deepseek-v4.1-flash's thinking runs away at temperature 0 (2026-09-11): full thinking
    looped forever on a dense spec in 4 of 4 runs, and even "low" hit the 900s gym timeout on
    a review task in 2 of 4 full-suite runs (a streamed probe caught it repeating itself). Only
    "off" has no thinking channel to run away in. The fix is the temperature, not the level:
    at the model's default temperature, low finished that review in 29s."""
    temp0 = temperature == 0 or (consensus and temperature is None)
    loopers = [m for m in (model, consensus) if (m or "").startswith("deepseek-v4.1")]
    if backend == "ollama" and temp0 and loopers and think != "off":
        return (f"WARNING: {loopers[0]} at temperature 0 with thinking on can run away (full: "
                "4 of 4 loops on a dense spec; low: 2 of 4 timeouts on a review, 2026-09-11). "
                "Drop --temperature 0 and use --think low, or use --think off.")
    return None


def _local_needs_images_but_has_none(entry, files):
    """True when a local route takes images only (vision-prescreen) and this call is not all
    images: no --file at all, or any file that is not png/jpg/jpeg/gif/webp. Such a call keeps
    the Gemini default, which reads PDFs and documents; logged so the choice is visible."""
    if not (isinstance(entry, dict) and entry.get("images_only")):
        return False
    exts = (".png", ".jpg", ".jpeg", ".gif", ".webp")
    if files and all(f.lower().endswith(exts) for f in files):
        return False
    log("[cost] this tag's local route reads images only; "
        + ("no --file given" if not files else "a --file is not an image")
        + ": staying on the Gemini default")
    return True


def call_ollama(prompt, system, temperature, model, max_tokens, images=None, think=None,
                image_tokens=0):
    """Local model via Ollama (http://localhost:11434). Free, unlimited, offline.
    images: optional list of base64-encoded image bytes (needs a vision model: VISION_LOCAL).
    think: None leaves the model's default; True/False or a level is sent as Ollama's `think`
    field. Added 2026-09-11 for deepseek-v4.1-flash, whose thinking loops forever at
    temperature 0 on a dense spec and which passes the same spec in 1.1s with it off."""
    # Default restored 2026-12-13: Qwen4 (QWEN4_LOCAL), gym-gated. From 11-28 to 12-13 a bare
    # call refused, because the only local text model left was llama3.2:3b (0.00 on agent-gym
    # struct tasks) and swapping it in would have degraded every bare call silently.
    model = model or os.environ.get("OLLAMA_MODEL") or QWEN4_LOCAL
    if music_blocks(model):
        # Checked here, at the one place every local call passes (a tag's default, --backend
        # ollama, a cascade rung, the weak-labeller), and before the request: a 35 GB model
        # loading under Logic is exactly what the switch is for.
        log(f"ERROR: music mode is on ({MUSIC_SWITCH}): no local model runs on this Mac, so "
            f"'{model}' was not called. Send this call to a cloud route "
            f"(--backend openai --base-url zai-coding --model {ZAI_MODEL} is flat-rate), "
            "or wait for `music off`.")
        sys.exit(1)
    msgs = []
    if system:
        msgs.append({"role": "system", "content": system})
    user_msg = {"role": "user", "content": prompt}
    if images:
        user_msg["images"] = images
    msgs.append(user_msg)
    body = {"model": model, "messages": msgs, "stream": False}
    if think is not None:
        body["think"] = think
    opts = {}
    if temperature is not None:
        opts["temperature"] = temperature
    if max_tokens is not None:
        opts["num_predict"] = max_tokens
    # Auto-size the context window: Ollama SILENTLY truncates the prompt to the server
    # default (~32k here) — long digests would lose their head without warning. Estimate
    # conservatively at 3 chars/token (markdown/code measures ~3.4; prose ~4) + output
    # headroom, round up to a power-of-two step, cap at 131072 (gpt-oss:20b native;
    # measured 2026-07-12: KV cost at 131k is negligible on MXFP4 MoE, 3/3 needle recall
    # at 52k tokens).
    # image_tokens (local_images' estimate) since 2026-12-14: four page-sized parts of a tall
    # capture are ~11k tokens, more than the 8192 floor, and a short window drops their start.
    est = (len(prompt) // 3 + (len(system) // 3 if system else 0) + (max_tokens or 4096) + 512
           + (image_tokens or 0))
    # The Qwen4 tag carries num_ctx 65536 in its Modelfile. Asking for LESS would make Ollama
    # reload the 35 GB model at a smaller window and could cut a thinking answer short, so for
    # it only a bigger window is ever requested (2026-12-13).
    floor = QWEN4_CTX if model == QWEN4_LOCAL else 8192
    if est > floor:
        ctx = 16384
        while ctx < est and ctx < 131072:
            ctx *= 2
        opts["num_ctx"] = min(ctx, 131072)
        if est > 131072:
            log(f"WARNING: input ~{est} est. tokens exceeds the 131072 num_ctx cap — head will truncate. Split the input or use --backend gemini (1M context).")
    if opts:
        body["options"] = opts
    req = urllib.request.Request("http://localhost:11434/api/chat", method="POST",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=GEN_HTTP_TIMEOUT) as r:
            resp = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "replace")
        if model == QWEN4_LOCAL:
            log(f"ERROR: Ollama HTTP {e.code}: {msg[:300]}. '{model}' is a derived tag: "
                f"ollama pull qwen4:35b-a3b && ollama create {model} -f {QWEN4_MODELFILE}")
        else:
            log(f"ERROR: Ollama HTTP {e.code}: {msg[:300]}. Is '{model}' pulled? Try: ollama pull {model}")
        sys.exit(1)
    except TimeoutError:
        # A READ timeout lands here (a connect timeout is a URLError, below). Until 2026-12-13
        # it escaped as a raw traceback. Measured that day, twice (8.0 and 22.6 GiB free RAM):
        # Ollama held the Qwen4 load while it waited to unload the claude-mem observer
        # (llama3.2:3b-obs), which never went idle; `ollama ps` showed it "Stopping...".
        log(f"ERROR: Ollama gave no answer for '{model}' in {GEN_HTTP_TIMEOUT}s "
            "(SMITH_GEN_TIMEOUT). Check `ollama ps`.")
        if model == QWEN4_LOCAL:
            log("  Usual cause: Ollama is waiting to unload another model (`ollama ps` shows it "
                "'Stopping...', often the claude-mem observer llama3.2:3b-obs) before it loads "
                "the 35 GB Qwen4, and that model never goes idle. It clears when that model "
                "unloads; `ollama stop` does NOT clear it (it only marks the model). Stopping "
                "that model's llama-server runner while a Qwen4 request waits does. Or send "
                "this call to its cloud route with --backend gemini.")
        sys.exit(1)
    except urllib.error.URLError as e:
        log(f"ERROR: can't reach Ollama ({e}). Start it: `ollama serve`, then `ollama pull {model}`.")
        sys.exit(1)
    _note_reported_model(resp)
    global _LAST_FINISH
    _LAST_FINISH = resp.get("done_reason")
    text = resp.get("message", {}).get("content", "")
    thinking = resp.get("message", {}).get("thinking") or ""
    log("\n--- ollama meta ---")
    log(f"backend: ollama  model: {model}  ({_ollama_route_label(model)})")
    pe, ec = resp.get("prompt_eval_count"), resp.get("eval_count")
    if pe is not None or ec is not None:
        log(f"tokens: prompt={pe} output={ec}")
    if think is not None or thinking:
        log(f"think: {'default' if think is None else think}  thinking chars: {len(thinking)}")
    if think is False and thinking:
        # A model that ignores the switch is worse than one without it: the caller
        # believes thinking is off. gpt-oss does exactly this and can return EMPTY content.
        log(f"WARNING: {model} ignored think=false and thought anyway ({len(thinking)} chars); "
            "use a level such as --think low for this model.")
    return text


# --- Code pre-flight (pure stdlib, no model calls) -------------------------------
#
# DESIGN DECISION: SYNTAX-CHECK ONLY, never EXECUTE, by default.
#
# When an offload is a code-generation task, we want to catch obviously-broken
# drafts (syntax errors) at the backend before they reach the orchestrator, so a
# broken draft can be auto-retried or flagged instead of wasting a verify pass.
#
# We do this by PARSING the code (ast.parse), NOT by running it. Running
# model-generated code here would be executing untrusted input on the user's
# machine with the user's privileges, env vars, network, and filesystem — a
# classic arbitrary-code-execution hole. A "draft" can contain anything: an
# `os.system("rm -rf ...")` at import time, a network exfil call, an infinite
# loop, or a crash. ast.parse touches none of that: it only builds the syntax
# tree and reports SyntaxError, with zero side effects. Real execution (sandboxed
# subprocess, resource limits, no network) could be a SEPARATE, EXPLICIT opt-in
# later, but it must default OFF. Syntax-check is the safe, useful 80%: it catches
# the failure mode we actually see from LLM code drafts (truncation, unbalanced
# brackets, stray prose), and it cannot harm the host.

def extract_code(text: str) -> str:
    """Strip a single leading/trailing Markdown code fence if present, else return as-is.

    Handles ```python ... ```, ```py ... ```, and bare ``` ... ``` fences. If the
    text isn't fenced (or is malformed), it's returned unchanged so the caller can
    still attempt to parse it.
    """
    if text is None:
        return ""
    s = text.strip()
    if not s.startswith("```"):
        return text
    lines = s.splitlines()
    # Drop the opening fence line (```python / ```py / ``` plus any info string).
    lines = lines[1:]
    # Drop the closing fence line if the block is properly closed.
    if lines and lines[-1].strip().startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines)


def preflight_python(code: str) -> tuple:
    """Syntax-check (NOT execute) Python source after stripping any code fence.

    Returns (True, "") if it parses cleanly, else (False, "<SyntaxError msg + lineno>").
    """
    src = extract_code(code)
    try:
        ast.parse(src)
        return (True, "")
    except SyntaxError as e:
        msg = e.msg or "invalid syntax"
        line = e.lineno if e.lineno is not None else "?"
        return (False, f"{msg} (line {line})")


# First-person "I did / will do an action" phrases that mark an agentic non-answer
# (the CLI describing a file action instead of returning the requested content).
_ACTION_PHRASES = (
    "i have created", "i have written", "i have implemented", "i have added",
    "i have updated", "i have modified", "i have generated", "i have edited",
    "i created", "i wrote", "i implemented", "i added", "i've created",
    "i've implemented", "i've written", "has been created", "have been created",
    "has been written", "have been written", "has been implemented",
    "i will now", "i'll now", "i will wait", "i am now", "i'll wait",
    "i understand you want", "i understand that you want",
    "let me know if", "if you'd like me to", "if you would like me to",
    "would you like me to", "let me know whether",
)
_FILE_TEST_PHRASES = (
    "already exist", "already exists", "the file", "the files", ".py file",
    "tests pass", "tests passed", "all tests", "test file", "have been verified",
    "has been verified", "and verified",
)
_CODE_TOKENS = (
    "def ", "class ", "import ", "lambda ", "=>", "#include", "</", "/>",
    "::", "->", ":=", "```", "    return ", "\treturn ", "; ", " === ",
)
_DECL_RE = re.compile(
    r"(?m)^\s*(?:function|const|let|var|public|private|static)\s+\w+\s*[(=]")


def _looks_like_content(resp):
    """True if the text carries code/markup/structured substance worth keeping."""
    s = resp.strip()
    low = s.lower()
    if any(tok in low for tok in _CODE_TOKENS):
        return True
    if _DECL_RE.search(s):
        return True
    if (s.startswith("{") and s.rstrip().endswith("}")) or (
            s.startswith("[") and s.rstrip().endswith("]")):
        return True
    if re.search(r"(?m)^\s{0,3}(#{1,6}\s|[-*+]\s|\d+\.\s|\|)", s):
        return True
    return False


def detect_agentic_nonanswer(resp):
    """Flag a Gemini-CLI reply that DESCRIBES AN ACTION instead of containing the requested
    content (e.g. 'I created the file...'). Conservative: tuned for low false positives."""
    if not resp:
        return False
    s = resp.strip()
    if not s:
        return False
    low = s.lower()
    if _looks_like_content(s):
        return False
    if len(s) > 600 or s.count("\n") >= 6:
        return False
    if not any(p in low for p in _ACTION_PHRASES):
        return False
    has_file_test = any(p in low for p in _FILE_TEST_PHRASES)
    starts_with_action = any(low.startswith(p) for p in _ACTION_PHRASES)
    return has_file_test or starts_with_action


def call_gemini_cli(prompt, system, temperature, model, preflight=False):
    """Drive the locally-installed Gemini CLI using its OWN auth (the OAuth/Google login),
    instead of the metered API key. The point: a logged-in CLI runs on your subscription /
    account quota, so you dodge the API free-tier rate limits (429s) entirely.

    By default the GEMINI_API_KEY is hidden from the CLI's environment so it falls back to your
    Google login — run `gemini` once and pick "Login with Google" to set that up. Set
    GEMINI_CLI_USE_API_KEY=1 to let the CLI use the API key instead (defeats the purpose, but
    handy for testing). Text in, text out: --file and --search stay on the `gemini` backend.
    """
    binary = os.environ.get("GEMINI_CLI") or shutil.which("gemini")
    if not binary:
        log("ERROR: gemini CLI not found. Install it (`npm i -g @google/gemini-cli`) or set "
            "GEMINI_CLI=/path/to/gemini.")
        sys.exit(2)
    # The gemini CLI is an agentic CODER: left alone it may try to create files and report on the
    # action instead of returning the content. This directive (plus read-only `plan` mode) pins it
    # to plain text-generation behavior, reliably, across models.
    directive = ("Output only the requested content as plain text. Do not use any tools, and do not "
                 "create, edit, or read files. Do not describe what you did. Return just the answer.")
    body = f"{system}\n\n{prompt}" if system else prompt
    # Always pin a clean model. The CLI's OWN default is a tool-preview model that leaks its
    # tool-use "thinking" into the response field; a plain model returns just the answer. Map our
    # flash/pro aliases (default flash) and pass full CLI model names through unchanged.
    _cli_models = {"flash": "gemini-2.5-flash", "pro": "gemini-2.5-pro",
                   "flash-lite": "gemini-2.5-flash-lite"}
    cli_model = _cli_models.get(model or "flash", model)

    use_key = os.environ.get("GEMINI_CLI_USE_API_KEY", "").lower() in ("1", "true", "yes")
    env = dict(os.environ)
    if not use_key:  # force OAuth/subscription auth by hiding the key from the CLI
        for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            env.pop(k, None)
    # Run in a neutral temp dir so the CLI can't pick up a project's GEMINI.md/context or
    # touch real files (it's also in read-only `plan` mode).
    cwd = os.path.join(tempfile.gettempdir(), "agent-smith-gemini-cli")
    os.makedirs(cwd, exist_ok=True)

    def _invoke(text):
        """Run the CLI once with the given full prompt text; return (answer, mname, toks)."""
        cmd = [binary, "-p", text, "-o", "json", "--skip-trust", "--approval-mode", "plan",
               "-m", cli_model]
        # Deny ALL tools at the policy level — belt-and-suspenders with the directive + read-only
        # `plan` mode. The model then can't go agentic, and denied tools drop from its prompt.
        _policy = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deny_all_tools.toml")
        if os.path.exists(_policy):
            cmd += ["--policy", _policy]
        try:
            out = subprocess.run(cmd, input="", capture_output=True, text=True, env=env,
                                 cwd=cwd, timeout=600)
        except subprocess.TimeoutExpired:
            log("ERROR: gemini CLI timed out (600s).")
            sys.exit(1)
        except OSError as e:
            log(f"ERROR: could not run the gemini CLI at {binary}: {e}")
            sys.exit(1)
        if out.returncode != 0:
            err = (out.stderr or out.stdout or "").strip()
            if "auth method" in err.lower() or "login" in err.lower():
                log("ERROR: the gemini CLI has no login configured for subscription/OAuth use. Run "
                    "`gemini` once and choose 'Login with Google', then retry. (Or set "
                    "GEMINI_CLI_USE_API_KEY=1 to use your API key through the CLI.)")
            else:
                log(f"ERROR: gemini CLI exited {out.returncode}: {err[:500]}")
            sys.exit(1)
        try:
            d = json.loads(out.stdout)
            ans = d.get("response", "")
            stats = d.get("stats", {}).get("models", {})
            mname = next(iter(stats), "default")
            toks = stats.get(mname, {}).get("tokens", {})
        except (json.JSONDecodeError, AttributeError):
            ans, mname, toks = out.stdout.strip(), "default", {}
        return ans, mname, toks

    answer, mname, toks = _invoke(directive + "\n\n" + body)

    # If the CLI returned an agentic non-answer (it described a file action instead of returning the
    # content), retry once with a firmer directive and keep whichever reply isn't a non-answer.
    if detect_agentic_nonanswer(answer):
        log("\n--- gemini-cli: agentic non-answer detected, retrying once ---")
        firmer = ("CRITICAL: Do NOT create, edit, or reference files, and do NOT describe any "
                  "action. Output ONLY the literal requested content as your reply.")
        r_ans, r_mname, r_toks = _invoke(firmer + "\n\n" + directive + "\n\n" + body)
        if not detect_agentic_nonanswer(r_ans):
            answer, mname, toks = r_ans, r_mname, r_toks

    log("\n--- gemini-cli meta ---")
    auth = "API key (via CLI)" if use_key else "OAuth/subscription"
    log(f"backend: gemini-cli  model: {mname}  auth: {auth}  (its own $20 a month cap, "
        f"not the API's rate limit)")
    if toks:
        log(f"tokens: prompt={toks.get('prompt')} total={toks.get('total')} thoughts={toks.get('thoughts')}")

    # Code pre-flight (opt-in): syntax-check the draft; auto-retry ONCE on a syntax error.
    if preflight:
        ok, err = preflight_python(answer)
        if not ok:
            log(f"PREFLIGHT: draft failed Python syntax-check: {err} — retrying once.")
            fix = (f"Your previous output had a syntax error: {err}. "
                   "Return corrected, syntactically valid code only.")
            retry_text = directive + "\n\n" + body + "\n\n" + fix
            answer, mname2, toks2 = _invoke(retry_text)
            if toks2:
                log(f"tokens (retry): prompt={toks2.get('prompt')} total={toks2.get('total')}")
            ok2, err2 = preflight_python(answer)
            if ok2:
                log("PREFLIGHT: retry parses cleanly.")
            else:
                log(f"WARNING: PREFLIGHT still failing after one retry: {err2}. "
                    "Returning the draft anyway — SCRUTINIZE this code before trusting it.")
        else:
            log("PREFLIGHT: draft parses cleanly.")
    return answer


def _subject(prompt, explicit=None, limit=160):
    """Derive a human-readable 'what was this for' line for the ledger.

    The ledger used to record only size/speed/model, so 887 runs were
    indistinguishable after the fact and nothing could be reviewed or routed on
    purpose (found 2026-07-18). An explicit --purpose wins; otherwise take the
    first substantive line of the prompt, which in practice reads like a task
    title. Set SMITH_LOG_PROMPTS=0 to record only explicit purposes.
    """
    if explicit:
        return explicit[:limit]
    if os.environ.get("SMITH_LOG_PROMPTS", "1") in ("0", "false", "no"):
        return None
    for line in (prompt or "").splitlines():
        line = " ".join(line.split())
        # Skip fences/markup-only lines that carry no meaning as a title.
        if len(line) > 12 and not line.startswith(("```", "#", "<", "-", "*", "|")):
            return line[:limit]
    return " ".join((prompt or "").split())[:limit] or None


def _unreviewed_count(path):
    """How many REVIEWABLE runs still have no verdict — mirrors usage_report.py's
    run_key/is_benchmark/is_reviewable logic. Benchmarks, smoke checks, and
    pre-2026-07-18 rows (no stored purpose) can never be verdicted, so counting
    them turned the nag into noise: it read 859 when the real queue was 58.
    Swallows all errors — this is a nag, never allowed to break a real run."""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import grades  # the run identity verdict.py and the reports use (run_id, or ts+script+model)
        runs, grade_rows, _ = grades.read(path)
        seen = grades.latest(grade_rows)
        # Gym runs stay IN: an eval is not fleet usage, but it is still
        # gradeable evidence, so usage_report keeps it in the review queue.
        return sum(1 for r in runs
                   if r.get("script") != "cascade-attempt" and r.get("tag") != "smoke"
                   and (r.get("purpose") or r.get("task") or r.get("tag"))
                   and grades.grade_of(seen, r) is None)
    except Exception:
        return None


def _archive_output(ledger_path, rec, text):
    """Save a run's output next to the ledger so it can actually be reviewed later.

    The loop demanded a verdict on every run but the tool never stored what to
    judge — so 58 runs aged into permanently unreviewable (found 2026-07-28).
    Outputs land in data/outputs/<date>/<ts>-<script>-<model>.txt and the row
    carries the path. SMITH_NO_ARCHIVE=1 opts out (e.g. sensitive content).

    ts has only seconds resolution, so parallel runs of one model can finish in the
    same second. The file is created exclusively and a taken name gets -2, -3...:
    with "w" the second run overwrote the first, and both rows named the survivor
    (found 2026-10-28 by the Lab 06 regrade, which had to set such a run aside).
    """
    if not text or os.environ.get("SMITH_NO_ARCHIVE") in ("1", "true", "yes"):
        return None
    try:
        ts = rec.get("ts", "")
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", f"{ts}-{rec.get('script')}-{rec.get('model')}")
        d = os.path.join(os.path.dirname(ledger_path), "outputs", ts[:10] or "undated")
        os.makedirs(d, exist_ok=True)
        base = os.path.join(d, safe[:150])
        fp, n = base + ".txt", 1
        while True:
            try:
                fh = open(fp, "x")
                break
            except FileExistsError:
                n += 1
                fp = f"{base}-{n}.txt"
        with fh:
            fh.write(text[:1_000_000])
        return os.path.relpath(fp, os.path.dirname(ledger_path))
    except Exception:
        return None


# ---- inputs: keep what a run was GIVEN, beside what it said ---------------------------------------
# 2026-11-07: a doc-format grade can be backed by proof_doc.py --source DRAFT, but only while the draft
# exists. Over the 10 goods checked that day, 8 drafts were gone (4 deleted, 4 piped on stdin and never
# saved) and the other 2 had changed. The output was archived; its input never was. So piped stdin and
# --file inputs are copied to data/outputs/<date>/<run>.in/ and the row names them in `inputs`.
# Text only, and never truncated: a cut draft would make a false proof, so an input over the cap is
# recorded (size, sha256) and not copied. Binary files (PDFs, images, audio) are recorded, not copied.
# Same opt-out as the output: SMITH_NO_ARCHIVE=1 (nothing is even read). SMITH_ARCHIVE_INPUTS=0 stops
# only this. Not covered: an inline prompt argument, --batch, --cascade.
INPUT_MAX_BYTES = 1_000_000     # one input; the output archive caps at the same size
INPUT_MAX_ITEMS = 8             # inputs kept per run; the rest are recorded, not copied
INPUT_HASH_MAX = 200_000_000    # a file bigger than this is recorded without a hash
_INPUTS = []                    # set once per run by _note_inputs(), read by _ledger()


def _read_stdin():
    """Piped stdin, or "" at a terminal. A background shell's stdin is a socket that never
    closes, so a run given only a prompt argument blocks in read() with nothing on stderr: seen
    2026-11-07, 9 minutes that looked like a slow API. No timeout (a slow producer may send its
    first byte minutes later); after SMITH_STDIN_WAIT_NOTICE seconds (default 10) of no data and
    no EOF, it says so once, and keeps waiting."""
    if sys.stdin.isatty():
        return ""
    try:
        import select
        wait = float(os.environ.get("SMITH_STDIN_WAIT_NOTICE") or 10)
        if not select.select([sys.stdin], [], [], wait)[0]:
            log(f"[stdin] waiting for piped input: no data and no EOF after {wait:g} s. If nothing "
                f"is being piped in, this waits forever: run with < /dev/null.")
    except (ValueError, OSError, TypeError):    # no fileno (a test's StringIO) or no select
        pass
    return sys.stdin.read()


def _inputs_enabled():
    return (os.environ.get("SMITH_NO_ARCHIVE") not in ("1", "true", "yes")
            and os.environ.get("SMITH_ARCHIVE_INPUTS") != "0")


def _note_inputs(stdin_text, files, record=True, stdin_is_prompt=False):
    """Remember this run's inputs for _ledger(). Always clears what an earlier run left; reads
    nothing when archiving is off. Provenance must never break a call, so it swallows everything.
    `stdin_is_prompt`: no prompt argument was given, so stdin carries the instructions too; the
    stdin row says so (role prompt, else data), because a proof that compares a page against its
    draft needs the draft alone (proof_doc.py --source, run by verdict.py)."""
    global _INPUTS
    _INPUTS = []
    if not record or not _inputs_enabled():
        return
    try:
        items = []
        if stdin_text and stdin_text.strip():
            raw = stdin_text.encode("utf-8", "surrogateescape")
            items.append({"kind": "stdin", "name": "stdin", "bytes": len(raw),
                          "role": "prompt" if stdin_is_prompt else "data",
                          "sha256": hashlib.sha256(raw).hexdigest(),
                          "data": raw if len(raw) <= INPUT_MAX_BYTES else None,
                          "why": None if len(raw) <= INPUT_MAX_BYTES else "too large"})
        for fp in files or []:
            it = {"kind": "file", "name": os.path.basename(fp) or "file", "bytes": None,
                  "sha256": None, "data": None, "why": None}
            try:
                size = os.path.getsize(fp)
                it["bytes"] = size
                if size <= INPUT_HASH_MAX:
                    h = hashlib.sha256()
                    head = b""
                    with open(fp, "rb") as fh:
                        while True:
                            chunk = fh.read(1 << 20)
                            if not chunk:
                                break
                            if len(head) <= INPUT_MAX_BYTES:
                                head += chunk
                            h.update(chunk)
                    it["sha256"] = h.hexdigest()
                    if size > INPUT_MAX_BYTES:
                        it["why"] = "too large"
                    elif b"\0" in head:
                        it["why"] = "binary"
                    else:
                        try:
                            head.decode("utf-8")
                            it["data"] = head
                        except UnicodeDecodeError:
                            it["why"] = "binary"
                else:
                    it["why"] = "too large"
            except OSError:
                it["why"] = "unreadable"
            items.append(it)
        for i, it in enumerate(items):
            if i >= INPUT_MAX_ITEMS and it["data"] is not None:
                it["data"], it["why"] = None, "limit"
        _INPUTS = items
    except Exception:  # noqa: BLE001
        _INPUTS = []


def _archive_inputs(ledger_path, output_rel):
    """Copy the noted inputs next to the archived output <stem>.txt, into <stem>.in/. Returns the
    `inputs` list for the ledger row (paths relative to the ledger folder), or None."""
    if not _INPUTS or not output_rel:
        return None
    try:
        root = os.path.dirname(ledger_path)
        stem = output_rel[:-4] if output_rel.endswith(".txt") else output_rel
        d = os.path.join(root, stem + ".in")
        rows, copied = [], 0
        for i, it in enumerate(_INPUTS, 1):
            row = {"kind": it["kind"], "name": it["name"], "bytes": it["bytes"], "sha256": it["sha256"]}
            if it.get("role"):
                row["role"] = it["role"]
            if it["data"] is not None:
                os.makedirs(d, exist_ok=True)
                safe = "stdin.txt" if it["kind"] == "stdin" else \
                    f"file-{i}-" + re.sub(r"[^A-Za-z0-9._-]", "_", it["name"])[:80]
                fp = os.path.join(d, safe)
                with open(fp, "wb") as fh:
                    fh.write(it["data"])
                row["archived"] = os.path.relpath(fp, root)
                copied += 1
            else:
                row["why"] = it["why"] or "not kept"
            rows.append(row)
        if copied:
            log(f"[inputs] kept {copied} input cop{'y' if copied == 1 else 'ies'} beside the output "
                f"({os.path.relpath(d, root)}); SMITH_NO_ARCHIVE=1 or SMITH_ARCHIVE_INPUTS=0 stops this")
        return rows
    except Exception:  # noqa: BLE001
        return None


# What the endpoint SAID it ran, as opposed to what we asked for. Set by whichever
# backend actually made the call; consumed by _ledger().
#
# 2026-08-14: z.ai rolled GLM-5.3 out to every Coding Plan subscriber and retired 5.2 in
# place — asking for `glm-5.2` now returns `glm-5.3`. The ledger recorded the REQUESTED
# name, so every code-draft/long-digest delegation kept logging "glm-5.2" while running on
# a different model, and the 27/27 gym sweep that earned that route describes a model the
# account can no longer call. Same failure class as fleet_check.py's "ollama pull updates
# weights in place" — but on a cloud lane, where nothing was watching.
_REPORTED_MODEL = None

# Why the last openai-compat / ollama call stopped ("stop", "length", ...). A side channel
# like _REPORTED_MODEL: the call functions return only text, and the cascade needs to tell a
# truncated answer from a finished one. Set by the backend that ran, read by run_cascade().
_LAST_FINISH = None


def _note_reported_model(resp):
    """Record the model an OpenAI-compatible / Ollama response claims to be."""
    global _REPORTED_MODEL
    try:
        _REPORTED_MODEL = (resp or {}).get("model") or None
    except Exception:  # noqa: BLE001 — provenance must never break a call
        _REPORTED_MODEL = None


# ---- --json: keep the first complete JSON value ------------------------------------------------
# Measured 2026-11-07 on 7,994 archived JSON-looking answers: classify @ glm-5.3 returned 116 of
# 2,755 that did not parse, and the first reading of that number was WRONG. 81 are an intentional
# row format (`[0,"ADS","H"],[1,"PERSONAL","H"],...`, valid once wrapped in [ ]); "keep the first
# value" would have kept ONE row and deleted the rest. Only 10 are a complete object followed by a
# corrupted fragment of another answer (`ame plug-ins, and sessions sounding exactly the same..."}`);
# 23 have unescaped quotes inside a string and 2 are truncated. So this trims only when what
# follows the first complete object/array contains no other JSON value, and touches nothing else.
# It never fishes a value out of prose and never completes a truncated one.
_JSON_DEC = json.JSONDecoder()
JSON_DROP_PREVIEW = 160     # chars of the dropped text kept in the ledger row
JSON_SCAN_MAX = 200         # bracket positions checked for a SECOND json value before assuming one


def _fence_inner(t):
    m = re.match(r"^```[A-Za-z0-9_-]*[ \t]*\n(.*?)\n?```\s*$", t, re.S)
    return m.group(1) if m else None


def _has_json_value(rest):
    """True if ANOTHER complete JSON object/array starts anywhere in `rest`. Conservative: more
    than JSON_SCAN_MAX candidate positions counts as yes, so a doubt never deletes data (81 of the
    measured cases were rows in a row, and 3 were a first object followed by 27 KB of further
    valid objects)."""
    for n, m in enumerate(re.finditer(r"[\{\[]", rest), 1):
        if n > JSON_SCAN_MAX:
            return True
        try:
            val, _ = _JSON_DEC.raw_decode(rest, m.start())
        except ValueError:
            continue
        if isinstance(val, (dict, list)):
            return True
    return False


def _json_pass(text, want, trim):
    """(text to deliver, ledger fields) for a single-run answer.

    json_status is one of
      ok         the whole answer parses as JSON
      fenced     it parses once a code fence is peeled off; delivered UNCHANGED (callers match fences)
      trimmed    a complete object/array opens the answer and non-JSON text follows: only the value
                 is delivered (needs want and trim)
      trimmable  the same, but delivered unchanged because --json was not given (or the switch is off)
      multiple   a complete value is followed by ANOTHER valid JSON value: never trimmed
      malformed  anything else (truncated, broken quoting, prose): delivered unchanged
    Runs that did not ask for JSON and do not look like it get no fields at all. json_flag says
    whether --json/--schema was given, so the ledger can show which callers would benefit."""
    t = (text or "").strip()
    flag = {"json_flag": bool(want)}
    if not t:
        return text, ({"json_status": "malformed", **flag} if want else {})
    starts = t.startswith(("{", "["))
    try:
        json.loads(t)
        return text, ({"json_status": "ok", **flag} if (want or starts) else {})
    except ValueError:
        pass
    inner = _fence_inner(t) if t.startswith("```") else None
    if inner is not None:
        try:
            json.loads(inner)
            return text, {"json_status": "fenced", **flag}
        except ValueError:
            pass
    if starts:
        try:
            val, end = _JSON_DEC.raw_decode(t)
        except ValueError:
            return text, {"json_status": "malformed", **flag}
        rest = t[end:].strip()
        if isinstance(val, (dict, list)) and rest:
            if _has_json_value(rest):
                return text, {"json_status": "multiple", **flag}
            info = {"json_dropped_chars": len(rest), "json_dropped": rest[:JSON_DROP_PREVIEW], **flag}
            if want and trim:
                return t[:end], {"json_status": "trimmed", **info}
            return text, {"json_status": "trimmable", **info}
    return text, ({"json_status": "malformed", **flag} if (want or starts) else {})


def _json_deliver(text, args):
    """(text to print and archive, extra ledger fields, the raw text when it was trimmed else None).
    SMITH_JSON_TRIM=0 turns the trim off; the status is still recorded."""
    want = bool(getattr(args, "json", False) or getattr(args, "schema", None))
    out, info = _json_pass(text, want, os.environ.get("SMITH_JSON_TRIM", "1") != "0")
    st = info.get("json_status")
    if st == "trimmed":
        log(f"[json] kept the first complete JSON value and dropped {info['json_dropped_chars']} chars "
            f"of non-JSON text after it ({info['json_dropped'][:60]!r}). The raw answer is archived "
            f"as output_file_raw.")
    elif st == "trimmable":
        log(f"[json] note: {info['json_dropped_chars']} chars of non-JSON text follow a complete JSON "
            f"value; delivered unchanged (--json would drop them).")
    elif want and st == "multiple":
        log("[json] note: the answer holds several JSON values in a row (rows without outer "
            "brackets, or a second object); delivered unchanged.")
    elif want and st == "malformed":
        log("[json] WARNING: --json was given but the answer is not valid JSON (truncated, broken "
            "quoting or prose); delivered unchanged.")
    return out, info, (text if st == "trimmed" else None)


def _ledger(rec, output=None, raw_output=None):
    """Append one usage record to the skill's data/usage.jsonl (SMITH_LEDGER overrides).

    The `model` field is the model that ACTUALLY RAN whenever the endpoint reports one —
    not the string we asked for. Routing weights and verdicts key on this field, so a
    silent server-side swap must not be able to accrue trust under the old name.

    Progress tracking only — must never affect the run, so it swallows everything.
    `output` is the run's answer text; it gets archived for later review."""
    try:
        served = _REPORTED_MODEL
        asked = rec.get("model")
        if served and asked and served != asked:
            rec["model"] = served
            rec["model_requested"] = asked
            rec["model_swapped"] = True
            log(f"WARNING: endpoint served '{served}' but '{asked}' was requested — "
                f"ledger is recording the SERVED model. Trust earned by '{asked}' does "
                f"not transfer.")
        elif served and not asked:
            rec["model"] = served
    except Exception:  # noqa: BLE001
        pass
    try:
        import datetime
        import uuid
        # run_id names this row alone: ts has only seconds resolution, so parallel runs of one
        # model can share ts, script and model, and verdict.py --run-id grades one of them.
        rec = {"ts": datetime.datetime.now().isoformat(timespec="seconds"),
               "run_id": uuid.uuid4().hex[:12], **rec}
        rec.setdefault("project", os.path.basename(os.getcwd()) or None)
        path = os.environ.get("SMITH_LEDGER") or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data", "usage.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        saved = _archive_output(path, rec, output)
        if saved:
            rec["output_file"] = saved
            if rec.get("script") == "gemini":
                kept = _archive_inputs(path, saved)
                if kept:
                    rec["inputs"] = kept
        if raw_output:      # the answer as the model returned it, when --json delivered less of it
            saved_raw = _archive_output(path, dict(rec, script=f"{rec.get('script')}-raw"), raw_output)
            if saved_raw:
                rec["output_file_raw"] = saved_raw
        with open(path, "a") as f:
            f.write(json.dumps(rec) + "\n")
        # Only nag on rows that are themselves reviewable — a witness/verdict row
        # would otherwise double-print the same reminder after a single run.
        if rec.get("script") not in ("witness", "verdict", "cascade-attempt"):
            n = _unreviewed_count(path)
            if n:
                log(f"[review] {n} run{'s' if n != 1 else ''} awaiting verdict — "
                    f"verdict.py good|bad \"why\" --tag {rec.get('tag') or 'SHAPE'}")
    except Exception:
        pass


def call_openai_compat(prompt, system, temperature, model, max_tokens, base_url,
                       search=False, reasoning_effort=None):
    """Any OpenAI-compatible /chat/completions endpoint: Groq, Cerebras, OpenRouter,
    GitHub Models, xAI — or local servers (ollama's /v1, mlx_lm server, LM Studio).
    Auth = Bearer OPENAI_API_KEY if set (local servers usually need none).

    search=True attaches z.ai's `web_search` tool (z.ai endpoints only). Probed
    2026-08-10 on the Coding Plan endpoint: HTTP 200, finish_reason=stop, five
    real ref_N links. The pay-per-token `zai` alias answers 1113 "insufficient
    balance", so the flat-rate coding lane is the only working z.ai route."""
    BASE_ALIASES = {"groq": "https://api.groq.com/openai/v1",
                    "openrouter": "https://openrouter.ai/api/v1",
                    "openai": "https://api.openai.com/v1",
                    "ollama": "http://localhost:11434/v1",
                    # z.ai (Zhipu) — OpenAI-compatible. Verified 2026-07-28.
                    "zai": "https://api.z.ai/api/paas/v4",
                    # z.ai GLM Coding Plan (subscribed 2026-07-28, $18/mo flat) — separate
                    # endpoint, separate quota from the pay-per-token "zai" alias above.
                    # ZAI_API_KEY authenticates both (same account key, per z.ai docs).
                    "zai-coding": "https://api.z.ai/api/coding/paas/v4",
                    # Cloudflare Workers AI — needs CF_ACCOUNT_ID (32-hex) in the env.
                    "cloudflare": "https://api.cloudflare.com/client/v4/accounts/"
                                  + (os.environ.get("CF_ACCOUNT_ID") or "MISSING_CF_ACCOUNT_ID")
                                  + "/ai/v1"}
    base = base_url or os.environ.get("OPENAI_BASE_URL") or ""
    base = BASE_ALIASES.get(base, base).rstrip("/")
    if not base:
        log("ERROR: --backend openai needs --base-url or OPENAI_BASE_URL "
            "(shorthands: groq | openrouter | ollama | zai | cloudflare — "
            "or a full .../v1 URL).")
        sys.exit(2)
    if "MISSING_CF_ACCOUNT_ID" in base:
        log("ERROR: --base-url cloudflare needs CF_ACCOUNT_ID set (32-hex, from the "
            "Cloudflare dashboard — a numeric id is NOT an account id).")
        sys.exit(2)
    if not model:
        log("ERROR: --backend openai needs --model (endpoint-specific, e.g. "
            "openai/gpt-oss-120b on Groq).")
        sys.exit(2)
    msgs = ([{"role": "system", "content": system}] if system else [])
    msgs.append({"role": "user", "content": prompt})
    body = {"model": model, "messages": msgs}
    if temperature is not None:
        body["temperature"] = temperature
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if reasoning_effort is None and _is_zai_base(base) and str(model).startswith("glm-5.4"):
        # 2026-12-20: every z.ai route is glm-5.4, and at z.ai's default (max) it ran away
        # (3 of 4 runs EMPTY, 11-27). A call that names no effort gets low; --think wins.
        reasoning_effort = "low"
        log("[zai] glm-5.4 with no --think: sending reasoning_effort=low (z.ai's default max "
            "ran away)")
    if reasoning_effort is not None:
        # z.ai's field (see ZAI_EFFORTS). Other OpenAI-compatible hosts spell reasoning
        # control differently, so refuse rather than send a field they may silently drop.
        if not _is_zai_base(base) or reasoning_effort not in ZAI_EFFORTS:
            log(f"ERROR: reasoning_effort={reasoning_effort!r} is z.ai-only, one of "
                f"{'|'.join(ZAI_EFFORTS)} (got base {base}).")
            sys.exit(2)
        body["reasoning_effort"] = reasoning_effort
    if search:
        if "z.ai" not in base and "bigmodel.cn" not in base:
            log("ERROR: --search on the openai backend is z.ai-only "
                "(--base-url zai-coding). Other endpoints have no web_search tool.")
            sys.exit(2)
        body["tools"] = [{"type": "web_search",
                          "web_search": {"enable": "True",
                                         "search_engine": "search-prime",
                                         "search_result": "True",
                                         "count": "5",
                                         "content_size": "high"}}]
        # Grounded answers cite, so they run long — and GLM spends most of the
        # budget on a hidden reasoning channel BEFORE writing content (probed
        # 2026-08-10: 872 of 981 completion tokens were reasoning). A caller's
        # default max_tokens is what produced the 2026-08-04 double-EMPTY, so
        # floor it here rather than trusting the call site.
        if body.get("max_tokens", 0) < SEARCH_MIN_TOKENS:
            body["max_tokens"] = SEARCH_MIN_TOKENS
    # Cloudflare-fronted APIs (e.g. Groq) 403 urllib's default UA — send a real one.
    headers = {"Content-Type": "application/json", "User-Agent": "agent-smith/1.4"}
    key = os.environ.get("OPENAI_API_KEY")
    if "groq.com" in base:
        key = os.environ.get("GROQ_API_KEY") or key
    elif "z.ai" in base or "bigmodel.cn" in base:
        key = os.environ.get("ZAI_API_KEY") or key
    elif "api.cloudflare.com" in base:
        key = os.environ.get("CF_API_TOKEN") or key
    elif "openrouter.ai" in base:
        key = os.environ.get("OPENROUTER_API_KEY") or key
    if key:
        headers["Authorization"] = f"Bearer {key}"
    resp = None
    for attempt in range(3):
        req = urllib.request.Request(f"{base}/chat/completions", method="POST",
                                     data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                resp = json.loads(r.read().decode())
            break
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:300]
            if e.code == 429 and attempt == 0 and _is_zai_base(base):
                # z.ai's 429 is either its concurrency limit (1302, passes in
                # seconds) or a used-up plan window (lasts hours). Ask the plan
                # once; only the first is worth the backoff.
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                import zai_quota
                out = zai_quota.check_429(os.environ.get("ZAI_API_KEY"))
                if out:
                    log(f"ERROR: {out}\n  z.ai said: {msg}")
                    sys.exit(1)
            if e.code in (429, 500, 502, 503) and attempt < 2:
                wait = 4 * (attempt + 1)
                log(f"HTTP {e.code} from endpoint (free tiers rate-limit); retry in {wait}s ...")
                time.sleep(wait)
                continue
            log(f"ERROR: {base} HTTP {e.code}: {msg}")
            sys.exit(1)
        except urllib.error.URLError as e:
            log(f"ERROR: can't reach {base} ({e}).")
            sys.exit(1)
    _note_reported_model(resp)
    global _LAST_FINISH
    choice = (resp.get("choices") or [{}])[0]
    _LAST_FINISH = choice.get("finish_reason")
    msg = choice.get("message", {}) or {}
    text = msg.get("content", "") or ""
    u = resp.get("usage") or {}
    log("\n--- openai-compat meta ---")
    served = resp.get("model")
    log(f"endpoint: {base}  model: {model}"
        + (f"  SERVED: {served}" if served and served != model else "")
        + ("  auth: bearer" if key else "  auth: none"))
    if u:
        log(f"tokens: prompt={u.get('prompt_tokens')} output={u.get('completion_tokens')}")
    if search:
        # z.ai has shipped the refs under several containers; check all of them
        # rather than trusting one shape.
        refs = (resp.get("web_search") or msg.get("web_search")
                or resp.get("references") or [])
        if refs:
            log("sources:")
            for r_ in refs:
                when = r_.get("publish_date") or ""
                log(f"  - [{r_.get('refer') or '?'}] {r_.get('title') or '(untitled)'}"
                    + (f"  ({when})" if when else ""))
                log(f"      {r_.get('link') or r_.get('url') or '(no link)'}")
        else:
            log("sources: (none returned — z.ai may not have searched; treat the "
                "answer as UNGROUNDED)")
    # Reasoning models (glm-4.5-flash, gpt-oss, …) spend the budget on a hidden
    # reasoning channel FIRST and only then write `content`. Too small a --max-tokens
    # returns HTTP 200 with an EMPTY answer — success-shaped failure, the kind that
    # lands in the ledger as `ok`. Say so loudly instead. (Measured 2026-07-28:
    # glm-4.5-flash burned all 300 tokens reasoning; 3000 produced a full answer.)
    if not text.strip():
        why = []
        if msg.get("reasoning_content"):
            why.append(f"{len(msg['reasoning_content'])} chars went to reasoning_content")
        if choice.get("finish_reason") == "length":
            why.append("finish_reason=length (budget exhausted)")
        log(f"WARNING: empty content from {model}"
            + (f" — {'; '.join(why)}. Raise --max-tokens." if why
               else f" (finish_reason={choice.get('finish_reason')})."))
    return text


def _normalize_output(text):
    """Normalize a model output for consensus comparison: strip, casefold, and
    collapse every internal whitespace run to a single space."""
    return re.sub(r"\s+", " ", (text or "").strip().casefold())


def _witness_due(primary_model):
    """FSRS-style witness scheduling: trust has a forgetting curve. The re-verification
    interval for a model GROWS with its streak of consecutive witness agreements
    (interval = BASE * 2^streak runs, capped) and COLLAPSES back to BASE on any witness
    disagreement or verified-bad verdict. Verification never reaches zero; stable routes
    just earn longer intervals. Env: SMITH_WITNESS_BASE (default 4), SMITH_WITNESS_CAP
    (default 256). Setting SMITH_WITNESS_RATE switches back to legacy flat-rate sampling."""
    rate_env = os.environ.get("SMITH_WITNESS_RATE")
    if rate_env is not None:  # legacy/explicit flat-rate mode
        import random
        r = float(rate_env)
        return r > 0 and random.random() < r
    base = max(1, int(os.environ.get("SMITH_WITNESS_BASE", "4")))
    cap = int(os.environ.get("SMITH_WITNESS_CAP", "256"))
    path = os.environ.get("SMITH_LEDGER") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "usage.jsonl")
    if not os.path.isfile(path):
        return True  # no history: witness the first run
    from collections import deque
    rows = []
    with open(path) as f:
        for line in deque(f, maxlen=2000):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                rows.append(r)
    streak, runs_since, seen_witness = 0, 0, False
    for r in reversed(rows):
        s = r.get("script")
        if s == "witness" and r.get("primary_model") == primary_model:
            seen_witness = True
            if r.get("agree"):
                streak += 1
            else:
                break  # disagreement: curve resets here
        elif (s == "verdict" and r.get("ref_model") == primary_model
              and r.get("verdict") == "bad"):
            break  # verified-bad: curve resets here
        elif s not in ("witness", "verdict") and r.get("model") == primary_model:
            if not seen_witness:
                runs_since += 1
    if not seen_witness:
        return True  # model never witnessed
    # NOTE: the current run's ledger row is appended BEFORE this check, so
    # runs_since already counts it — compare directly, no +1.
    return runs_since >= min(base * (2 ** streak), cap)


def _witness(prompt, system, primary_model, primary_text, images, context):
    """Drift sensor (witness verification): silently re-run a DUE local call on a
    second model and compare. Trust is continuously re-earned — see _witness_due for
    the forgetting-curve schedule. Local-only (free), fail-safe, and a disagreement
    is a SIGNAL for review logged to the ledger, never an auto-verdict (the witness
    may be the wrong one). SMITH_WITNESS_MODEL sets the witness (no default since 2026-11-28)."""
    try:
        if images or not _witness_due(primary_model):
            return
        norm = " ".join((primary_text or "").split())
        if not norm or len(norm) > 280:
            return  # only short structured outputs compare meaningfully
        # The witness has to be a model that is actually installed and differs from the
        # primary. gemma4:26b went 2026-08-16, qwen3-coder:30b 2026-09-22, and gpt-oss:20b +
        # llama3.1:8b 2026-11-28, leaving only llama3.2:3b (the tiny floor). So there is no
        # default witness now: it runs only when SMITH_WITNESS_MODEL names one.
        wmodel = os.environ.get("SMITH_WITNESS_MODEL")
        if not wmodel or wmodel == primary_model:
            return
        wtext = call_ollama(prompt, system, 0.0, wmodel, None)
        agree = _outputs_agree(primary_text, wtext)
        _ledger({"script": "witness", "primary_model": primary_model,
                 "witness_model": wmodel, "agree": agree, "context": context,
                 "primary_out": norm[:120],
                 "witness_out": " ".join((wtext or "").split())[:120]})
        if not agree:
            log(f"[witness] DRIFT SIGNAL: {wmodel} disagrees with {primary_model} "
                f"({context}) — review recommended; see ledger.")
    except (Exception, SystemExit):  # witness must never harm the primary run
        pass


def _strip_fences(text):
    """Drop a wrapping markdown code fence. Whether a model wraps its answer in
    ```python is a formatting habit, not a disagreement."""
    return _split_fence(text)[0]


def _split_fence(text):
    """(body, language_tag_or_None). The fence's tag is the most reliable
    language signal available, so it is captured rather than discarded."""
    t = (text or "").strip()
    m = re.match(r"^```([a-zA-Z0-9_.+-]*)[ \t]*\r?\n(.*?)```\s*$", t, re.DOTALL)
    if not m:
        return t, None
    return m.group(2).strip(), (m.group(1).strip().lower() or None)


# Fence tag -> tree-sitter grammar name. Only the languages this fleet actually
# drafts; the pack ships 306, but guessing beyond what we use buys nothing.
_TS_LANGS = {
    "swift": "swift", "js": "javascript", "javascript": "javascript",
    "jsx": "javascript", "ts": "typescript", "typescript": "typescript",
    "tsx": "tsx", "go": "go", "rust": "rust", "rs": "rust", "java": "java",
    "c": "c", "cpp": "cpp", "c++": "cpp", "objc": "objc", "kotlin": "kotlin",
    "ruby": "ruby", "rb": "ruby", "php": "php", "bash": "bash", "sh": "bash",
    "zsh": "bash", "html": "html", "css": "css", "json": "json",
    "yaml": "yaml", "yml": "yaml", "toml": "toml", "sql": "sql",
    "dockerfile": "dockerfile", "lua": "lua", "scala": "scala",
}
# Tried in order when there is no fence tag. Deliberately short: each attempt
# is a full parse, and a wrong-language parse must be REJECTED (below), not
# silently accepted.
_TS_SNIFF = ("swift", "typescript", "javascript", "go", "rust", "json", "yaml")

# Delimiters carrying no meaning beyond what the tree shape already encodes.
# Everything else anonymous (operators, keywords) IS meaning and is kept.
_TS_PUNCT = frozenset({";", ",", "{", "}", "(", ")", "[", "]", ":", "\n"})


def _ts_skeleton(text, lang_tag=None):
    """Structural fingerprint of NON-Python source via tree-sitter, or None.

    Python has a stdlib AST and needs no dependency, so it is handled by
    _py_skeleton. Everything else previously fell through to exact-match, which
    is the bug that pinned the witness at 18% agreement — a reformatted Swift
    draft or a moved JS semicolon read as drift. The fleet drafts Swift,
    TypeScript, YAML and Dockerfiles routinely, so that fallback covered real
    traffic (found 2026-07-20).

    tree-sitter is OPTIONAL. agent-smith's zero-dependency guarantee holds: if
    the packages are absent this returns None and behaviour is exactly what it
    was. Enable with:  pip install tree-sitter tree-sitter-language-pack
    """
    if not (text or "").strip():
        return None
    try:
        from tree_sitter_language_pack import get_parser
    except Exception:  # noqa: BLE001 — absent/broken dep must never matter
        return None

    names = ([_TS_LANGS[lang_tag]] if lang_tag and lang_tag in _TS_LANGS
             else list(_TS_SNIFF))
    src = text.encode("utf-8", "replace")
    for name in names:
        try:
            tree = get_parser(name).parse(src)
        except Exception:  # noqa: BLE001 — grammar missing for this language
            continue
        # tree-sitter is ERROR-TOLERANT: it returns a tree for nonsense input
        # rather than raising. Without this check two unrelated blobs could
        # both "parse" and compare structurally similar, so a tree carrying any
        # error is treated as not-this-language.
        if tree.root_node.has_error:
            continue
        out = []

        def walk(node):
            t = node.type
            if "comment" in t:  # prose, not structure
                return
            if node.child_count == 0:
                # Leaf: keep its text so renamed identifiers still count as drift.
                out.append(f"{t}:{node.text.decode('utf-8', 'replace')}")
                return
            out.append(t)
            # ALL children, not just named ones: operators (+ - == &&) and
            # keywords (const/let/func) are ANONYMOUS nodes in tree-sitter, so
            # walking named_children silently dropped them and made `a + b`
            # compare equal to `a - b` — a false AGREEMENT, which is the
            # dangerous direction for a drift sensor. Pure delimiters stay
            # excluded: they carry no meaning the tree shape doesn't already
            # encode, and counting `;` would resurrect the semicolon false drift.
            for ch in node.children:
                if ch.is_named:
                    walk(ch)
                elif ch.type not in _TS_PUNCT:
                    out.append(f"op:{ch.type}")

        try:
            walk(tree.root_node)
        except RecursionError:
            return None
        return f"{name}\n" + "\n".join(out)
    return None


def _py_skeleton(text):
    """Structural fingerprint of Python source, or None if it isn't parseable.

    Normalizes away the things two models legitimately differ on without either
    being wrong: formatting, comments, docstrings, and type annotations. What
    survives is the actual structure — names, control flow, operations.
    """
    try:
        import ast
        tree = ast.parse(text)
    except (SyntaxError, ValueError, MemoryError, RecursionError):
        return None
    try:
        import ast
        for node in ast.walk(tree):
            # Type hints are style, not behavior.
            if isinstance(node, ast.arg):
                node.annotation = None
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                node.returns = None
            if isinstance(node, ast.AnnAssign):
                node.annotation = ast.Name(id="_", ctx=ast.Load())
            # Docstrings are prose; two correct answers word them differently.
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)) and getattr(node, "body", None):
                first = node.body[0]
                if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str) and len(node.body) > 1):
                    node.body = node.body[1:]
        return ast.dump(tree, annotate_fields=True, include_attributes=False)
    except Exception:  # noqa: BLE001 — a sensor must never raise
        return None


def _outputs_agree(a, b):
    """True when two model outputs agree.

    Exact-match after normalization is right for the SHORT structured outputs
    this was built for (classify/extract). It is WRONG for code: it was applied
    to one-shot code generation and reported drift for markdown fences and type
    hints, so the sensor sat at 18% agreement, every model's trust streak stayed
    pinned at 0, and the FSRS interval never grew (found 2026-07-18). When both
    sides are parseable Python, compare structure instead.
    """
    a_s, a_lang = _split_fence(a)
    b_s, b_lang = _split_fence(b)
    if _normalize_output(a_s) == _normalize_output(b_s):
        return True
    ska, skb = _py_skeleton(a_s), _py_skeleton(b_s)
    if ska is not None and skb is not None:
        return ska == skb
    # Non-Python code: same structural comparison via tree-sitter when it is
    # installed. Falls through to the old exact-match result when it is not, so
    # the zero-dependency path is unchanged.
    tsa = _ts_skeleton(a_s, a_lang or b_lang)
    tsb = _ts_skeleton(b_s, b_lang or a_lang)
    if tsa is not None and tsb is not None:
        return tsa == tsb
    return False


def run_batch(args, prompt):
    """--batch MANIFEST: run one prompt over many files on the LOCAL backend, writing one
    output file per item — Claude stays out of the per-item loop entirely (zero tokens/item).
    Manifest = one input path per line (# comments / blank lines skipped). Images
    (png/jpg/jpeg/gif/webp) attach as vision input (auto-picks VISION_LOCAL); other files are
    read as text (first 24K chars) and appended to the prompt. Per-item results land in
    --out-dir as <name>.out.txt; ONE JSON summary prints to stdout.

    --consensus MODEL2 additionally runs every item on MODEL2 (temperature forced to 0 for
    BOTH models unless the user passed --temperature). Agreement (normalized-equal outputs)
    writes <name>.out.txt as usual; disagreement writes <name>.A.txt (primary) +
    <name>.B.txt (MODEL2) and queues the item's input path in <out-dir>/_escalate.txt.
    An escalated item is a SUCCESSFUL item: ok = agreed + escalated, and the ledger status
    stays "ok" unless the failed list is non-empty. A backend error from EITHER model puts
    the item on the failed list instead of the escalation queue."""
    IMG_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
    if args.backend not in ("ollama", "openai"):
        log("ERROR: --batch runs on --backend ollama (local) or --backend openai "
            "(e.g. --base-url zai-coding). Cost is checked separately, per route.")
        sys.exit(2)
    if args.file:
        log("ERROR: --batch and --file don't combine — list the inputs in the manifest.")
        sys.exit(2)
    if not prompt.strip():
        log("ERROR: --batch needs a prompt (the operation to run on each item).")
        sys.exit(2)
    if args.consensus is not None and not args.consensus.strip():
        log("ERROR: --consensus needs a non-empty MODEL2.")
        sys.exit(2)
    t0 = time.time()
    try:
        with open(args.batch) as f:
            items = [ln.strip() for ln in f
                     if ln.strip() and not ln.strip().startswith("#")]
    except OSError as e:
        log(f"ERROR: can't read manifest {args.batch}: {e}")
        sys.exit(2)
    if not items:
        log("ERROR: manifest is empty.")
        sys.exit(2)
    any_img = any(p.lower().endswith(IMG_EXTS) for p in items)
    # Vision auto-pick moved gemma4:26b -> qwen3-vl:4b (2026-08-16). gemma4's weights are
    # gone, and the vision-v1 suite says the 3.3 GB model was the better pick regardless:
    # 100% vs 80% recall, and gemma4 INVENTED 4 fields on a tall page in 6s. See
    # references/measured-results.md "Vision REPLICATED + extended".
    if args.backend == "openai":
        # An ollama tag is meaningless on a hosted endpoint; pick the Coding Plan model.
        model = args.model or ZAI_MODEL
        if any_img:
            log(f"ERROR: --batch with images needs --backend ollama (local vision, "
                f"{VISION_LOCAL}); the openai lane here is text-only.")
            sys.exit(2)
    else:
        # Images auto-pick VISION_LOCAL again since 2026-12-14 (re-pulled; none 11-28 to 12-14).
        # A text-only batch still needs --model: no text default was ever set for --batch.
        model = args.model
        if not model and any_img:
            model = VISION_LOCAL
            log(f"[batch] images: auto-picked {VISION_LOCAL} (local vision)")
        if not model:
            log("ERROR: --batch on ollama needs --model for text items. Installed: `ollama list`.")
            sys.exit(2)
    consensus = args.consensus
    temperature = args.temperature
    if consensus:
        if consensus == model:
            log(f"ERROR: --consensus MODEL2 equals the effective primary model ({model}) — "
                "two votes from one model is no consensus. Pick a different model.")
            sys.exit(2)
        if temperature is None:
            temperature = 0.0  # determinism: exact-match voting wants repeatable outputs
        if any_img:
            log(f"note: manifest contains images — MODEL2 ({consensus}) must be a vision "
                "model, or its votes will be silent garbage.")
    enforce_batch_cost_guard(items, args.backend, model, consensus, args.base_url,
                             args.allow_metered)
    sys_primary, tailored_primary = tailor_system(args.system, model, args.tag, args.no_tailor)
    if tailored_primary:
        log(f"[tailor] appended corrective clause for {', '.join(tailored_primary)} (primary)")
    sys_consensus, tailored_consensus = (None, [])
    if consensus:
        sys_consensus, tailored_consensus = tailor_system(args.system, consensus, args.tag,
                                                           args.no_tailor)
        if tailored_consensus:
            log(f"[tailor] appended corrective clause for {', '.join(tailored_consensus)} "
                "(consensus)")
    out_dir = args.out_dir or (os.path.splitext(args.batch)[0] + "_out")
    os.makedirs(out_dir, exist_ok=True)
    escalate_path = os.path.join(out_dir, "_escalate.txt")
    if consensus:
        # The escalation queue describes THIS run only — truncate any previous run's.
        open(escalate_path, "w").close()
    ok, failed, consec_exit = 0, [], 0
    agreed, escalated = 0, 0
    out_names = _unique_batch_names(items)
    for i, path in enumerate(items, 1):
        base = out_names[path]
        log(f"[{i}/{len(items)}] {base} ...")
        try:
            if not os.path.exists(path):
                raise RuntimeError("file not found")
            images, item_prompt, img_tokens = None, prompt, 0
            if path.lower().endswith(IMG_EXTS):
                if os.path.getsize(path) > 20_000_000:
                    raise RuntimeError("image too large (>20MB)")
                images, img_tokens, note = local_images([path], tile=not args.no_tile)
                item_prompt = note + prompt
            else:
                with open(path, "r", errors="replace") as fh:
                    item_prompt = f"{prompt}\n\n--- {base} ---\n{fh.read(24_000)}"
            text = _batch_generate(args, item_prompt, sys_primary, temperature, model,
                                   images, img_tokens)
            # ⚠ An empty answer is a FAILURE, not a success. Measured 2026-09-06: a
            # 10-image vision prescreen wrote four 0-byte files and still reported
            # {"batch": 10, "ok": 10, "failed": []}. gym.py already treats gen-empty as
            # unmeasurable rather than a result; the batch path never did, so it was
            # reporting the strongest possible success for no output at all.
            if not (text or "").strip():
                raise RuntimeError("empty response (raise --max-tokens, or the model "
                                   "returned nothing for this input)")
            out_path = os.path.join(out_dir, base + ".out.txt")
            if consensus:
                text2 = _batch_generate(args, item_prompt, sys_consensus, temperature,
                                        consensus, images, img_tokens)
                a_path = os.path.join(out_dir, base + ".A.txt")
                b_path = os.path.join(out_dir, base + ".B.txt")
                if _outputs_agree(text, text2):
                    with open(out_path, "w") as fh:
                        fh.write(text)
                    for stale in (a_path, b_path):  # re-run: item disagreed last time
                        if os.path.exists(stale):
                            os.remove(stale)
                    agreed += 1
                else:
                    with open(a_path, "w") as fh:
                        fh.write(text)
                    with open(b_path, "w") as fh:
                        fh.write(text2)
                    if os.path.exists(out_path):  # re-run: item agreed last time
                        os.remove(out_path)
                    with open(escalate_path, "a") as fh:
                        fh.write(path + "\n")
                    escalated += 1
                    log(f"  DISAGREE: escalated ({base}.A.txt vs {base}.B.txt)")
            else:
                with open(out_path, "w") as fh:
                    fh.write(text)
                _witness(item_prompt, sys_primary, model, text, images, f"batch:{base}")
            ok += 1  # consensus mode: ok = agreed + escalated (both calls succeeded)
            consec_exit = 0
        except SystemExit:
            # call_ollama exits on server/model errors; count as an item failure, but
            # three in a row means the backend is down — stop wasting the queue.
            # With --consensus this counts AT MOST ONCE PER ITEM (whichever of the two
            # calls exited) and resets only when BOTH calls succeed.
            failed.append(base)
            consec_exit += 1
            if consec_exit >= 3:
                log("ABORT: 3 consecutive backend failures — is `ollama serve` up?")
                break
        except Exception as exc:  # noqa: BLE001 — item isolation is the contract
            failed.append(base)
            consec_exit = 0
            log(f"  FAILED: {exc}")
    summary = {"batch": len(items), "ok": ok, "failed": failed[:20],
               "failed_count": len(failed), "out_dir": out_dir, "model": model,
               "seconds": round(time.time() - t0, 1)}
    rec = {"script": "gemini", "backend": "ollama", "model": model,
           "purpose": _subject(prompt, args.purpose), "tag": args.tag,
           "batch": len(items), "ok": ok, "failed_count": len(failed),
           "images": sum(1 for p in items if p.lower().endswith(IMG_EXTS)) or None,
           "tailored": tailored_primary or None, "think": args.think,
           "tailored_consensus": tailored_consensus or None,
           "seconds": summary["seconds"],
           # escalations are successes awaiting review — only real failures flip status
           "status": "ok" if not failed else "partial"}
    if consensus:
        summary["consensus_model"] = consensus
        summary["agreed"] = agreed
        summary["escalated"] = escalated
        rec.update({"consensus_model": consensus, "agreed": agreed,
                    "escalated": escalated})
    print(json.dumps(summary))
    _ledger(rec)


def _cascade_validate(args):
    """Refuse every flag combination --cascade would silently ignore. A switch that does
    nothing is the house bug class, and here it would also mean a caller who typed
    --model believes the ladder obeyed it."""
    bad = []
    if args.backend or args.model or args.base_url:
        bad.append("--backend/--model/--base-url (the ladder chooses them; use --ladder/--start)")
    if args.search:
        bad.append("--search (web grounding has no ladder; use --tag research)")
    if args.batch or args.consensus:
        bad.append("--batch/--consensus (batch has its own escalation queue)")
    if args.think:
        bad.append("--think (ollama only; the ladder has cloud rungs)")
    if args.schema:
        bad.append("--schema (only the Gemini API honours it; use --json to gate on valid JSON)")
    if args.file:
        bad.append("--file (no ladder reads files; images have no cloud rung)")
    if bad:
        log("ERROR: --cascade cannot be combined with: " + "; ".join(bad))
        sys.exit(2)


def _probe_local():
    """(load1, ncpu, ollama_up) — split out so tests can fake a wedged Mac."""
    try:
        load1 = os.getloadavg()[0]
    except (OSError, AttributeError):
        load1 = None
    up = False
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=2) as r:
            up = r.status == 200
    except Exception:       # noqa: BLE001 — any failure means "not answering"
        up = False
    return load1, os.cpu_count(), up


def _agentic_gate(text):
    return "agentic-nonanswer" if detect_agentic_nonanswer(text) else None


def _call_rung(rung, name, prompt, sys_eff, args, max_tokens):
    if rung["backend"] == "ollama":
        return call_ollama(prompt, sys_eff, args.temperature, rung["model"], max_tokens)
    if rung["backend"] == "openai":
        return call_openai_compat(prompt, sys_eff, args.temperature, rung["model"],
                                  max_tokens, rung["base_url"])
    return call_gemini_cli(prompt, sys_eff, args.temperature, rung["model"])


def run_cascade(args, prompt, t0):
    """Escalation ladder (2026-10-20). One prompt walks up the rungs until an output passes
    the mechanical gates; only the accepted output reaches stdout. Failed attempts are
    ledgered as script "cascade-attempt" (out of the review queue, out of the routing
    weights: a gate failure is a mechanical signal, not a verdict) and tied to the winner by
    `cascade_id`. `cascade.py --report` turns them into per-tag escalation rates.

    The SoundCheck guard runs per rung and DROPS cloud rungs rather than exiting, because
    stopping at the local rung is the whole point; if nothing is left the run fails closed
    instead of silently rerouting (same policy as enforce_soundcheck_guard)."""
    global _LAST_FINISH, _REPORTED_MODEL
    import datetime
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import cascade

    try:
        names = cascade.build_ladder(args.tag, args.ladder, args.start)
    except ValueError as e:
        log(f"ERROR: {e}")
        sys.exit(2)
    if not names:
        log(f"ERROR: every rung is blocked for --tag {args.tag}.")
        sys.exit(2)

    hits = _soundcheck_paths(args)
    if hits:
        kept = [n for n in names if not _cloud_route(cascade.RUNGS[n]["backend"],
                                                     cascade.RUNGS[n]["model"])]
        log("[cascade] SoundCheck material in play: cloud rungs removed ("
            + ", ".join(n for n in names if n not in kept) + "), ladder is now local-only.")
        names = kept
        if not names:
            log("ERROR: --cascade has no local rung for this ladder, and SoundCheck material "
                "may not go to a cloud backend. Pipe it to --backend ollama by hand.")
            sys.exit(2)

    cid = datetime.datetime.now().isoformat(timespec="microseconds") + f"-{os.getpid()}"
    path, local_skip, probed = [], None, False
    for i, name in enumerate(names):
        rung = cascade.RUNGS[name]
        label = f"{name} {rung['model']}"
        if rung["local"]:
            if not probed:
                local_skip = cascade.local_unhealthy(*_probe_local())
                probed = True
            if local_skip:
                log(f"[cascade] skip {label}: {local_skip}")
                path.append(f"{name}:skip")
                continue
        env_needed = rung.get("needs_env")
        if env_needed and not os.environ.get(env_needed):
            log(f"[cascade] skip {label}: {env_needed} is not set")
            path.append(f"{name}:skip")
            continue
        held = gemini_hold() if rung["backend"] in ("gemini", "gemini-cli") else None
        if held:
            log(f"[cascade] skip {label}: the Gemini lanes are held until {held}")
            path.append(f"{name}:skip")
            continue

        max_tokens = cascade.floor_max_tokens(name, args.max_tokens)
        sys_eff, tailored = tailor_system(args.system, rung["model"], args.tag, args.no_tailor)
        if tailored:
            log(f"[tailor] appended corrective clause for {', '.join(tailored)}")
        _LAST_FINISH, _REPORTED_MODEL = None, None
        log(f"[cascade] try {label}  (rung {i + 1}/{len(names)})")
        t1 = time.time()
        reason, text = None, ""
        try:
            text = _call_rung(rung, name, prompt, sys_eff, args, max_tokens)
        except SystemExit as e:
            reason = f"call-failed (exit {e.code})"
        if reason is None:
            reason = cascade.check_output(
                text, finish_reason=_LAST_FINISH, want_json=bool(args.json),
                want_python=args.gate == "python", extra=(_agentic_gate,))
        row = {"backend": rung["backend"], "model": rung["model"],
               "purpose": _subject(prompt, args.purpose), "tag": args.tag,
               "prompt_chars": len(prompt), "out_chars": len(text or ""),
               "cascade_id": cid, "rung": name, "rung_index": i,
               "seconds": round(time.time() - t1, 1)}
        if reason:
            log(f"[cascade] {label} FAILED gate: {reason}")
            path.append(f"{name}:{reason}")
            _ledger({"script": "cascade-attempt", "status": "gate_fail",
                     "gate_reason": reason, **row}, output=text or None)
            continue
        path.append(f"{name}:ok")
        log(f"[cascade] {' -> '.join(path)}")
        print(text)
        sys.stdout.flush()
        _ledger({"script": "gemini", "status": "ok", "cascade": path, "tailored": tailored or None,
                 "finish": _LAST_FINISH, **{**row, "seconds": round(time.time() - t0, 1)}},
                output=text)
        if rung["backend"] == "ollama":
            _witness(prompt, sys_eff, rung["model"], text, [], "oneshot")
        return

    log(f"ERROR: every rung failed or was skipped: {' -> '.join(path)}")
    _ledger({"script": "cascade-attempt", "status": "exhausted", "cascade_id": cid,
             "tag": args.tag, "purpose": _subject(prompt, args.purpose), "rung": "-",
             "rung_index": len(names), "gate_reason": "exhausted", "cascade": path,
             "seconds": round(time.time() - t0, 1)})
    sys.exit(1)


def main():
    # Force UTF-8 on stdout/stderr so Gemini's Unicode output (em-dashes, accents, etc.)
    # prints cleanly on Windows consoles, which often default to cp1252.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    ap = argparse.ArgumentParser(description="Query Gemini from the shell.")
    ap.add_argument("prompt", nargs="?", help="Prompt text. If omitted, read from stdin.")
    ap.add_argument("--backend", choices=["gemini", "gemini-cli", "fm", "ollama", "openai"],
                    default=None,
                    help="gemini (cloud API, default — files/grounding/JSON) | gemini-cli (drives the "
                         "logged-in Gemini CLI on your OAuth login — its own $20 a month cap, see "
                         "gemini_hold) | "
                         "fm (Apple on-device, free/offline/private) | ollama (local model, free/unlimited) | "
                         "openai (ANY OpenAI-compatible endpoint via --base-url: Groq/Cerebras/OpenRouter/"
                         "GitHub Models/local servers; auth = OPENAI_API_KEY env if set).")
    ap.add_argument("--base-url", default=None, dest="base_url",
                    help="openai backend endpoint base (or OPENAI_BASE_URL env), "
                         "e.g. https://api.groq.com/openai/v1 or http://localhost:11434/v1")
    ap.add_argument("--model", default=None,
                    help="gemini: flash|pro|flash-lite|<name> (default flash). "
                         "ollama: model tag (required; no default since 2026-11-28). gemini-cli: full CLI model name "
                         "or omit for the CLI's default. Ignored for fm.")
    ap.add_argument("--system", help="System instruction (role/style/constraints).")
    ap.add_argument("--file", action="append", default=[], metavar="PATH",
                    help="Attach a file (PDF/image/text/csv/...). Repeatable.")
    ap.add_argument("--search", "--grounding", dest="search", action="store_true",
                    help="Enable live Google Search grounding (for research / fresh facts).")
    ap.add_argument("--url", action="append", default=[], metavar="URL",
                    help="Read this page through Ollama Cloud and answer from it; nothing is "
                         "searched. Repeatable, up to 5. A bare --tag research runs it on "
                         "gpt-oss:120b-cloud.")
    ap.add_argument("--json", action="store_true", help="Force a JSON response.")
    ap.add_argument("--schema", metavar="PATH", help="Path to a JSON Schema file (implies --json).")
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--max-tokens", type=int, default=None, dest="max_tokens")
    ap.add_argument("--thinking-budget", type=int, default=None, dest="thinking_budget",
                    help="Token budget for model 'thinking' (0 = off, faster/cheaper on Flash).")
    ap.add_argument("--think", choices=THINK_CHOICES, default=None,
                    help="ollama: send Ollama's `think` field, on|off or a level "
                         "low|medium|high|max (default: the model's own). z.ai (--backend "
                         "openai --base-url zai-coding): low|high|max, sent as "
                         "reasoning_effort (z.ai's default is max). 'off' fixes "
                         "deepseek-v4.1-flash's temp-0 reasoning loop (1.1s PASS vs no answer). "
                         "gpt-oss IGNORES 'off' and returns empty content; use 'low' for it. "
                         "Gemini's equivalent is --thinking-budget.")
    ap.add_argument("--list-models", action="store_true", help="List models this key can use, then exit.")
    ap.add_argument("--batch", metavar="MANIFEST",
                    help="Batch mode (ollama backend only): file listing one input path per "
                         "line; runs the prompt over every item, writes <name>.out.txt each "
                         "to --out-dir, prints ONE JSON summary. Zero Claude tokens per item.")
    ap.add_argument("--out-dir", default=None, dest="out_dir",
                    help="--batch output directory (default: <manifest>_out).")
    ap.add_argument("--consensus", default=None, metavar="MODEL2",
                    help="Consensus batch mode (requires --batch, ollama backend only): run "
                         "every item on BOTH the primary model and MODEL2 (temperature 0 "
                         "unless --temperature). Agreement writes <name>.out.txt as normal; "
                         "disagreement writes <name>.A.txt/<name>.B.txt and appends the item "
                         "to <out-dir>/_escalate.txt (re-run those on a stronger model, or "
                         "review by hand). Designed for SHORT structured outputs "
                         "(classify/extract) where exact-match voting is meaningful. MODEL2 "
                         "must differ from the primary, and must be a vision model when the "
                         "manifest contains images.")
    ap.add_argument("--purpose", default=None, metavar="TEXT",
                    help="One-line 'what this run is for', recorded in the usage ledger. "
                         "Auto-derived from the prompt when omitted.")
    ap.add_argument("--tag", default=None, metavar="TASKSHAPE",
                    help="Task-shape label (research | doc-format | classify | vision ...). "
                         "Groups the ledger and feeds hebbian routing weights.")
    ap.add_argument("--preflight", action="store_true",
                    help="Treat the output as Python code: syntax-check it (no execution) and, on a "
                         "syntax error, auto-retry ONCE before returning. (gemini-cli backend.)")
    ap.add_argument("--allow-metered", action="store_true", dest="allow_metered",
                    help="permit a --batch fan-out over a :cloud tag, which bills every "
                         "manifest item against the Ollama Cloud allowance")
    ap.add_argument("--cascade", action="store_true",
                    help="Escalation ladder: start at the cheapest rung the tag has earned and "
                         "hand the SAME prompt to the next rung when an output fails a "
                         "mechanical gate (empty, truncated, bad --json, --gate python syntax "
                         "error, a described-not-done reply). Rungs: T0 llama3.2:3b, T1 "
                         "gpt-oss:20b (removed 2026-11-28, explicit --ladder only), T2 z.ai glm-5.4, T3 gemini-cli pro (see cascade.py). "
                         "Local rungs are skipped when the Mac is overloaded or Ollama is down. "
                         "Text only: incompatible with --backend/--model/--search/--batch/"
                         "--consensus/--think/--schema/--file.")
    ap.add_argument("--ladder", default=None, metavar="T1,T2",
                    help="--cascade: replace the tag's default ladder with these rungs, in order.")
    ap.add_argument("--start", default=None, metavar="RUNG",
                    help="--cascade: skip every rung below this one on the ladder.")
    ap.add_argument("--gate", choices=["python"], default=None,
                    help="--cascade: extra mechanical gate. python = the output must parse "
                         "(syntax-checked, never executed).")
    ap.add_argument("--no-tile", action="store_true", dest="no_tile",
                    help="Local vision: send a tall image whole instead of cutting it into "
                         "overlapping page-sized parts (the default since 2026-12-14).")
    ap.add_argument("--no-tailor", action="store_true", dest="no_tailor",
                    help="Skip auto-appended per-model corrective clauses (see MODEL_PROFILES). "
                         "Route warnings for a known-bad model+tag combo still print.")
    args = ap.parse_args()
    t0 = time.time()

    # Mandatory tagging (2026-07-28): habit alone left 863/915 ledger runs untagged,
    # which makes them invisible to gap_report and the hebbian router. A memory/SKILL.md
    # instruction to "always tag" didn't stick — mechanical enforcement does.
    if not args.tag and not args.list_models:
        log("ERROR: --tag SHAPE is required on every call (research | doc-format | classify | "
            "vision-prescreen | long-digest | code-draft | copy-draft | translate | "
            "subagent-fanout | audio-transcribe | ...). Untagged runs don't feed gap_report or "
            "the hebbian router. Reuse an existing tag or coin a new one.")
        sys.exit(2)

    if args.cascade:
        _cascade_validate(args)
    elif args.ladder or args.start or args.gate:
        log("ERROR: --ladder/--start/--gate only mean something with --cascade.")
        sys.exit(2)

    # 2026-08-31 cost directive (Josh, explicit, twice): "use z.ai over Gemini —
    # I already paid for a year of z.ai." research now DEFAULTS to the z.ai grounded
    # lane DESPITE the measured accuracy gap (glm-5.3 scored 6/10 on the 08-31 re-run
    # of evals/research_grounding_eval.py vs gemini-pro's 10/10; failure mode: stale
    # pre-training facts wearing real citations — Swift 6.2, Zig 0.14.0, Go 1.26.1,
    # each with 5 live refs). The user chose cost knowingly; the compensating control
    # is the standing rule that Claude RE-VERIFIES every delegated version/date claim,
    # reinforced by the banner below on every routed run. gemini-pro (the measured
    # 10/10 lane) stays one flag away — `--model pro` — and remains the right call
    # when a research answer is correctness-critical and hard to re-verify.
    # Grounding is forced on: ungrounded GLM research is strictly worse (pure
    # pre-training), and web_search is $0 marginal on the flat-rate Coding Plan.
    # 2026-12-24 (Josh: "Use Ollama Cloud for web"): research goes to an Ollama Cloud model
    # with ollama.com's own web search in front of it. Same ten release questions, twice a
    # lane (evals/research_ollama_cloud_2026-12-24.*): gpt-oss:120b-cloud and kimi-k3.1-pro
    # 20 of 20 once the one "miss" was read (Rust 1.101.0 came out that day; the 12-20 truth
    # was stale), deepseek-v4.1-flash 18 of 20 with 5 to review; z.ai GLM + its web_search
    # had 5 to 6 of 20 on 12-20. gpt-oss answers in 2 to 4 s. It is metered, so it needs the
    # key and more than the reserve left; without either the call takes the z.ai lane below.
    # --url (2026-12-28): read the given page(s) on Ollama Cloud instead of searching.
    if args.url:
        bad = [u for u in args.url if not re.match(r"https?://[^\s/]+", u)]
        if bad:
            log(f"ERROR: --url takes http(s) addresses; this is not one: {bad[0]}")
            sys.exit(2)
        if len(args.url) > OLLAMA_FETCH_MAX_URLS:
            log(f"ERROR: --url takes at most {OLLAMA_FETCH_MAX_URLS} pages a call.")
            sys.exit(2)
        if args.search or args.cascade or args.batch or args.backend == "gemini":
            log("ERROR: --url reads the pages it is given; it does not go with --search, "
                "--cascade, --batch or --backend gemini.")
            sys.exit(2)
        if args.tag == "research" and args.backend is None and args.model is None:
            have_key = bool(os.environ.get("OLLAMA_API_KEY"))
            left = ollama_cloud_left() if have_key else None
            if left is None or left <= OLLAMA_RESERVE_USD:
                log("ERROR: --url needs Ollama Cloud (" + (
                    "no OLLAMA_API_KEY" if not have_key else
                    "the allowance could not be read" if left is None else
                    f"the allowance is down to ${left:.2f}, the reserve")
                    + "). Read the page with WebFetch instead.")
                sys.exit(2)
            args.backend, args.model = "ollama", RESEARCH_CLOUD_MODEL
            args.think = args.think or "low"
            log(f"[route] --tag research --url: Ollama Cloud reads the page(s) and "
                f"{RESEARCH_CLOUD_MODEL} answers from them (${left:.2f} of the allowance left)")
    if args.tag == "research" and args.backend is None and args.model is None \
            and not args.cascade:
        left = ollama_cloud_left() if os.environ.get("OLLAMA_API_KEY") else None
        if left is not None and left > OLLAMA_RESERVE_USD:
            args.backend, args.model, args.search = "ollama", RESEARCH_CLOUD_MODEL, True
            args.think = args.think or "low"
            log(f"[route] --tag research defaults to Ollama Cloud {RESEARCH_CLOUD_MODEL} + "
                f"ollama.com web search (${left:.2f} of the allowance left; 20 of 20 on the "
                f"12-24 release questions). Still re-check a version or date you will act on.")
        else:
            args.backend = "openai"
            args.base_url = "zai-coding"
            args.model = ZAI_MODEL                # glm-5.3 until 2026-12-20 (5g/16b)
            if not args.search:
                args.search = True
            log("[route] --tag research falls back to z.ai GLM + web_search ("
                + ("no OLLAMA_API_KEY" if not os.environ.get("OLLAMA_API_KEY") else
                   "the Ollama Cloud allowance could not be read" if left is None else
                   f"the Ollama Cloud allowance is down to ${left:.2f}, the reserve") + ")")
            log("  *** z.ai research measured 5 to 6 of 20 on 2026-12-20.")
            log("  *** Failure mode: STALE pre-training facts cited to real sources.")
            log("  *** RE-VERIFY every version number and date against a primary source.")

    # Resolve the cost-driven defaults BEFORE anything else reads args.backend. Only
    # fires when the caller left both --backend and --model unset — an explicit choice
    # of either always wins. --search has no LOCAL equivalent, so it always forces
    # cloud regardless of either table. Paid-subscription checked first:
    # it beat the local baseline in the gym, so it wins the tags it covers.
    if args.cascade:
        pass          # the ladder picks every rung; the per-tag tables do not apply
    elif args.backend is None and args.model is None and not args.search \
            and args.tag in DEFAULT_PAID_FOR_TAG:
        _apply_paid_route(args, DEFAULT_PAID_FOR_TAG[args.tag])
    elif args.backend is None and args.model is None and not args.search \
            and args.tag in DEFAULT_LOCAL_FOR_TAG \
            and not _local_needs_images_but_has_none(DEFAULT_LOCAL_FOR_TAG[args.tag], args.file):
        entry = DEFAULT_LOCAL_FOR_TAG[args.tag]
        cfg = entry if isinstance(entry, dict) else {"model": entry}
        args.backend = "ollama"
        args.model = cfg["model"]
        log(f"[cost] --tag {args.tag} defaults to local (--backend ollama --model "
            f"{args.model}, free/unlimited) — pass --backend gemini to override")
        if args.tag in PAID_SPILL_FOR_TAG:
            # Decided once the prompt is read (_spill needs its length): why Qwen4 cannot
            # take this call, if it cannot: music mode (no local model may run), or size.
            args._spill_over = cfg.get("max_chars")
            if music_blocks(cfg["model"]):
                args._spill_why = "music mode is on"
        floor = cfg.get("min_max_tokens")
        if floor and (args.max_tokens is None or args.max_tokens < floor):
            log(f"[cost] --tag {args.tag} raises --max-tokens to {floor} "
                f"(reasoning-budget floor for this shape — silent empty output otherwise) "
                f"— pass --max-tokens to override")
            args.max_tokens = floor
    if not args.cascade:
        args.backend = args.backend or "gemini"
        enforce_soundcheck_guard(args)    # --cascade checks this per rung instead

    if args.think:
        # Refuse rather than ignore: a switch that silently does nothing is the house bug
        # class. Gemini's equivalent is --thinking-budget; OpenAI-compatible hosts each
        # spell it differently, so there is nothing safe to forward there.
        if args.backend == "openai" and _is_zai_base(args.base_url):
            if args.think not in ZAI_EFFORTS:
                log(f"ERROR: on z.ai --think takes {'|'.join(ZAI_EFFORTS)} (sent as "
                    f"reasoning_effort). GLM-5.3's thinking is forced on, so "
                    f"'{args.think}' has no z.ai meaning.")
                sys.exit(2)
        elif args.backend != "ollama":
            log(f"ERROR: --think applies to --backend ollama, or --backend openai on z.ai "
                f"(got --backend {args.backend}); for Gemini use --thinking-budget.")
            sys.exit(2)
        if args.think == "off" and "gpt-oss" in (args.model or ""):
            log("WARNING: gpt-oss ignores think=false and can return EMPTY content "
                "(measured 2026-09-08); pass --think low instead.")
    loop_warning = _temp0_loop_warning(args.backend, args.model, args.consensus,
                                       args.temperature, args.think)
    if loop_warning:
        log(loop_warning)

    if args.consensus and (not args.batch or args.backend != "ollama"):
        log("ERROR: --consensus MODEL2 only works with --batch on --backend ollama "
            "(two local models vote per item; disagreement fires escalation).")
        sys.exit(2)

    if args.list_models:
        key = api_key()
        d = http_json(f"{BASE}/v1beta/models?key={key}")
        for m in d.get("models", []):
            if "generateContent" in m.get("supportedGenerationMethods", []):
                print(m["name"].replace("models/", ""))
        return

    # Piped stdin is INPUT DATA: with a prompt arg it appends below the prompt (the
    # documented `cat spec.txt | gemini.py "Make a checklist"` shape); with no prompt
    # arg it IS the prompt. Previously stdin was silently dropped when a prompt arg
    # was present — every backend lost the piped payload (caught 2026-07-12).
    stdin_text = _read_stdin()
    if args.prompt is not None:
        prompt = f"{args.prompt}\n\n{stdin_text}" if stdin_text.strip() else args.prompt
    else:
        prompt = stdin_text
    if not prompt.strip() and not args.file:
        log("ERROR: no prompt given (pass an argument or pipe text on stdin).")
        sys.exit(2)
    spill_why = getattr(args, "_spill_why", None)
    spill_over = getattr(args, "_spill_over", None)
    if not spill_why and spill_over and len(prompt) > spill_over and not args.batch:
        spill_why = (f"input is {len(prompt):,} characters, past the {spill_over:,} "
                     f"measured on {args.model}")
    if spill_why and not args.cascade:
        args._spill_bytes = len(prompt.encode("utf-8"))
        _spill(args, spill_why, len(prompt))
        enforce_soundcheck_guard(args)    # the call now leaves the machine

    _note_inputs(stdin_text, args.file, record=not (args.cascade or args.batch),
                 stdin_is_prompt=args.prompt is None)

    if args.cascade:
        run_cascade(args, prompt, t0)
        return

    if args.batch:
        run_batch(args, prompt)
        return

    # Text-only backends: on-device Apple FM, a local Ollama model, or the OAuth'd Gemini CLI.
    # File ingest and web grounding stay on the `gemini` (API) backend, where they're free.
    if args.url and args.backend not in ("fm", "ollama", "gemini-cli", "openai"):
        log(f"ERROR: --url works on the text backends (ollama, openai, fm, gemini-cli), "
            f"not on {args.backend}. Pass --backend, or use a bare --tag research.")
        sys.exit(2)
    if args.backend in ("fm", "ollama", "gemini-cli", "openai"):
        images, img_tokens = [], 0
        fell_back = None          # set when a Gemini CLI spill failed and z.ai answered
        if args.file:
            # Local vision: IMAGE files ride the ollama backend (VISION_LOCAL, qwen3-vl:4b)
            # — free/unlimited/private. Non-image files still need the API.
            IMG_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
            bad = [f for f in args.file if not f.lower().endswith(IMG_EXTS)]
            if args.backend != "ollama" or bad:
                log(f"ERROR: --file on local backends: only IMAGE files "
                    f"(png/jpg/jpeg/gif/webp) and only on --backend ollama (local vision "
                    f"via {VISION_LOCAL}). PDFs/docs/other need --backend gemini.")
                sys.exit(2)
            for fp in args.file:
                if not os.path.exists(fp):
                    log(f"ERROR: file not found: {fp}")
                    sys.exit(2)
                if os.path.getsize(fp) > 20_000_000:
                    log(f"ERROR: image too large (>20MB): {fp}")
                    sys.exit(2)
            images, img_tokens, tile_note = local_images(args.file, tile=not args.no_tile)
            prompt = tile_note + prompt
        cloud_search = bool(args.search) and args.backend == "ollama" and _is_ollama_cloud_tag(args.model)
        if args.search and args.backend != "openai" and not cloud_search:
            log("ERROR: --search (web grounding) is on an Ollama Cloud tag (--backend ollama "
                "--model <name>:cloud), the openai backend pointed at z.ai (--base-url "
                "zai-coding), or the gemini (API) backend. A local model has no web search.")
            sys.exit(2)
        if (cloud_search or args.url) and not args.purpose:
            args.purpose = _subject(prompt)
        if args.url:
            context, read = ollama_page_context(args.url)
            prompt = context + prompt
            log(f"[url] Ollama read {len(read)} page(s); they are put before the question")
            for u in read:
                log(f"  source: {u}")
        if cloud_search:
            context, urls = ollama_web_context(prompt)
            prompt = context + prompt
            log(f"[search] Ollama web search: {len(urls)} pages put before the question")
            for u in urls:
                log(f"  source: {u}")
        if args.backend == "fm":
            model_eff = "fm"
        elif args.backend == "ollama":
            # Images auto-pick VISION_LOCAL (qwen3-vl:4b) again since 2026-12-14; it was
            # gemma4:26b until 08-16 and none from 11-28 to 12-14. Qwen4 reads images too but
            # scored 91% recall with 12 invented fields to qwen3-vl:4b's 98%/3 (vision suite,
            # 12-13), so a bare call with images goes to the 4B. Without images a bare call
            # resolves to QWEN4_LOCAL exactly as call_ollama does, so the ledger, route
            # warnings and verdicts name the real model. OLLAMA_MODEL still wins.
            if images and not args.model and not os.environ.get("OLLAMA_MODEL"):
                args.model = VISION_LOCAL
                log(f"[vision] image input: auto-picked {VISION_LOCAL} (local vision)")
            model_eff = args.model or os.environ.get("OLLAMA_MODEL") or QWEN4_LOCAL
        elif args.backend == "openai":
            model_eff = args.model or "unset"
        else:
            model_eff = args.model or "default"
        sys_eff, tailored = tailor_system(args.system, model_eff, args.tag, args.no_tailor)
        if tailored:
            log(f"[tailor] appended corrective clause for {', '.join(tailored)}")
        if args.backend == "fm":
            text = call_fm(prompt, sys_eff, args.temperature)
        elif args.backend == "ollama":
            text = call_ollama(prompt, sys_eff, args.temperature, model_eff,
                               args.max_tokens, images, think=_think_value(args.think),
                               image_tokens=img_tokens)
        elif args.backend == "openai":
            text = call_openai_compat(prompt, sys_eff, args.temperature, args.model,
                                      args.max_tokens, args.base_url,
                                      search=args.search,
                                      reasoning_effort=_zai_effort(args))
        else:
            _warn_gemini_hold(args.backend)      # silent for a spill: it only gets here unheld
            try:
                text = call_gemini_cli(prompt, sys_eff, args.temperature, args.model,
                                       preflight=args.preflight)
            except SystemExit as e:
                if not getattr(args, "_cli_spill", False):
                    raise
                # A spill to the CLI that failed (quota, login, timeout) still has z.ai.
                log(f"[route] the Gemini CLI failed (exit {e.code}); --tag {args.tag} re-runs "
                    f"on z.ai")
                fell_back = "gemini-cli"
                args.model = None
                _apply_paid_route(args, PAID_SPILL_FOR_TAG[args.tag])
                model_eff = args.model
                sys_eff, tailored = tailor_system(args.system, model_eff, args.tag, args.no_tailor)
                text = call_openai_compat(prompt, sys_eff, args.temperature, args.model,
                                          args.max_tokens, args.base_url, search=args.search,
                                          reasoning_effort=_zai_effort(args))
        text, jinfo, raw_text = _json_deliver(text, args)
        print(text)
        sys.stdout.flush()
        _ledger({"script": "gemini", "backend": args.backend, "model": model_eff,
                 "purpose": _subject(prompt, args.purpose), "tag": args.tag,
                 "files": [os.path.basename(f) for f in args.file] or None,
                 "prompt_chars": len(prompt), "out_chars": len(text),
                 "images": len(images) or None, "tailored": tailored or None,
                 "search": bool(args.search) or None, "think": args.think,
                 "urls": list(args.url) or None,
                 **jinfo, **({"fallback_from": fell_back} if fell_back else {}),
                 "seconds": round(time.time() - t0, 1), "status": "ok"},
                output=text, raw_output=raw_text)
        if args.backend == "ollama":
            _witness(prompt, sys_eff, model_eff, text, images, "oneshot")
        return

    # --- gemini backend (default) ---
    key = api_key()
    _warn_gemini_hold(args.backend)
    default_model = DEFAULT_MODEL_BY_TAG.get(args.tag, "flash")
    if args.model is None and args.tag in DEFAULT_MODEL_BY_TAG:
        log(f"[route] --tag {args.tag} defaults to {default_model} "
            f"(ledger-measured; pass --model to override)")
    model = ALIASES.get(args.model or default_model, args.model or default_model)
    sys_eff, tailored = tailor_system(args.system, model, args.tag, args.no_tailor)
    if tailored:
        log(f"[tailor] appended corrective clause for {', '.join(tailored)}")

    parts = []
    for fp in args.file:
        if not os.path.exists(fp):
            log(f"ERROR: file not found: {fp}")
            sys.exit(2)
        parts.append(make_file_part(fp, key))
    if prompt.strip():
        parts.append({"text": prompt})

    body = {"contents": [{"role": "user", "parts": parts}]}

    if sys_eff:
        body["systemInstruction"] = {"parts": [{"text": sys_eff}]}
    if args.search:
        body["tools"] = [{"googleSearch": {}}]

    gen = {}
    if args.temperature is not None:
        gen["temperature"] = args.temperature
    if args.max_tokens is not None:
        gen["maxOutputTokens"] = args.max_tokens
    if args.thinking_budget is not None:
        gen["thinkingConfig"] = {"thinkingBudget": args.thinking_budget}
    if args.schema or args.json:
        gen["responseMimeType"] = "application/json"
    if args.schema:
        with open(args.schema) as f:
            gen["responseSchema"] = json.load(f)
    if gen:
        body["generationConfig"] = gen

    url = f"{BASE}/v1beta/models/{model}:generateContent?key={key}"
    # Grounded research is the one shape with a measured second lane, so it's the
    # only one allowed to reroute when the monthly cap blows (see 2026-07-28, which
    # took the research lane down for four days). SMITH_NO_FALLBACK=1 opts out.
    may_fall_back = bool(args.search) and not os.environ.get("SMITH_NO_FALLBACK")
    try:
        resp = http_json(url, method="POST", body=body, fallback_ok=may_fall_back)
    except QuotaExhausted as e:
        if not os.environ.get("ZAI_API_KEY"):
            log(f"ERROR: Gemini quota exhausted ({e}) and ZAI_API_KEY is unset — "
                "no fallback lane available.")
            sys.exit(1)
        log("\n" + "!" * 72)
        log(f"GEMINI QUOTA EXHAUSTED -> falling back to z.ai {ZAI_MODEL} + web_search")
        log(f"  cause: {e}")
        log("  *** LOWER-ACCURACY LANE: scored 6/10 vs gemini-pro's 10/10 on the")
        log("  *** research eval (evals/research_grounding_eval_glm53_2026-08-31.json).")
        log("  *** Its failure mode is reporting STALE pre-training facts WITH")
        log("  *** real citations attached. RE-VERIFY every version and date.")
        log("!" * 72)
        text = call_openai_compat(prompt, sys_eff, args.temperature, ZAI_MODEL,
                                  args.max_tokens,
                                  "https://api.z.ai/api/coding/paas/v4", search=True)
        text, jinfo, raw_text = _json_deliver(text, args)
        print(text)
        sys.stdout.flush()
        _ledger({"script": "gemini", "backend": "openai", "model": ZAI_MODEL,
                 "purpose": _subject(prompt, args.purpose), "tag": args.tag,
                 "prompt_chars": len(prompt), "out_chars": len(text),
                 "search": True, "fallback_from": "gemini-quota-exhausted",
                 **jinfo,
                 "seconds": round(time.time() - t0, 1), "status": "ok"},
                output=text, raw_output=raw_text)
        return

    fb = resp.get("promptFeedback", {})
    if fb.get("blockReason"):
        log(f"ERROR: Gemini blocked the prompt ({fb['blockReason']}).")
        sys.exit(1)

    cands = resp.get("candidates", [])
    if not cands:
        log(f"ERROR: empty response from Gemini.\n{json.dumps(resp)[:1500]}")
        sys.exit(1)
    cand = cands[0]
    text = extract_text(cand)
    text, jinfo, raw_text = _json_deliver(text, args)
    print(text)
    sys.stdout.flush()

    # Diagnostics to stderr (Claude can read these; they don't pollute stdout).
    u = resp.get("usageMetadata", {})
    log(f"\n--- gemini meta ---")
    log(f"model: {model}")
    log(f"tokens: prompt={u.get('promptTokenCount')} output={u.get('candidatesTokenCount')} "
        f"thoughts={u.get('thoughtsTokenCount', 0)} total={u.get('totalTokenCount')}")
    _ledger({"script": "gemini", "backend": "gemini", "model": model,
             "purpose": _subject(prompt, args.purpose), "tag": args.tag,
             "file_names": [os.path.basename(f) for f in args.file] or None,
             "prompt_chars": len(prompt), "out_chars": len(text),
             "tokens_prompt": u.get("promptTokenCount"),
             "tokens_out": u.get("candidatesTokenCount"),
             "search": bool(args.search), "files": len(args.file),
             "tailored": tailored or None,
             **jinfo,
             "seconds": round(time.time() - t0, 1), "status": "ok"},
            output=text, raw_output=raw_text)
    fr = cand.get("finishReason")
    if fr and fr != "STOP":
        log(f"finishReason: {fr}  (output may be truncated/partial)")
    if args.search:
        srcs = grounding_sources(cand)
        if srcs:
            log("sources:")
            for title, uri in srcs:
                log(f"  - {title or '(untitled)'}: {uri}")
        else:
            log("sources: (none returned — Gemini may not have searched)")


if __name__ == "__main__":
    main()
