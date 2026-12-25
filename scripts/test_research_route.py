#!/usr/bin/env python3
"""Probes for the research route (2026-12-24, Josh: "Use Ollama Cloud for web"): an Ollama Cloud
model answers from pages ollama.com's own web search returned. In-process main(), urlopen
faked, ledger in a temp dir. No model and no network.
    python3 -B scripts/test_research_route.py
"""
import contextlib, importlib.util, io, json, os, sys, tempfile, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="research-")
os.environ.update(HEAVY_DIR=TMP, SMITH_LEDGER=os.path.join(TMP, "usage.jsonl"), SMITH_NO_ARCHIVE="1",
                  OLLAMA_API_KEY="k", ZAI_API_KEY="z", SMITH_OLLAMA_BALANCE="40", SMITH_WITNESS_RATE="0")
os.environ.pop("OLLAMA_MODEL", None)
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location("g", os.environ.get("GEMINI_PY") or os.path.join(HERE, "gemini.py"))
g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
g._witness = lambda *a, **k: None
PAGES = {"results": [{"title": "Releases", "url": "https://example.org/r", "content": "Widget 9.9 is out. " + "pad " * 5000},
                     {"title": "Blog", "url": "https://example.org/b", "content": "old news"}]}


class R:
    def __init__(self, d): self.b = json.dumps(d).encode()
    def read(self): return self.b
    def __enter__(self): return self
    def __exit__(self, *a): return False


def run(argv, pages=PAGES):
    sent = []
    def fake(req, timeout=None):
        body = json.loads(req.data.decode()) if req.data else {}
        sent.append((req.full_url, body, dict(req.header_items())))
        if "web_search" in req.full_url:
            return R(pages)
        if "11434" in req.full_url:
            return R({"model": body.get("model"), "message": {"content": "Widget 9.9 (https://example.org/r)"},
                      "done": True, "prompt_eval_count": 1, "eval_count": 1})
        return R({"model": "glm-5.4", "choices": [{"message": {"content": "x"}, "finish_reason": "stop"}], "usage": {}})
    real, argv0, stdin = urllib.request.urlopen, sys.argv, sys.stdin
    urllib.request.urlopen, sys.argv, sys.stdin = fake, ["gemini.py", *argv], io.StringIO("")
    err, out, code = io.StringIO(), io.StringIO(), 0
    try:
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            g.main()
    except SystemExit as e:
        code = e.code or 0
    finally:
        urllib.request.urlopen, sys.argv, sys.stdin = real, argv0, stdin
    return code, sent, err.getvalue(), out.getvalue()


fails = 0
def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(f"{'PASS' if ok else 'FAIL'} {name}" + (f"   [{detail}]" if not ok else ""))


code, sent, err, out = run(["--tag", "research", "What is the latest Widget?"])
urls = [u for u, _, _ in sent]
check("bare --tag research searches ollama.com, then asks an Ollama Cloud model",
      code == 0 and len(sent) == 2 and "ollama.com/api/web_search" in urls[0] and "11434" in urls[1], f"{code} {urls}")
check("the search carries the question and the key",
      sent and sent[0][1].get("query") == "What is the latest Widget?" and "Bearer k" in str(sent[0][2]), str(sent[:1])[:200])
chat = sent[-1][1] if sent else {}
prompt = json.dumps(chat)
check("the model is gpt-oss:120b-cloud at think low", chat.get("model") == "gpt-oss:120b-cloud" and chat.get("think") == "low",
      f"{chat.get('model')} {chat.get('think')}")
check("the pages, their URLs and the rule to answer from them come before the question",
      "Widget 9.9 is out" in prompt and "https://example.org/r" in prompt and "not from memory" in prompt
      and prompt.index("Widget 9.9 is out") < prompt.index("What is the latest Widget?"))
check("a page is cut at 6,000 characters", prompt.count("pad ") < 1600, str(prompt.count("pad ")))
check("the sources are listed for the reader", "source: https://example.org/r" in err)
rec = [json.loads(l) for l in open(os.environ["SMITH_LEDGER"])][-1]
check("the ledger row says search, on the cloud model", rec.get("search") is True and "gpt-oss" in str(rec.get("model")), str(rec)[:200])
check("no Gemini and no z.ai request was made", not any("googleapis" in u or "z.ai" in u for u in urls))

code, sent, err, out = run(["--tag", "research", "q"], pages={"results": []})
check("no results: exit 1 and the model is never asked (no answer from memory)",
      code == 1 and not any("11434" in u for u, _, _ in sent), f"{code} {[u for u, _, _ in sent]}")

os.environ["SMITH_OLLAMA_BALANCE"] = "5"
code, sent, err, out = run(["--tag", "research", "q"])
z = [b for u, b, _ in sent if "z.ai" in u]
check("allowance at the reserve: z.ai GLM + its web_search, and said so",
      code == 0 and z and z[-1].get("tools") and "reserve" in err, f"{code} {err[-200:]}")
os.environ["SMITH_OLLAMA_BALANCE"] = "none"
code, sent, err, out = run(["--tag", "research", "q"])
check("allowance unknown: z.ai too", any("z.ai" in u for u, _, _ in sent) and "could not be read" in err)
os.environ["SMITH_OLLAMA_BALANCE"] = "40"
key = os.environ.pop("OLLAMA_API_KEY")
code, sent, err, out = run(["--tag", "research", "q"])
check("no OLLAMA_API_KEY: z.ai too", any("z.ai" in u for u, _, _ in sent) and "no OLLAMA_API_KEY" in err)
os.environ["OLLAMA_API_KEY"] = key

code, sent, err, out = run(["--tag", "smoke", "--backend", "ollama", "--model", "kimi-k3.1-pro:cloud", "--search", "q"])
check("--search works on any Ollama Cloud tag named by hand",
      code == 0 and "web_search" in sent[0][0] and sent[-1][1].get("model") == "kimi-k3.1-pro:cloud", f"{code}")
code, sent, err, out = run(["--tag", "smoke", "--backend", "ollama", "--model", "qwen4-smith:35b-a3b", "--search", "q"])
check("--search on a LOCAL model is refused: it has no web search", code == 2 and not sent, f"{code} {len(sent)}")

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
