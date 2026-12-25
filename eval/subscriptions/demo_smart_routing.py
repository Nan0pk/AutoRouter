#!/usr/bin/env python3
"""End-to-end offline demo of the improved decision engine and Continuation Card.

Uses the real quoted prices/allowances in eval/subscriptions/ and the repo's
gate, and prints transparent decisions for both ~$10/month subscriptions.
No inference is run; outcome stats are hypothetical to exercise the math.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from autorouter.decide import (ModelOption, OutcomeStats, PlanState, choose,  # noqa: E402
                               price_row_cost)
from autorouter.handoff import ContinuationCard, compress, handoff_gain  # noqa: E402
from scripts.classify import classify  # noqa: E402

GOAT_QUOTA = ROOT / "eval/subscriptions/quota.command-code-goat.csv"
GO_QUOTA = ROOT / "data/quota.example.csv"


def options(path, provider, ladder):
    import csv
    rows = {}
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["provider"] == provider:
                rows[r["model"]] = r
    out = []
    for tier, model in ladder.items():
        if model not in rows:
            continue
        r = rows[model]
        out.append(ModelOption(
            ref=f"{provider}/{model}", tier=tier,
            cost=price_row_cost(r), capability=0.0,
            input_cost=float(r["input_cost"]),
            cache_write_cost=float(r["cache_write_cost"] or r["input_cost"]),
            free=float(r["monthly_limit_usd"]) == 0.0,
        ))
    return out


def main():
    goat = options(GOAT_QUOTA, "command-code", {
        "T0": "beam-1.0-contributor", "T1": "deepseek-v4.1-flash-1214",
        "T2": "claude-haiku-5-5", "T3": "minimax-m4", "T4": "kimi-k3.1-pro",
    })
    go = options(GO_QUOTA, "opencode-go", {
        "T0": "beam-free", "T1": "mimo-v2.6-flash",
        "T2": "deepseek-v4.1-flash", "T4": "kimi-k3.1-pro",
    })
    # Capability priors from the curated ladders (0 when not measured).
    caps = {
        "command-code/deepseek-v4.1-flash-1214": 0.455,
        "command-code/claude-haiku-5-5": 0.519,
        "command-code/minimax-m4": 0.642,
        "command-code/kimi-k3.1-pro": 0.909,
        "opencode-go/mimo-v2.6-flash": 0.346,
        "opencode-go/deepseek-v4.1-flash": 0.455,
        "opencode-go/kimi-k3.1-pro": 0.909,
    }
    for opt in goat + go:
        object.__setattr__(opt, "capability", caps.get(opt.ref, 0.05))

    prompts = [
        "rename foo to bar",
        "fix this failing unit test",
        "why does this deadlock under load?",
        "fix SQL injection in the login query",
    ]
    # Hypothetical measured outcomes for the T1 model on both plans.
    stats = {
        "command-code/deepseek-v4.1-flash-1214": OutcomeStats(18, 20),
        "opencode-go/mimo-v2.6-flash": OutcomeStats(12, 20),
    }
    out = [
        "# Smart-routing demo (offline, modelled prices, hypothetical outcomes)",
        "",
        "Token mix A: 800 fresh + 50,000 cache-read + 150 output. "
        "Window state: 35% used (normal) unless noted. The demo starts every "
        "session on T4 to exercise mid-task downgrade/delegation decisions.",
        "",
        "## Decisions",
        "",
        "| Prompt | Gate | Plan | Action | Model | Expected cost | Reason |",
        "|---|---|---|---|---|---:|---|",
    ]
    for plan_name, opts, current in (
        ("OpenCode Go", go, "opencode-go/kimi-k3.1-pro"),
        ("Command Code GOAT", goat, "command-code/kimi-k3.1-pro"),
    ):
        for prompt in prompts:
            g = classify(prompt)
            d = choose(g, opts, current_model=current, stats=stats,
                       plan=PlanState(window_used_pct=35), prefix_tokens=50_000,
                       card_tokens=600, reuse_credit=0.25, target_success=0.80)
            out.append(f"| {prompt} | {g['class']} ({g['tier_hint']}) | {plan_name} | "
                       f"{d.action} | `{d.to_model}` | ${d.expected_cost:.6f} | {d.reason} |")
        # Window pressure case
        pressure_prompt = "add pagination to the users endpoint"
        g = classify(pressure_prompt)
        d = choose(g, opts, current_model=current, stats=stats,
                   plan=PlanState(window_used_pct=95), prefix_tokens=50_000,
                   card_tokens=600, target_success=0.80)
        out.append(f"| {pressure_prompt} (window 95%) | standard | {plan_name} | "
                   f"{d.action} | `{d.to_model}` | ${d.expected_cost:.6f} | {d.reason} |")

    cheap = next(o for o in goat if o.tier == "T1")
    strong = next(o for o in goat if o.tier == "T4")
    g1 = handoff_gain(cheap, strong, 0.9, prefix_tokens=50_000, card_tokens=600)
    g2 = handoff_gain(cheap, strong, 0.9, prefix_tokens=800_000, card_tokens=1200)
    out += [
        "",
        "## Mid-task handoff economics (GOAT T4 -> T1 with a Continuation Card)",
        "",
        f"- Warm/small prefix (50K): {g1['recommendation']} "
        f"(switch ${g1['switch_expected_cost']:.6f}, delegate ${g1['delegate_expected_cost']:.6f}, "
        f"stay ${g1['stay_expected_cost']:.6f}, switch penalty ${g1['switch_penalty']:.6f})",
        f"- Large prefix (800K): {g2['recommendation']} "
        f"(switch ${g2['switch_expected_cost']:.6f}, delegate ${g2['delegate_expected_cost']:.6f}, "
        f"stay ${g2['stay_expected_cost']:.6f}, switch penalty ${g2['switch_penalty']:.6f})",
        "",
        "## Sample Continuation Card",
        "",
        "```text",
    ]
    card = compress(ContinuationCard(
        task_id="fix-zero-total",
        goal="Fix the zero-total aggregation bug in aggregate.py and finish summarize()",
        acceptance=["total_by_key([{'k':'a','v':2},{'k':'a','v':-2}]) == {}"],
        constraints=["Edit only aggregate.py and summary.py", "Do not change public API"],
        workspace={"aggregate.py": "a" * 64, "summary.py": "b" * 64},
        checkpoint="checkpoint-1",
        check_command="python3 -m unittest behavior/pilot-blocker.py",
        check_exit=1,
        check_output="AssertionError: total_by_key returned {'a': 0}, expected {}",
        failed_hypotheses=["sorted(items) before aggregating"],
        next_action="Replace the running total with a dict that deletes keys at zero",
        budget_tokens=900,
    ))
    out += [card.render(strong.ref).rstrip(), "```", ""]
    text = "\n".join(out)
    dest = ROOT / "eval/subscriptions/out/smart_routing_demo.md"
    dest.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
