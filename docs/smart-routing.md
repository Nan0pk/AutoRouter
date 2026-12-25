# Smarter, cheaper routing and mid-task handoff — design and prototype

> **Status: offline reference implementation, not live enforcement.** The modules
> `autorouter/decide.py`, `autorouter/handoff.py` and `autorouter/outcomes.py` are
> implemented, stdlib-only, and covered by CI unit tests. They do not by themselves
> switch models in OpenCode, Command Code, or Hermes, and they do not meter or cap a
> subscription. See [`enforcement.md`](enforcement.md) for the authoritative boundary,
> and [`eval/subscriptions/README.md`](../eval/subscriptions/README.md) for the
> OpenCode Go / Command Code GOAT pricing comparison that motivates this design.

## 1. Why the current router hits a ceiling

The shipped OpenCode example is deliberately simple: a keyword gate (`classify.py`)
maps a prompt to a static tier map, and a reset plugin re-gates on the next turn.
That is a good v1, but it leaves five sources of value on the table:

1. **Static tier maps ignore plan economics.** GOAT boosts DeepSeek V4.1 Flash 1214
   to $100 while MiMo V2.6 Flash gets $20; OpenCode Go's illustrative allowances are
   reversed (MiMo $60, DeepSeek $80 with estimated cache prices). A tier map curated
   for one plan is the wrong ladder for the other.
2. **No feedback loop.** `gate-router.jsonl` writes decisions but nothing reads them
   back. A heuristic that under-routes a debugging class never learns.
3. **Cost is modelled per request, not per solved task.** With cache-heavy agent
   traffic (50K+ cache reads per request), cache-read price dominates, and a 2% share
   of escalations can erase the savings from routing 60% down (see the modelled
   workload in `eval/subscriptions/README.md`).
4. **No quota awareness at runtime.** Neither a 5-hour window meter nor a per-model
   boost multiplier influences the choice, even though both subscriptions share a pool
   with rolling windows.
5. **Mid-task switches are all-or-nothing.** Today's choices are: stay on the session
   model, spawn an advisory subagent, or switch at a turn boundary with `delayMs: 0`
   (which trades away the prompt cache). There is no compact, structured checkpoint
   for moving a *partially completed task* to a better or cheaper model.

## 2. The improved architecture

```
prompt / turn / verifier result
        |
        v
  classify.py (front door: class, risk overrides, score)
        |
        v
  outcome ledger (autorouter/outcomes.py) -> Wilson success lower bounds
        |
        v
  cost-aware decider (autorouter/decide.py)
    * explicit token-mix + cache price per model
    * cascade break-even inequality (cheap-first vs strong-first)
    * rolling-window shadow price + free fallback
    * switch penalty = cold-cache prefill + Continuation Card
    * action in {stay, downgrade, escalate, switch, delegate, free_fallback}
        |
        +--> stay / switch   : session model change (cache cold on switch)
        +--> delegate        : pinned subagent with Continuation Card (root cache warm)
        +--> handoff protocol: checkpoint + compress + exact verifier contract
        |
        v
  outcomes.jsonl (hashed IDs, whitelisted fields) -> next decision
```

## 3. Decision math (all deterministic, no decider tokens)

### 3a. Cascade break-even — when cheap-first is actually rational

Let `C_cheap`, `C_strong` be expected credits per attempt under the plan's real
token mix (including cache reads), `V` be verifier cost, `p` the success probability
of the cheap tier, and `rho` the fraction of the cheap attempt's work preserved by a
checkpointed handoff (`0` without a Continuation Card). Then:

```
cheap-first  = C_cheap + V + (1 - p) * C_strong * (1 - rho)
strong-first = C_strong
cheap-first wins  iff  p > (C_cheap + V) / (C_strong * (1 - rho))
```

This is the standard FrugalGPT / RouteLLM cascade condition ([FrugalGPT summary](https://startupfortune.com/how-to-route-llm-requests-to-cheaper-models-without-losing-answer-quality/), [cascade economics](https://leanlm.ai/blog/llm-model-routing)). Empirically calibrated routers on real traffic typically cut roughly a third of cost at under 2% quality loss ([RouterArena discussion](https://agentropic.ai/blog/llm-model-routing-cost/)); published 85–98% figures are benchmark ceilings. Budget for the modest range, not the headline.

The `rho` term is the key insight for coding agents: **the Continuation Card is what makes cascades affordable**. Without it, every escalation pays for the cheap attempt twice. With it, the strong model starts from the exact checkpoint, failed hypotheses, and verifier output instead of a stale transcript.

### 3b. Success estimates from outcomes, not vibes

`autorouter/outcomes.py` appends only whitelisted numeric/enum fields keyed by
`sha256(session)` and `sha256(decision_id)` — never prompts, check output, paths, or
credentials. `OutcomeStats.lower_bound()` returns a conservative one-sided Wilson
lower bound with a Beta(1,1) prior. A model with 1/10 successes is treated as
unreliable rather than "10% success with certainty"; a model with no data is labelled
`"prior"` so the decision record is honest about what it knows.

### 3c. Rolling-window shadow price

For Go (5-hour = 20% of monthly) and GOAT (5-hour $20 of $100), capacity is not just
a monthly total — it is a *burst* constraint. `PlanState.effective_multiplier()`
applies a shadow price that rises as the 5-hour meter passes a configurable threshold
(default 70%), and `free_fallback` selects a free route once the window reaches 90%.
Extending this into **window-aware scheduling** (delay non-urgent T4 bursts until just
after a rolling window resets; prefer low-boost models while a boosted model's window
is hot) is a further quota win specific to subscriptions.

### 3d. Switch penalty and delegation

KV caches are model-specific and prefix-matched byte-for-byte
([prompt caching discipline](https://agentpatterns.ai/context-engineering/prompt-caching-architectural-discipline/),
[model switching tradeoffs](https://medium.com/@arundobriyal_33904/stop-swapping-models-mid-conversation-97f54605774d)).
So moving an active conversation to a new model costs:

```
switch_penalty = (prefix_tokens + card_tokens) * target.cache_write_rate / 1e6 + verify_cost
```

`autorouter/decide.py` compares three paths: `stay` (current model), `switch` (root
model changes, pay the penalty), and `delegate` (root model and its cache stay warm;
a pinned subagent receives the Continuation Card and pays a small integration
overhead). This generalizes the repo's existing "delegation beats re-routing for
cache" principle into an explicit inequality, and it is why the demo in
`eval/subscriptions/demo_smart_routing.py` recommends **delegate** over mid-session
**switch** on both subscriptions once the cached prefix is large.

## 4. Mid-task switching without losing context: the Continuation Card

Best practice for long-running agents is to treat compaction and model handoff as an
*operational boundary*, not conversational summarization: write durable state before
the switch, keep the prompt prefix stable, put volatile state last, and store bulky
artifacts externally by reference
([context/compaction guidance](https://github.com/DenisSergeevitch/agents-best-practices/blob/main/references/context-memory-compaction.md),
[context window economics](https://zylos.ai/research/2026-05-27-context-window-economics-persistent-agents/),
[continuity and cost](https://zylos.ai/research/2026-05-05-ai-agent-context-window-management-compaction-continuity-cost/)).

`autorouter/handoff.py` implements this as a typed, deterministic **Continuation Card**:

| Section | Content | Cache rule |
|---|---|---|
| `STABLE_PREFIX` | Verbatim goal, acceptance criteria, constraints/risk, workspace manifest (`path -> sha256`), tool contract | Byte-identical across handoffs for the same task; safe to cache |
| `DYNAMIC_TAIL` | Checkpoint id, exact check command + exit + **verbatim** failure tail, failed hypotheses (do not repeat), next action, elision stubs | Volatile; appended last so it never busts the prefix |

Why this beats naive summarization:
- **Exact evidence survives:** compression elides stale tool output with a stub
  ("elided N chars; re-run <command>") but keeps the last failure lines verbatim,
  along with all user constraints and acceptance criteria. LLM summaries routinely
  drop exact error strings and edge-case constraints.
- **No secrets or full transcripts:** source files stay in the workspace/manifest;
  only hashes enter the card.
- **Model-independent:** any harness or model can consume the same card — making it
  the portable handoff unit for OpenCode, Command Code Mods, and Hermes.
- **Failure memory:** `failed_hypotheses` prevents the stronger model from repeating
  the cheap model's dead ends.

**Triggers for a mid-task decision** (all observable, never "the model felt stuck"):
1. A named local verifier fails twice after one bounded correction (the repo's
   `@resume-check` / `evidence_rescue` signal) → upgrade with card.
2. Tool-loop detector: same file/command repeated N times without state change →
   upgrade or ask for human input.
3. Context pressure at ~70–75% of the window → compact/checkpoint before hitting
   hard limits, and consider a phase-boundary handoff.
4. Rolling-window meter near cap or on-demand credits risk → downgrade or free route.
5. Mid-task risk emergence (auth, data loss, destructive migration detected in a
   tool call or new instruction) → immediate upgrade, no cheap-first gamble.
6. Phase boundary (plan → implement → verify → repair) → regenerate the card and
   pick the phase's cheapest capable model. Phase-based routing beats turn-based
   re-gating because the cache stays warm within a phase
   ([phase checkpoints](https://zylos.ai/research/2026-05-27-context-window-economics-persistent-agents/)).

**Anchored iterative compaction:** merge new state into the existing card rather than
re-summarizing the whole session each time; keep a progress log so a resumed model
never falsely declares completion.

## 5. One portable "Plan Economics" descriptor for any similar subscription

To stop hand-curating ladders per provider, describe each plan as data:

```json
{
  "plan": "command-code-goat", "price_usd_month": 10,
  "shared_pool_credits": 100, "multiplier": 10,
  "windows": {"rolling_5h": 20, "weekly": 50, "monthly": 100},
  "free_routes": ["beam-1.0-contributor", "glyph-cluster-free"],
  "peak_schedule": {"deepseek-v4.1-flash-1214": "01-04 & 06-10 UTC Mon-Fri, 2x"},
  "models": {
    "deepseek-v4.1-flash-1214": {"allowance_usd": 100, "in": 0.15, "out": 0.60,
                                "cache_read": 0.003, "privacy": "zdr", "header": "x-session-id"},
    "kimi-k3.1-pro": {"allowance_usd": 60, "in": 2.00, "out": 10.00,
                      "cache_read": 0.20, "privacy": "zdr"}
  }
}
```

From this, a `build_plan_router.py` step can compute per-model `est_cost_per_request`
under a declared token mix, derive capability tiers from verified evidence, apply
boost/window/privacy constraints, and emit the quota-aware tier map + ceilings
automatically. The exact same pipeline then works for OpenCode Go, Go Plus, Command
Code GOAT/Max, Claude Code, or Codex. Privacy flags matter: free contributor routes
with training opt-in are excluded from routine routing by default
(`allow_free=False` in `decide.py`) and used only under explicit window pressure.

## 6. Best-practice alignment

| Practice | Source | How this repo adopts it |
|---|---|---|
| Cascade break-even / selective escalation | [Startup Fortune](https://startupfortune.com/how-to-route-llm-requests-to-cheaper-models-without-losing-answer-quality/), [LeanLM](https://leanlm.ai/blog/llm-model-routing) | `decide.break_even_probability`, checkpoint `reuse_credit` |
| Calibrate thresholds on your own logs; monitor escalation rate as an SLO | [Agentropic](https://agentropic.ai/blog/llm-model-routing-cost/), [TrueFoundry](https://www.truefoundry.com/blog/llm-routing-cost-quality-aware-model-selection) | `outcomes.summarize` reports escalation/retry rates and Wilson bounds |
| Prefer deterministic classifiers + cheap verifiers over LLM-as-judge routers | [Agentropic](https://agentropic.ai/blog/llm-model-routing-cost/), [TianPan](https://tianpan.co/blog/2025-11-03-llm-routing-model-cascades) | Front door remains `classify.py`; verifiers are local checks |
| Prompt caching is prefix-based and model-specific | [AgentPatterns](https://agentpatterns.ai/context-engineering/prompt-caching-architectural-discipline/), [Medium](https://medium.com/@arundobriyal_33904/stop-swapping-models-mid-conversation-97f54605774d) | Stable prefix / dynamic tail, explicit `switch_penalty`, delegate-first |
| Structured compaction + external state + exact constraints preserved | [agents-best-practices](https://github.com/DenisSergeevitch/agents-best-practices/blob/main/references/context-memory-compaction.md), [Zylos](https://zylos.ai/research/2026-05-27-context-window-economics-persistent-agents/) | Continuation Card with whitelisted fields, hashes, verbatim check tail |
| Route on context pressure and phase, not just prompt text | [Zylos](https://zylos.ai/research/2026-05-05-ai-agent-context-window-management-compaction-continuity-cost/) | Triggers 3 and 6 above |
| Joined decision traces for attribution | [Agentropic](https://agentropic.ai/blog/llm-model-routing-cost/) | Hashed `decision_id` links `gate-router.jsonl` to `outcomes.jsonl` |

## 7. Phased plan (highest ROI first)

| Phase | Deliverable | Where | Verification |
|---|---|---|---|
| **P0 (done, offline)** | Cascade math, Wilson bounds, window shadow price, switch/delegate choice, Continuation Card, privacy-preserving outcome ledger | `autorouter/{decide,handoff,outcomes}.py`, `tests/test_{decide,handoff,outcomes}.py`, `eval/subscriptions/demo_smart_routing.py` | `bash scripts/check.sh` (188 tests) |
| **P1** | Plan Economics descriptor + `build_plan_router.py`; emit quota-aware ladders for Go / GOAT / future plans automatically | `schema/plan-economics.schema.json`, `scripts/build_plan_router.py` | Golden-config tests against `eval/subscriptions/` |
| **P2** | Wire outcome recording and `decide.py` into `gate-router` (OpenCode) and a Command Code Mod (`transformInput` + `beforeModelRequest`); add `--force` escape hatch and a real local quota counter with soft cap | `examples/opencode/plugins/`, `integrations/command-code/` | Behavioural tests asserting chosen model + ledger + cap; update `docs/enforcement.md` only when real |
| **P3** | Card-based checkpoint handoff in `eval/run_handoff.py` generalized to arbitrary tasks; new eval arms `cascade_card`, `window_aware`, `fixed_workhorse_retry`; ≥5 samples/task with bootstrap CI | `eval/` | First valid `valid_evidence: true` measured run on both subscriptions |

The trust boundary in P2 is real: a local quota counter is an estimate of the
provider's shared-window meter, not a hard billing limit. Read the provider's meter
when available (`opencode.ai/inference/go/v1/usage`, Command Code `/usage`), treat
unavailable readings as unknown, and never claim a hard spending cap without
provider-side controls.

## 8. Try the prototype now

```bash
python3 eval/subscriptions/demo_smart_routing.py
python3 -m autorouter.decide --gate-json '{"class":"complex","risk":["security"]}' \
  --options '[{"ref":"go/mimo","tier":"T1","cost":0.00085},{"ref":"go/kimi","tier":"T4","cost":0.0131}]'
python3 -m autorouter.outcomes --ledger /path/to/outcomes.jsonl --group-by model
```
