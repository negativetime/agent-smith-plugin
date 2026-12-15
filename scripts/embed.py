#!/usr/bin/env python3
"""embed.py — embeddings on this Mac (embeddinggemma-2), reranking via Cloudflare Workers AI.

The fleet had NO embedding or reranking capability until 2026-07-28: every
retrieval question was answered by Claude reading files. This closes that gap
with two models that are free on the Workers Free plan.

    # rank a corpus against a query (the useful one)
    embed.py --rerank --query "how do I reverse a linked list" --docs notes.txt --top-k 5

    # raw vectors, one JSON object per input, for your own index (LOCAL by default since
    # 2026-12-14: embeddinggemma-2 on llama.cpp, 768-d, free, nothing leaves the Mac)
    embed.py --tag classify "some text" "another text"
    embed.py --docs corpus.txt --out vectors.jsonl            # documents (the default)
    embed.py --as query "what causes the northern lights?"   # a search query
    embed.py --backend cloudflare --docs corpus.txt           # bge-m3, 1024-d (the old route)

Local: agent-gym 2026-12-13/14 (SciFact / NFCorpus nDCG@10): embeddinggemma-2 0.851 / 0.369 at
64 docs/s, against bge-m3 (this script's Cloudflare model, run locally) 0.644 / 0.316. Josh
chose it 12-14. Pinned file: ggml-org/embeddinggemma-2-GGUF @ LOCAL_REVISION, BF16, blob sha256
LOCAL_SHA256, gguf-radar + ggufcheck clean 12-14. llama.cpp's `llama serve` is started for the
call on a free port and stopped after. ⚠ Vectors from the two backends are different spaces
(768-d vs 1024-d): never mix them in one index, so a local failure STOPS, it does not fall
back on its own. Each output line names its model.

Env (Cloudflare only): CF_API_TOKEN + CF_ACCOUNT_ID. Pure stdlib.

Verified shapes 2026-07-28:
  POST /ai/run/@cf/baai/bge-m3            {"text":[...]}  -> result.data = [[float]*1024]
  POST /ai/run/@cf/baai/bge-reranker-base {"query":str,"contexts":[{"text":str}]}
                                          -> result.response = [{"id":int,"score":float}] desc
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

EMBED_MODEL = "@cf/baai/bge-m3"           # 1024-dim, multilingual
RERANK_MODEL = "@cf/baai/bge-reranker-base"
# The reranker takes the whole candidate set in one request; chunk so a big corpus
# can't blow the payload, then merge on score. Scores are comparable across chunks
# because each is an independent query-document relevance, not a within-batch softmax.
RERANK_CHUNK = 100

# Local embeddings (2026-12-14). The model card's prompts, as agent-gym measured them.
LOCAL_MODEL = "embeddinggemma-2"
LOCAL_REPO = "ggml-org/embeddinggemma-2-GGUF"
LOCAL_FILE = "embeddinggemma-2-BF16.gguf"
LOCAL_REVISION = "6ea3e3a309d12a4779cfda98b8c19800d2d5da71"
LOCAL_SHA256 = "68bae29d62fb8c7d23e98d21fd4662753ddd636e6b62b8a70dfe059a9844f216"
LOCAL_CTX = 8192          # the gym ran it at 8192; longer inputs are clipped to it
LOCAL_DIM = 768
LOCAL_BATCH = 16
PROMPTS = {"document": "title: none | text: {x}",
           "query": "task: search result | query: {x}",
           "raw": "{x}"}


def log(*a):
    print(*a, file=sys.stderr)


def _ledger(rec):
    """Mirror gemini.py's ledger so fleet usage stays in one place."""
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
        with open(path, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass


def cf_run(model, payload):
    tok = os.environ.get("CF_API_TOKEN")
    acct = os.environ.get("CF_ACCOUNT_ID")
    if not tok or not acct:
        log("ERROR: CF_API_TOKEN and CF_ACCOUNT_ID must be set.\n"
            "  CF_ACCOUNT_ID is the 32-hex ACCOUNT id (`wrangler whoami`) — a member id "
            "is also 32-hex and will 404 with error 7003.")
        sys.exit(2)
    url = (f"https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{model}")
    body = json.dumps(payload).encode()
    for attempt in range(3):
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": f"Bearer {tok}", "Content-Type": "application/json",
            "User-Agent": "agent-smith/1.5"})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")[:300]
            if e.code in (429, 500, 502, 503) and attempt < 2:
                wait = 4 * (attempt + 1)
                log(f"HTTP {e.code}; retry in {wait}s ...")
                time.sleep(wait)
                continue
            if "Paid plan" in msg or "5035" in msg:
                log(f"ERROR: {model} needs a Workers PAID plan. bge-m3 and "
                    f"bge-reranker-base are free; GLM-5.2 is not.")
                sys.exit(1)
            # A cfat_ token that verifies fine at /accounts/$ID/tokens/verify can still
            # 401 here when it lacks the Workers AI permission — say so, since the raw
            # message ("Authentication error") reads like a bad token.
            if e.code in (401, 403):
                log(f"ERROR: HTTP {e.code} — the token is probably missing "
                    f"Account -> Workers AI -> Read. Account-owned (cfat_) tokens are "
                    f"edited under Manage Account > API Tokens, not My Profile.\n  {msg}")
                sys.exit(1)
            log(f"ERROR: HTTP {e.code}: {msg}")
            sys.exit(1)
        except urllib.error.URLError as e:
            log(f"ERROR: can't reach Cloudflare ({e}).")
            sys.exit(1)


class LocalError(Exception):
    pass


def local_model_path():
    """The pinned GGUF in the HF cache, or LocalError. The blob's file name is its sha256 (HF's
    content-addressed store), so a file swapped under the same name is refused."""
    hub = os.environ.get("HF_HUB_CACHE") or os.path.expanduser("~/.cache/huggingface/hub")
    link = os.path.join(hub, "models--" + LOCAL_REPO.replace("/", "--"), "snapshots",
                        LOCAL_REVISION, LOCAL_FILE)
    real = os.path.realpath(link)
    if not os.path.isfile(real):
        raise LocalError(f"{LOCAL_REPO}/{LOCAL_FILE} @ {LOCAL_REVISION[:7]} is not in the HF cache "
                         f"({link}). Get it: hf download {LOCAL_REPO} {LOCAL_FILE} "
                         f"--revision {LOCAL_REVISION}, then scan it (gguf-radar + ggufcheck).")
    if os.path.basename(real) != LOCAL_SHA256:
        raise LocalError(f"{link} resolves to {real}, not the pinned blob {LOCAL_SHA256[:12]}...: "
                         f"refusing an unscanned file.")
    return real


def _free_port():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


def _post(base, path, payload, timeout=600):
    req = urllib.request.Request(base + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


class LocalServer:
    """`llama serve` for one call: started on a free port, stopped on exit, crash included."""

    def __init__(self):
        self.bin = os.environ.get("SMITH_LLAMA_BIN") or os.path.expanduser("~/.local/bin/llama")
        self.proc, self.log = None, None

    def __enter__(self):
        model = local_model_path()
        if not os.access(self.bin, os.X_OK):
            raise LocalError(f"no llama.cpp binary at {self.bin} (SMITH_LLAMA_BIN overrides)")
        port = _free_port()
        self.base = f"http://127.0.0.1:{port}"
        logdir = os.path.expanduser("~/Library/Caches/agent-smith/embed")
        os.makedirs(logdir, exist_ok=True)
        self.log = os.path.join(logdir, f"server-{time.strftime('%Y%m%d-%H%M%S')}-{port}.log")
        with open(self.log, "w") as lf:
            self.proc = subprocess.Popen(
                [self.bin, "serve", "-m", model, "--port", str(port), "--alias", LOCAL_MODEL,
                 "--ctx-size", str(LOCAL_CTX), "-np", "1", "--embedding",
                 "-b", str(LOCAL_CTX), "-ub", str(LOCAL_CTX)],
                stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        deadline = time.time() + 120
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise LocalError(f"llama serve exited ({self.proc.returncode}) while loading; log {self.log}")
            try:
                with urllib.request.urlopen(self.base + "/health", timeout=2) as r:
                    if r.status == 200:
                        return self
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(0.5)
        raise LocalError(f"llama serve not ready after 120 s; log {self.log}")

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        return False

    def clip(self, texts):
        """Cut texts to LOCAL_CTX tokens as the server counts them (its own /tokenize, special
        tokens included), keeping the start; llama.cpp refuses a longer input outright. A token
        covers at least one byte, so a text whose UTF-8 length fits is never tokenized.
        Same rule agent-gym's embed_eval.clip was probed with (12-14)."""
        n_special = (len(_post(self.base, "/tokenize", {"content": "a", "add_special": True})["tokens"])
                     - len(_post(self.base, "/tokenize", {"content": "a", "add_special": False})["tokens"]))
        keep = LOCAL_CTX - n_special
        out, cut = [], 0
        for t in texts:
            if len(t.encode()) + n_special <= LOCAL_CTX:
                out.append(t)
                continue
            toks = _post(self.base, "/tokenize", {"content": t, "add_special": False})["tokens"]
            if len(toks) <= keep:
                out.append(t)
                continue
            cut += 1
            n = keep
            while True:
                t2 = _post(self.base, "/detokenize", {"tokens": toks[:n]})["content"]
                if len(_post(self.base, "/tokenize", {"content": t2, "add_special": False})["tokens"]) <= keep:
                    break
                n -= 1
            out.append(t2)
        return out, cut

    def embed(self, texts):
        vecs = []
        for i in range(0, len(texts), LOCAL_BATCH):
            chunk = texts[i:i + LOCAL_BATCH]
            try:
                data = _post(self.base, "/v1/embeddings", {"model": LOCAL_MODEL, "input": chunk})["data"]
            except urllib.error.HTTPError as e:
                raise LocalError(f"embed batch {i // LOCAL_BATCH}: HTTP {e.code} "
                                 f"{e.read().decode('utf-8', 'replace')[:300]}")
            if len(data) != len(chunk):
                raise LocalError(f"asked for {len(chunk)} vectors, got {len(data)}: refusing "
                                 f"to emit a misaligned index")
            data.sort(key=lambda d: d["index"])
            vecs.extend(d["embedding"] for d in data)
        return vecs


def read_docs(path):
    """One document per non-blank line. Blank lines and # comments are skipped."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith("#"):
                out.append(s)
    return out


def do_rerank(args, docs, t0):
    ranked = []
    for start in range(0, len(docs), RERANK_CHUNK):
        chunk = docs[start:start + RERANK_CHUNK]
        d = cf_run(args.model or RERANK_MODEL,
                   {"query": args.query, "contexts": [{"text": t} for t in chunk]})
        for r in (d.get("result") or {}).get("response") or []:
            # ids are chunk-local — map back to the caller's original indices.
            ranked.append({"index": start + r["id"], "score": r["score"],
                           "text": chunk[r["id"]]})
    ranked.sort(key=lambda r: -r["score"])
    if args.top_k:
        ranked = ranked[:args.top_k]
    print(json.dumps(ranked, ensure_ascii=False, indent=2))
    log(f"\n--- rerank meta ---\nmodel: {args.model or RERANK_MODEL}  "
        f"candidates: {len(docs)}  returned: {len(ranked)}  "
        f"top score: {ranked[0]['score']:.4f}" if ranked else "no results")
    _ledger({"script": "embed", "backend": "cloudflare",
             "model": args.model or RERANK_MODEL, "tag": args.tag or "rerank",
             "purpose": args.purpose or f"rerank {len(docs)} docs: {args.query[:80]}",
             "candidates": len(docs), "returned": len(ranked),
             "seconds": round(time.time() - t0, 1), "status": "ok"})


def do_embed_local(args, texts, t0):
    wrapped = [PROMPTS[args.as_].format(x=t) for t in texts]
    try:
        with LocalServer() as srv:
            wrapped, clipped = srv.clip(wrapped)
            vecs = srv.embed(wrapped)
    except (LocalError, urllib.error.URLError, OSError) as e:
        log(f"ERROR: local embedding failed: {e}\n  Nothing was written. For Cloudflare's bge-m3 "
            f"say --backend cloudflare (a different 1024-d space: do not mix it into a local index).")
        _ledger({"script": "embed", "backend": "local", "model": LOCAL_MODEL,
                 "tag": args.tag or "embed", "purpose": args.purpose or f"embed {len(texts)} texts",
                 "seconds": round(time.time() - t0, 1), "status": "error", "error": str(e)[:300]})
        sys.exit(1)
    dims = len(vecs[0]) if vecs else None
    if dims != LOCAL_DIM:
        log(f"ERROR: {LOCAL_MODEL} returned {dims}-d vectors, expected {LOCAL_DIM}: refusing.")
        sys.exit(1)
    rows = [{"text": t, "model": LOCAL_MODEL, "as": args.as_, "embedding": v}
            for t, v in zip(texts, vecs)]
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        log(f"wrote {len(vecs)} vectors -> {args.out}")
    else:
        print(json.dumps(rows, ensure_ascii=False))
    log(f"\n--- embed meta ---\nmodel: {LOCAL_MODEL} (local)  as: {args.as_}  vectors: {len(vecs)}  "
        f"dims: {dims}" + (f"  clipped to {LOCAL_CTX} tokens: {clipped}" if clipped else ""))
    _ledger({"script": "embed", "backend": "local", "model": LOCAL_MODEL,
             "tag": args.tag or "embed", "purpose": args.purpose or f"embed {len(texts)} texts",
             "vectors": len(vecs), "dims": dims, "as": args.as_, "clipped": clipped,
             "seconds": round(time.time() - t0, 1), "status": "ok"})


def do_embed(args, texts, t0):
    vecs, dims = [], None
    for start in range(0, len(texts), RERANK_CHUNK):
        chunk = texts[start:start + RERANK_CHUNK]
        d = cf_run(args.model or EMBED_MODEL, {"text": chunk})
        data = (d.get("result") or {}).get("data") or []
        if len(data) != len(chunk):
            log(f"ERROR: asked for {len(chunk)} vectors, got {len(data)} — refusing to "
                f"emit a misaligned index.")
            sys.exit(1)
        vecs.extend(data)
        dims = len(data[0]) if data else dims
    model = args.model or EMBED_MODEL
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            for t, v in zip(texts, vecs):
                f.write(json.dumps({"text": t, "model": model, "embedding": v}, ensure_ascii=False) + "\n")
        log(f"wrote {len(vecs)} vectors -> {args.out}")
    else:
        print(json.dumps([{"text": t, "model": model, "embedding": v}
                          for t, v in zip(texts, vecs)], ensure_ascii=False))
    log(f"\n--- embed meta ---\nmodel: {args.model or EMBED_MODEL}  "
        f"vectors: {len(vecs)}  dims: {dims}")
    _ledger({"script": "embed", "backend": "cloudflare",
             "model": args.model or EMBED_MODEL, "tag": args.tag or "embed",
             "purpose": args.purpose or f"embed {len(texts)} texts",
             "vectors": len(vecs), "dims": dims,
             "seconds": round(time.time() - t0, 1), "status": "ok"})


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("texts", nargs="*", help="texts to embed (or use --docs)")
    ap.add_argument("--docs", metavar="PATH", help="file, one document per line")
    ap.add_argument("--rerank", action="store_true",
                    help="rank --docs against --query instead of embedding")
    ap.add_argument("--query", help="the query, with --rerank")
    ap.add_argument("--top-k", type=int, default=None, dest="top_k")
    ap.add_argument("--backend", choices=["local", "cloudflare"], default=None,
                    help=f"embeddings: local ({LOCAL_MODEL}, the default) or cloudflare "
                         f"({EMBED_MODEL}); --rerank is always cloudflare")
    ap.add_argument("--as", dest="as_", choices=list(PROMPTS), default="document",
                    help="local only: the model card's prompt for documents (default) or "
                         "search queries; raw sends the text untouched")
    ap.add_argument("--model", default=None,
                    help=f"cloudflare only: default {EMBED_MODEL} / {RERANK_MODEL} for --rerank")
    ap.add_argument("--out", default=None, help="write JSONL vectors here instead of stdout")
    ap.add_argument("--tag", default=None, help="task-shape label for the ledger")
    ap.add_argument("--purpose", default=None)
    args = ap.parse_args()
    t0 = time.time()

    docs = read_docs(args.docs) if args.docs else list(args.texts)
    if not docs:
        log("ERROR: give texts as arguments or --docs PATH.")
        sys.exit(2)
    if args.rerank:
        if not args.query:
            log("ERROR: --rerank needs --query.")
            sys.exit(2)
        if args.backend == "local":
            log("ERROR: --rerank runs on Cloudflare only (no local reranker has been measured).")
            sys.exit(2)
        do_rerank(args, docs, t0)
    elif args.backend == "cloudflare" or (args.backend is None and args.model):
        do_embed(args, docs, t0)
    else:
        if args.model:
            log("ERROR: --model names a Cloudflare model; the local backend has one model.")
            sys.exit(2)
        do_embed_local(args, docs, t0)


if __name__ == "__main__":
    main()
