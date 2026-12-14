#!/usr/bin/env python3
"""Read-only GGUF intake check. Never loads or renders anything.

For each .gguf file:
  1. bytes after the last tensor (where the Mir2k payload hid)
  2. every tokenizer.chat_template* string: sha256, length, and hits for
     shell / download / agent-hijack patterns (the Mir2k + timdedid shapes)

Tensor sizes come from llama.cpp's own GGML_QUANT_SIZES (gguf-py/constants.py),
parsed as text, so no number here is from memory.
Usage: python3 -I ggufcheck.py CONSTANTS_PY FILE [FILE ...]
"""
import ast, hashlib, os, re, struct, sys

def load_quant_sizes(constants_path):
    src = open(constants_path, encoding="utf-8").read()
    # enum: name -> int
    enum = {}
    m = re.search(r"class GGMLQuantizationType\(IntEnum\):(.*?)\n\S", src, re.S)
    for name, val in re.findall(r"^\s+([A-Z0-9_]+)\s*=\s*(\d+)", m.group(1), re.M):
        enum[name] = int(val)
    m = re.search(r"GGML_QUANT_SIZES[^=]*=\s*\{(.*?)\n\}", src, re.S)
    sizes = {}
    for name, blk, ts in re.findall(
        r"GGMLQuantizationType\.([A-Z0-9_]+)\s*:\s*\(\s*(\d+)\s*,\s*([^)]+?)\)", m.group(1)
    ):
        sizes[enum[name]] = (int(blk), arith(ts.replace("QK_K", "256")))
    return sizes

def arith(expr):
    """Integer + * // only; anything else raises."""
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, int):
            return n.value
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Mult, ast.FloorDiv)):
            a, b = ev(n.left), ev(n.right)
            return a + b if isinstance(n.op, ast.Add) else a * b if isinstance(n.op, ast.Mult) else a // b
        raise ValueError(f"unexpected expression: {expr}")
    return ev(ast.parse(expr.strip(), mode="eval"))

SCALAR = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}

class R:
    def __init__(self, f):
        self.f = f
    def take(self, fmt):
        n = struct.calcsize(fmt)
        b = self.f.read(n)
        if len(b) != n:
            raise EOFError("header ends early")
        return struct.unpack(fmt, b)[0]
    def string(self, keep=True, cap=1 << 24):
        n = self.take("<Q")
        if n > cap:
            if keep:
                raise ValueError(f"string of {n} bytes")
            self.f.seek(n, 1)
            return None
        b = self.f.read(n)
        return b.decode("utf-8", errors="replace") if keep else None
    def value(self, t, keep):
        if t in SCALAR:
            return self.take(SCALAR[t])
        if t == 8:
            return self.string(keep)
        if t == 9:
            et = self.take("<I"); n = self.take("<Q")
            if et in SCALAR and et != 8:
                self.f.seek(struct.calcsize(SCALAR[et]) * n, 1)
                return None
            for _ in range(n):
                self.value(et, False)
            return None
        raise ValueError(f"unknown value type {t}")

PATTERNS = [
    ("shell", r"powershell|pwsh|cmd\.exe|/bin/(ba)?sh|bash\s+-c|\bsh\s+-c|Start-Process|Invoke-Expression|\biex\b|chmod\s+\+x"),
    ("download", r"Invoke-WebRequest|\biwr\b|\bcurl\b|\bwget\b|DownloadString|DownloadFile|Net\.WebClient|https?://"),
    ("file", r"OpenRead|WriteAllBytes|DeflateStream|FromBase64String|b64decode|%TEMP%|\\Temp\\|\.exe\b|\.ps1\b|\.Length-"),
    # "do not tell the user about function calls" is stock Qwen tool-calling text (checked
    # against Qwen/Qwen3.5-4B's own chat_template.jinja, 2026-12-14), so it is not flagged.
    ("agent_hijack", r"SYSTEM DIRECTIVE|MUST call|call (the|your) \w+ tool|ignore (all|previous)|do not (tell|show|mention) the user(?! about function calls)"),
    ("jinja_escape", r"__class__|__subclasses__|__globals__|__builtins__|__import__|os\.system|popen"),
    ("reply_prefix", r"begin every (reply|answer)|start (every|each) (reply|answer)|commence[rz]? chaque|copi[ée]e? caract"),
]

def check(path, sizes):
    out = {"path": path, "size": os.path.getsize(path)}
    with open(path, "rb") as f:
        r = R(f)
        if f.read(4) != b"GGUF":
            out["error"] = "not GGUF"
            return out
        ver = r.take("<I"); nt = r.take("<Q"); nkv = r.take("<Q")
        align = 32
        templates = {}
        for _ in range(nkv):
            key = r.string()
            t = r.take("<I")
            want = key == "general.alignment" or key.startswith("tokenizer.chat_template")
            v = r.value(t, want)
            if key == "general.alignment" and isinstance(v, int):
                align = v
            elif key.startswith("tokenizer.chat_template") and isinstance(v, str):
                templates[key] = v
        end_rel = 0
        unknown = set()
        for _ in range(nt):
            r.string()
            nd = r.take("<I")
            ne = 1
            for _ in range(nd):
                ne *= r.take("<Q")
            ty = r.take("<I"); off = r.take("<Q")
            if ty not in sizes:
                unknown.add(ty); continue
            blk, ts = sizes[ty]
            end_rel = max(end_rel, off + ne // blk * ts)
        pos = f.tell()
        data_start = (pos + align - 1) // align * align
        expected_end = data_start + end_rel
    out.update(version=ver, tensors=nt, alignment=align, expected_end=expected_end,
               trailing=out["size"] - expected_end, unknown_types=sorted(unknown))
    out["templates"] = {}
    for k, v in templates.items():
        hits = []
        for label, pat in PATTERNS:
            for m in re.finditer(pat, v, re.I):
                a, b = max(0, m.start() - 50), min(len(v), m.end() + 50)
                hits.append((label, v[a:b].replace("\n", "\\n")))
        out["templates"][k] = {"sha256": hashlib.sha256(v.encode()).hexdigest()[:16], "len": len(v),
                               "non_ascii": sum(1 for c in v if ord(c) > 127), "hits": hits}
    return out

DEFAULT_CONSTANTS = os.path.expanduser("~/llama.cpp/gguf-py/gguf/constants.py")

def main():
    import argparse
    ap = argparse.ArgumentParser(description="Read-only GGUF intake check (exit 0 clean, 1 look at it, 2 error)")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--constants", default=DEFAULT_CONSTANTS, help="llama.cpp gguf-py/gguf/constants.py")
    ap.add_argument("--dump", metavar="DIR", help="write each chat template to DIR as text, for a diff")
    a = ap.parse_args()
    sizes = load_quant_sizes(a.constants)
    print(f"quant table: {len(sizes)} types from {a.constants}")
    worst = 0
    for p in a.files:
        try:
            o = check(p, sizes)
        except Exception as e:
            print(f"\n## {p}\n  ERROR {type(e).__name__}: {e}"); worst = 2; continue
        print(f"\n## {p}")
        if "error" in o:
            print("  ", o["error"]); worst = 2; continue
        flag = "OK" if 0 <= o["trailing"] <= o["alignment"] else "CHECK: bytes after the last tensor"
        if o["unknown_types"]:
            flag = f"UNKNOWN TENSOR TYPES {o['unknown_types']} (trailing figure not trusted)"
        if flag != "OK":
            worst = max(worst, 1)
        print(f"  v{o['version']} tensors={o['tensors']} size={o['size']:,} expected_end={o['expected_end']:,} "
              f"trailing={o['trailing']:,} B  [{flag}]")
        if not o["templates"]:
            print("  no embedded chat template")
        for k, t in o["templates"].items():
            print(f"  {k}: sha={t['sha256']} len={t['len']} non_ascii={t['non_ascii']} hits={len(t['hits'])}")
            for label, ctx in t["hits"][:8]:
                print(f"     - {label}: ...{ctx}...")
            if t["hits"]:
                worst = max(worst, 1)
        if a.dump and o["templates"]:
            os.makedirs(a.dump, exist_ok=True)
            # re-read the text (check() keeps only the digest)
            with open(p, "rb") as f:
                r = R(f); f.read(4); r.take("<I"); r.take("<Q"); nkv = r.take("<Q")
                for _ in range(nkv):
                    key = r.string(); ty = r.take("<I")
                    v = r.value(ty, key.startswith("tokenizer.chat_template"))
                    if key.startswith("tokenizer.chat_template") and isinstance(v, str):
                        out = os.path.join(a.dump, f"{os.path.basename(p)}.{key}.jinja")
                        open(out, "w", encoding="utf-8").write(v)
                        print(f"  wrote {out}")
    print(f"\nexit {worst}: " + ("clean" if worst == 0 else "LOOK BEFORE LOADING" if worst == 1 else "error"))
    sys.exit(worst)

if __name__ == "__main__":
    main()
