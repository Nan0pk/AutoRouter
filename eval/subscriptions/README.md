# AutoRouter on two ~$10/month coding subscriptions

**Question:** what does the routing hierarchy look like when AutoRouter is applied to
**OpenCode Go ($10/mo)** and **Command Code GOAT ($10/mo)**, and does it actually save
quota, improve performance, or add value?

**Short answer:** the *capability* ladder is largely the same on both subscriptions because
they share most models; the *quota-aware* ladder is **not** the same, because the two plans
boost different models. A tiered policy saves ~92% of allowance versus always using the
strongest tier under a modelled agent workload, but it does **not** automatically beat a
well-chosen fixed workhorse, and **no measured quota saving exists in this repo**.

> **Status of this experiment: offline analytical only.** No inference was run, no account
> meters were read (no credentials or `opencode`/`cmd` binaries in this workspace), and no
> claim below is a measurement of a real subscriber's quota. Benchmark readings are
> `unverified` (source URL known, no archived snapshot), and OpenCode Go's per-model
> allowances and cache prices come from the repo's illustrative `data/quota.example.csv`.

---

## 1. The two subscriptions at ~$10/month

| | OpenCode Go | Command Code GOAT |
|---|---|---|
| Price | **$10/mo** (Go Plus $40, Teams $20/seat) | **$10/mo** (+ processing fee) |
| Budget model | One **shared allowance** across paid models; per-model "monthly limit" = what $10 buys if spent only on that model | Up to **$100 credits** (10× multiplier) from one shared pool; per-model allowances $10–$100 |
| Rolling windows | 5-hour = **20%** of monthly, weekly = **50%** (Mon 00:00 UTC), monthly = 100% | 5-hour **$20**, weekly **$50**, monthly **$100**; roll from first use |
| Beyond limits | Free model (e.g. Beam Contributor) or opt-in "Use balance" (pay-as-you-go) | On-demand/top-up credits (never throttled); free preview models up to 1,000 req/day |
| Free routes | Beam Contributor (training opt-in), Iceman Contributor Free (not ZDR) | Glyph Cluster, Crux Alpha (until 2026-01-05), Flint 1.1, Beam 1.0 Contributor |
| AutoRouter injection | OpenCode plugin hook (`gate-router`, enforced), Hermes native delegation | `/model`, `cmd -p`, **Mods API `beforeModelRequest` returning `{model}`**, `addAgent` subagents, Provider API (`CommandCode-Session-Id` / `x-session-id`) |

**Name-collision warning:** Command Code also has a **$1/mo plan called "Go"** (up to $10
credits, ~26K requests, CLI/desktop/VS Code only, **no API access**). At "~$10 of similar
value", the comparable Command Code plan is **GOAT ($10/mo → up to $100 credits)**, not
Command Code's $1 Go plan. The $1 plan has no third-party harness/API route, so AutoRouter
can only be applied there via Command Code's own Mods API or manual `/model` switching.

Sources: [OpenCode Go docs](https://opencode.ai/docs/go),
[OpenCode Go usage limits](https://opencode.ai/docs/console/go/),
[Command Code pricing](https://commandcode.ai/pricing),
[GOAT plan](https://commandcode.ai/docs/plans/goat),
[Pricing & Limits](https://commandcode.ai/docs/resources/pricing-limits),
[Command Code Mods](https://commandcode.ai/docs/mods),
[Provider API](https://commandcode.ai/docs/provider).

---

## 2. Routing hierarchy — what actually runs

Both hierarchies start with the same deterministic gate
(`scripts/classify.py`, ~30 ms, no decider tokens), run once on the first prompt of an
eligible root session:

```
prompt -> classify.py (complexity score + risk overrides)
       -> tierFor(decision):
            security | data_loss        -> T4
            T3+ hint | broad_scope      -> T3
            T1 hint | trivial ("main")  -> T1 (trivial falls back to T2 if T1 absent)
            otherwise                   -> T2
       -> session pinned to tier's model; fallback only to CHEAPER configured tiers
```

Gate calibration on the 162 labelled prompts: **0% under-routing, 16.5% over-routing on the
79-prompt test split**, risk overrides 13/13 kept (in-sample, not held-out accuracy).

### A. OpenCode Go — shipped, enforced config (`examples/opencode/opencode.jsonc`)

| Tier | Model | Allowance from repo example CSV | Cache read ($/M, estimated) | Use / ceiling |
|---|---|---|---|---|
| T0 | `opencode-go/beam-contributor` | Free | 0 | **Manual only**; disposable non-sensitive text; training opt-in |
| **T1** | `opencode-go/mimo-v2.6-flash` | $60 / ~150,400 req/mo illustrative | 0.014 | Trivial + straightforward volume; not multi-file or logic-heavy |
| **T2** | `opencode-go/deepseek-v4.1-flash` | $80 / ~173,330 req/mo illustrative | 0.015 | Routine engineering workhorse; escalate harder work |
| **T3** | `opencode-go/minimax-m4` | *no row in example CSV* | — | Complex scoped generalist; TB 4.0 44.95%, Vibe 76.43% |
| **T4** | `opencode-go/kimi-k3.1-pro` | $15 / ~735 req/mo illustrative | 0.20 | Hardest terminal coding + automatic security/data-loss escalation; TB 4.0 63.64% |
| T5 | *none emitted* | — | — | External `openai/gpt-6.1-sol` expert pin is manual-only |

Enforcement: `gate-router` plugin pins the session; `auto-model-reset` returns
`router/auto` after each turn (default `delayMs: 0` = turn-adaptive); delegation to
`helper`/`researcher`/`specialist`/`expert` is **advisory prompt text**, not enforced.

### B. Command Code GOAT — quota-aware ladder derived here (`router.command-code-goat.json`)

| Tier | Model | GOAT allowance | Cache read ($/M, published) | Why it lands here |
|---|---|---|---|---|
| T0 | `command-code/beam-1.0-contributor` | Free, ≤1,000 req/day | 0 | Manual only; training opt-in, not for private code |
| **T1** | `command-code/deepseek-v4.1-flash-1214` | **$100 boosted** (10×) | **0.003** | Cheapest per cache-heavy request ($0.00036), 10× allowance, Vibe 74.64% (1017 snapshot). Peak 2× for 7h/day Mon–Fri |
| **T2** | `command-code/claude-haiku-5-5` | $20 premium | 0.01 | Vibe 76.59% at $0.000655/req; better generalist ceiling than DeepSeek |
| **T3** | `command-code/minimax-m4` | $20 / ~5,670 req/mo | 0.05 | TB 4.0 44.95%, Vibe 76.43%; scoped complex work |
| **T4** | `command-code/kimi-k3.1-pro` | $60 / ~4,410 req/mo | 0.20 | TB 4.0 63.64%, ~882 req per 5-hour window; security/data-loss + hardest terminal |
| T5 | `command-code/claude-sonnet-5-6` | $10 / ~1,190 req/mo | 0.10 | Manual-only escalation at list price; not in automatic ladder |

**The ladder reorders between plans.** On OpenCode Go, T1 = MiMo V2.6 Flash and T2 =
DeepSeek V4.1 Flash. On GOAT, DeepSeek 1214 has a 10× boosted allowance ($100 vs MiMo's
$20) and a published $0.003/M cache-read price (5× cheaper than Go's estimated $0.014/M
for MiMo), so DeepSeek moves **down** to T1 and Claude Haiku 5.5 becomes the T2 workhorse.
This is the methodology working as designed: tiers are capability × *actual plan quota*, not
a universal model ranking.

**Enforcement path on Command Code is stronger than on OpenCode's example:** a TypeScript
Mod can use `hooks.transformInput` to run `classify.py` and `beforeModelRequest` to return
`{model}` for that request, plus `addAgent` for pinned subagents and `cmd.on('model_request_end')`
for a decision/usage ledger. That maps directly onto AutoRouter's `chooseModel` + `delegate`
primitives as *enforced code* rather than advice. Not implemented here — this is an
integration design, not a shipped Command Code mod.

### C. Gate decisions on the same 10 prompts (both ladders use the same `tierFor`)

| Prompt | Class / score | Go tier | GOAT tier |
|---|---|---|---|
| "rename foo to bar" | trivial / -4 | T1 MiMo Flash | T1 DeepSeek 1214 |
| "fix a typo in README" | trivial / -4 | T1 MiMo Flash | T1 DeepSeek 1214 |
| "fix this failing unit test" | standard / -1 (T1) | T1 MiMo Flash | T1 DeepSeek 1214 |
| "add pagination to the users endpoint" | standard / -1 (T1) | T1 MiMo Flash | T1 DeepSeek 1214 |
| "why does this deadlock under load?" | complex / 11 (T3+) | T3 MiniMax M4 | T3 MiniMax M4 |
| "redesign the storage layer" | complex / 7 (broad_scope) | T3 MiniMax M4 | T3 MiniMax M4 |
| "fix SQL injection in the login query" | complex / 0 (security) | T4 Kimi K3.1 Pro | T4 Kimi K3.1 Pro |
| "drop the production users table and backfill" | complex / 0 (data_loss) | T4 Kimi K3.1 Pro | T4 Kimi K3.1 Pro |
| "clean up 40 files of boilerplate" | complex / 0 (broad_scope) | T3 MiniMax M4 | T3 MiniMax M4 |
| "research how our cache invalidation works" | standard / -1 (T1) | T1 MiMo Flash | T1 DeepSeek 1214 |

---

## 3. What the offline pipeline produced

Run with `tb4=0.8, swe_bench=0.2` (Vals Terminal-Bench 4.0 and SWE-bench Verified figures
quoted in `docs/opencode-go-ladder.md`, read 2026-12-05):

* `out/scored.go.json` (22 models) and `out/scored.goat.json` (17 models), both
  **`0/N observations verified`** because no archived snapshot was captured.
* With `--require-verified`, **every model becomes `insufficient verified evidence`** — no
  automatic tier survives on unverified evidence.
* `out/router.go.json` / `out/router.goat.json` (starter generic configs) and
  `router.command-code-goat.json` (curated, passes `validate_router.py` and the JSON Schema).
* Capability-only scorer tiers differ from the curated quota-aware ladder: e.g. Kimi K3.1 Pro
  scores 0.909 → `T5`, Gemini 4 Argon 0.823 → `T4`, MiniMax M4 0.642 → `T2`, Claude Haiku 5.5
  0.519 → `T1`, DeepSeek V4.1 Flash (1017) 0.455 → `T1`, MiMo V2.6 Flash 0.346 → `T0`.
  The curated ladders deliberately compress/offset these by quota, $/solve, and reliability.
* **Version caveat:** Vals's `DeepSeek V4.1 Flash 1017` row is not a `1214` measurement;
  `docs/opencode-go-ladder.md` warns not to join undated/Preview/GA rows. `1214` therefore
  gets `insufficient evidence` in `out/scored.goat.json`, and its T1 placement is a
  quota-and-price decision with directional family evidence only.

---

## 4. Does it save quota? Explicit token-mix model

Two mixes: **A** = Command Code's documented typical agent request (800 fresh input +
50,000 cache read + 150 output — ~98% of tokens are cache reads); **B** = `score_models.py`
defaults (20k input at 50% cache hit + 2k output). Hypothetical workload: 60% T1 / 30% T2 /
8% T3 / 2% T4, 1,000 requests/month. Reproduce with `python3 eval/subscriptions/quota_model.py`.

**Cost per request under mix A (credits = $ at list rates):**

| Model | OpenCode Go (est. cache prices) | Command Code GOAT (published cache prices) |
|---|---:|---:|
| T1 volume (Go MiMo Flash / GOAT DeepSeek 1214) | $0.000854 | $0.000360 (peak $0.000570, blended $0.000421) |
| T2 workhorse (Go DeepSeek Flash / GOAT Haiku 5.5) | $0.000960 | $0.000655 |
| T3 MiniMax M4 | *no Go allowance row* | $0.003605 |
| T4 Kimi K3.1 Pro | $0.013100 | $0.013100 |
| Reference: Gemini 4 Argon / Claude Sonnet 5.6 | $0.013100 / — | — / $0.008100 |

**Cache reads dominate.** On GOAT DeepSeek 1214, 50k cached tokens cost $0.150 of the
$0.360 total (42%); on Go MiMo Flash with the estimated 0.014/M cache price, $0.700 of
$0.854 (82%). Headline input/output prices mislead — **cache-read price is the main quota
lever** for long coding sessions. Our mix-A implied requests/month match Command Code's
published estimates within ~5% (e.g. MiMo 68,027 vs 64,900; Haiku 30,534 vs 29,900; Kimi
4,580 vs 4,410), giving confidence in the GOAT arithmetic. Go's published request estimates
are ~2× higher than mix A implies, consistent with `data/quota.example.csv` being illustrative.

**1,000-request workload, credits burned:**

| Policy | OpenCode Go | Command Code GOAT |
|---|---:|---:|
| Tiered AutoRouter | **1.062** *(lower bound: Go T3 has no quota row)* | **0.963** |
| Fixed T2 workhorse | 0.960 | 0.655 |
| Fixed T4 strongest | 13.100 | 13.100 |
| Tiered vs fixed T4 | **91.9% less quota** | **92.6% less quota** |
| Tiered vs fixed T2 | **−10.7% (costs more)** | **−47.0% (costs more)** |

**Interpretation:** routing down saves enormous quota *versus pinning a strong model*, but
can consume **more** quota than pinning a good workhorse, because 2% of requests at $0.0131
(T4) cost more than the savings from routing 60% down from T2 to T1. The gate's over-routing
rate (16.5%) can flip the sign. Rolling windows reinforce the upside: Go's 5-hour cap is only
20% of the monthly allowance and GOAT's is $20/$100, so avoiding even a few T4 escalations
during a burst prevents an early window throttle. GOAT's 10× DeepSeek boost makes this
effect much larger than on Go's illustrative allowances.

---

## 5. Value-add beyond raw quota saving

1. **Deterministic, zero-token routing.** `classify.py` is ~30 ms, costs no decider tokens,
   and is reproducible; the old LLM decider over-routed trivial prompts. GOAT also offers
   `Jev` ($0.042/M input, free output, ~595K req/mo) as a cheap decision model if an
   LLM decider is ever wanted — AutoRouter's default deliberately avoids it.
2. **Risk overrides.** Short prompts mentioning security, data loss, or broad scope cannot
   be routed down: 13/13 risk cases kept in gate calibration.
3. **Cache-aware policy choice.** Session-sticky (`delayMs` large / disable reset) preserves
   prompt cache; turn-adaptive (`delayMs: 0`, shipped in the Go example) re-gates every turn
   at the cost of cache churn. On both plans — especially GOAT with 98% cache-read volume —
   this tradeoff dominates the quota math. AutoRouter documents it rather than hiding it.
4. **Explicit ceilings in model descriptions** plus JSON-Schema-validated configs, so a
   router is told what each model is *not* for.
5. **Delegation with pinned subagents** (advisory in the shipped OpenCode example; native
   via `addAgent` + Task tool on Command Code; enforced native delegation in the Hermes
   setup command).
6. **Observability:** `gate-router.jsonl` decision ledger (class, tier, model, gate ms — no
   prompt text) and opt-in `scripts/value.py` / `value.js` shared telemetry (account meters
   from Go's `/v1/usage` and Codex's rate-limits; no prompts, keys, or raw IDs).
7. **Evidence-based escalation:** `@resume-check <name>` promotes a repeated failed local
   verifier to at least T3+ (OpenCode) or requires a specialist (Hermes), instead of
   escalating on prompt wording alone.
8. **Better subscription consumption is real as a mechanism, unproven as a result:** both
   plans share a single pool across models and have rolling windows, so shifting low-risk
   volume to the plan's most-boosted, cheapest-cache model genuinely preserves allowance for
   high-stakes work. Whether it improves *solved tasks per dollar/credit* is unmeasured.

---

## 6. Verdict on performance improvement

Routing down does **not** guarantee better task outcomes; it trades capability for quota.
From `docs/opencode-go-ladder.md` (Vals TB 4.0, mini-SWE-agent, estimated $/solve =
cost/test ÷ resolution):

| Model | TB 4.0 resolved | Est. $/solve |
|---|---:|---:|
| MiMo V2.6 Flash (Go T1) | 24.24% | $0.87 |
| DeepSeek V4.1 Flash 1017 (Go T2) | 31.82% | $1.70 |
| MiniMax-M4 (T3) | 44.95% | $8.12 |
| Kimi K3.1 Pro (T4) | 63.64% | $7.18 |
| Claude Haiku 5.5 (GOAT T2) | 36.36% | $8.58 |
| Gemini 4 Argon | 57.58% | $30.64 |

At API list prices, Kimi K3.1 Pro has a *lower* estimated $/solve than MiniMax-M4 and
Claude Haiku 5.5 — so T1/T2 routing wins on **throughput and allowance**, not necessarily on
**cost per solved hard task**, and under-routing causes retries that erase savings. The repo's
eval harness was built to settle this, but **no valid measured run is committed**: two
non-synthetic runs are `valid_evidence: false` due to adapter errors, and the synthetic
self-test (`39 task runs`, `workhorse_control=13/13`, `autorouter=13/13`, synthetic cost
$0.0134 vs $0.0114) proves only plumbing. Per `docs/enforcement.md`, there is **no runtime
quota ledger or budget cap**: the decision ledger is write-only, and quota numbers are
descriptive inputs, not enforcement.

---

## 7. Reproduction

```bash
# Gate calibration + synthetic eval plumbing (not evidence)
python3 scripts/calibrate_gate.py --split test --max-under 0.05 --max-over 0.20 --json
python3 eval/run_eval.py --self-test --arms workhorse_control,autorouter,evidence_rescue

# Score both subscriptions on quoted, unverified benchmark rows
python3 scripts/score_models.py --benchmarks eval/subscriptions/benchmarks.opencode-go.csv \
  --quota data/quota.example.csv --weights 'tb4=0.8,swe_bench=0.2' \
  --out eval/subscriptions/out/scored.go.json
python3 scripts/score_models.py --benchmarks eval/subscriptions/benchmarks.command-code-goat.csv \
  --quota eval/subscriptions/quota.command-code-goat.csv --weights 'tb4=0.8,swe_bench=0.2' \
  --out eval/subscriptions/out/scored.goat.json

# Verify no tier survives on unverified evidence alone
python3 scripts/score_models.py --benchmarks eval/subscriptions/benchmarks.opencode-go.csv \
  --quota data/quota.example.csv --require-verified --weights 'tb4=0.8,swe_bench=0.2'

# Validate curated Command Code GOAT ladder + quota model
python3 scripts/validate_router.py --config eval/subscriptions/router.command-code-goat.json \
  --schema schema/autorouter.schema.json
python3 eval/subscriptions/quota_model.py
```

To turn this from an estimate into evidence: run `eval/run_eval.py` with the real ACP adapter
against both subscriptions, enable `scripts/value.py` for shared account-meter observations,
and compare `autorouter` against `fixed_workhorse_retry` over ≥5 samples/task (see
`eval/README.md` and `docs/subscription-value.md`).
