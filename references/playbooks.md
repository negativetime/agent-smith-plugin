# Task playbooks

Concrete Gemini-vs-Claude splits for higher-level workflows you do a lot. The principle is
always the same:

> **Gemini drafts the bulky text artifact; Claude — or a script holding your credentials —
> does anything that touches an account, a repo, a build, or a live service.**

Gemini has no access to your tools, files, logins, or this conversation. So the *generation
and research* half offloads to it; the *execution* half (deploy, commit, post, run) never
does. When a task mixes both, split it at that seam: offload the draft, keep the action.

Each playbook below lists what fires it, the Gemini half (with a runnable helper command —
`SKILL=~/.claude/skills/agent-smith`), the Claude/script half, and how to verify cheaply.

---

## 1. Planning

**Fires when:** the user wants a plan, proposal, roadmap, design write-up, or an
options/trade-off analysis — anything where the heavy part is *drafting prose from research*,
not making the final call.

**Offload to Gemini:**
- Background research (use `--search` for anything time-sensitive or external).
- A structured first-draft plan from a one-paragraph goal: phases, risks, open questions.
- Option write-ups ("give me 3 approaches to X with pros/cons").

```bash
python3 "$SKILL/scripts/gemini.py" --search \
  "Draft a phased rollout plan for <goal>. Include phases, owner-less task lists, risks, and open questions. Cite any external facts."
```

**Keep on Claude:**
- The actual decision and any repo-/product-specific specifics Gemini can't know.
- Sequencing against the real codebase, dependencies, and the user's constraints.
- The committed plan (and, in plan mode, the ExitPlanMode call — that's yours).

**Verify:** sanity-check Gemini's facts and that the phases map to reality; cut filler. A plan
draft is cheap to check because *you* own the judgment regardless of what it wrote.

---

## 2. Website / landing-page content

**Fires when:** the user needs copy or first-draft markup for a site or page — marketing copy,
a blog post, FAQ, feature/benefit sections, meta descriptions, alt text, or rough HTML/CSS to
iterate on. (Think Psychosonic site, app landing/privacy/support pages.)

**Offload to Gemini:**
- Body copy, headlines, CTAs, FAQ entries, blog drafts — in volume and variations.
- First-draft semantic HTML + CSS from a description ("a hero + 3 feature cards + footer").
- SEO bits: meta titles/descriptions, alt text for a batch of images, schema.org JSON-LD.

```bash
python3 "$SKILL/scripts/gemini.py" --model pro --system "Conversion copywriter + front-end dev" \
  "Write a landing-page hero + 3 feature cards (semantic HTML, minimal CSS) for <app>. Voice: <brand voice>. Also give 2 alt headline options."
```

**Keep on Claude:**
- Wiring the markup into the real repo/framework (Workers, the actual templates, the build).
- Brand-voice final pass, factual claims about the product, legal/privacy wording.
- Accessibility and in-browser verification (the Chrome/Playwright tools are yours, not Gemini's).

**Verify:** read the copy for voice and truth (Gemini will confidently overclaim product
features — strip anything not real); lint/preview the markup yourself before it ships.

---

## 3. Cloudflare / infrastructure artifacts

**Fires when:** the user needs *config or boilerplate as text* — `wrangler.toml`, a Worker
scaffold, a Dockerfile, CI YAML, a Terraform/IaC module first draft. The drafting is bulky and
mechanical; that's Gemini's lane.

**Offload to Gemini:**
- First-draft `wrangler.toml`, Worker entry scaffolds, route/binding boilerplate.
- CI/CD pipeline YAML, Dockerfiles, infra modules from a spec.
- Explanatory docs/READMEs for the infra.

```bash
python3 "$SKILL/scripts/gemini.py" --model pro \
  "Draft a wrangler.toml + a minimal Worker (TypeScript) that serves a static site with one /api/health route. I'll fill in real account IDs and deploy."
```

**Keep on Claude — this is the hard boundary:**
- **The actual deploy/config is NEVER Gemini's.** Deploying a Worker, editing KV/R2/D1, reading
  account state — that's done through **Claude's Cloudflare MCP tools with your credentials**, or
  `wrangler` you run. Gemini cannot touch your account and must not be asked to.
- Real account IDs, secrets, bindings, and the post-deploy smoke test.

**Verify:** confirm the boilerplate matches current Cloudflare schema (it drifts — cross-check
against `wrangler` or the Cloudflare docs MCP), then *you* deploy and confirm it's live.

---

## 4. Business postings (one announcement → many posts)

**Fires when:** the user has news (app launch, update, blog post) and wants it turned into many
platform-specific posts. This is Gemini's sweet spot: high-volume, templated, low-stakes text.

**Offload to Gemini:**
- One source announcement → tailored variants per platform (X/Twitter, LinkedIn, Instagram
  caption, Threads, a short newsletter blurb), each respecting length/voice norms.
- Hashtag sets, A/B headline variants, a week's worth of teaser posts from one launch.

```bash
python3 "$SKILL/scripts/gemini.py" --model pro --system "Social media manager for <brand>" \
  "Turn this launch note into posts for X (<=280), LinkedIn (professional), and an Instagram caption with hashtags. Source: <paste announcement>. Match brand voice: <voice>."
```

**Keep on Claude / a script with your tokens:**
- **The actual posting is NEVER Gemini's** — it has no access to your accounts. Publishing goes
  through a script holding *your* platform API tokens, or you post manually. (When the apps are
  live and you want this automated, that's a separate posting-script project — this skill only
  drafts the content.)
- Final approval of voice, claims, and timing; nothing auto-publishes unreviewed.

**Verify:** read each variant for brand voice and accurate claims, check lengths against
platform limits, and confirm *you* approve before anything is posted.

---

## 5. Info-doc HTML-ification (the HTML-docs rule, token-consciously)

**Fires when:** saving ANY information doc for the user — brief, status doc, guide, handoff,
README, PROJECT.html. The standing rule says styled self-contained HTML; HTML costs ~3× the
tokens of markdown, so the styling premium goes to the fleet, not Claude.

**The split:**
- **Claude drafts the content tight** — markdown-shaped, complete, final wording. This IS the
  correctness-critical half; the fleet must not write or alter content.
- **Offload the conversion** — attach the draft + the house shell
  (`references/html-doc-shell.html`, ~1KB CSS, light/dark, stable class set):

```bash
# The route (z.ai glm-5.4 low). The prompt lives in ONE file, references/doc-format-prompt.txt.
# Shell INSIDE the prompt argument, draft ALONE on stdin: z.ai refuses --file, and a draft piped
# together with the shell cannot be auto-proved (verdict.py refuses an input that carries HTML).
# This form lets `verdict.py good --tag doc-format` run proof_doc.py itself (verified 2026-11-28).
python3 "$SKILL/scripts/gemini.py" --tag doc-format \
  "$(cat "$SKILL/references/doc-format-prompt.txt"; echo; cat "$SKILL/references/html-doc-shell.html")" \
  < /path/to/draft.md > doc.html
# Gemini fallback, same prompt file:
python3 "$SKILL/scripts/gemini.py" --model pro --temperature 0 \
  --file /path/to/draft.md --file "$SKILL/references/html-doc-shell.html" \
  "$(cat "$SKILL/references/doc-format-prompt.txt")" > doc.html
# The prompt limits .pill to status words already in the draft (2026-11-28 A/B on the real 14 KB
# synth-defs spec: the old ".pill" class hint invented a "Design only" pill in 2 of 5 runs, the
# limited prompt in 0 of 7 across 4 drafts; proof_doc's `pills` check now catches the slip).
# --temperature 0 is REQUIRED: at default temp gpt-oss dropped whole sentences and
# compressed explanations despite the preserve-exactly instruction (verdict 2026-07-12).
# API congested/429? Use the PAID subscription lane FIRST (before local):
#   cat draft.md "$SKILL/references/html-doc-shell.html" | \
#     python3 "$SKILL/scripts/gemini.py" --backend gemini-cli --model pro --temperature 0 "Convert..." > doc.html
# (gemini-cli has no --file; stdin carries the payload. 2026-07-12: 3.8s when API took 50s+.)
# local/offline route (free, private): --backend ollama --model gpt-oss:20b --max-tokens 16384
# (gpt-oss stays resident for the claude-mem observer on the 36GB Mac; the 26b/30b models
#  can't co-reside with it and pay a 20-60s swap — see SKILL.md fleet-routing residency note.
#  16384 is REQUIRED: gpt-oss's reasoning channel eats ~75% of the budget — at 8192 a
#  doc-sized output truncates mid-file [measured 2026-07-12, verdict logged]. ~8 min/doc;
#  gemini-pro is the primary route, local is the offline fallback.)
```

**Then check parity mechanically — `scripts/parity.py draft.md out.html`.** Exit 0 = every
sentence and table cell of the draft survived; exit 1 lists what was dropped. This is the step
that makes temp-0 drift survivable rather than invisible, and it exists as a script because the
hand-rolled version is wrong in a way that reads as correct (see its docstring). It also warns
when the page's text runs >1.15x the draft, since parity alone cannot see INVENTED content —
every draft unit can be present in a page that also made things up.

**temp 0 is necessary but NOT sufficient — and as of 2026-09-22 there is NO local route left
for this playbook.** Both models that passed it have been removed (gemma4:26b 08-16,
qwen3-coder:30b 09-22), and the one remaining local text model is the one measured to FAIL it.
**The route is z.ai `glm-5.4` at reasoning_effort low since 2026-11-27** (bare `--tag doc-format`
goes there automatically; gym 12/12, see SKILL.md). Before that it was z.ai `glm-5.3`: gym-gated
2026-09-22 at 28/28 across the doc suite, 10/10 on `doc_fidelity_html_long` — this exact task,
the one gpt-oss:20b fails 3 times in 16. Cloud `pro` is the fallback. Do NOT substitute
gpt-oss:20b because it is what is installed locally — that is the exact failure below.
The agent-gym `doc_fidelity_html_long` task (added 2026-07-18) runs at `--temperature 0` and
gpt-oss:20b still silently rewrote a heading, `Balancer` → `Baler`, while keeping
`BalancerUnit` correct in the body of the same section — the same shape as the
`TarotCore` → `TatartCore` production failure. Temp 0 stopped the sentence-dropping; it did
not stop proper-noun corruption. On that task **gemma4:26b and qwen3-coder:30b both passed
and gpt-oss:20b failed**, and the ledger agrees (doc tags: gpt-oss:20b 1 good / 3 bad,
gemini-pro 2 good / 0 bad, flash 1 good / 0 bad). So: cloud `pro` stays the primary route,
and the local fallback was **gemma4:26b or qwen3-coder:30b, not gpt-oss:20b** — both now
removed, so there is no local fallback at all; re-pull and re-gate one before claiming there is.
Whatever
the route, diff proper nouns and figures against the draft before shipping — this failure is
specifically designed to survive a skim.

**Keep on Claude:** the draft itself; the parity check; saving to the project's home repo.

**Verify (cheap, never re-read your own draft through the fleet):** strip tags and diff word
sets against the draft (`python3 -c` two-liner or eyeball section count + a few anchor
phrases); confirm no external URLs in `<link>/<script>/<img>`, `<style>` matches the shell,
and it opens clean. Then `verdict.py good|bad --tag doc-format`.

**Project design languages:** for repos with a house style (Teletype phosphor, Psychosonic
Paper Chapel), pass that project's existing CSS block as the shell instead — same recipe.

---

## 6. Correctness-critical review (fleet drafts findings, Claude verifies every one)

**Fires when:** you want a first pass over a diff, a bug report, or a design for problems —
code review, security review, "did I miss anything" sweeps. This is the one playbook where the
drafted artifact is a set of *claims about correctness*, not prose or boilerplate — so the seam
isn't "offload the words, keep the action," it's **offload the search, keep the verdict.**
Nothing the fleet finds is true until Claude re-derives it from the real code.

**Offload to the fleet:**
- A first pass over a diff/file/spec, batched per-hunk or per-file (`--batch`) so review scales
  without blowing one model's context.
- Flagging *candidates* — the fleet's job is recall (don't miss anything plausible), not
  precision. Precision is Claude's job on the next pass.

```bash
python3 "$SKILL/scripts/gemini.py" --backend ollama --batch --tag subagent-fanout \
  "You are reviewing ONE git diff from a shipping app whose full test suite currently passes —
treat that as strong evidence the code already works; you are hunting for what the tests don't
cover, not re-deriving already-passing behavior from scratch.

For EVERY finding: quote the exact line(s) verbatim, then restate the guard/condition or data
flow in your own words, then explain what concrete input makes it fail. If you can't quote the
line, you don't have a finding. Before flagging anything as unhandled, check whether a function
it calls already handles it — read the callee, don't assume from the name.

Default to CLEAN. A CLEAN verdict on a hunk you actually read is more useful than a speculative
finding you can't back with a quote. If you run out of budget before finishing a hunk, say
SKIPPED (budget) for it explicitly — do not let it silently read as clean.

Diff:
<hunk>"
```

**Keep on Claude:**
- **Every finding gets independently re-checked against the real file before it's acted on** —
  read the actual line, actual control flow, actual callee. This is the standing rule for every
  playbook here, but it's load-bearing for this one specifically: a fleet model's code review
  measured **0/4 real findings** on one pass (misread a guard's polarity, called a non-empty
  literal "could be empty," flagged a path as unexpanded when the callee already expanded it) —
  see the `gpt-oss:20b` profile clause in `gemini.py` for the exact evidence.
- The actual fix, and the commit. A verified-real finding still gets fixed by Claude, not by
  pasting the fleet's suggested patch — the fleet doesn't have repo/tool access to make the fix
  correctly anyway.
- Anything where the *search itself* requires judgment the fleet doesn't have (architectural
  fit, "is this the right abstraction," cross-file invariants a single-hunk batch can't see).

**Verify:** for each CLEAN, spot-check a sample (you don't have to re-read everything — that
erases the savings). For each finding, always re-read the quoted line yourself before believing
it: does the guard actually say what it claims, does the callee actually not handle it. Discard
anything you can't confirm firsthand. `verdict.py good|bad --tag subagent-fanout` either way —
a bad verdict here is worth more than a good one, because it's a ready-made regression case for
the prompt/routing (see the gpt-oss:20b profile clause and the `min_max_tokens` floor this
finding produced).

---

## The seam, restated

For every one of these: **offload the words, keep the action.** If a step would deploy, commit,
post, charge, or run against a live service or your credentials, it stays on Claude or a script
you control — because Gemini structurally can't do it, and pretending it can is how a workflow
goes wrong.
