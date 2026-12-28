#!/usr/bin/env python3
"""Probes for gemini.py --url (2026-12-28, Josh: "add the page-read route"): Ollama Cloud reads
the page(s) given, and the model answers from them; nothing is searched. In-process main(),
urlopen faked, ledger in a temp dir. No model and no network.
    python3 -B scripts/test_page_read.py
"""
import contextlib, importlib.util, io, json, os, sys, tempfile, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="pageread-")
os.environ.update(HEAVY_DIR=TMP, SMITH_LEDGER=os.path.join(TMP, "usage.jsonl"), SMITH_NO_ARCHIVE="1",
                  OLLAMA_API_KEY="k", ZAI_API_KEY="z", SMITH_OLLAMA_BALANCE="40", SMITH_WITNESS_RATE="0")
os.environ.pop("OLLAMA_MODEL", None)
sys.path.insert(0, HERE)
spec = importlib.util.spec_from_file_location("g", os.path.join(HERE, "gemini.py"))
g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
g._witness = lambda *a, **k: None
PAGES = {"https://example.org/r": {"title": "Releases", "content": "Widget 9.9 shipped on 2026-12-20. " + "pad " * 30000},
         "https://example.org/b": {"title": "Blog", "content": "Widget news"},
         "https://example.org/empty": {"title": "App", "content": "  "}}


class R:
    def __init__(self, d): self.b = json.dumps(d).encode()
    def read(self, *a): return self.b
    def __enter__(self): return self
    def __exit__(self, *a): return False


def run(argv, fail_fetch=False):
    sent = []
    def fake(req, timeout=None):
        body = json.loads(req.data.decode()) if req.data else {}
        sent.append((req.full_url, body, dict(req.header_items())))
        if "web_fetch" in req.full_url:
            if fail_fetch:
                raise OSError("connection refused")
            return R(PAGES.get(body.get("url"), {"content": ""}))
        if "web_search" in req.full_url:
            return R({"results": [{"title": "t", "url": "https://s.org", "content": "c"}]})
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


code, sent, err, out = run(["--tag", "research", "--url", "https://example.org/r", "When did Widget 9.9 ship?"])
urls = [u for u, _, _ in sent]
check("bare research --url: Ollama reads the page, then an Ollama Cloud model answers",
      code == 0 and len(sent) == 2 and "ollama.com/api/web_fetch" in urls[0] and "11434" in urls[1], f"{code} {urls}")
check("nothing is searched", not any("web_search" in u for u in urls))
check("the fetch carries the URL and the key",
      sent and sent[0][1] == {"url": "https://example.org/r"} and "Bearer k" in str(sent[0][2]), str(sent[:1])[:200])
chat = sent[-1][1] if sent else {}
prompt = json.dumps(chat)
check("the model is gpt-oss:120b-cloud at think low", chat.get("model") == "gpt-oss:120b-cloud" and chat.get("think") == "low",
      f"{chat.get('model')} {chat.get('think')}")
check("the page, its URL and the rule to answer from it come before the question",
      "Widget 9.9 shipped" in prompt and "https://example.org/r" in prompt and "not from memory" in prompt
      and prompt.index("Widget 9.9 shipped") < prompt.index("When did Widget 9.9 ship?"))
check("a long page is cut to the 90,000-character budget, and stderr says so",
      prompt.count("pad ") < 23000 and "cut to the first 90,000" in err, f"{prompt.count('pad ')} {err[-300:]}")
check("the page read is listed for the reader", "source: https://example.org/r" in err)
rec = [json.loads(l) for l in open(os.environ["SMITH_LEDGER"])][-1]
check("the ledger row names the page and no search, and its purpose is the question",
      rec.get("urls") == ["https://example.org/r"] and not rec.get("search")
      and str(rec.get("purpose", "")).startswith("When did Widget 9.9 ship?"), str(rec)[:300])

code, sent, err, out = run(["--tag", "research", "--url", "https://example.org/r", "--url", "https://example.org/b", "q"])
prompt = json.dumps(sent[-1][1]) if sent else ""
check("two pages: both read, both before the question, the budget shared",
      code == 0 and sum("web_fetch" in u for u, _, _ in sent) == 2 and "[2] Blog" in prompt
      and "cut to the first 45,000" in err, f"{code} {err[-200:]}")

code, sent, err, out = run(["--tag", "research", "--url", "https://example.org/empty", "q"])
check("a page with no text: exit 1, the model is never asked",
      code == 1 and not any("11434" in u for u, _, _ in sent) and "no text" in err, f"{code}")
code, sent, err, out = run(["--tag", "research", "--url", "https://example.org/r", "q"], fail_fetch=True)
check("a fetch that fails: exit 1, the model is never asked",
      code == 1 and not any("11434" in u for u, _, _ in sent), f"{code}")

for argv, why in ((["--url", "file:///etc/passwd"], "a non-http address"),
                  (["--url", "https://a.org"] * 6, "six pages"),
                  (["--url", "https://a.org", "--search"], "--search with it"),
                  (["--url", "https://a.org", "--cascade"], "--cascade with it"),
                  (["--url", "https://a.org", "--backend", "gemini"], "the Gemini API backend")):
    code, sent, err, out = run(["--tag", "research", *argv, "q"])
    check(f"refused before any request: {why}", code == 2 and not sent, f"{code} {len(sent)} {err[-160:]}")

code, sent, err, out = run(["--tag", "smoke", "--url", "https://example.org/b", "q"])
check("a tag that falls to the Gemini API: refused, not silently ignored",
      code == 2 and not sent and "text backends" in err, f"{code} {len(sent)} {err[-160:]}")

os.environ["SMITH_OLLAMA_BALANCE"] = "5"
code, sent, err, out = run(["--tag", "research", "--url", "https://example.org/r", "q"])
check("allowance at the reserve: exit 2, told to use WebFetch, nothing sent",
      code == 2 and not sent and "WebFetch" in err, f"{code} {err[-200:]}")
os.environ["SMITH_OLLAMA_BALANCE"] = "40"
key = os.environ.pop("OLLAMA_API_KEY")
code, sent, err, out = run(["--tag", "research", "--url", "https://example.org/r", "q"])
check("no OLLAMA_API_KEY: exit 2, nothing sent", code == 2 and not sent and "no OLLAMA_API_KEY" in err, f"{code}")
os.environ["OLLAMA_API_KEY"] = key

code, sent, err, out = run(["--tag", "smoke", "--backend", "ollama", "--model", "kimi-k3.1-pro:cloud",
                            "--url", "https://example.org/b", "q"])
check("--url works with a model named by hand", code == 0 and "web_fetch" in sent[0][0]
      and sent[-1][1].get("model") == "kimi-k3.1-pro:cloud", f"{code}")
code, sent, err, out = run(["--tag", "research", "--search", "plain search still works"])
check("plain research search is unchanged: one search, no fetch",
      code == 0 and "web_search" in sent[0][0] and not any("web_fetch" in u for u, _, _ in sent), f"{code}")

print("\nALL PASS" if not fails else f"\n{fails} FAILED")
sys.exit(1 if fails else 0)
