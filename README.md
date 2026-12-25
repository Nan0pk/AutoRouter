# AutoRouter

[![CI](https://github.com/Nan0pk/AutoRouter/actions/workflows/ci.yml/badge.svg)](https://github.com/Nan0pk/AutoRouter/actions/workflows/ci.yml)

A **methodology + toolkit** for building **quota-aware, capability-tiered automatic model routing** in any AI coding harness.

Instead of pinning one model forever, AutoRouter teaches a harness to:

1. **Judge each model's real capability** from reputable benchmarks.
2. **Respect provider quotas** — subscription allowances, rate windows, peak pricing.
3. **Tier models** into a clean capability ladder (`T0`–`T5`).
4. **Route each task** to the cheapest model that can do it well.
5. **Gate trivial prompts** so simple work never touches the full hierarchy.
6. **Delegate mid-conversation** to cheaper or stronger models for subtasks.

The point is not a specific config — it's a **reproducible process** you can run against
*any* provider catalog to produce *your own* router.

---

## Core ideas (the short version)

**Want a working setup first?** Run `python3 scripts/setup_autorouter.py setup hermes`,
or ask an assistant in this repo to **“set up AutoRouter in Hermes.”** Choose
**AutoRouter-All** (existing subscription allowances plus verified free models),
one provider, exact models, or free models only.
Setup installs native routing and checks a real two-model handoff.
After setup, select **AutoRouter → AutoRouter-All** in Hermes's model picker.
See [SETUP.md](SETUP.md) for preview, status, verification, undo and limits. Hermes
is the first target of this command; other harness names are unsupported.

- **Capability × quota is the real objective.** A model is "best" only relative to how much of
  it you can actually use. The most capable models usually have the *smallest* allowances.
- **Tiers make routing legible.** Collapse dozens of models into `T0`–`T5` bands; route by task
  difficulty, not by model name.
- **Ceilings make routing work.** Every model description must say what it is **not** for.
  A router told to *"pick the cheapest model that can handle it well"* will respect an explicit
  capability ceiling.
- **Not every prompt needs the hierarchy.** A complexity gate sends trivial prompts to the main
  model and only escalates real work — and it is measured: under-routing and over-routing are
  counted separately, and security / data-loss / broad-scope prompts always escalate.
- **Delegation beats re-routing for cache.** Keep the session model fixed; hand subtasks to
  pinned subagents on other models.
- **Evidence has a shelf life and a shape.** Every benchmark number carries its source, the date
  it was collected, the benchmark version, and the conditions it was measured under. A score
  without provenance is a rumour; a score with thin coverage is not a tier.

---

## Implementation status

This is a **methodology + toolkit** with a native Hermes setup command. The
generic builder and older harness examples retain their own integration limits.

| Capability | Status | Where |
|---|---|---|
| Interactive Hermes setup + native delegation | **Implemented** — four model-source choices, existing logins, backup/undo and explicit live handoff verification | `scripts/setup_autorouter.py`, `SETUP.md` |
| Quota-aware tiers + capability-ceiling descriptions | **Implemented** (config) | `examples/`, `schema/` |
| Offline scoring → tiers → config builder | **Implemented** | `scripts/score_models.py`, `build_router.py` |
| Config validation | **Implemented** — custom checks; `--schema` for real JSON Schema | `scripts/validate_router.py` |
| Provenance, evidence coverage, "insufficient evidence" tiers | **Implemented** — three-valued provenance (`verified`/`unverified`/`estimated`); `verified` requires a source URL and an archived snapshot | `scripts/score_models.py`, `data/README.md` |
| Verified-vs-unverified reporting | **Implemented** — `verified_coverage` per model, `0/97` for the illustrative dataset | `scripts/score_models.py` |
| Explicit token-mix + cache cost model (no blended input+output) | **Implemented** | `scripts/score_models.py` |
| Complexity gate (heuristic) | **Implemented and calibrated** — 162 labelled prompts, 0% under-routing / 16.5% over-routing on the test split (**in-sample, not held-out accuracy**). **Enforced in the OpenCode example** (`gate-router` runs it before the first request); **advisory** in the generic toolkit | `scripts/classify.py`, `examples/opencode/plugins/gate-router/`, `tests/gate/` |
| Model selection per prompt | **Implemented** (OpenCode example) — deterministic: `classify.py` decides the tier, the `tiers` map names the model, the session is pinned before the first request. `opencode-auto-model` (an LLM decider) stays supported as an alternative but is referenced, not vendored, and not in CI | `examples/opencode/` |
| Routing decision ledger | **Implemented, not enforced** — one JSON line per decision (class, tier, model, gate duration; never the prompt text). Nothing reads it back: no rollup, no cap | `examples/opencode/plugins/gate-router/` |
| Quota ledger / budget enforcement | **Not implemented** — quota is descriptive guidance only, with no counter or cap | — |
| Delegation orchestration (pinned subagents) | **Advisory** (OpenCode agent prompts; nothing verifies the hand-off) | `examples/opencode/agents/` |
| Return to `auto` after a turn | **Implemented** (OpenCode plugin) — only for sessions that started on auto; manual model choices are left alone | `examples/opencode/plugins/` |
| End-to-end evaluation (success, cost, latency, escalations) | **Two runs committed, both invalid** — adapter errors; fail-closed: `valid_evidence: false` | `eval/`, `eval/results/` |
| Cost-aware cascade planner, outcome ledger, Continuation Card handoff | **Implemented offline, advisory at runtime** — break-even math, Wilson bounds, window shadow price, switch-vs-delegate choice, cache-safe structured handoff | `autorouter/{decide,handoff,outcomes}.py`, [`docs/smart-routing.md`](docs/smart-routing.md), `eval/subscriptions/` |

**Read [`docs/enforcement.md`](docs/enforcement.md) before relying on any of this.** It records,
per capability, what actually runs versus what is advice. The short version: the methodology and
the offline checks are real and CI-enforced; the **complexity gate and quota economics are
advisory**, not runtime policy, unless a harness implements them. **No quota-saving claim in this
repository is backed by a measurement.**

---

## Repository layout

```
AutoRouter/
├── README.md
├── docs/
│   ├── methodology.md          # the full thought process (start here)
│   ├── routing-model.md        # tiers, complexity gate, delegation, pseudo-code
│   └── harness-integration.md  # how to port this to any harness
├── schema/
│   ├── autorouter.schema.json  # JSON Schema for a harness-agnostic router config
│   └── scored.schema.json      # JSON Schema for the scored model table
├── examples/
│   ├── opencode/               # a complete, working OpenCode setup (Go plan)
│   │   ├── opencode.jsonc
│   │   ├── agents/             # orchestrator + delegation subagents
│   │   └── plugins/            # gate-router (enforced gate) + auto-model-reset
│   └── generic/
│       └── router.config.json  # harness-agnostic example
├── scripts/
│   ├── classify.py             # complexity gate (route vs. stay-main, delegate vs. inline)
│   ├── calibrate_gate.py       # labelled-set calibration: under- vs over-routing
│   ├── score_models.py         # benchmark + quota CSVs  ->  capability/value tiers
│   ├── build_router.py         # scored tiers            ->  a starter router config
│   ├── validate_router.py      # validate a router config + resolve model IDs
│   └── install_opencode.sh     # idempotent install of examples/opencode into a config dir
├── eval/                       # task set + arm comparison
│   ├── tasks.jsonl             # 13 self-contained tasks with declarative checks
│   ├── pins.json               # pinned models, settings, costs, task-set hash
│   ├── run_eval.py             # fixed-workhorse vs fixed-strong vs AutoRouter
│   ├── adapters/               # real-harness adapters (opencode: CLI adapter + eval agent)
│   └── results/                # measured reports (JSON + Markdown)
├── tests/
│   ├── gate/labeled_prompts.csv # 162 labelled prompts + risk families
│   └── test_classify.py         # gate unit + calibration-budget tests
├── data/
│   ├── README.md               # data status: the example figures are UNVERIFIED
│   ├── benchmarks.example.csv  # long-format observations + provenance status + URLs
│   └── quota.example.csv       # quota/economics inputs; cache prices are estimates
└── templates/
    ├── orchestrator.md         # self-aware delegation orchestrator prompt
    └── subagent.md             # pinned-model subagent template
```

---

## Quick start — build a router

The pipeline mirrors how this repo's OpenCode example was made:

```bash
# 1. Complexity gate — does a prompt need the hierarchy at all?
python3 scripts/classify.py "rename this variable"

# 2. Score models from capability + quota data.
#    Each score reports evidence coverage and how much of it is verified
#    against a source URL + archived snapshot; sparse models get
#    "insufficient evidence" instead of a tier. Cost is priced from an
#    explicit token mix + cache model, not a blended input+output number.
#    Add --require-verified to withhold tiers from unverified evidence.
python3 scripts/score_models.py \
  --benchmarks data/benchmarks.example.csv \
  --quota data/quota.example.csv \
  --input-tokens 20000 --output-tokens 2000 --cache-hit-rate 0.5 \
  --out scored.json

# 3. Generate a starter router config from the scored tiers
python3 scripts/build_router.py --scored scored.json --harness opencode --out my-router.json

# 4. Validate it with built-in checks
python3 scripts/validate_router.py --config my-router.json
```

To check model IDs against a catalog, add `--catalog /path/to/your-catalog.json`;
the repository does not provide `catalog.json` in the quick start. `--schema`
also requires the optional `jsonschema` package. The commands above use only
the Python 3 standard library.

---

## The worked example: OpenCode + Go plan

`examples/opencode/` contains the deterministic **OpenCode Go** example.
See the [December 2026 evidence review](docs/opencode-go-ladder.md) for
model choices, costs, reference models, and free-route constraints.

- A **`T1`–`T4` tier map**: MiMo V2.6 Flash, DeepSeek V4.1 Flash, MiniMax-M4, and Kimi K3.1 Pro.
- A **`gate-router` plugin** that runs `scripts/classify.py` before the first request of a session
  and pins that session to the tier's model — deterministic, no decider tokens, and every decision
  is appended to a JSONL ledger.
- A self-aware **`auto` orchestrator** agent that runs on the routed model and delegates
  subtasks to pinned-model subagents (`helper`, `researcher`, `specialist`, `expert`).
- An **`auto-model-reset` plugin** that returns the session to `router/auto` when a turn ends, so
  it never gets stuck on the last routed model and the next prompt is re-gated.

Catalog membership is not proof of account or regional access. The example
does not automatically opt into Contributor terms, paid overage, free fallback
or an external provider for root prompts.

Install it into your own OpenCode config (idempotent, backs up what it overwrites, and validates
the result against the live model catalog):

```bash
bash scripts/install_opencode.sh --dry-run   # show the plan
bash scripts/install_opencode.sh             # install into ~/.config/opencode
```

Existing installs preserve local maps and agent files. To adopt the new
**root** ladder explicitly, preview with
`bash scripts/install_opencode.sh --refresh-ladder --dry-run`, then remove
`--dry-run` to apply it. This replaces only the gate's two model tables
in the merged config; it does not overwrite existing agent files or change a
manually selected main model.

---

## Porting to another harness

AutoRouter is harness-agnostic because it only assumes two primitives:

1. **`chooseModel(task)`** — pick a model for a unit of work.
2. **`delegate(subtask, agent)`** — run a subtask on a different model.

Everything else is configuration. See **[docs/harness-integration.md](docs/harness-integration.md)**
for injection points (plugins/hooks, agent configs, or an LLM proxy) and per-harness notes.

---

## Evaluation (and what it does not prove)

`eval/` compares four arms on the same task set: a fixed workhorse, the same workhorse with one
retry, a fixed strong model, and the **gate-based policy** (`scripts/classify.py` + a tier map,
not the OpenCode plugin). It reports success, cost, quota consumed, latency, retries/escalations, routing
overhead, and every failure case, with models, prices and settings pinned in `eval/pins.json`.

**No valid evaluation run has been committed yet.** Two non-synthetic reports in `eval/results/`
are invalid because of adapter errors; neither is evidence of routing performance. The harness
runs in CI in synthetic mode, which tests the plumbing and is explicitly not evidence. So the
quota-saving argument in this README is a design hypothesis, not a result — see [`docs/enforcement.md`](docs/enforcement.md#claims) and
[`eval/README.md`](eval/README.md#status).

The [checkpoint handoff pilot](eval/README.md#checkpoint-handoff-pilot) is a separate opt-in
scenario. It tests a bounded workhorse repair, specialist handoff, and workhorse continuation
using disposable workspaces. It can run offline or through a private OpenCode ACP worker.

## Design principles

- **Never invent benchmark numbers.** If a model is absent from a leaderboard, mark it `n/a`.
  Treat self-reported lab cards as upper bounds.
- **Prefer agentic evidence.** For coding agents, Terminal-Bench / DeepSWE outrank saturated
  single-shot SWE-bench.
- **Watch for reward-hacking.** Some models' coding scores are inflated by answer leakage.
- **Reserve the scarce.** Tiny-quota frontier models are for genuinely hard work only.
- **Keep the cache — or choose not to, deliberately.** Session-sticky routing (one decision per
  session) preserves the prompt cache; turn-adaptive routing re-decides each turn. Both are
  supported (§3a of `docs/routing-model.md`); pick one and measure it.
- **Stay reproducible.** Config is data → tiers → config; re-run when models or prices change.

## Subscription measurement

An opt-in [shared usage ledger and evidence-based escalation](docs/subscription-value.md)
is available for OpenCode and Hermes. Account-window observations, completed calls, and
verified check outcomes are separate measurements; savings remain unproven.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Run `bash scripts/check.sh` before opening a PR — it's
the same check CI runs.

## License

MIT — see [LICENSE](LICENSE).
