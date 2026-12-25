#!/usr/bin/env python3
"""Cost-aware, evidence-based routing decision engine (offline reference implementation).

This is the "smart" layer AutoRouter's current deterministic tier map lacks. It combines:
  1. a calibrated front-door gate (`scripts/classify.py`, risk overrides),
  2. empirical success lower bounds from an outcome ledger (Wilson bound),
  3. cascade break-even math (cheap-first vs strong-first per expected cost),
  4. explicit token-mix + cache pricing, including a cold-cache SWITCH PENALTY,
  5. rolling-window quota pressure (shadow price + free fallback), and
  6. delegation vs mid-session model switch as competing actions.

The cascade break-even identity (FrugalGPT / RouteLLM family):

    cheap-first cost = C_cheap + C_verify + (1 - p_cheap) * C_strong * (1 - rho)
    cheap-first wins iff  p_cheap > (C_cheap + C_verify) / (C_strong * (1 - rho))

where rho is the fraction of the cheap attempt's work preserved by checkpointed
handoff to the stronger model. Without a checkpoint, rho = 0 and every escalation
pays for the cheap attempt twice. With a Continuation Card (see autorouter/handoff.py),
rho > 0 is exactly what makes cascades affordable on coding tasks.

STATUS: offline reference implementation and planner. It does not by itself change
any harness's live model selection or enforce a quota -- see docs/enforcement.md.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence

# One-sided ~80% normal quantile, used for a conservative Wilson lower bound.
WILSON_Z = 1.2815515655446004
HIGH_RISK = frozenset({"security", "data_loss"})
TIER_ORDER = {f"T{i}": i for i in range(6)}


@dataclass(frozen=True)
class ModelOption:
    """One routable model on one specific subscription plan."""

    ref: str
    tier: str
    cost: float                     # expected credits/$ per request under the token mix
    capability: float = 0.0         # 0..1 evidence-backed capability score
    input_cost: float = 0.0         # $/1M input tokens
    cache_write_cost: float = 0.0   # $/1M cache-write tokens
    free: bool = False
    max_requests_per_month: Optional[int] = None

    def __post_init__(self):
        if self.cost < 0 or not 0.0 <= self.capability <= 1.0:
            raise ValueError("cost must be >= 0 and capability in [0, 1]")


@dataclass(frozen=True)
class PlanState:
    """Live subscription meter readings; unknown gauges stay 0 (not assumed full)."""

    window_used_pct: float = 0.0
    weekly_used_pct: float = 0.0
    monthly_used_pct: float = 0.0
    shadow_price: float = 0.0          # extra multiplier applied as the window fills
    window_threshold_pct: float = 70.0
    free_preferred_above_pct: float = 90.0

    def __post_init__(self):
        for name in ("window_used_pct", "weekly_used_pct", "monthly_used_pct"):
            val = getattr(self, name)
            if not 0.0 <= val <= 100.0:
                raise ValueError(f"{name} must be in [0, 100]")

    def effective_multiplier(self) -> float:
        """Shadow price rises linearly once the rolling window crosses its threshold."""
        span = max(1.0, 100.0 - self.window_threshold_pct)
        pressure = max(0.0, (self.window_used_pct - self.window_threshold_pct) / span)
        return 1.0 + self.shadow_price + pressure

    @property
    def prefer_free(self) -> bool:
        return self.window_used_pct >= self.free_preferred_above_pct


@dataclass(frozen=True)
class OutcomeStats:
    """Success/failure counts for one (tier/model, task class) bucket."""

    successes: int = 0
    trials: int = 0
    prior_alpha: float = 1.0
    prior_beta: float = 1.0

    def __post_init__(self):
        if self.trials < 0 or self.successes < 0 or self.successes > self.trials:
            raise ValueError("require 0 <= successes <= trials")

    def lower_bound(self, z: float = WILSON_Z) -> Optional[float]:
        """Conservative Wilson lower bound with a Beta(prior_alpha, prior_beta) prior.

        Returns None when there is no data at all, so callers can distinguish
        'measured unreliable' from 'not yet observed'.
        """
        if self.trials == 0:
            return None
        s = self.successes + self.prior_alpha
        n = self.trials + self.prior_alpha + self.prior_beta
        p = s / n
        denom = 1.0 + z * z / n
        center = p + z * z / (2.0 * n)
        margin = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * n)) / n)
        return max(0.0, (center - margin) / denom)


@dataclass(frozen=True)
class Decision:
    action: str                       # stay | downgrade | escalate | switch | delegate | free_fallback
    from_model: Optional[str]
    to_model: str
    tier: str
    reason: str
    expected_cost: float
    break_even_p: float
    switch_penalty: float
    success_estimate: float
    evidence: str                     # measured | prior | risk-override | window-fallback
    alternatives: List[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


def break_even_probability(cheap_cost: float, strong_cost: float,
                           verify_cost: float = 0.0, reuse_credit: float = 0.0) -> float:
    """Minimum cheap-tier success probability for cheap-first to beat strong-first."""
    if not 0.0 <= reuse_credit <= 1.0:
        raise ValueError("reuse_credit must be in [0, 1]")
    net_strong = strong_cost * (1.0 - reuse_credit)
    if net_strong <= 0.0:
        return 1.0
    return min(1.0, max(0.0, (cheap_cost + verify_cost) / net_strong))


def cascade_expected_cost(p_cheap: float, cheap_cost: float, strong_cost: float,
                          verify_cost: float = 0.0, reuse_credit: float = 0.0) -> float:
    """Expected credits for trying cheap first, then escalating on failure."""
    return cheap_cost + verify_cost + max(0.0, 1.0 - p_cheap) * strong_cost * (1.0 - reuse_credit)


def switch_penalty(target: ModelOption, prefix_tokens: int = 0,
                   card_tokens: int = 0, verify_cost: float = 0.0) -> float:
    """Cold-cache cost of moving an active conversation to `target`.

    A receiving model has no KV cache for the old prefix; the Continuation Card
    becomes its new stable prefix, so its cold prefill is billed at cache-write
    (or plain input) rates. This is the number that mid-task switching must beat.
    """
    write_rate = target.cache_write_cost if target.cache_write_cost > 0 else target.input_cost
    return ((prefix_tokens + card_tokens) * write_rate / 1_000_000.0) + verify_cost


def price_row_cost(row: Dict[str, str], fresh_input: int = 800,
                   cache_read: int = 50_000, cache_write: int = 0,
                   output: int = 150) -> float:
    """Explicit token-mix cost from a quota CSV row (no blended input/output)."""

    def num(key):
        s = (row.get(key) or "").strip()
        if not s or s.lower() in ("n/a", "na", "-", "none"):
            return None
        return float(s)

    ic, oc = num("input_cost"), num("output_cost")
    if ic is None or oc is None:
        raise ValueError("input_cost and output_cost are required")
    cr = num("cache_read_cost")
    cw = num("cache_write_cost")
    cr = ic if cr is None else cr
    cw = ic if cw is None else cw
    return (fresh_input * ic + cache_write * cw + cache_read * cr + output * oc) / 1_000_000.0


def _success_probability(opt: ModelOption, stats: Dict[str, OutcomeStats],
                         gate_hint: Optional[str]) -> tuple[float, str]:
    """Measured Wilson lower bound when available; conservative capability prior otherwise."""
    s = stats.get(opt.ref)
    if s is not None and s.trials > 0:
        lb = s.lower_bound()
        return (0.0 if lb is None else lb), "measured"
    tier = TIER_ORDER.get(opt.tier, 2)
    hint = TIER_ORDER.get(gate_hint, 2) if gate_hint else tier
    # Higher tiers get a higher prior; never claim measured certainty.
    prior = min(0.90, max(0.15, 0.25 + 0.12 * min(tier, hint)))
    return prior * min(1.0, 0.5 + opt.capability), "prior"


def choose(gate: Dict, options: Sequence[ModelOption],
           current_model: Optional[str] = None,
           stats: Optional[Dict[str, OutcomeStats]] = None,
           plan: Optional[PlanState] = None,
           target_success: float = 0.85,
           prefix_tokens: int = 0, card_tokens: int = 600,
           verify_cost: float = 0.0, reuse_credit: float = 0.0,
           allow_delegation: bool = True, allow_free: bool = False) -> Decision:
    """Pick the cheapest defensible action for one gated prompt.

    Order of precedence:
      1. high-stakes risk override -> strongest tier, no cheap-first gamble;
      2. rolling-window exhaustion with a free route -> free fallback;
      3. expected-cost cascade over tiers (including switch/delegate penalty).
    """
    if not options:
        raise ValueError("at least one ModelOption is required")
    stats = stats or {}
    plan = plan or PlanState()
    opts = sorted(options, key=lambda o: (o.cost, -o.capability))
    strong = max(opts, key=lambda o: (TIER_ORDER.get(o.tier, 0), o.capability, -o.cost))
    risk = set(gate.get("risk") or [])
    hint = gate.get("tier_hint")
    mult = plan.effective_multiplier()

    def eff(opt: ModelOption) -> float:
        return 0.0 if opt.free else opt.cost * mult

    def pay(opt: ModelOption) -> float:
        pen = 0.0 if opt.ref == current_model else switch_penalty(opt, prefix_tokens, card_tokens, verify_cost)
        return eff(opt) + pen, pen

    # 1. Hard safety floor: never gamble cheap-first on security / data loss.
    if HIGH_RISK & risk:
        cost, pen = pay(strong)
        if current_model == strong.ref:
            return Decision("stay", current_model, strong.ref, strong.tier,
                            "high-risk prompt already on strongest tier", cost, 1.0, pen,
                            1.0, "risk-override")
        action = "delegate" if (allow_delegation and gate.get("delegate")
                                and pen > 0 and current_model) else "escalate"
        return Decision(action, current_model, strong.ref, strong.tier,
                        f"risk override {sorted(HIGH_RISK & risk)}: start at strongest tier",
                        cost, 1.0, pen, 1.0, "risk-override")

    # 2. Rolling-window pressure: use a free route instead of burning scarce credits.
    free = [o for o in opts if o.free]
    if plan.prefer_free and free:
        best_free = min(free, key=lambda o: (o.cost, -o.capability))
        cost, pen = pay(best_free)
        action = "stay" if current_model == best_free.ref else "free_fallback"
        return Decision(action, current_model, best_free.ref, best_free.tier,
                        f"rolling window at {plan.window_used_pct:.0f}%: prefer free route",
                        cost, 1.0, pen, 1.0, "window-fallback")

    # 3. Expected-cost cascade over tiers, cheapest first.
    #    Training-opt-in / free preview routes are excluded from routine routing
    #    by default (privacy + reliability); step 2 uses them only under window
    #    pressure, or when the caller explicitly opts in with allow_free=True.
    pool = opts if allow_free else [o for o in opts if not o.free] or opts
    best: Optional[Decision] = None
    best_key = (True, math.inf)       # admissible first, then cheapest
    for opt in pool:
        p, evidence = _success_probability(opt, stats, hint)
        be = break_even_probability(eff(opt), eff(strong), verify_cost, reuse_credit)
        ev = cascade_expected_cost(p, eff(opt), eff(strong), verify_cost, reuse_credit)
        total, pen = pay(opt)
        # A tier is admissible if it is empirically good enough OR cheap-first
        # is break-even even against the strongest tier.
        admissible = p >= target_success or p >= be
        score = ev + pen
        rank = (not admissible, score)
        if best is None or rank < best_key:
            best_key = rank
            if not admissible:
                reason = "no tier clears target; minimum-cost cascade fallback"
            elif p >= be and p < target_success:
                reason = "cheap-first break-even"
            else:
                reason = "cheapest tier above success target"
            if opt.ref != current_model and pen > 0:
                reason += "; includes cold-cache handoff cost"
            best = Decision(
                action="stay" if opt.ref == current_model else "switch",
                from_model=current_model, to_model=opt.ref, tier=opt.tier,
                reason=reason, expected_cost=score, break_even_p=be,
                switch_penalty=pen, success_estimate=p, evidence=evidence,
                alternatives=[o.ref for o in opts if o.ref != opt.ref],
            )
    assert best is not None

    # 4. Delegation vs mid-session switch: keep the root cache warm when the
    #    switch penalty exceeds the direct saving and the gate permits delegation.
    if (best.action == "switch" and current_model and allow_delegation
            and gate.get("delegate") and best.switch_penalty > 0):
        current = next((o for o in opts if o.ref == current_model), None)
        if current is not None:
            delegate_cost = best.expected_cost - best.switch_penalty + verify_cost
            if delegate_cost < best.expected_cost:
                return Decision("delegate", current_model, best.to_model, best.tier,
                                "delegation preserves the root model's prompt cache "
                                f"(switch penalty {best.switch_penalty:.6f} > delegation overhead)",
                                delegate_cost, best.break_even_p, 0.0,
                                best.success_estimate, best.evidence,
                                best.alternatives)
    return best


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Cost-aware AutoRouter decision planner.")
    ap.add_argument("--gate-json", required=True, help="classify.py --json output (or JSON string)")
    ap.add_argument("--options", required=True, help="JSON list of ModelOption objects, or a scored.json file")
    ap.add_argument("--stats", help="JSON object: ref -> {successes, trials}")
    ap.add_argument("--plan-json", help="JSON PlanState object")
    ap.add_argument("--current", help="current provider/model ref")
    ap.add_argument("--target-success", type=float, default=0.85)
    ap.add_argument("--prefix-tokens", type=int, default=0)
    ap.add_argument("--card-tokens", type=int, default=600)
    ap.add_argument("--verify-cost", type=float, default=0.0)
    ap.add_argument("--reuse-credit", type=float, default=0.0)
    ap.add_argument("--no-delegation", action="store_true")
    args = ap.parse_args(argv)

    gate_text = args.gate_json
    if not gate_text.lstrip().startswith("{"):
        gate_text = open(gate_text, encoding="utf-8").read()
    gate = json.loads(gate_text)

    opt_text = open(args.options, encoding="utf-8").read() if not args.options.lstrip().startswith("[") else args.options
    raw = json.loads(opt_text)
    if isinstance(raw, dict) and "models" in raw:
        options = [
            ModelOption(
                ref=r["key"], tier=r["tier"],
                cost=r["est_cost_per_request"],
                capability=r.get("capability") or 0.0,
                input_cost=r.get("input_cost") or 0.0,
                cache_write_cost=r.get("cache_write_cost") or r.get("input_cost") or 0.0,
            )
            # An unknown cost is not a free model: leave it out of cost planning.
            for r in raw["models"] if r.get("tier") and r.get("est_cost_per_request") is not None
        ]
        unpriced = [r["key"] for r in raw["models"]
                    if r.get("tier") and r.get("est_cost_per_request") is None]
        if unpriced:
            print("skipped, cost unknown: " + ", ".join(unpriced), file=sys.stderr)
    else:
        options = [ModelOption(**r) for r in raw]

    stats = {}
    if args.stats:
        for ref, s in json.loads(open(args.stats, encoding="utf-8").read()).items():
            stats[ref] = OutcomeStats(**s)
    plan = PlanState(**json.loads(open(args.plan_json, encoding="utf-8").read())) if args.plan_json else PlanState()

    d = choose(gate, options, args.current, stats, plan, args.target_success,
               args.prefix_tokens, args.card_tokens, args.verify_cost, args.reuse_credit,
               allow_delegation=not args.no_delegation)
    print(d.to_json())
    return 0


if __name__ == "__main__":
    sys.exit(main())
