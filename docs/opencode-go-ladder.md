# OpenCode Go ladder: December 2026 evidence review

Scope: coding agents doing repository work, terminal debugging, and application
changes. The example is a policy choice, not a universal model ranking or a
measurement of a subscriber's quota. No new inference was run for this review.

## The default map

| Tier | OpenCode Go route | Use it for | Why it landed here |
|---|---|---|---|
| T1 | `mimo-v2.6-flash` | Trivial and straightforward work | In Vals Terminal-Bench 4.0 it resolves more than Hy4 Flash (24.24% vs 15.15%) for $0.21 vs $0.10 per attempt. Hy4 Flash is cheaper, but not the default. |
| T2 | `deepseek-v4.1-flash` | Routine fixes and implementation | Vals TB 4.0's **1017** row is 31.82% at $0.54/test, and Vibe Code is 74.64% at $0.58/test. A good default across workloads, not the cheapest on every board. |
| T3 | `minimax-m4` | Complex but scoped generalist work | Vals TB 4.0: 44.95%; Vibe Code: 76.43% at $3.22/test, close to Haiku's 76.59% at $6.07/test. Not the cheapest terminal specialist. |
| T4 | `kimi-k3.1-pro` | Hard terminal work and high-stakes root escalation | 63.64% in Vals TB 4.0; 59.7% with Claude Code at max effort in [TB 4.1]. Keep it off bulk work; its Vibe Code score and cost are less attractive. |

The gate emits T4 on security/data-loss flags, not solely because a task is
long. It emits no T5. There is no default Argon reserve or automatic
external-model escalation. The `specialist` example pin follows T3; T4 stays
the high-stakes **root** route. Existing explicit/manual selections and
the separate external expert pin are not changed by this review. Historical
evaluation pins remain separate so old results can be reproduced. The
illustrative benchmark CSVs are not inputs to this manually curated example.

## Cost and capability, without mixing workloads

Numbers below were read on 2026-12-05. [Vals TB 4.0] uses mini-SWE-agent (66
tasks, avg@3). Each **estimated $/solve** uses the same row's `cost per test /
(resolution % / 100)`. For example, DeepSeek 1017 is `$0.54 / 0.3182 ≈ $1.70`.
The inputs are rounded; the result is not a Go bill or quota measurement.
[Vals Vibe Code v1.1.1][Vibe] uses OpenHands and publishes a **score**, not a
binary pass rate, so report its cost per test directly.

| Model | TB 4.0 resolved | TB $/test | TB est. $/solve | Vibe score · $/test |
|---|---:|---:|---:|---:|
| Hy4 Flash | 15.15% | $0.10 | $0.66 | 61.58% · $0.12 |
| MiMo V2.6 Flash | 24.24% | $0.21 | $0.87 | 56.57% · $0.56 |
| MiMo V2.6 Pro | 31.31% | $0.46 | $1.47 | 64.78% · $1.04 |
| DeepSeek V4.1 Flash 1017 | 31.82% | $0.54 | $1.70 | 74.64% · $0.58 |
| GLM-5.3 Flash | 37.37% | $1.22 | $3.26 | 19.42% · $4.70 |
| Claude Haiku 5.5 | 36.36% | $3.12 | $8.58 | 76.59% · $6.07 |
| MiniMax-M4 | 44.95% | $3.65 | $8.12 | 76.43% · $3.22 |
| Kimi K3.1 Pro | 63.64% | $4.57 | $7.18 | 71.46% · $7.49 |
| DeepSeek V4 Pro 0813 | 14.14% | $3.31 | $23.41 | 64.56% · $0.36 |
| Gemini 4 Argon | 57.58% | $17.64 | $30.64 | 75.36% · $8.11 |

**Task shape changes the answer.** DeepSeek V4 Pro 0813 and GLM-5.3 Flash
scored 96.40% at $0.10/test and 92.00% at $0.02/test, respectively, on [Vals
SWE-bench Verified][SWE]. That archived board is evidence for bounded patches,
not for replacing a terminal specialist. In [Vals Code Migration][Migration],
Argon scored 68.17% at $57.82/test, while DeepSeek V4.1 Flash **1017** scored
44.21% at $1.86/test. Vals also lists an undated V4.1 Flash row separately;
do not silently join them. The same rule applies to Preview versus GA models.

Do not divide Artificial Analysis $/task by any other board's pass rate.
Do not read TB 4.1's aggregate run cost as cost per test, or attribute
differences between Claude Code, Codex, Antigravity, and mini-SWE-agent to
the model alone. Arena and [LiveBench] are useful corroboration, not
components of a blended coding-dollar score.

### Frontier and low-end references

The exact effort labels apply only to [Artificial Analysis][AA].
Vals rows use their own test setup; they are not measurements at the AA effort.
The references do not change the automatic ladder.

| Reference | AA Index · $/task | Vals TB 4.0 resolved · $/test | Vibe score · $/test |
|---|---:|---:|---:|
| Opus 5.5 High (Default Fallback) | 52 · $3.46 | 65.15% · $12.04 | 78.49% · $35.77 |
| GPT-6.2 Astra High | 60 · $2.07 | 63.13% · $4.69 | 78.57% · $7.92 |
| GPT-6.2 Sol High | 55 · $0.56 | 60.61% · $1.13 | 79.48% · $3.23 |
| GPT-6 Luna Max (Go has `gpt-6-luna`) | 28 · $0.15 | 13.64% · $0.35 | 65.31% · $1.35 |

The checked catalog has GPT-6 Luna, not GPT-6.2 Luna. Opus and GPT-6.2 are
non-Go references, not automatic fallbacks.

## Contributor/free models and field reports

- **Beam Contributor**: a manual T0 option for disposable, non-sensitive
  work. The Beam 1.0 benchmark is 4.04% on Vals TB 4.0 and 51.46% on Vibe;
  those are system results, not a guarantee for the Go endpoint.
- **Iceman Contributor Free**: no usable coding result found in the checked
  boards. Not ranked. Go lists it as not zero-data-retention.
- **Muse Spark 1.2/1.3 Contributor**: not zero-priced in the checked Go
  catalog. The related base-model results are mixed: Muse 1.2 scored 86.60%
  on Vals SWE-bench Verified, 6.06% on TB 4.0; Muse 1.3 scored 10.61% on TB
  4.0 (24.75% for its separately listed Max row). Do not treat these as
  validated Contributor endpoint results. [Go's docs][Go] require training
  opt-in for both Muse Contributor models and Beam Contributor.
- **LongCat-2.5**: the [vendor card][LongCat] reports 38.5 on TB 4.0 with
  Claude Code and 64.6 on DeepSWE v1.1 with mini-SWE-agent. Useful coverage,
  but not independent results under the Vals setup. Do not infer whether a
  free preview is still available from an archived catalog.
- Reports of [MiMo tool-call repetition][MiMo] and [GLM-5.3 Flash
  stream cutoffs on Go][GLM issue] are reliability warnings, not measured
  failure rates. Treat positive and negative forum anecdotes as signals to
  keep tool loops bounded, not as evidence of a model's quota or provider SLA.

[Go's paid models share allowance][Go] across 5-hour, weekly and monthly
windows. Free models may remain usable after a paid limit, subject to their
own limits and availability. Extra Usage is a separate, opt-in credit spend.
Neither the benchmark table nor the gate establishes a hard quota cap, and
the gate does not automatically switch to free on rate limits.

[Vals TB 4.0]: https://www.vals.ai/benchmarks/terminal-bench-4
[TB 4.1]: https://www.tbench.ai/leaderboard
[Vibe]: https://www.vals.ai/benchmarks/vibe-code-v1-1-1
[SWE]: https://www.vals.ai/benchmarks/swebench
[Migration]: https://www.vals.ai/benchmarks/code-migration
[AA]: https://artificialanalysis.ai/leaderboards/models
[LiveBench]: https://livebench.ai/
[Go]: https://opencode.ai/docs/go
[LongCat]: https://huggingface.co/meituan-longcat/LongCat-2.5
[MiMo]: https://mimo.xiaomi.com/blog/mimo-v2-6-tool-call-repetition
[GLM issue]: https://github.com/anomalyco/opencode/issues/50146
