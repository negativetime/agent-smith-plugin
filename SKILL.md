---
name: agent-smith
description: >-
  Offload bulky or research-heavy text work to the already-paid fleet — z.ai GLM for bulk
  drafting, Google Gemini (via GEMINI_API_KEY) for --file and --search — then
  verify and finish with Claude to spare Claude's tokens and context. Trigger PROACTIVELY,
  even if Gemini isn't named, whenever the heavy part of a task is generating or digesting
  text: web research on current facts or "what's new/changed in X" with source links;
  summarizing, digesting, or extracting from one long document OR many files (PDFs,
  transcripts, interviews, logs, CSVs, contracts) into bullets, tables, quotes, or themes;
  classifying or transforming many records; drafting a plan, proposal, roadmap, or research
  write-up; website, landing-page, or marketing copy (blog, FAQ, headlines, first-draft
  HTML/CSS); config or infrastructure boilerplate as text (wrangler.toml, Worker scaffolds,
  Dockerfiles, CI YAML, IaC modules); turning one announcement into many platform-specific
  social or marketing posts; or any mass first-draft code or boilerplate. Trigger for CODE
  work too: drafting a new module, class, CLI tool, or test suite from a clear spec; porting
  or translating code; or a multi-step scratch-sandbox build (fix-a-bug, add-a-feature,
  build-a-small-app) via the bundled smith_agent.py tool loop. Also trigger when the user
  says "use Gemini" or "agent-smith", mentions the local fleet, asks to save Claude tokens,
  or asks where tokens go / to audit or reduce Claude token usage. Gemini drafts; Claude scopes,
  cross-checks, integrates, and delivers. Do NOT use for short/quick/interactive work, small
  edits, correctness-critical debugging, or security-sensitive tasks — and never for the
  EXECUTION half of a task: deploying to Cloudflare, posting to a live account, committing or
  building, or anything needing your credentials, tools, or live repo context. Gemini has no
  access to your accounts or tools, so those stay on Claude or a script you control. Don't use
  it to install or configure Gemini itself.
---

> ⚠ **GEMINI IS OUT OF THE RUNNING (Josh 2026-12-24; on 12-23 "tapped out for the month").** Its
> lanes sit under a **$20 a month cap** he keeps "mostly for experiments"; on 12-23 the CLI
> answered 429 after about 1,190 judge calls, then hung. `gemini_hold()` in gemini.py: no route
> picks Gemini by itself (a long-digest spill skips the CLI, `--cascade` skips T3, research
> never names it). A call that names `--backend gemini|gemini-cli`, or lands on Gemini because
> no table routes its tag, still runs behind a WARNING. `SMITH_GEMINI_HOLD_UNTIL=off` brings it
> back for one call or shell. Wherever older text below offers Gemini, `--model pro` or
> `gemini-cli` as a route, a fallback, a judge or a second reader, this banner wins.
>
> ✅ **WEB RESEARCH IS ON OLLAMA CLOUD (Josh 2026-12-24: "Use Ollama Cloud for web").** Bare
> `--tag research` asks ollama.com's own web search (`/api/web_search`, `OLLAMA_API_KEY`), puts
> up to 8 pages in front of the question and has `gpt-oss:120b-cloud` (`--think low`) answer
> from them, in 2 to 4 s. Measured the same day on the ten release questions, twice a lane
> (`evals/research_ollama_cloud_2026-12-24.*`): gpt-oss and `kimi-k3.1-pro:cloud` 20 of 20
> once read (the one "miss" was Rust 1.101.0, out that day), `deepseek-v4.1-flash` 18 of 20;
> z.ai GLM + its web_search had 5 to 6 of 20 on 12-20. `--search` also works on any Ollama
> Cloud tag named by hand; a local model is refused. Metered: with no key, or the allowance at
> its $5.00 reserve or unreadable, the call falls back to z.ai GLM and says so. One search, one
> answer, no tool loop: a question needing several searches is still Claude's, and a version
> or date you will act on is still worth one look at the source. Where older text below says
> research goes to z.ai or Gemini, this banner wins. Probes: `scripts/test_research_route.py`.
>
> ✅ **PAGE READS ON OLLAMA CLOUD, AND MAIN-SESSION WEB CALLS ARE REFUSED (Josh 2026-12-28: "add
> the page-read route and the main-session refusal").** Four days after the banner above, Claude
> had made 226 web calls (12-25 to 12-28) against ONE fleet research run; 158 of them read a page
> the caller already had, which a search does not replace. `--url URL` (repeatable, up to 5) has
> ollama.com read the page (`/api/web_fetch`) and puts it before the question; a bare
> `--tag research --url` answers on `gpt-oss:120b-cloud`, nothing is searched, and the pages
> share a 90,000-character budget. No key or the allowance at the reserve: exit 2 (read the
> page with WebFetch). Live 12-28: python.org/downloads, "Python 3.15.3, Dec. 8, 2026",
> matching the page. `research_nudge.py` now REFUSES a main-session WebSearch, WebFetch or Exa
> call and gives the command (a search: `--tag research "<query>"`; a page: `--tag research
> --url <url> "<question>"`). Re-sending the IDENTICAL call within 30 minutes runs it (for
> searches that build on each other, a page behind a login or drawn by scripts, or a fleet call
> that failed); `[claude]` in a WebFetch prompt runs it at once; SoundCheck lookups run. Subagents
> are never refused (the hook input's `agent_id` marks them): the web-fetch agent has no shell,
> so it gets nothing, and the others get the old nudge. Each refusal, escape and nudge is a
> line in `data/nudges.jsonl` (hook "research"). Probes: `scripts/test_page_read.py`,
> `scripts/test_research_nudge.py`.
>
> ✅ **EVERY z.ai ROUTE IS `glm-5.4` (2026-12-20, Josh: "it should only use GLM 5.4", every
> route).** `ZAI_MODEL` in gemini.py: translate, copy-draft, subagent-fanout, research (+ the
> Gemini-quota research fallback), long-digest's last spill, `--batch` on openai, cascade T2,
> `smith_agent --explore`, limit_handoff's opus/sonnet slots (haiku stays `glm-5.3-flash`: no
> 5.4 flash exists). code-draft and doc-format were already 5.4. A z.ai glm-5.4 call with no
> `--think` sends `reasoning_effort=low` (z.ai's default max ran away, 11-27); the handoff's
> Anthropic endpoint takes no effort field. Known when chosen: long-digest 0g/1b on 5.4, translate
> tied 5.3 in the gym, the rest ungraded on 5.4. 12-20 RESEARCH EVAL (10 release questions x2,
> truth read from each project's own source that day; evals/research_glm54_vs_53_2026-12-20.*):
> glm-5.3 5/20 (14 wrong versions, 1 no-answer), glm-5.4 low 6/20 (9 wrong, 5 no-answer), glm-5.4
> high 5/20. 5.4 low is no worse and states fewer stale versions, so research stays on it; but
> GLM research is right only ~1 time in 4: RE-VERIFY every version and date. Grade early 5.4
> runs on every route. Where older text below says glm-5.3 for a route, this banner wins.
>
> ✅ **QWEN4 IS THE LOCAL MODEL (2026-12-13).** `qwen4-smith:35b-a3b` = Qwen4-35B-A3B on
> Ollama (~35 GB, 65k context, a thinking model), built from `ollama/Modelfile.qwen4-smith`.
> agent-gym: L3 6/6 + 18/18, code-gen 15/15, struct/extract/grounding/docs/doc-format pass.
> In the code: `classify` defaults to it; a bare `--backend ollama` uses it again (no more
> refusal); cascade T1 = Qwen4 and `classify` starts at T1; `BLOCKED` is empty. WEAK:
> translate 10 of 20 (placeholders 0 of 4), code review 0 of 4 (found neither planted bug):
> both warn and keep z.ai
> `glm-5.3`. No vision suite has graded it, so `vision-prescreen` stays on Gemini. Its ledger
> starts at zero: run `verdict.py` on its calls. Tag gone? `ollama pull qwen4:35b-a3b &&
> ollama create qwen4-smith:35b-a3b -f "$SKILL/ollama/Modelfile.qwen4-smith"`. Where the
> 11-28 banner below disagrees, this one wins.
> ⚠ **A cold call can hang.** While the claude-mem observer (`llama3.2:3b-obs`) is loaded,
> Ollama can decide to unload it before loading Qwen4, and the observer is almost never idle,
> so the load just waits. Seen twice on 12-13, at 8.0 and at 22.6 GiB of free RAM: the load sat
> 20 min the first time, and calls died at the 600 s timeout both times. `ollama ps` shows the
> observer as "Stopping...". It clears on its own; `ollama stop` does NOT clear it (it only
> marks the model). What clears it at once: with the Qwen4 request already waiting, stop the
> observer's runner process (the `llama-server` whose `--model` is the observer's blob). Qwen4
> loads that second and the observer reloads beside it. It is claude-mem's model: ask Josh.
> Warm, a classify call takes about 1 s.
>
> ⚠ **LOCAL FLEET SHRANK 2026-11-28.** Josh removed `gpt-oss:20b`, `qwen3-vl:4b` and
> `llama3.1:8b` from Ollama (idle since 10-03 / 09-06 / 11-09; disk was at 3 GiB). Every
> mention of them below is HISTORY, not a route. What is left locally: `llama3.2:3b` (tiny,
> `classify` default) and `llama3.2:3b-obs` (claude-mem observer). In the code:
> `subagent-fanout` → z.ai `glm-5.3`; `vision-prescreen` → the Gemini default (`--file`);
> cascade `classify`/`subagent-fanout` start at T2; a bare `--backend ollama` now REFUSES
> without `--model`; the witness runs only if `SMITH_WITNESS_MODEL` is set. Private or
> SoundCheck content that must stay on the Mac: `--backend fm` (Apple's on-device model).
> To bring a lane back: `ollama pull <tag>`, re-add its line in `gemini.py`, re-run the gym.
>
> **2026-12-13/14 the fleet grew back (agent-gym December refresh, Josh's yes per lane):**
> `qwen4-smith:35b-a3b` is the local text model (`classify`, cascade T1, bare `--backend
> ollama`). `qwen3-vl:4b` is installed again as `VISION_LOCAL` (re-pulled, scanned clean 12-14):
> an image on an explicit `--backend ollama` call picks it, and `--tag vision-prescreen` routes
> there when EVERY `--file` is an image (a PDF still goes to Gemini). Tall images (height > 2x
> width) are cut into overlapping page-sized parts first (`local_images`, macOS `sips`;
> `--no-tile` opts out): untiled, this pull read the suite's 1275x5625 page at 70% with 9 invented
> fields over 3 runs; tiled, the four original pages read 100% with 0 invented (12-15). On the new
> tall WEB page (web_tall, 1280x6400) fixed cuts sliced two lines and both were misread every run,
> so parts are now cut along blank rows: 7/8, the miss being '1Z' read as '12' in a 23-character
> tracking code (the digit-string rule below). Whole, the same page read 3/8. `embed.py` embeds LOCALLY by default on embeddinggemma-2 (see
> Embeddings below). Probes: `test_vision_local.py`, `test_embed_local.py`.

# Gemini Offload

## The deal

You (Claude) are the orchestrator and the quality bar. **Delegate the bulk, keep the
judgment.** Backend output is an intermediate, never a deliverable — pull every result
through your own review before it counts. This spends the fleet's tokens instead of
Claude's, per the user's standing quota-economy preference.

## What to offload vs. keep

**Offload** (voluminous and checkable): research/fact-finding (`--search`), digesting big
inputs (`--file` — let the backend read the 200 pages, not you), first-draft generation
(code, configs, tests, copy from a clear spec).
**Keep** (subtle, stateful, expensive to get wrong): orchestration, repo-aware edits,
correctness-critical reasoning, security, final review + integration.
**Break-even:** don't offload small work — overhead exceeds savings below ~50 KB input /
a page or two of output (measured; see [references/measured-results.md](references/measured-results.md)).
**Route elsewhere — persistent corpus:** when the corpus is one Josh will interrogate
*repeatedly* (not one-shot digested), or he wants an audio overview of it, use the
`notebooklm` skill instead of `--file`/`long-digest` — a notebook persists and re-answers,
a `gemini.py` call is one-and-done. ⚠ NotebookLM runs do NOT touch `data/usage.jsonl`, so
`gap_report.py` cannot see them — say so in the report or the route reads as "Claude did it".

## Task playbooks

**Offload the words, keep the action** — anything that deploys, commits, posts, or charges
stays with you (backends have no credentials).

| Workflow | Offload | Keep |
|---|---|---|
| Planning | research, draft plans, option write-ups | the decision, repo specifics |
| Website content | copy, blog/FAQ, first-draft HTML/CSS | wiring, voice/legal pass, browser test |
| Cloudflare/infra | wrangler.toml, Dockerfiles, CI YAML *as text* | the deploy — your MCP + creds |
| Business postings | announcement → per-platform posts | actual posting; final approval |
| Info-doc HTML (the HTML-docs rule) | md-draft → styled HTML via `references/html-doc-shell.html` | the draft's content, parity check, saving |

Full recipes: [references/playbooks.md](references/playbooks.md).

## The loop

1. **Scope** — tight, self-contained prompt; the backend has none of this conversation.
2. **Delegate** — pick backend + model below.
3. **Review in proportion to payload** — backends hallucinate APIs/citations; run/lint code.
   **Never re-ingest a large input to verify** — sample: check format, a few known anchors,
   spot-check sections. (Full re-read = you paid twice.)
4. **Finish** — integrate yourself; send focused revision prompts rather than redoing.
5. **Report + record the verdict** — tell the user what you delegated and verified, then:
   `python3 "$SKILL/scripts/verdict.py" good` (or `bad "why"`). One line, every review.
   When a check backs the grade, attach it: `--evidence FILE` (or `-` for stdin) takes the
   pytest output, the list of URLs that resolved, the length or diff check. It is copied to
   `data/evidence/` (git-ignored) with its sha256; `verdict.py audit` re-checks every proof
   and exits 1 on a deleted or edited one. Match the proof to the shape. In research, doc-format,
   code-draft and app-build it is what lets a streak of 10 reach spot-check (see Verdicts).
   Empty files are refused.
   ⚠ With other sessions running, a bare verdict grades the newest run of ANY session
   (2026-10-18: one landed on another session's classify run). Pass `--run-id` (or `--ts`)
   from your own run's ledger row; `grep '<your --purpose>' data/usage.jsonl` finds it. When
   several runs fit one `--ts` (parallel runs finishing in the same second), verdict.py
   refuses and lists their run_ids rather than guess.

## Using the helper

`scripts/gemini.py` — answer on stdout; model/tokens/sources on stderr (read both).
Pure stdlib, runs on macOS/Linux/Windows (`python3` vs `python`; skill dir
`~/.claude/skills/agent-smith` vs `%USERPROFILE%\.claude\skills\agent-smith`).
Key: `GEMINI_API_KEY` (fallback `GOOGLE_API_KEY`) in the environment.

**`--tag SHAPE` is REQUIRED on every call** (enforced in code 2026-07-28 — an untagged call
exits 2 before spending anything). Habit alone left 863/915 runs untagged and therefore
invisible to `gap_report.py` and the hebbian router. Reuse an existing shape or coin one;
use `--tag smoke` for throwaway routing checks so they stay out of the review queue.

```bash
SKILL=~/.claude/skills/agent-smith
python3 "$SKILL/scripts/gemini.py" --tag copy-draft "Explain X in 5 bullets"
cat spec.txt | python3 "$SKILL/scripts/gemini.py" --tag draft-spec "Make a checklist"
python3 "$SKILL/scripts/gemini.py" --search --tag research "What's new in Swift?"
python3 "$SKILL/scripts/gemini.py" --file report.pdf --tag long-digest "Summarize as bullets"
python3 "$SKILL/scripts/gemini.py" --file inv.pdf --schema s.json --tag classify "Extract items"

# BATCH (local, zero Claude tokens per item): manifest = one path per line;
# images ride vision, text appends to prompt; per-item .out.txt + ONE JSON summary.
python3 "$SKILL/scripts/gemini.py" --backend ollama --batch files.txt --tag classify --out-dir out "Classify: ..."

# CONSENSUS batch (disagreement fires escalation): each item on TWO local models at
# temp 0; agree -> accept; disagree -> .A/.B files + _escalate.txt queue. SHORT outputs only.
python3 "$SKILL/scripts/gemini.py" --backend ollama --model llama3.2:3b \
  --batch records.txt --consensus gpt-oss:20b --tag classify --out-dir cls "One word: ..."
```

Windows: same flags, `python` launcher, `Get-Content` for stdin.
**Flags:** `--tag` (REQUIRED) · `--model` · `--system` · `--file` (repeatable) · `--search` ·
`--json`/`--schema` · `--temperature` · `--max-tokens` · `--thinking-budget N` (Gemini) ·
`--think on|off|low|medium|high|max` (ollama; gpt-oss ignores `off`, use `low`; on z.ai
`low|high|max`, sent as `reasoning_effort`: z.ai defaults to max, which ran GLM-5.3 EMPTY on
doc-format, long-digest and code-draft, so those tags now send `low`; doc-format
and code-draft run glm-5.4 [2026-11-27]) ·
`--preflight` (gemini-cli syntax check) · `--list-models` · `--no-tailor` (below).
API internals: [references/gemini-api.md](references/gemini-api.md).

**`--json` keeps the first complete JSON value (2026-11-07).** With `--json` or `--schema`, a
single-run answer that opens with one complete object/array followed by NON-JSON text (measured:
a corrupted fragment of another answer) is delivered as that value alone. The raw answer is
archived as `output_file_raw`, stderr says what was dropped, and the ledger row records
`json_status`, `json_flag`, `json_dropped_chars` and `json_dropped` (its first 160 chars).
It **never** trims when another JSON value follows (rows in a row such as
`[0,"ADS","H"],[1,"PERSONAL","H"]`, or a second object), never strips a code fence, never
completes truncated JSON and never pulls a value out of prose. `json_status`: `ok` · `fenced`
(valid inside a fence, delivered unchanged) · `trimmed` · `trimmable` (it would have trimmed, but
`--json` was not given) · `multiple` · `malformed`. A run that asked for no JSON and does not look
like JSON gets no fields. `json_flag` shows which callers pass `--json`. Not covered: `--batch`
(per-file output, and `--consensus` compares raw text) and `--cascade` (its own gate). On the
ollama and OpenAI-compatible backends `--json` does not change the request (only the Gemini API
honours it), so the trim is all it does there. `SMITH_JSON_TRIM=0` keeps the status, stops the trim.

**Per-model prompt tailoring (2026-07-26).** `--system` carries TASK framing (role/style);
`gemini.py` separately auto-appends a MODEL framing clause — a known, measured failure mode
for whichever model is actually resolved (e.g. gpt-oss:20b → strip reasoning-residue dead
code before returning; qwen3-vl:4b → flag long digit strings as unverified unless reading a
crop). Every call through a profiled model gets the fix instead of relying on Claude to
retype a lane note by hand. Table = `MODEL_PROFILES` in `gemini.py` (evidence-only: add an
entry after a `verdict.py bad`, not a hunch). `--no-tailor` opts a single call out; a
`[tailor]` stderr line + `"tailored"` ledger field confirm it fired. `ROUTE_WARNINGS` (not
suppressed by `--no-tailor`) separately flags a known-bad model+tag combo already called out
as a Route BLOCK below — a routing decision, not something a prompt clause should paper
over. Design + verification: [references/model-tailoring-2026-07-26.md](references/model-tailoring-2026-07-26.md).

## Backends (`--backend`) — default `gemini`, reach for edges

| backend | runs on | cost | files/web | use when |
|---|---|---|---|---|
| `gemini` | Google cloud (`GEMINI_API_KEY`) | free tier, rate-limited | **yes** | ⚠ **specialist since 2026-09-05, no longer the bulk default** — reach for it for `--file`/`--search`, the only things ONLY it can do. Its quota is the **API's**, separate from the consumer Gemini Pro plan; Pro buys this backend nothing |
| `gemini-cli` | your OAuth login | ⚠ **CAPPED, not flat: $20 a month, kept "mostly for experiments" (Josh 12-23). OUT of the running since 2026-12-24** | no | Experiments, or a small job when the free API is slow (measured 2026-07-12: 3.8s vs 50s+ congested API). Never bulk: on 12-23 about 1,190 judge calls used the month up (429), then the CLI hung. Text-only: pipe file contents via stdin. Until 2026-12-24 this row called it "already bought" |
| `fm` | this Mac (~3B) | free | no | private + simple bulk (`FM_HELPER` path) |
| `ollama` | this Mac **unless the tag is a cloud tag** (`:cloud` OR `:<size>-cloud`, e.g. `gpt-oss:20b-cloud`) | free, unlimited — **except cloud tags** | images yes | private/offline/high-volume; the FLEET below. ⚠ **`--model <name>:cloud` is NOT local**: a signed-in daemon proxies it through `localhost:11434` to Ollama's servers, so it leaves the machine and spends the metered allowance. It looks identical to a local call at the call site — see Ollama Cloud below |
| `openai` | any OpenAI-compatible URL | free tiers exist | no | burst beyond Gemini; shorthands `groq`\|`openrouter`\|`openai`\|`ollama`; auth `OPENAI_API_KEY` (Groq: `GROQ_API_KEY`). Groq `openai/gpt-oss-120b` = verified free frontier-adjacent. **Free clouds may train on your data** — which matters for SoundCheck material (Listen, Inc.'s IP, code-guarded) and credentials; Josh's own work is fine here |

## Escalation ladder — `--cascade` (2026-10-20, opt-in)

Idea taken from the "small / medium / large local" router pattern, minus the parts that do
not fit this Mac. **Claude already picks the tag, so a small-model prompt classifier adds a hop
and a silent-misroute risk; the part worth taking is the CASCADE.** Start at the cheapest rung the
tag has earned; if the output fails a *mechanical* gate, hand the same prompt up one rung.

```bash
python3 "$SKILL/scripts/gemini.py" --cascade --tag classify "One word: ..."
python3 "$SKILL/scripts/gemini.py" --cascade --tag code-draft --gate python "Write ..."
python3 "$SKILL/scripts/gemini.py" --cascade --ladder T1,T2 --tag subagent-fanout "..."   # explicit
python3 "$SKILL/scripts/cascade.py" --report     # escalation rate per tag, from the ledger
```

| rung | model | note |
|---|---|---|
| T0 | `llama3.2:3b` local | on NO default ladder (0.00 on gym struct_classify); reach it with `--ladder T0,T1,T2` |
| T1 | `qwen4-smith:35b-a3b` local (since 12-13; was `gpt-oss:20b`) | free/private; thinking model, so `min_max_tokens` 32000; a cold call loads ~35 GB first |
| T2 | z.ai `glm-5.3` | the "large" tier, already paid; the first rung for every default ladder except `classify` |
| T3 | `gemini-cli` pro | capped login ($20 a month), text only; SKIPPED: Gemini is out of the running (top banner) |

Default ladders (`LADDER_BY_TAG` in `cascade.py`) only add rungs ABOVE the route the tag already
earned, so `--cascade` never starts lower than the plain call would. Unknown tags: T2, T3.

- **Gates are mechanical only:** empty, `finish_reason=length`, `--json` that does not parse,
  `--gate python` syntax error, a described-not-done reply, a rung that exits. A pass means
  "worth reviewing", never "correct": the verdict loop is unchanged.
- **Local rungs are skipped** when load > 1.5 x cores or Ollama is not answering
  (local-fleet-preflight, now enforced). Missing `ZAI_API_KEY` skips T2.
- **SoundCheck:** cloud rungs are DROPPED from the ladder (not rerouted). An all-cloud ladder
  exits 2 with no call made. Path-based, like the plain guard.
- **Blocked pairs** (`BLOCKED` in `cascade.py`) are removed with no override. Empty since
  2026-12-13: the one block, `T1` + `doc-format`, was gpt-oss:20b's; Qwen4 passed that task.
- **Only the winner prints.** Failed rungs are ledgered as `script: cascade-attempt`, tied to the
  winner by `cascade_id`; they stay out of the review queue, `verdict.py`, `gap_report.py` and the
  hebbian weights (a gate failure is a mechanical signal, not a verdict).
- **The report only advises.** It never edits a routing table: a table changed by a report nobody
  read is the stale-derived-state class. A tag escalating >= 40% over >= 5 runs is flagged to start higher.
- Refused (exit 2) rather than ignored: `--backend/--model/--search/--batch/--consensus/--think/
  --schema/--file` with `--cascade`.
- Off by default. Flip a tag to cascade-by-default only after `--report` shows real runs.
- Probes: `python3 -B scripts/test_cascade.py` (no model calls; 7 guards mutation-tested).

## Local fleet routing (gym-earned; evidence → [references/measured-results.md](references/measured-results.md))

- **Qwen4 (`qwen4-smith:35b-a3b`) is the one strong local model since 2026-12-13.** Private or
  offline work goes here: classify (the default), code-gen, structured extraction, grounding,
  long private digests up to its 65k window. Not translate or code review (warnings fire).
  The bullets below that name `gpt-oss:20b`, `gemma4`, `qwen3-coder` or `qwen3-vl` are history.
- **Music switch (2026-12-13).** While `~/.claude/heavy/MUSIC` exists (`music on`, the heavy
  queue's switch) no local model runs: `gemini.py`'s `call_ollama` and `smith_agent.py`'s `chat`
  exit 1 before any request and name the cloud route. A cloud tag still goes out. Send the call
  to `--backend openai --base-url zai-coding --model glm-5.3`, or wait for `music off`. Never
  work around it. Probes: `scripts/test_music_switch.py`.

- **Quality code / app builds:** `gpt-oss:20b` (12 GB) — TRUSTED code-gen/struct/edits/
  app-builds (double perfect sweep). Review watch-item: reasoning residue (commented-out
  debug prints, dead branches, doc claims for absent code).
- **Vision + design: `gemma4:26b` REMOVED 2026-08-16** (18 GB reclaimed, Josh's call). It held
  the design crown and was the image auto-pick, but had gone 4 weeks unused and the vision-v1
  suite measured it INVENTING 4 fields on a tall page (20% recall in 6s — it wasn't reading)
  where `qwen3-vl:4b` scored 100% at a fifth the size. **`gemini.py`'s image auto-pick now
  resolves to `qwen3-vl:4b`.**
- **DESIGN lane RE-GATED 2026-08-16 — `gpt-oss:20b` takes it (20.0/24 blinded).** 4-way
  re-gate after gemma4 left: gemini-pro 22.5 · **gpt-oss:20b 20.0** · qwen3-coder:30b 15.0 ·
  gemini-flash incomplete (503). So local design work goes to `gpt-oss:20b`, **not**
  `qwen3-coder:30b`, which was weak here (dead branches, falsely-documented exceptions, a
  printed success message for work it never did). ⚠ It held the SPEED lane; those weights
  were REMOVED 2026-09-22 and that lane is now vacant (below).
  ⚠ Known, REPLICATED defect: gpt-oss:20b writes *int-only `consume` on a float bucket* in
  rate-limiter-shaped code — same flaw as 07-04, six weeks apart. Review numeric-boundary
  code from it. ⚠ `--tag design` still defaults to **flash**, deliberately: flash TIED pro
  (11.5) on the only task both finished, so there is no measured basis for a pro override.
  Pass `--model pro` by hand when a design task deserves the ceiling.
- **Vision pre-screen — TRUSTED (2026-07-12, 2-consecutive gate):** `qwen3-vl:4b` (3.3 GB
  dl, ~8 GB loaded, 256k ctx) — co-resides with gpt-oss:20b. Run 1: **9/9** (incl. tiny-text
  OCR on a dense SC editor); run 2: **8/9 on fresh corpus incl. a TALL 5265px scroll** where
  it read even small-text prices correctly (no gemma4-style invention). The one miss —
  dropped a leading digit in a 10-digit app ID on a full-window shot — read EXACTLY on a
  field crop. **Lane rule: for exact long digit strings (IDs, serials, keys), crop the field
  first or double-read.** Use for "which screen / did the dialog open / read this field":
  `--backend ollama --model qwen3-vl:4b --file shot.png`. gemma4:26b keeps the
  quality/design crown.
- **Fast bulk drafts: `qwen3-coder:30b` REMOVED 2026-09-22** (18 GB reclaimed, Josh's call —
  unused since 2026-09-09, and the disk was needed for the Bibliome bundled-model bake-off).
  It was the ollama default and the 2–8s one-shot lane. **The SPEED lane is now vacant**; no
  local model has earned it. `gemini.py`'s bare-ollama default now resolves to `gpt-oss:20b`
  (slower, but TRUSTED and already resident for the claude-mem observer). Re-pull and
  re-gate before routing to the 30b again: `ollama pull qwen3-coder:30b`.
- **Long private digests — NEW LANE (validated 2026-07-12):** `gpt-oss:20b` at up to
  **131k context** — RAM stays flat at 12 GB (MXFP4 MoE), 3/3 needle recall + correct
  comprehension measured at 52k tokens (~4.6 min). `gemini.py` now auto-sizes `num_ctx`
  from input length (Ollama silently truncates otherwise). Use for transcripts/contracts/
  logs too private for free cloud tiers; beyond ~130k tokens split it or use `--backend
  gemini` (1M). Caveat: the witness re-run doubles the cost of a long-prompt call.
- **Lighter backup: REMOVED 2026-08-16.** `qwen2.5-coder-smith:14b` (9 GB, our gym-gated
  fine-tune) was deleted after 18 ledger runs and zero good/bad verdicts in either
  direction — an unverified route occupying disk, not a trusted one. Re-pull and re-earn
  a slot with real verdicts before routing to it again.
- **Bench / second opinion:** `agents-a1` (21 GB, trusted everywhere, no lane) — decorrelated
  lineage; premium consensus/witness third voice. `llama3.2:3b` = tiny text floor only.
- **Cloud model choice:** `flash` for bulk text; **`pro` for code/design/research synthesis**
  and as escalation when local attempts fail.
- **Residency (36 GB Mac, since the claude-mem observer went local 2026-07-12):** the observer
  keeps `gpt-oss:20b` (12 GB) hot most of the day. The residency conflict that motivated this
  paragraph is GONE as of 2026-09-22: gemma4:26b (08-16) and qwen3-coder:30b (09-22) are both
  removed, so nothing local competes with the observer for GPU memory any more. Local text is
  `gpt-oss:20b`, vision is `qwen3-vl:4b` (3.3 GB, co-resides). If Ollama wedges
  (model stuck "Stopping...", requests hang): `kill` the `llama-server` runner PID, or
  restart Ollama.app.
- Always: **the model drafts, you verify** — every winner has shipped a bug a review caught.

## DEFAULT-TO-LOCAL / DEFAULT-TO-PAID routes — gap report 2026-07-25, updated 2026-07-28

**Enforced in code as of 2026-07-27 (cost pass — user wants minimum spend):** `gemini.py`'s
`DEFAULT_LOCAL_FOR_TAG` table auto-routes `--tag doc-format|classify|vision-prescreen|
subagent-fanout` to the free local model below whenever BOTH `--backend` and `--model` are
left unset — logs `[cost] --tag X defaults to local`. Passing either flag explicitly still
wins (e.g. `--backend gemini` forces cloud). `--search` always forces cloud (no local web
grounding) regardless of tag.

**`code-draft` AND `long-digest` moved to a NEW `DEFAULT_PAID_FOR_TAG` table as of
2026-07-28** — bare `--tag code-draft` or `--tag long-digest` now route to the z.ai
**GLM Coding Plan** (`glm-5.3`, `https://api.z.ai/api/coding/paas/v4`, needs
`ZAI_API_KEY`), logging `[paid] --tag X defaults to the z.ai GLM Coding Plan`. Flat $18/mo
subscription — the marginal cost of one more call is $0.00, so this table is checked BEFORE
the free-local table and wins where both would apply. `code-draft`'s justification:
agent-gym swept it 27/27 the same day (all 5 agentic tasks incl. native tool-calling), beat
the local TRUSTED baseline's wall-clock on 4/5 agentic tasks, and the user explicitly asked
to prioritize a resource already paid for.

`long-digest`'s justification is different and worth stating precisely, because it's a
judgment call, not just a benchmark win: a head-to-head vs the local TRUSTED baseline
(`gpt-oss:20b`) on the same document + same 5 questions scored GLM 4/5 in 25s vs
gpt-oss:20b 5/5 in **4:49** — an 11x wall-clock gap for a one-point accuracy difference.
The user's call: Claude verifies every delegated output regardless of which model drafted
it — that's not new for this tag, it's the standing rule — so a small accuracy gap
shouldn't outweigh an 11x time cost; verification is the constant, optimize the other
variable. GLM's context window (1M, docs-verified) comfortably exceeds gpt-oss:20b's 131k,
so this isn't a capacity tradeoff either.

**Privacy scope, narrowed by Josh 2026-09-05: only SoundCheck material is off-limits.**
His own apps, repos, notes, drafts and marketing copy are fine on a cloud backend — do not
hedge about them or ask. The exception is real and is not about Josh's preference: SoundCheck
material is **Listen, Inc.'s IP** (SC + hardware manuals, unreleased DEV25 build docs,
Perforce material, AES papers, a protocol capture), so it is not ours to put on someone
else's servers. Credentials and third-party PII stay local for the obvious reasons.

**The SoundCheck rule is enforced in code, not by this paragraph** (`enforce_soundcheck_guard`
in `gemini.py`, added 2026-09-05 — the salem-bus-data lesson was that prompt rules alone
failed and code guards fixed it). Any `--file`/`--batch` path, or a cwd, resolving under a
path containing `soundcheck` **hard-exits (2)** on a cloud route, where "cloud" includes
⚠ `--backend ollama --model <name>:cloud` — AND the registry's second spelling
`<name>:<size>-cloud` (`gpt-oss:20b-cloud`), which the guard missed until 2026-09-11 — both
of which look local at the call site but are not.
It blocks rather than silently rerouting, because a local model may be the wrong tool for
that task too and Josh should pick.

⚠ **The guard is path-based and cannot see prose you paste into the prompt.** That part is
still on you. And note `--file` does NOT work for documents on a local backend (images
only), so the local route for a SoundCheck doc is a pipe:
`cat <path> | gemini.py --backend ollama --model qwen4-smith:35b-a3b '<instruction>'`
(or `--backend fm`, Apple's small on-device model).

Every paid-default tag auto-raises `--max-tokens` to a measured floor (**32000 since
2026-09-05**, was 8000) if the caller left it unset or too low — a budget calibrated for one
shape can leave another shape returning EMPTY content, since GLM spends part of its budget on
a hidden reasoning channel before writing anything visible. Passing `--max-tokens` explicitly
still wins if it's already at or above the floor.

**Why 32000, measured against this exact endpoint 2026-09-05:** glm-5.3 returned
`finish_reason=length` with `content=""` on **six of six** attempts at `max_tokens` 8000,
spending 7994–8000 of its 8000 tokens on the hidden reasoning channel, then wrote a full
19–25 KB module on **three of three** at 32000 (13.6k–23.2k reasoning tokens first). 8000
was never a floor, it was a coin flip that had been landing. Raising a **ceiling costs
nothing** — you are billed for what is generated, not for what you allowed — so treat this
as insurance, not spend. The table's model string also moved `glm-5.2` → `glm-5.3`: z.ai
retired 5.2 in place on 2026-08-14, so the old string had been silently running 5.3 while
logging the wrong name into the ledger.

`--backend ollama --model qwen4-smith:35b-a3b` is the explicit local override for `code-draft`
(gym code-gen 15/15; it was `gpt-oss:20b` until that model was removed 11-28) —
local stays free/private, just no longer the silent default. ⚠ The `qwen3-coder:30b` and
`gemma4:26b` overrides named here until 2026-09-22 are both REMOVED; pulling them back is a
download, not a flag.

Any remaining tag with neither a `DEFAULT_PAID_FOR_TAG` nor `DEFAULT_LOCAL_FOR_TAG` entry
still defaults to the Gemini API — their evidence isn't strong enough yet to force a
different route silently.

Reach for these WITHOUT re-deriving the gap report; each is a measured gap joined with a
ledger-trusted (or trial-ready) route. Tag every run so the streak builds.

- **Read-only repo questions (what a Claude Explore subagent does)** → `smith_agent.py
  --explore DIR --question "…"`, or `--fanout q.txt -j 4` for several at once. See "Explore
  mode" under smith_agent below. 5/5 correct on its first live trial, 2026-10-03.
- **Read-only fan-out / grep-and-summarize sweeps** → `--backend ollama --batch`
  (`--tag subagent-fanout` — must match `gap_report.py`'s `SHAPES` tag exactly, or the run
  is invisible to the gap report; `fanout-digest` was a stale/wrong tag name here until
  2026-07-27, never actually used). Biggest untouched vein: 663 Claude-side Agent/Explore
  calls, still **0% delegated** as of 2026-07-28. First real evidence landed that day
  though: a 10-file read+summarize test against `zai-glm-5.2` scored 10/10 against ground
  truth (verdict good) — a genuine trial-ready result, not just an untested route anymore.
  **Correctness-critical work (code review, bug hunts) is fair game for this tag too** —
  the fleet drafts candidate findings, Claude re-verifies every one against the real file
  before acting; see playbook 6 in
  [references/playbooks.md](references/playbooks.md) for the prompt template that fixed a
  measured 0/4-false-positive run (`--max-tokens` floor raised to 8192, `gpt-oss:20b`'s
  profile clause now demands a quoted line + restated guard before any finding).
- **Long-document digest** (logs, transcripts, CSVs, contracts) → bare `--tag long-digest`
  goes to **local Qwen4** (`qwen4-smith:35b-a3b`) since 2026-12-20 (Josh). Measured 12-18 on
  the 38 gold-v9-depth papers: Qwen4 kept 27/38 drafts vs glm-5.3 13/38, but ~71 s a run vs
  6 s. Only 28k-99k-character inputs were measured, so an input over **100,000 characters
  SPILLS**, logged `[route] ... spills from`; music mode spills too. **A spill goes to Ollama
  Cloud `deepseek-v4.1-flash:1214-cloud` first** (Josh 12-20 "let's use everything we can":
  22/38 on 12-18, median 26 s) while the monthly allowance has more than $5.00 left (read from
  ollama.com/api/balance, cached 10 min) and the input is at most 360,000 characters (the
  131072 num_ctx cap in call_ollama). **Then the Gemini CLI, but NOT while Gemini is out of the
  running (since 2026-12-24, top banner): the spill then goes straight to z.ai** (`--backend
  gemini-cli`; Josh 12-20 "add gemini-cli before GLM too": 22/38 at 41 s; it turned out to be
  capped at $20 a month, not flat) for inputs up to
  600,000 bytes (its prompt rides argv; macOS ARG_MAX is 1 MiB). If the CLI fails (quota,
  login, timeout) the call re-runs on z.ai and the ledger row says `fallback_from`. Last, and
  for every `--batch`, z.ai `glm-5.4` low (`PAID_SPILL_FOR_TAG`). An explicit `--backend
  gemini-cli` never falls back. A spill re-runs the SoundCheck guard (SC material stays local or exits 2).
  `--batch` items stay local (each is capped at 24k characters). **No daytime rule**: for
  part of 12-20 it spilled by day while Claude's work was in the heavy queue, then Josh removed
  every daytime restriction on local models; `music on` is the one pause. (`gpt-oss:20b`, the old private route, was removed 11-28.)
- **Screenshot / vision prescreen** → `--tag vision-prescreen --file shot.png` (local
  `qwen3-vl:4b`, tall captures cut along blank rows automatically; original 4 pages 100% / 0
  invented, tall web page 7/8 (12-15);
  3g/0b TRUSTED before its 11-28 removal, its ledger record restarts now, so verdict it).
  Digit-string crop rule still applies. ~127M Claude context tokens of screenshots;
  local first-pass describes, Claude views only flagged shots. Digit-string crop rule applies.
- **Mechanical code boilerplate from a clear spec** (Codable conformance, enum plumbing,
  UI-label tables, test scaffolds) → bare `--tag code-draft` now defaults to the z.ai GLM
  Coding Plan (`glm-5.3`, see the DEFAULT-TO-PAID section above) — gym-swept 27/27
  2026-07-28, no residency swap. `--backend ollama --model gpt-oss:20b` is the local/private
  override (qwen3-coder:30b and gemma4:26b are REMOVED as of 2026-09-22).
- **Code that has to pass a build: use the build loop, not a one-shot draft (measured
  2026-12-25/26, `~/Library/Caches/agent-smith-h2h/2026-12-24/`).** Two measurements on real
  past work:
  - *Plan tasks, `smith_agent.py --repo` on glm-5.4:* 10 of 10. Ten Offgrid plan tasks that had
    gone to Haiku subagents (332k output tokens) were replayed from the plan text; every run
    finished, stayed in its write scope, and the tests that shipped with the task pass on a
    fresh copy of base plus the agent's patch. The plan text held the code, so this is carrying
    out a written plan (write, build, fix, test), not design. Times were not measurable (ten at
    once beside other builds). A cold Swift or Xcode build outlasts the default limits (90 s a
    command, 300 s for verify): raise them with `SMITH_CMD_TIMEOUT=600 SMITH_VERIFY_TIMEOUT=900`
    (`scripts/test_timeouts.py`). The Agent hook enforces a one-build trial of this ("Plan-task
    stop" below).
  - *One-shot test suites (`gemini.py`, shape `test-draft`):* write the Catch2 suite for one of
    five shipped Player effects from its header, source and a sibling suite; graded by compile
    (one repair round), every case passing in the real Tests binary, and planted bugs caught.
    Suites passing in full: the author's own first drafts (Opus 5.5) 1 of 4, deepseek-v4.1-flash
    1 of 5 (24 of 26 cases in the 3 that built), kimi-k3.1-pro 1 of 5 (20 of 28), glm-5.4 0 of 5
    (19 of 37; one never compiled), local Qwen4 0 of 5 (one draft, did not compile; the rest
    timed out loading or came back empty, think low included). No lane writes a passing suite
    blind, the author included: a model that cannot run the tests guesses the numbers. A suite
    that passes in full caught every planted bug (8 of 8). So send test writing through
    `smith_agent.py --repo` with the test command as `verify`, or review a one-shot draft case
    by case. kimi needs `--think low` or it answers empty.
- **Classification / tag / label batches** → `llama3.2:3b` (`--tag classify`; 1g/0b),
  `--consensus gpt-oss:20b` when accuracy matters.
- **Web research** → `--tag research`. ⚠ **Bare `--tag research` goes to z.ai GLM-5.3 +
  web_search, NOT Gemini** (Josh's cost call 2026-08-31, reaffirmed 2026-12-18 "stay on GLM
  to save money"; do not re-propose switching it). He chose it knowing the gap: ledger
  research glm-5.3 5 good / 16 bad vs gemini-pro 52g/15b, and the 12-12 and 12-14 GLM model
  surveys missed every Aug-Dec 2026 release. The compensating control is yours: re-verify
  every version, date and "latest X" claim, and pass `--model pro` by hand when an answer is
  correctness-critical and hard to re-verify (release/model surveys are the measured worst
  case). Delegated share: 41% at 12-20, up from 2% at 07-25; but that 41% set the ledger's
  LIFETIME against 30 days of Claude calls. On the same 30 days (12-24) it is 1%: 7 fleet runs
  against 509 Claude calls, 358 of them made by subagents. The two bullets below are the
  history behind this.
- **Research on z.ai — SECOND LANE, NOT A REPLACEMENT (measured 2026-08-10).** z.ai's own
  `web_search` tool works on the Coding Plan endpoint and is wired to `--search` on the
  `openai` backend (z.ai hosts only; `SEARCH_MIN_TOKENS=8000` floor, since grounded runs
  put ~89% of the completion budget into hidden `reasoning_content`). But on a 10-question
  current-release eval with ground truth read from primary sources
  (`evals/research_grounding_eval.py`): **gemini-pro 10/10, glm-5.2 + web_search 7/10.**
  Every GLM miss was the same failure — *stale pre-training fact, real citations attached*
  ("Python 3.14.0, released October 7 2025 [2,3]" vs the true 3.14.7 / 2026-08-05).
  Retrieval was fine (5.0 sources/question vs Gemini's 2.6); it answered around them.
  So (08-10, SUPERSEDED 08-31 by the cost call above): `--tag research` stayed on
  gemini-pro and z.ai took research only when Gemini's monthly cap blew — `gemini.py` now reroutes automatically on a cap-shaped 429 and
  prints an UNVERIFIED banner; re-verify every version and date it returns.
  `SMITH_NO_FALLBACK=1` disables the reroute. Transient 429s are NOT treated as caps.
- **Route BLOCK:** `doc-format @ gpt-oss:20b` is 0g/**3b** — do not send doc-format there.
  Confirmed by the gym, not just the ledger: it goes **13/16 on `doc_fidelity_html_long`**,
  i.e. it fails ~1 run in 5 with the silent `Balancer`→`Baler` proper-noun corruption.
- **doc-format is LOCAL again since 2026-12-20: Qwen4 (`qwen4-smith:35b-a3b`), prompts up to
  20,000 characters** (house prompt + shell + draft; about a 16 KB draft). The 12-18 head-to-head
  (7 archived drafts x 2 through `proof_doc.py`, `~/Library/Caches/agent-smith-h2h/2026-12-18`):
  Qwen4 14/14 full passes, glm-5.4 low 12/14 (a code fence around the page; an invented word in
  a `.pill`), Qwen4 28-100 s a run vs GLM 20-58 s. A longer prompt, or music mode, spills straight
  to glm-5.4 low (`PAID_SPILL_FOR_TAG`; no Ollama Cloud or Gemini CLI lane for this tag). Its
  ledger record on Qwen4 starts at zero: grade every run with proof. Probes:
  `scripts/test_doc_format_route.py`. ⚠ A text `--file` exits 2 on BOTH routes (local and
  z.ai take only images there): pipe the draft on stdin under the prompt, as `doc_nudge.py` shows.
- **(history) doc-format had NO LOCAL route from 2026-09-22 to 12-20** — its only two qualified models
  (gemma4:26b 08-16, qwen3-coder:30b 09-22) are both removed and the one remaining local
  text model is the blocked one. It was dropped from `DEFAULT_LOCAL_FOR_TAG`.
- **doc-format routes to z.ai `glm-5.4` at `reasoning_effort` low (2026-11-27).** Gym-gated
  first: `zai-glm-5.4-low` 12/12 on the three doc tasks at `--repeat 4`, median 10 s, bloat
  1.25x. Its ledger record starts at zero, so grade every run with proof until it earns a
  tier. long-digest stayed on `glm-5.3` low (local Qwen4 since 12-20): 5.4 silently completed truncated identifiers
  in a manual digest (graded bad). The 5.3 history below is kept for the record.
- **(history) doc-format routed to z.ai `glm-5.3` (`DEFAULT_PAID_FOR_TAG`, 2026-09-22).** Gated
  before adding, per this file's own rule: **28/28** across `doc_fidelity_html`,
  `doc_fidelity_html_long` and `doc_shell_verbatim`, including **10/10 on the long task**
  that catches gpt-oss:20b (13/16) and sinks nemotron-3.5-lightning-30b (0/4).
  ⚠ **This is a COST decision, not a quality upgrade — do not misread it.** In the GYM z.ai is
  the better-sampled arm (28 runs vs gemini-pro's 2). In the LEDGER it is the opposite:
  `doc-format @ gemini-pro-latest` is **23 good / 1 bad, 96%, streak 9 (light review)** on real
  production work, where z.ai has gym evidence and barely any production verdicts. So
  gemini-pro remains the better-EVIDENCED route; z.ai wins because it is flat-rate already-paid
  while gemini-pro spends the rate-limited free API tier. Revert to gemini-pro on the first bad
  verdict, and verdict z.ai's doc-format runs until it builds a comparable production record.
  ⚠ Also worth recording: the route removed on 2026-09-22 was NOT marginal —
  `doc-format @ qwen3-coder:30b` was **21 good / 1 bad, 95%, streak 8**. SKILL.md's old "2g/0b"
  figure badly understated it. Re-pulling it is a real option if z.ai disappoints.
  ⚠ Median `bloat_ratio` 1.49x vs gemini-pro's 1.32x. That metric is output-vs-reference
  LENGTH, not proof of invention, but keep diffing proper nouns and figures against the draft.

## Gemini is no longer the default for bulk — 2026-09-05

**`translate` and `copy-draft` joined `DEFAULT_PAID_FOR_TAG`**, so bulk drafting now routes
to z.ai by default rather than to Gemini. Two facts drive it, and the first is the one that
is easy to get wrong:

⚠ **The consumer Gemini Pro subscription does NOT raise this script's quota.** They are
different products. `gemini.google.com` (where Josh is on **Pro**) is the consumer app;
`--backend gemini` calls `generativelanguage.googleapis.com` with `GEMINI_API_KEY`, which is
the **API**, on its own separate quota. Burning the consumer allowance has no effect here,
and Pro buys this script nothing. Josh declined the extra ~$25/mo paid API tier, so the API
stays on its **free, rate-limited** tier — which is exactly what makes it the wrong default
for volume.

The second: z.ai is already paid for, its marginal cost is $0.00, and on the only head-to-head
measured it is also the better option (TRANSLATE 83% vs Ollama Cloud's 60%; it emitted a full
module at 32000 where ollama.com's `/v1` returned nothing).

**Gemini keeps what only it can do:** `--file` and `--search`. Nothing else routes there by
default. Deliberately NOT moved: `design` stays on **flash** (flash TIED pro 11.5 on the only
task both finished — no measured basis to move it) and `research` moved to z.ai GLM +
web_search on 2026-08-31 (Josh's cost call; see Web research above).

⚠ **z.ai limits CONCURRENCY, not volume:** ~6 requests in flight, then HTTP 429
`code 1302, Rate limit reached for requests` fires instantly. Keep fan-outs serial-ish.

**What's left of the Coding Plan:** `python3 "$SKILL/scripts/zai_quota.py"` reads it from
z.ai (the 5-hour window, the week, and the month's MCP calls, each with % used and reset
time). Check it before a big fan-out. On a z.ai 429, `gemini.py` and `smith_agent.py` ask
it once: a used-up window stops the run at once and names the reset; anything else (the
1302 concurrency limit) gets the usual backoff. What a full window reads has not been seen
yet (exhausted() takes >= 100%). Found in yetone/magpie 2026-12-10, probed with our key.

**Paid capacity line:** `scripts/capacity.py brief` runs at SessionStart. It prints one
`PAID CAPACITY` line when the GLM week is more than 10 points behind the share of the week
gone, when a GLM window is used up, or when the Ollama allowance is more than $5.00 behind
pace; silent otherwise. `fanout_nudge.py` and `doc_nudge.py` (both GLM routes) append the
GLM part. One read of both plans is cached for an hour in
`~/Library/Caches/agent-smith/capacity.json`; the nudges read only the cache and say nothing
once it is 6 hours old. Why: on 2026-12-10 both plans sat near idle (~30 GLM calls in 30
days, no Ollama Cloud run since September) with GLM already the default route; nothing
showed the numbers at the moment of choosing. `python3 "$SKILL/scripts/capacity.py"` gives
both plans in full.

**Fan-out hook (`fanout_nudge.py`, redesigned 2026-12-20, Josh: "make the fan-out nudge actually
work").** A read-only question sent to the Agent tool is DENIED, and the denial carries the
`smith_agent.py --explore` command to run instead. Read-only means an Explore agent, or a
general-purpose one whose description opens like a question (find, map, trace, ...), names no
building or review work, and whose prompt says read-only (`readonly_dispatch`, shared with
gap_report.py). Implementation agents, reviews and other agent types are never touched. To send
one to Claude anyway (it needs Claude's judgment, or --explore failed on it), re-send it with
`[claude]` in the description. SoundCheck work is never denied, and `smith_agent` itself now
refuses to read a SoundCheck tree with a cloud model. Why: the old hook only added a note while
the subagent ran, so it could change nothing; and the gap report counted all 204 Agent calls in
30 days as fan-out (~1.63M tokens) when only 6 were read-only questions.

**Plan-task stop (same hook, 2026-12-30, Josh: "yes").** An agent launched with "You are
implementing Task N ..." is DENIED with the `smith_agent.py --repo` command, contract fields and
review steps, so ONE plan-driven build runs its tasks on glm-5.4 (Josh's trial of 12-26; three plan
builds had gone to Haiku past the memory note that said so). Fixers, reviewers and other agent types
run untouched. `[claude]` in the description runs a task on Claude: use it when the plan does not
hold the task's code, or GLM's run or patch failed. The trial belongs to the first session refused
(a refusal with no GLM run after it lapses in 12 hours); once the ledger holds a `plan-task` run,
no other build is stopped. Also let through, with the reason: a repo with submodules (Cratekeeper
Player; `--repo` can check them out since 12-30, but no real Player build has passed there yet: the
replay is `~/Library/Caches/agent-smith-h2h/2026-12-30/player-task/`), a used-up GLM window,
SoundCheck work. When that build
is done, report to Josh; he decides whether it becomes the default. Log: `data/nudges.jsonl`, hook
`plan-task`.

**`--backend gemini-cli` is a separate lane, and it is CAPPED, not flat (corrected
2026-12-24)** — it runs on Josh's OAuth login under a $20 a month cap he keeps "mostly for
experiments" (12-23, when about 1,190 judge calls used the month up and the CLI then hung).
Out of the running since 2026-12-24 (top banner). By hand only: experiments, or a small job when the free API
is slow or 429ing; never a bulk fan-out. Text-only: pipe file contents via stdin.

## Ollama Cloud — metered lane, gym/eval only — 2026-09-05

$20/mo plan carrying **$60 of included usage**. Reached by suffixing a model tag with
`:cloud` (`--backend ollama --model glm-5.3:cloud`) — or, on older catalog entries,
`:<size>-cloud` (`gpt-oss:120b-cloud`) — which the signed-in local daemon
proxies to Ollama's servers. No API key needed on that path; `OLLAMA_API_KEY` is only for
the hosted `https://ollama.com/v1` endpoint.

⚠ **`:cloud` is not local and not private.** It is the same `--backend ollama` flag, the
same `localhost:11434` endpoint and the same command shape as a free on-device call, but
the data leaves the machine and the request is billed against the allowance. Anything
genuinely sensitive must use a tag WITHOUT the suffix.

⚠ **NOT a production lane.** The 2026-09-05 gate granted none. All five cloud models
saturated the suite (CODE-GEN 5/5, DOCS 2/2, STRUCT 2/2, agentic 6/6), so the only
discriminating capability was TRANSLATE — where z.ai's glm-5.3 scored 83% against Ollama
Cloud's 60% on the same weights. **Prefer z.ai for real work.** Spend this allowance on
work where a wrong answer is cheap and caught: gym gates, `--repeat` confirm runs, building
harder tasks, and bulk first drafts Claude verifies anyway.

**DeepSeek V4.1 Flash — gated 2026-09-11, no lane.** `deepseek-v4.1-flash:cloud` (cloud only,
no pro tag), the cheapest DeepSeek here: $0.15 in / $0.003 cached / $0.60 out off-peak,
doubled at peak. Same-day full suite: **50 pass / 4 fail / 4 unmeasurable**, vs v4-flash
50/8/0 and z.ai glm-5.3 49/9/0; median 7s vs 5s vs 22s. ⚠ **Never call it with
`--temperature 0`:** greedy decoding loops its thinking channel on dense specs (285k chars
ending in `, , , ,`, zero answer), so the call sits until gemini.py's 600s timeout.
**Run it with `--think low` at the DEFAULT temperature** (the `--think` flag was added
2026-09-11). Same-day full suite (the gym runs one-shots at temp 0):

| V4.1 setting | pass / fail / unmeas | median | TRANSLATE | EXTRACT |
|---|---|---|---|---|
| thinking on (default) | 50 / 4 / 4 | 7s | 3/5 | 2/2 |
| `--think low`, 4 runs | 50–52 / 4–8 / 0–2 | 4–5s | 10/20 | 8/8 |
| `--think off` | 44 / 14 / 0 | 1s | 1/5 | 0/2 |

Low confirmed 4/4 on code-gen, app-build, edit, design, docs, extract and grounding, and
passes the task full thinking loops on. But at temp 0 even low ran away on a review task in
2 of 4 runs (900s timeout), so drop `--temperature 0`; gemini.py warns on it. Off never runs
away but invents trips on the EXTRACT pair (Nashville, Salem NH — the production traps). Not
**Decision (Josh, 2026-09-11): z.ai stays the default for bulk; V4.1 at `--think low`, default
temperature, is the lane for spending the Ollama allowance on Claude-verified CODE and
EXTRACTION drafts** — not review, not translation. Full numbers: the `ollama-deepseek-v4.1-flash*`
entries in agent-gym's `gym.py`.

**Budget: read it from `/api/balance`.** `GET https://ollama.com/api/balance` gives the
included allowance and what is left of it in dollars, plus the cycle's `period.from` and
`period.until` (found in yetone/magpie, probed 2026-12-10: $60 of $60, cycle 12-10 to
01-10). `GET /api/usage` still gives per-model request counts and `activity.cost`, the
out-of-pocket overage *beyond* the allowance, so `cost: 0.00000` does NOT mean the work was
free. (Until 2026-12-10 we read only `/api/usage` and guessed the reset from a log;
`data/ollama_usage.jsonl` is that old log, no longer read.)

    python3 "$SKILL/scripts/ollama_budget.py"

Reports used and left, the cycle's dates, the burn rate since the cycle began, and the
per-day spend needed to finish it. Baseline 09-05: 4.1%
= $2.46 of $60 after one 6-model gate, needing ~$1.97/day to exhaust by 10-05 — roughly one
gate-equivalent per day.

## Standing offload targets — token audit 2026-07-12

Measured: 136M Claude output tokens/30d, only 0.2% offloaded. Biggest single consumer
(claude-mem observer, ~16% of ALL output) now runs on local `gpt-oss:20b` via claude-mem's
openrouter provider → `http://127.0.0.1:11434/v1`. Ranked remaining targets — main-loop web
research (habit gap: 679 searches + 701 fetches ran on Opus), read-only subagent fan-outs,
first-draft code via smith_agent, screenshot pre-screening, session hygiene — with numbers,
the claude-mem config/revert path, and the generalizable "point any custom-endpoint tool at
the fleet" precedent: [references/token-audit-2026-07-12.md](references/token-audit-2026-07-12.md).
Re-run the audit: `python3 /Users/joshualangberg/Python/docs/token_audit.py`.

## Agentic offload — smith_agent.py (sandboxed tool loop)

Multi-step repo tasks (fix a bug, add a feature, build a small app). `--backend`/`--model`
are explicit flags every time (smith_agent.py isn't tag-routed like gemini.py), so this
is a documented DEFAULT PRACTICE, not something the tool enforces — reach for it by hand:

```bash
# DEFAULT since 2026-07-28: z.ai GLM Coding Plan — gym-swept 27/27 incl. APP-BUILD 3/3
# and CODE-EDIT 2/2 at L3 (real tool loop), beat local gpt-oss:20b's wall-clock on 4/5
# agentic tasks, flat-rate subscription (marginal cost $0.00). Needs ZAI_API_KEY.
python3 "$SKILL/scripts/smith_agent.py" --backend openai \
  --base-url https://api.z.ai/api/coding/paas/v4 --model glm-5.3 \
  --api-key-env ZAI_API_KEY --completions-path /chat/completions \
  --workdir /path/to/SCRATCH --prompt-file task.txt
# --completions-path IS REQUIRED here: the default is /v1/chat/completions and z.ai's
# Coding Plan endpoint has no /v1 segment, so without it every call 404s on
# /v4/v1/chat/completions (measured 2026-09-12; the flag was missing from this example).

# local/private fallback (free, no data leaves the machine):
python3 "$SKILL/scripts/smith_agent.py" --model gpt-oss:20b \
  --workdir /path/to/SCRATCH --prompt-file task.txt
# big single-file writes: add --max-gen-tokens 4096 (default 1600 truncates them)
# cloud escalation: --backend gemini --model pro (5x slower, 503 risk)
```

### Repo mode — `--repo` (a real repo, under a declared write scope)

Added 2026-09-12. Runs the same loop in a **disposable git worktree** taken from HEAD, and
settles to a **patch** you apply yourself. Borrowed from claude-vibe-squad's task contract
and commit-time scope gate.

```bash
python3 "$SKILL/scripts/smith_agent.py" --repo ~/Developer/Foo --contract task.md
# or without a contract:
#   --repo ~/Developer/Foo --write-scope 'Sources/Engine/**' --prompt-file task.txt
```

A contract is front matter plus the task prose, so the bound is reviewable before the run:

```
---
model:        glm-5.3
backend:      openai
base_url:     https://api.z.ai/api/coding/paas/v4
api_key_env:  ZAI_API_KEY
completions_path: /chat/completions
write_scope:  ["src/**"]
verify:       "python3 -m pytest -q"
tag:          code-edit
---
<the task, written like a ticket>
```

**Why the gate is at settlement, not at write_file.** `run_command` hands the model a
shell, so `echo x > README.md` never touches `write_file`. The scope check inside
`write_file` is ADVISORY (fast feedback so the model self-corrects); the authoritative gate
is the diff, taken against the **recorded base commit**, never against worktree HEAD — so a
model that commits or amends cannot hide a change from it. This bounds carelessness, not
malice: a model that wanted out of the worktree could get out.

- Refused **at launch**: no `--write-scope`, an unbounded scope (`**`, `*`), `.git`, a
  leftover worktree from a crashed run.
- Refused **at settlement**: any path outside the scope; any deletion without
  `--allow-delete`; an empty diff (`finish_no_diff` — `did_write` only sees `write_file`,
  so a run_command-only session would otherwise report a false completion).
- On a violation the worktree is **kept** plus a `.violations.json`, so it can be inspected.
- Build artifacts the verify command itself creates (`__pycache__`, `*.pyc`,
  `.pytest_cache`, `.DS_Store`) are unstaged rather than failed, and **reported** as
  `artifacts` in the summary. Nothing is silently dropped.
- **The harness runs `verify` itself** (2026-11-07; until then it was only an instruction to
  the model, and a run that never ran it, saw it fail, or ran something that tested nothing all
  returned the same summary). When the model calls `finish`, smith_agent runs the contract's
  `verify` in the worktree and reads the real exit code. A failure sends the model back with the
  output (twice at most); after that the run is accepted but recorded as UNVERIFIED. **Read
  `verified` in the summary before trusting a draft**: `true` (exit 0), `false` (nonzero, timed
  out after 300 s, or could not start), `null` (the run ended with no finish attempt, so nothing
  ran). `verify` holds `rc`, `seconds`, `timed_out`, `bounces` and the last 1200 characters of
  output; the ledger row carries `verified`, `verify_rc`, `verify_bounces`. A prose-only give-up
  that still counts as finished is verified once at the end. Exit 0 proves only that the command
  passed, and a command that tests nothing also exits 0: an EMPTY `verify.tail` on a test command
  is the tell. No `verify:` in the contract means no new keys; `--explore` is not gated.
  `SMITH_VERIFY_GATE=0` restores the instruction-only behaviour.
- `--carry-ignored PATH` does `cp -R`, never a symlink: symlinking gitignored assets into a
  worktree once left the SOURCE tree holding self-referential symlinks after
  `git worktree remove`. Teardown re-checks the source with `ls -la` (never `du`, which
  reports 0B for a broken link). A contract can name them too: `carry_ignored: ["path"]`
  (Cratekeeper Player needs `["third_party/create-bridge"]` or its configure step stops).
- **Submodules are checked out (2026-12-30, for Cratekeeper Player), nested ones too**, at the
  commits the base records, cloned from this disk (the source's own checkout, else its shared git
  dir) and never from the network. One whose commit is not here refuses the run at launch and
  prints the `git submodule update` to run. They are read-only: the settled diff cannot see an edit
  inside a submodule, so any change there (an edit, a new file, a commit, a deleted `.git`) is a
  violation and there is no patch; otherwise a run that patched JUCE to pass would read as verified.
  A write scope inside one is refused at launch. Probes: `python3 -B scripts/test_submodules.py`.

Worktrees and settled patches land in `data/worktrees/` (gitignored); override with
`SMITH_WORKTREES`.

Probes: `python3 -B scripts/test_repo_mode.py` (45 checks, no model calls). Mutation-tested
— removing the base-diff, the scope check, the empty-diff rule or the error guard each
fails exactly its own probe.

Rules: for a sandbox (`--workdir`) it is SCRATCH dirs only (it executes model shell); use
`--repo` for a live repo, and still read the patch before applying it. Write the task like
a ticket (spec, exact outputs, how to verify); seed a `test_public.py`; **verify the result
yourself**, then verdict it. Canonical source + harness: `~/Developer/agent-gym/`.

### Explore mode: `--explore` + `--fanout` (the fleet's Explore subagent), 2026-10-03

Use this INSTEAD of a Claude `Explore` / read-only `general-purpose` Agent call for a repo
question: where is X, how does Y work, list every Z. The fleet agent gets its own tools
(`list_files`, `grep`, line-numbered `read_file`, `finish(report)`), with **no write or shell
tool**, and works on the real directory. Nothing is copied and nothing can change.

```bash
# one question (report is printed to stderr and archived under data/outputs/)
python3 "$SKILL/scripts/smith_agent.py" --explore ~/Developer/Foo \
  --question "Where is the sync conflict resolved? Cite file:line." < /dev/null
# several independent questions in parallel: one file, separated by lines of ---
python3 "$SKILL/scripts/smith_agent.py" --explore ~/Developer/Foo --fanout q.txt -j 4 < /dev/null
# -> <out-dir>/fanout-brief.md (READ FIRST: each answer's own opening), fanout.md (all answers
#    whole), plus qNN-*.md, *.jsonl transcripts; the JSON summary on stdout gives the size of
#    the brief, of fanout.md and of each answer
```

- **Read `fanout-brief.md` first (2026-12-24), then only the full answers you need.** It holds
  each answer's own opening (the agent leads with its direct answer), each question without
  the preamble they share, and the path and size of every whole answer. The answers
  themselves are never cut (`fanout.md`, `qNN-*.md`) and no second model summarises them;
  the brief shows up to 700 characters of each opening and 300 of each question. Measured
  on the 12-22/23 fan-outs, answers ran 9k-27k characters because the questions asked for
  inventories (no code dumps, 11-94 checked citations each), so a length cap would have
  thrown away what was asked for. A 6-question `fanout.md` was 86k characters; read it
  whole only when you need every answer.
- **Default route is z.ai glm-5.4** (flat-rate Coding Plan) when `--model`/`--backend` are
  omitted; tag defaults to `subagent-fanout`. `-j` defaults to 4 and is capped at 4 on z.ai
  (5 until 2026-12-24). z.ai refuses past about 6 requests in flight, and the 6 are the
  ACCOUNT's, so another session's pipeline counts: measured 12-24 with one running, 3 or 4
  requests at once were all served, 5 -> 1 refused, 8 -> 2. A refused request waits and tries
  again for about 165 s (jittered); a question that still dies on a 429/502/503 is **asked
  again alone once its siblings are done**, and the summary lists it under `retried`. (On
  12-22 one question of six was lost to the cap and re-asked by hand.) Local ollama defaults to
  `-j 1`. A metered route (Gemini API, Ollama `:cloud`) refuses to fan out without `--allow-metered`.
- **Every answer cites `path:line`, and the tool checks each citation** against the real file
  (`cites: N valid / M invalid`, with examples of the bad ones in `fanout.md`). That catches
  invented files and lines. It cannot catch a wrong reading of a real line, so still re-check
  the citations your next step depends on.
- **A question is `ok` only if its report file exists and is non-empty.** An empty `finish`
  is `finish_empty_report`, a failure. Any failure makes the fan-out exit 1.
- Out of turns, the agent gets one last-call turn to hand in what it has (`stop=*_last_call`).
  A substantive prose answer with no `finish` call is accepted (`stop=no_tools`).
- Each agent writes its own ledger row (`output_file`, `cites`, `fanout` id, a microsecond
  `ts`), so verdict each one: `verdict.py good|bad "why" --ts <ts from fanout.md> --tag
  subagent-fanout`. ⚠ Parallel children finish in the same second; second-resolution `ts`
  made three runs share one verdict key until this was fixed.
- **First live trial (2026-10-03):** 5 questions about this skill's own scripts, `-j 4`,
  **62 s wall, 5/5 correct** against a grep answer key, **52/52 citations valid**; 18 to 48 s
  each, 3 to 7 turns. Easy single-file lookups mostly; broader "trace this flow" questions are
  still unmeasured, so verify those harder.
- Keep using Claude's Agent tool when the job needs edits, a shell, judgment, or a chain of
  dependent steps. `gemini.py --batch` is still the tool for *one prompt over a known file list*.

Probes: `python3 -B scripts/test_explore.py` (75 checks, a fake OpenAI server, no model
calls). Mutation-tested: dropping the stale-index check, the write refusal, or the
empty-report rule each fails its own probe.

## Limit-hit handoff — limit_handoff.py (keep working on GLM when Claude is cut off)

One script on three hooks (StopFailure, Stop, SessionStart `startup|resume|clear`), all
`python3 -B "$SKILL/scripts/limit_handoff.py"`. When a session hits a real subscription limit
(`error == rate_limit` AND "hit your session/weekly limit"; the fast-mode credit 429 shares the
type and is ignored) it writes `~/.claude/handoffs/<session>.md` from the transcript (zero
tokens) and `~/.claude/handoffs/resume-glm.sh`, then notifies. Running that script is Lane A:
`claude --resume <id> --fork-session` on z.ai glm-5.3 (Coding Plan, flat), full transcript and
local MCP kept, claude.ai connectors off. ⚠ The script passes `--model 'opus[1m]'`: without it
Claude Code gives glm-5.3 a 200k window and a long session dies "Prompt is too long" (measured
2026-10-09; with it the 09-12 fork resumed at 156k tokens; GLM's real ceiling is unmeasured). In the GLM fork, the Stop hook rewrites the handoff
"Written by: glm-5.3"; the next Claude session in an overlapping folder gets it injected once,
marked unverified. Back on Claude, start or resume the ORIGINAL session, not the GLM fork
(Claude reading GLM's thinking blocks is untested).
- **SoundCheck refusal:** a session that USED SoundCheck material (an SC folder as cwd or in a
  path, soundcheck MCP tools/skills, an Agent prompt naming it) or where Josh named it in a
  prompt gets the local handoff but NO resume script, and an older script is deleted.
  Compaction summaries and bare filenames don't count. Measured 2026-10-09 on 541 sessions:
  26 flagged, up to 9 of them false refusals (safe direction); a bare word match flagged 7 of
  the 9 real limit sessions.
- Corpus: all 108 logged real limits (`~/.claude/stopfailure-payloads.jsonl`) trigger; the 4
  fast-mode 429s and 22 other errors don't. Stop costs 0.07 s on a 72 MB transcript.
- Test: `python3 -B scripts/test_limit_handoff.py` (24 checks, synthetic transcripts).
  Revert-checked: dropping the limit-text match or the compact-summary exclusion fails it.
- Origin: idea from github.com/Glazzy95/claude-mammouth-handoff (MIT), reviewed 2026-10-09.

## Local transcription — transcribe.py (audio → text, free, private)

`python3 "$SKILL/scripts/transcribe.py" FILE` (wav/mp3/m4a/aiff; `--timestamps`;
`--model small` for speed). mlx-whisper on Apple Silicon, ~2–4s per clip after load,
~98% semantic accuracy (measured). **Caveat: verify rare proper nouns by eye** (Sanskrit/
domain terms can be misheard). Pattern: transcribe locally, then offload the text digest.

## Progress tracking — ledger, verdicts, routing weights, witness

- Every run appends one JSON line to `data/usage.jsonl` (fail-safe; `SMITH_LEDGER` overrides).
  Review: `python3 "$SKILL/scripts/usage_report.py"` (`--today`, `--last N`, `--unreviewed`).
- **Say what a run is FOR (2026-07-18).** The ledger used to record only size/speed/model, so
  887 runs were indistinguishable after the fact and nothing could be reviewed or routed on
  purpose. Records now carry `purpose` (auto-derived from the prompt), `tag`, `project`, and
  input filenames. **Pass `--tag SHAPE` on every delegation** (`research`, `doc-format`,
  `classify`, `vision`, `copy-draft`, `long-digest`…) — it groups the report and feeds the
  hebbian routing weights below; add `--purpose "…"` when the first prompt line makes a poor
  title. `SMITH_LOG_PROMPTS=0` records only explicit purposes. `usage_report.py --unreviewed`
  is the review queue — coverage was ~4% (799/887 unverdicted), so the routing weights rest on
  a thin sample; verdict a few whenever you're already in the ledger.
- **Verdicts:** `ok` = completed, not correct. After review:
  `verdict.py good|bad|stale "why" [--tag TASKTYPE] [--model M] [--script S] [--evidence FILE]`. Tags feed the
  report's **hebbian routing weights**: per (task-shape, model) quality + streak → review
  tier (≥5 light review, ≥10 spot-check). Good strengthens a route; one bad resets it.
  **Spot-check needs proof** (decided 2026-11-07): in `research`, `doc-format`, `code-draft` and
  `app-build`, a streak of 10 earns spot-check only if 3 of its last 10 goods carry a proof that
  still holds NOW (`--evidence`; file present, sha256 matching, re-checked on every report, not
  trusted from the ledger). Short of that the report holds the route at light review and prints
  why. Judgement shapes (translate, copy-draft, long-digest, ...) are unchanged.
  `SMITH_EVIDENCE_NEEDED=N` changes the 3; `0` turns the rule off.
  A grade written without `--tag` counts toward the tag of the run it grades (2026-11-07);
  its own `--tag`, when given, wins.
  **To back an EXISTING good with a proof**, re-grade that run with the IDENTICAL note and
  `--evidence`: `verdict.py good "<same note>" --tag T --script gemini --model M --ts <run ts>
  --evidence FILE`. It is recorded as the same incident, so the route's counts do not change
  and the proof now holds (verified on a ledger copy: both held routes returned to spot-check
  after 3 re-grades each). Runs older than 2026-10-28 have no run_id, hence `--ts`. The proof
  has to come from a real check of that answer. **Research:** `python3 scripts/proof_urls.py
  <saved answer> > proof.txt` requests every URL and prints resolved / missing / unverified (exit 0
  only when ALL resolved, so attach only a clean one; a missing URL is a finding to read before you
  grade, not a proof). It also flags a redirect to a domain-for-sale page, and refuses non-public
  addresses, since the URLs come from model output. An answer that cites only Gemini grounding
  redirects (`vertexaisearch.cloud.google.com/grounding-api-redirect/...`) cannot be proven this way:
  they expire (exit 3). **Doc-format:** `python3 scripts/proof_doc.py doc.html --source draft.md >
  proof.txt` checks that the `<style>` block is byte-identical to the house shell's (parsed with a
  real HTML parser: the shell's own header comment contains the text `<style>`), the title and
  placeholders, that the page is complete, self-contained and has nothing outside `</html>`, and
  with `--source` that every figure, word and heading of the draft is in the page, in order, with no
  invented text. Exit 0 only when everything passed AND the draft was given; exit 3 means the
  structure passed but content parity was NOT checked, which is a partial proof, not a full one.
  **Run it at grading time, while the draft exists**: over the 10 goods in the 2026-11-07 window 8
  drafts were lost (deleted, or piped on stdin and never saved) and the other 2 had changed since,
  so a retroactive parity proof was not obtainable. Since 2026-11-07 `gemini.py` keeps the input
  for you (see "Outputs are archived" below): pass that copy as `--source`.
  **The check runs itself (2026-11-07).** A `good` on a research or doc-format run with no
  `--evidence` runs `proof_urls.py` / `proof_doc.py` on that run's saved answer (doc-format adds
  `--source` when the run archived exactly one draft: a `.md`/`.markdown`/`.txt` `--file`, or stdin
  piped BELOW a prompt argument; stdin that was the whole prompt holds the instructions, so it is
  never used). Clean (exit 0): the report is attached as the proof, row marked `evidence_auto`.
  Found a problem (exit 1): the good is REFUSED and nothing is written; read the report, then grade
  bad, or pass `--no-proof` if it does not count against the answer (a link that rotted after the
  run). Partial (unverifiable URLs, no draft): the good is recorded without a proof and the reason
  printed. So **for doc-format, pipe the draft on stdin under a prompt argument** (a text
  `--file` exits 2 on the local and z.ai routes, which take only images there; it worked only on
  the Gemini API, doc-format's route before 2026-09-22), or the route never earns a parity proof. `SMITH_AUTO_PROOF=0` turns it off. Measured
  on real saved answers (ledger copy): a clean research answer got its proof attached, the
  2026-09-12 answer with 3 dead links was refused, a grounding-only answer and a pre-archive page
  were recorded without one. Probes: `python3 -B scripts/test_auto_proof.py` (35 checks, 17 of 17
  mutants caught).
  `stale` = the output no longer exists to judge (pre-archive run, deleted workdir); it clears
  the queue WITHOUT counting as good or bad.
- **How grades count (2026-10-25): `scripts/grades.py`, the one rule both reports use.** Every
  good/bad grade counts, several on one run included; one incident counts once per route; a
  grade marked `duplicate_of`, and any `stale` one, never count. Until then both reports kept
  only the LAST grade per run, which silently hid 87 of 335 incidents, and gap_report counted
  rows where usage_report counted incidents. 55 grades that `verdict.py --model pro|flash` had
  filed on two stale runs (before the 09-07 stale-target guard) were moved to the runs they
  graded; each keeps `moved_from`. `data/verdicts.db` keyed on ts and so held 328 of 411
  grades; it is keyed by id now and rebuilds itself. Probes: `python3 -B scripts/test_grades.py`.
- **Outputs are archived (2026-07-28).** Every run writes its answer to
  `data/outputs/<date>/<ts>-<script>-<model>.txt` and the ledger row carries `output_file`.
  Before this, the loop demanded a verdict on every run while the tool stored nothing to
  judge — 17 runs aged into permanently ungradeable. `SMITH_NO_ARCHIVE=1` opts out.
  **Inputs too (2026-11-07).** Piped stdin and text `--file` inputs are copied to
  `data/outputs/<date>/<run>.in/` (`stdin.txt`, `file-N-<name>`), and the row's `inputs` field lists
  each with its size and sha256. Pass that path as `proof_doc.py --source`: before this, 8 of the 10
  draft files behind the doc-format goods were gone when a content-parity proof was wanted. Text
  only, at most 1,000,000 bytes each, never truncated (a cut draft would give a false proof): an
  input that is binary, over the cap or past the 8th is recorded with its sha256 and a `why`, not
  copied. When the whole prompt came on stdin (no prompt argument), `stdin.txt` holds the
  instructions as well; cut them before `--source`. Not covered: an inline prompt argument,
  `--batch`, `--cascade`, and any run before 2026-11-07. `SMITH_NO_ARCHIVE=1` stops it (nothing is
  read); `SMITH_ARCHIVE_INPUTS=0` stops only this. The copies can hold private material and sit in
  the git-ignored `data/outputs/`; check one with `shasum -a 256` against the row. Probes:
  `python3 -B scripts/test_input_archive.py`.
- **From a background shell, close stdin: `< /dev/null`.** `gemini.py` reads stdin whenever it
  is not a terminal, and a background shell's stdin is a socket that never closes, so a run
  given only a prompt argument waits in `read()` forever (2026-11-07: 9 minutes with an empty
  stderr, read as a slow API). There is no timeout, since a slow producer may send its first
  byte minutes later; after 10 s of no data and no EOF it prints `[stdin] waiting for piped
  input` once and keeps waiting (`SMITH_STDIN_WAIT_NOTICE=N` changes the 10). Probes:
  `python3 -B scripts/test_stdin_wait.py`.
- **The web hook (2026-07-28 nudge; a refusal in main sessions since 2026-12-28, see the banner
  at the top).** `scripts/research_nudge.py` is a `PreToolUse` hook on WebSearch, WebFetch and
  both Exa tools (wired in `~/.claude/settings.json`). In subagents it speaks on the 1st web call
  of a session and every 2nd after (`SMITH_NUDGE_AFTER` / `SMITH_NUDGE_EVERY`), except to the
  web-fetch agent; in a main session it refuses with the fleet command.
  Verified live: `hookSpecificOutput.additionalContext` DOES reach Claude on `PreToolUse`
  (the docs are ambiguous; this was tested, not assumed) and the search still runs.
- **The doc-write nudge (2026-11-28).** `scripts/doc_nudge.py`, a `PreToolUse` hook on `Write`:
  a hand-written `.html` of `SMITH_DOC_NUDGE_MIN_CHARS` (6000) or more with 3+ headings and no
  `<script>`, outside `~/.claude`, gets the playbook 5 command (shell in the prompt, draft alone on
  stdin, so `verdict.py good` auto-proves it). Once per file, `SMITH_DOC_NUDGE_MAX` (2) per session,
  state in `SMITH_NUDGE_STATE_DIR`. It sends context ONLY, no `permissionDecision`: an "allow" on
  a Write would skip the user's permission prompt. Verified live 2026-11-28 (3 KB page quiet,
  6 KB page nudged). Probes: `python3 -B scripts/test_doc_nudge.py`.
- **Feed failures back:** every `bad` = a ready-made regression test → new agent-gym task
  before that shape is delegated again.
- **Find the gaps — `python3 "$SKILL/scripts/gap_report.py"`.** The ledger only sees work that
  WAS delegated; it is structurally blind to work Claude did itself, which is where the gaps
  are. This joins the ledger against the Claude transcripts, read on every run (until
  2026-12-24 through `token_audit.json`, which went stale and measured other things), and
  splits the result two ways: **UNUSED** (Claude did it while a trusted route sat idle) and
  **MISROUTED** (delegated to a model the ledger scores badly at that shape). Standing
  measurement (unchanged 07-19 → 07-25): **web research 2% delegated** — 1,467 Claude calls
  vs 31 fleet runs while `research @ gemini-pro` sits at 9g/1b.
  **⚠️ Its Agent-call count OVERSTATES the fan-out gap — corrected 2026-08-10.** It counts
  every `Agent` spawn, but of 482 in 30d, 130 were `code-reviewer` and ~225 were
  `subagent-driven-development` writing code ("Implement Task 2: …"). The genuinely
  read-only, delegable population is **~100–120, not 482** — so read that row as an upper
  bound and judge the raw fleet run count, not the ratio. (Same class of error as the
  ratio drift: fleet counts are ledger-lifetime, Claude counts a sliding 30d, so the
  percentage climbs on its own as a busy month ages out.)
  Ranked routes now live in "DEFAULT-TO-LOCAL routes" above. Run it monthly, on gym day, or whenever quota gets tight;
  There is no `--refresh` or `--audit` any more: both are refused. Caveat it prints itself:
  tags only exist on runs since 2026-07-18, so pre-tag history is recovered by per-shape heuristics.
  **Corrected 2026-12-24** (an audit of the audit, then an independent review of the fix).
  (1) Every Claude-side count is read from the transcripts in one pass (`claude_side`, about
  7 s), subagents' files included, each tool call once however many resumed files hold it. The
  audit had given: for images, each one's base64 LENGTH as if it were text (164.7M
  "characters", ~41M "tokens"); for documents, every Read character, source code included
  (181M); for web research, only the tools in its top 40 (the Exa tools had dropped off) and
  every transcript on disk. Measured 12-24 over 30 days: 509 web calls (358 by subagents),
  810 images (at most ~3.9M context tokens: an image costs ⌈w/28⌉ x ⌈h/28⌉ tokens, capped at
  4,784), 44 Reads of 30,000+ characters outside source code and diffs (~446k tokens; the
  longest are listed so you can judge them: mostly Claude's own plans and memory files).
  (2) Both sides of every ratio are the last 30 days AND the same unit, with lifetime beside
  it: fleet images are image files (a tall one cut into 4 parts for the local model is one),
  fleet documents are documents (a run given three `--file` is three). With lifetime on the
  fleet side web research read 45% delegated; on the same 30 days it is 1%.
  (3) A head-to-head is a benchmark, not fleet usage: a run whose `--purpose` STARTS with
  `h2h-MMDD` is excluded (the 12-18/19 one had left 630 rows tagged long-digest and
  doc-format). Name every head-to-head run that way, and tag it `gym-eval`.
- **Fleet identity check:** `ollama pull` updates weights IN PLACE — a trusted model can
  silently become a different model. `python3 "$SKILL/scripts/fleet_check.py"` compares
  current digests vs the accepted baseline (`--accept` after a deliberate update + re-gate);
  run it when anything smells off, and always after pulling updates. Exit 3 = `ollama list`
  could not be read (daemon stopped): nothing was compared. Before 2026-11-07 a stopped daemon
  read as an empty fleet and reported every model MISSING.
  **Catalog diff (2026-11-07):** `fleet_check.py --catalog` diffs what Gemini and z.ai OFFER
  against `data/catalog_ids.json` and prints NEW ids (with the agent-gym command to measure one,
  or that it needs a `MODELS` entry first), GONE ids (with the agent-smith scripts that still
  name one) and a Gemini version string that changed; `--catalog --accept` records the lists.
  It routes nothing: a model earns a lane in the gym. The `-latest` aliases report no target, so
  a re-pointed alias is not seen here. A provider it cannot read is SKIPPED (exit 3), never
  reported as all gone, and `--accept` then writes nothing. Run it now and then, say weekly.
- **Witness comparison is STRUCTURAL, not textual.** Python uses the stdlib `ast`; other
  languages use tree-sitter when installed — `pip install tree-sitter tree-sitter-language-pack`
  (OPTIONAL: absent, non-Python falls back to exact-match, the pre-2026-07-20 behaviour, and
  nothing raises). Without it the sensor could not tell benign formatting from real drift in
  Swift/TS/YAML — spacing, semicolons and comments all read as disagreement, which is what
  pinned it at 18% agreement. Operators and keywords are kept in the fingerprint (they are
  anonymous tree-sitter nodes and were briefly dropped, making `a + b` equal `a - b`);
  delimiters are excluded.
- **Self-healing tool calls:** if Ollama's server-side tool parser 500s mid-session
  (truncated/complex calls — the known killer), smith_agent now drops native tool schemas
  and continues the SAME session via the JSON-fallback protocol instead of dying.
- **Ollama-down failover:** the whole local fleet also runs through any OpenAI-compatible
  server via `--backend openai --base-url` (llama-server, `mlx_lm server` — proven, LM
  Studio). Ollama is the hub, not a dependency. LM Studio pilot (install, CLI, perf vs
  Ollama, a real tool-loop bug found + fixed): [references/lmstudio-pilot-2026-07-15.md](references/lmstudio-pilot-2026-07-15.md).
- **Remote OpenAI-compatible lanes (`--base-url` shorthands):** `groq` · `openrouter` ·
  `openai` · `ollama` · **`zai-coding`** · `zai` · **`cloudflare`**. Auth resolves per host —
  `GROQ_API_KEY` · `ZAI_API_KEY` · `CF_API_TOKEN` · else `OPENAI_API_KEY`. `cloudflare`
  also needs `CF_ACCOUNT_ID` (32-hex; a numeric id is NOT an account id and 404s with
  error 7003).
  ⚠ **`zai` and `zai-coding` are different endpoints and only one is paid for.**
  `zai-coding` (`api/coding/paas/v4`) is the flat-rate Coding Plan — use this one. Plain
  `zai` (`api/paas/v4`) is the pay-per-token alias this account has **no balance on**; it
  answers `HTTP 429 code 1113 "Insufficient balance or no resource package"`, which reads
  like a rate limit and is not one. **This example itself said `zai` until 2026-09-07 and
  cost a detour** — `gemini.py` warns at the call site (line ~211), but the stale example
  is what got copied. Read the URL printed in any z.ai error before diagnosing.
  ```bash
  export ZAI_API_KEY=...        # keys live in the env, NEVER in a file
  python3 "$SKILL/scripts/gemini.py" --backend openai --base-url zai-coding \
    --model glm-5.3 --max-tokens 32000 --tag code-draft "..."
  ```
- **Vision stays LOCAL — bake-off settled 2026-07-28, do not re-litigate.** Screenshot/UI
  triage was the biggest measured offload gap (507M chars on Claude), so the Cloudflare
  vision models were tested against the incumbent on one full-res app-screenshot crop with
  exact ground truth (`Blue Jay 52% / Northern Cardinal 40% / American Robin 8%` — chosen
  because digit strings are `qwen3-vl:4b`'s known weak spot):
  | model | score | note |
  |---|---|---|
  | **`qwen3-vl:4b` (local, 3.3 GB)** | **6/6** | every species and digit exact, identical across trials. Free + private |
  | `@cf/llava-hf/llava-1.5-7b-hf` | **0/9** | does not OCR — it DESCRIBES AN IMAGINED SCENE ("two birds: a Robin and a Cardinal"), missed Blue Jay entirely, invented 60/40 then 50/50, and hallucinated a "European Robin" when downscaled |
  | `@cf/moondream/moondream3.1-9B-A2B` | untested | rejects every documented image shape (`Type mismatch of '/image'`) with no schema published; priced $0.30/$1.00 |
  llava's wiring is fine (`{"image":[bytes],"prompt","max_tokens"}` → HTTP 200) — it is a
  **capability** failure, not a config one. **A tiny local model beat both remote options
  outright.** Vision offload is closed until a genuinely stronger vision model appears.
- **Embeddings + reranking — `scripts/embed.py` (NEW 2026-07-28; embeddings LOCAL since
  2026-12-14).** Embeddings run on this Mac by default: `embeddinggemma-2` (768-d) on llama.cpp,
  started for the call and stopped after, pinned to `ggml-org/embeddinggemma-2-GGUF` @ 6ea3e3a,
  blob sha256 checked on every call (gguf-radar + ggufcheck clean 12-14). agent-gym SciFact /
  NFCorpus nDCG@10: **0.851 / 0.369** at 64 docs/s vs bge-m3 0.644 / 0.316. Caveat measured the
  same day: on NFCorpus-style (medical question) search embeddinggemma v1 scores 0.392 and
  Qwen3-Embedding 4B 0.413, so v2 is not best everywhere. Documents and queries need different
  prompts: `--as document` (default) or `--as query`. ⚠ Local (768-d) and Cloudflare (1024-d)
  vectors are different spaces: never mix them in one index; each output row names its
  `model`, and a local failure STOPS rather than falling back. Reranking stays on Workers AI
  (free, needs `CF_API_TOKEN` + `CF_ACCOUNT_ID`); no local reranker has been measured.
  ```bash
  # rank a corpus against a query — the high-value one (Cloudflare)
  python3 "$SKILL/scripts/embed.py" --rerank --query "reverse a linked list" \
      --docs corpus.txt --top-k 5 --tag rerank
  # 768-d local vectors for your own index; embed the query with --as query
  python3 "$SKILL/scripts/embed.py" --docs corpus.txt --out vectors.jsonl --tag embed
  python3 "$SKILL/scripts/embed.py" --as query --tag embed "reverse a linked list"
  # the old route: bge-m3 on Cloudflare, 1024-d
  python3 "$SKILL/scripts/embed.py" --backend cloudflare --docs corpus.txt --tag embed
  ```
  `@cf/baai/bge-m3` (1024-dim, multilingual) · `@cf/baai/bge-reranker-base`.
  **Pick by score shape, measured:** the reranker gives a CLIFF (0.99 / 0.97 for two
  relevant docs, then 0.02 for the first irrelevant one) so it is the precision filter;
  embeddings give a GRADIENT (0.72 relevant, 0.51 loosely related, 0.35 unrelated) so they
  are for recall and indexing. Reranking a shortlist beats thresholding cosine similarity.
  Chunks at 100 candidates and merges on score — the ids the API returns are chunk-local
  and are mapped back to caller indices, so never trust a raw `id` as a corpus index.
  **Cloudflare Workers AI — NOTHING is free; there is a small daily allowance
  (corrected 2026-07-28, an earlier note in this file wrongly said "FREE").** Every model
  is priced. Workers AI bills **$0.011 per 1,000 neurons** with a **10,000 neuron/day free
  allocation ≈ $0.11/day**. On **Workers Free the allowance is a HARD STOP** — calls fail
  once it is gone; only Workers Paid bills overage. `@cf/zai-org/glm-5.2` is additionally
  gated: HTTP 403 code 5035 "requires a Workers Paid plan" regardless of allowance.
  What $0.11/day actually buys (derived from the published per-model rates):
  | model | in tok/day | out tok/day | verdict |
  |---|---|---|---|
  | `@cf/baai/bge-reranker-base` | ~35 M | — | effectively unlimited at our scale |
  | `@cf/baai/bge-m3` | ~9 M | — | effectively unlimited |
  | `@cf/openai/gpt-oss-120b` | ~314 k | ~147 k | real but EXHAUSTIBLE — a few big jobs/day |
  | `@cf/qwen/qwen2.5-coder-32b-instruct` | ~167 k | ~110 k | exhaustible |
  | `@cf/zai-org/glm-5.2` | ~79 k | ~25 k | blocked on Free anyway |
  | ~~`@cf/meta/llama-3.1-8b-instruct`~~ | — | — | HTTP 410, deprecated 2026-05-30 |
  **So route by cost shape:** embeddings/reranking are ~300× cheaper per token than the
  chat models — treat those as free and the LLM lanes as a daily budget. No Worker needs
  deploying either way; Workers AI is a plain REST call.
  **Cloudflare token gotcha (cost a wrong diagnosis 2026-07-28).** Modern CF credentials
  carry a prefix + CRC32 suffix: `cfk_` user API key · `cfut_` user API token ·
  **`cfat_` ACCOUNT-OWNED API token**. An account-owned token **does not verify at
  `/user/tokens/verify`** — that endpoint answers `1000 Invalid API Token`, which reads
  exactly like a bad credential and is not. Use
  `GET /accounts/$CF_ACCOUNT_ID/tokens/verify` instead. Also: `wrangler whoami` prints the
  **account ID**; a *member ID* is also 32-hex and is NOT interchangeable.
  **z.ai reality check (measured 2026-07-28, NOT the marketing claim):** the account's
  `/models` lists `glm-4.5 4.5-air 4.6 4.7 5 5-turbo 5.1 5.2`, but every one of those
  returns **HTTP 429 "Insufficient balance or no resource package"**. Only
  `glm-4.5-flash` (not in the list) actually answers. The widely-repeated "300M free
  tokens/day for GLM-5.2" did **not** hold on a real key — GLM-5.2 needs a paid balance.
- **Classification/decisions — `scripts/jev.py` (NEW 2026-09-30).** Jev (`typesafe/jev-1.13`
  on OpenRouter's alpha Decisions API) is NOT a chat model — it answers predefined yes/no
  (`noul`), multiple-choice (`choice`), or scored (`score`) questions about a piece of text
  and returns calibrated probabilities, nothing else. No free text, no code — wrong tool for
  that, use `gemini.py`. Right tool whenever a task is a JUDGMENT CALL, not a generation:
  routing, a good/bad-shaped verdict, "is this really a duplicate," picking among a fixed
  set of options. Needs `OPENROUTER_API_KEY` (already in `~/.zshrc`). Cheap — measured
  $0.000062/doc classifying real PDF content against a 35-way taxonomy (Bibliome misfiling
  pilot, `jev-openrouter-decisions-api` memory note has the full writeup).
  ```bash
  # shorthand: one question (--noul/--choice/--score), name is always "answer"
  python3 "$SKILL/scripts/jev.py" --tag classify --state "some text" \
      --noul "Is this a bug report?" --true "Describes broken behavior." --false "A question."
  # general form: several questions about the same text, in ONE call
  python3 "$SKILL/scripts/jev.py" --tag classify --state "some text" \
      --questions-file questions.json
  ```
  Full JSON response (answers, probabilities, `usage.cost`) on stdout; a one-line summary
  and the real cost on stderr. Logged to the same usage ledger as every other script here
  (`"script": "jev"`, now a valid `verdict.py --script` target) — `--tag` is required.
  Probes: `python3 -B "$SKILL/scripts/test_jev.py"` (10 checks, pure stdlib, no model calls).
- **Reasoning models return an EMPTY answer on too small a budget** — success-shaped
  failure. `glm-4.5-flash` spends the budget on a hidden `reasoning_content` channel
  before writing `content`: at `--max-tokens 120` it returned HTTP 200 with **zero**
  content, at 3000 a full correct answer. `gemini.py` now logs a `WARNING: empty content`
  line naming the cause. Give any reasoning model ≥1500. (Same shape as the gpt-oss:20b
  8192-truncation lesson — reasoning overhead is not free budget.)
- **Witness drift sensor (trust has a forgetting curve):** local runs are silently re-run
  on `SMITH_WITNESS_MODEL` (default gpt-oss:20b) on an FSRS-style schedule — the interval
  grows with each consecutive agreement (every 4 runs -> 8 -> 16 ... cap 256) and COLLAPSES
  back to 4 on any disagreement or verified-bad verdict. Verification never reaches zero;
  stable routes just earn longer intervals. Disagreement = DRIFT SIGNAL in the report
  (never an auto-verdict). `SMITH_WITNESS_RATE` switches back to flat-rate sampling.
  **Comparator fixed 2026-07-18:** it was exact-match on raw text, applied to one-shot CODE
  generation — a markdown fence or a type hint counted as drift, so the sensor sat at 18%
  agreement, every model's streak stayed pinned at 0, the interval never grew, and the
  logged DRIFT entries before this date are mostly spurious (ignore them). Now: fences are
  stripped, and when both outputs parse as Python they're compared as AST skeletons with
  annotations/docstrings/comments normalized away — so formatting differences agree while
  a real logic change, a different algorithm, or a differing classification still flags.

## Troubleshooting

- `GEMINI_API_KEY is not set` → user exports it, fresh shell.
- HTTP 429 → auto-retries; persistent → z.ai or Ollama Cloud. A 429 from the CLI that says
  "monthly" means its $20 a month cap is spent (see the hold banner); it does not clear by waiting.
- Model not found → `--list-models`. Weak output → tighten prompt, lower temp, escalate pro.
- Blocked/empty → block reason is on stderr; rephrase.
