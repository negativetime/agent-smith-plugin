#!/usr/bin/env python3
"""Probes for embed.py's local backend (2026-12-14), with a FAKE `llama serve` and a fake HF
cache: no model is loaded and nothing leaves the machine.

    python3 -B test_embed_local.py        # exit 0 = all pass

The fake counts tokens as UTF-8 bytes (+2 special), refuses inputs over its context like
llama.cpp, and returns 768-d vectors. FAKE_MODE in the env makes it crash on load, return a
short batch, or return the wrong width. Every probe also checks that no fake server is left
running afterwards.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EMBED = os.path.join(HERE, "embed.py")
sys.path.insert(0, HERE)
import embed as E  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import http.server, json, os, sys
args = sys.argv[1:]
port = int(args[args.index("--port") + 1]); ctx = int(args[args.index("--ctx-size") + 1])
mode = os.environ.get("FAKE_MODE", "")
open(os.environ["FAKE_PIDFILE"], "a").write(f"{os.getpid()}\n")
if mode == "crash":
    sys.exit(7)
def toks(s, special):
    b = list(s.encode()); return ([1] + b + [2]) if special else b
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        data = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        self._send(200, {"status": "ok"})
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/tokenize":
            return self._send(200, {"tokens": toks(body["content"], body.get("add_special", False))})
        if self.path == "/detokenize":
            return self._send(200, {"content": bytes(body["tokens"]).decode(errors="replace")})
        inp = body["input"]
        for t in inp:
            if len(toks(t, True)) > ctx:
                return self._send(400, {"error": {"message": "input is larger than the max context size"}})
        with open(os.environ["FAKE_SEEN"], "a") as f:
            for t in inp: f.write(json.dumps(t) + "\n")
        n = len(inp) - 1 if mode == "short" else len(inp)
        dim = 512 if mode == "width" else 768
        self._send(200, {"data": [{"index": i, "embedding": [float(len(inp[i]) % 7 + 1)] + [0.0] * (dim - 1)}
                                  for i in range(n)]})
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


def setup(tmp, blob_name=E.LOCAL_SHA256):
    hub = os.path.join(tmp, "hub")
    repo = os.path.join(hub, "models--" + E.LOCAL_REPO.replace("/", "--"))
    os.makedirs(os.path.join(repo, "blobs"))
    os.makedirs(os.path.join(repo, "snapshots", E.LOCAL_REVISION))
    open(os.path.join(repo, "blobs", blob_name), "wb").write(b"GGUF fake")
    os.symlink(os.path.join("..", "..", "blobs", blob_name),
               os.path.join(repo, "snapshots", E.LOCAL_REVISION, E.LOCAL_FILE))
    fake = os.path.join(tmp, "llama")
    open(fake, "w").write(FAKE)
    os.chmod(fake, 0o755)
    return hub, fake


def run(tmp, hub, fake, args, mode=""):
    env = dict(os.environ, HF_HUB_CACHE=hub, SMITH_LLAMA_BIN=fake, FAKE_MODE=mode,
               FAKE_PIDFILE=os.path.join(tmp, "pids"), FAKE_SEEN=os.path.join(tmp, "seen"),
               SMITH_LEDGER=os.path.join(tmp, "ledger.jsonl"))
    return subprocess.run([sys.executable, "-B", EMBED, "--tag", "smoke", *args], env=env,
                          capture_output=True, text=True, timeout=120)


def alive(tmp):
    pf = os.path.join(tmp, "pids")
    if not os.path.exists(pf):
        return []
    time.sleep(0.3)
    out = []
    for p in open(pf).read().split():
        try:
            os.kill(int(p), 0)
            out.append(p)
        except OSError:
            pass
    return out


def main():
    fails = []

    def check(name, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + name + (f": {detail}" if detail and not cond else ""))
        if not cond:
            fails.append(name)

    # 1. happy path: vectors written, model named, prompt applied, server stopped
    with tempfile.TemporaryDirectory() as tmp:
        hub, fake = setup(tmp)
        out = os.path.join(tmp, "v.jsonl")
        r = run(tmp, hub, fake, ["--out", out, "alpha", "beta"])
        rows = [json.loads(l) for l in open(out)] if os.path.exists(out) else []
        check("happy path exits 0", r.returncode == 0, r.stderr[-300:])
        check("happy path writes 2 rows naming the local model",
              len(rows) == 2 and all(x["model"] == E.LOCAL_MODEL and len(x["embedding"]) == 768 for x in rows))
        seen = [json.loads(l) for l in open(os.path.join(tmp, "seen"))] if os.path.exists(os.path.join(tmp, "seen")) else []
        check("documents get the card's document prompt", seen == ["title: none | text: alpha", "title: none | text: beta"], seen)
        check("server stopped after success", not alive(tmp), alive(tmp))

    # 2. --as query uses the query prompt
    with tempfile.TemporaryDirectory() as tmp:
        hub, fake = setup(tmp)
        run(tmp, hub, fake, ["--as", "query", "--out", os.path.join(tmp, "q.jsonl"), "why"])
        seen = [json.loads(l) for l in open(os.path.join(tmp, "seen"))]
        check("queries get the query prompt", seen == ["task: search result | query: why"], seen)

    # 3. a blob that is not the pinned sha256 is refused, nothing written, no server started
    with tempfile.TemporaryDirectory() as tmp:
        hub, fake = setup(tmp, blob_name="0" * 64)
        out = os.path.join(tmp, "v.jsonl")
        r = run(tmp, hub, fake, ["--out", out, "alpha"])
        check("swapped blob refused", r.returncode == 1 and "pinned blob" in r.stderr, r.stderr[-300:])
        check("swapped blob: nothing written", not os.path.exists(out))
        check("swapped blob: no server started", not os.path.exists(os.path.join(tmp, "pids")))

    # 4. server dies while loading: error names the cloudflare route, does NOT fall back
    with tempfile.TemporaryDirectory() as tmp:
        hub, fake = setup(tmp)
        out = os.path.join(tmp, "v.jsonl")
        r = run(tmp, hub, fake, ["--out", out, "alpha"], mode="crash")
        check("crash on load exits 1", r.returncode == 1, r.stderr[-300:])
        check("crash on load names --backend cloudflare and writes nothing",
              "--backend cloudflare" in r.stderr and not os.path.exists(out))
        led = [json.loads(l) for l in open(os.path.join(tmp, "ledger.jsonl"))]
        check("crash on load ledgered as an error", led and led[-1]["status"] == "error" and led[-1]["backend"] == "local")

    # 5. a text over the context is clipped, not refused; the start is kept
    with tempfile.TemporaryDirectory() as tmp:
        hub, fake = setup(tmp)
        out = os.path.join(tmp, "v.jsonl")
        long = "start " + "é" * E.LOCAL_CTX
        r = run(tmp, hub, fake, ["--out", out, long, "short"])
        seen = [json.loads(l) for l in open(os.path.join(tmp, "seen"))] if os.path.exists(os.path.join(tmp, "seen")) else []
        check("long text embedded after clipping", r.returncode == 0 and len(seen) == 2, r.stderr[-300:])
        check("clipped text fits and keeps its start",
              seen and len(seen[0].encode()) + 2 <= E.LOCAL_CTX and seen[0].startswith("title: none | text: start"))
        check("clip count reported", "clipped to" in r.stderr)
        check("output row keeps the caller's ORIGINAL text",
              [json.loads(l)["text"] for l in open(out)] == [long, "short"])

    # 6. a short batch or a wrong width is refused, nothing written, server stopped
    for mode, word in (("short", "misaligned"), ("width", "expected 768")):
        with tempfile.TemporaryDirectory() as tmp:
            hub, fake = setup(tmp)
            out = os.path.join(tmp, "v.jsonl")
            r = run(tmp, hub, fake, ["--out", out, "a", "b"], mode=mode)
            check(f"{mode} reply refused", r.returncode == 1 and word in r.stderr, r.stderr[-300:])
            check(f"{mode} reply: nothing written", not os.path.exists(out))
            check(f"{mode} reply: server stopped", not alive(tmp), alive(tmp))

    # 7. routing: --rerank with --backend local refused; --model without --backend is cloudflare
    with tempfile.TemporaryDirectory() as tmp:
        hub, fake = setup(tmp)
        r = run(tmp, hub, fake, ["--rerank", "--backend", "local", "--query", "q", "a"])
        check("rerank on local refused", r.returncode == 2 and "Cloudflare only" in r.stderr, r.stderr[-200:])
        env_no_cf = {k: v for k, v in os.environ.items() if not k.startswith("CF_")}
        r = subprocess.run([sys.executable, "-B", EMBED, "--tag", "smoke", "--model", "@cf/baai/bge-m3", "a"],
                           env=dict(env_no_cf, SMITH_LEDGER=os.path.join(tmp, "l2.jsonl"),
                                    HF_HUB_CACHE=hub, SMITH_LLAMA_BIN=fake, FAKE_PIDFILE=os.path.join(tmp, "pids"),
                                    FAKE_SEEN=os.path.join(tmp, "seen")),
                           capture_output=True, text=True, timeout=60)
        check("--model alone goes to cloudflare (asks for CF creds, starts no local server)",
              r.returncode == 2 and "CF_API_TOKEN" in r.stderr and not os.path.exists(os.path.join(tmp, "pids")),
              r.stderr[-200:])

    print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED: ' + ', '.join(fails)}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
