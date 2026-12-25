"""Tests for the cost-aware decision engine and cascade break-even math."""
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from autorouter.decide import (  # noqa: E402
    Decision, ModelOption, OutcomeStats, PlanState,
    break_even_probability, cascade_expected_cost, choose, price_row_cost,
    switch_penalty,
)

CHEAP = ModelOption("go/mimo-v2.6-flash", "T1", 0.00085, capability=0.35,
                    input_cost=0.14, cache_write_cost=0.175)
WORK = ModelOption("go/deepseek-v4.1-flash", "T2", 0.00096, capability=0.45,
                   input_cost=0.15, cache_write_cost=0.1875)
STRONG = ModelOption("go/kimi-k3.1-pro", "T4", 0.0131, capability=0.91,
                     input_cost=2.0, cache_write_cost=2.5)
FREE = ModelOption("go/beam-free", "T0", 0.0, capability=0.06, free=True)
OPTIONS = [CHEAP, WORK, STRONG, FREE]


class BreakEven(unittest.TestCase):
    def test_formula_matches_algebra(self):
        # p > (C_c + V) / (C_s * (1-rho))
        self.assertAlmostEqual(break_even_probability(0.001, 0.02), 0.05)
        self.assertAlmostEqual(break_even_probability(0.001, 0.02, verify_cost=0.0005), 0.075)
        self.assertAlmostEqual(break_even_probability(0.001, 0.02, reuse_credit=0.5), 0.10)

    def test_cheap_first_beats_strong_first_above_threshold(self):
        c = cascade_expected_cost(0.9, 0.001, 0.02)
        self.assertLess(c, 0.02)
        bad = cascade_expected_cost(0.02, 0.001, 0.02)
        self.assertGreater(bad, 0.02)

    def test_reuse_credit_lowers_escalation_cost(self):
        a = cascade_expected_cost(0.8, 0.001, 0.02, reuse_credit=0.0)
        b = cascade_expected_cost(0.8, 0.001, 0.02, reuse_credit=0.5)
        self.assertLess(b, a)
        self.assertAlmostEqual(b - a, -0.002)


class OutcomeStatsTest(unittest.TestCase):
    def test_no_data_is_distinct_from_failure(self):
        self.assertIsNone(OutcomeStats(0, 0).lower_bound())

    def test_lower_bound_never_exceeds_point_estimate_and_rises_with_successes(self):
        s1 = OutcomeStats(successes=1, trials=10).lower_bound()
        s2 = OutcomeStats(successes=8, trials=10).lower_bound()
        self.assertLess(s1, s2)
        self.assertLessEqual(s2, 0.8)

    def test_more_trials_tighten_the_bound(self):
        self.assertLess(OutcomeStats(8, 10).lower_bound(), OutcomeStats(80, 100).lower_bound())

    def test_invalid_counts_rejected(self):
        with self.assertRaises(ValueError):
            OutcomeStats(5, 3)


class DecisionTest(unittest.TestCase):
    def test_high_risk_never_goes_cheap_first(self):
        d = choose({"class": "complex", "risk": ["security"], "delegate": False}, OPTIONS)
        self.assertEqual(d.action, "escalate")
        self.assertEqual(d.to_model, STRONG.ref)
        self.assertEqual(d.evidence, "risk-override")

    def test_data_loss_override_on_strong_current_stays(self):
        d = choose({"risk": ["data_loss"]}, OPTIONS, current_model=STRONG.ref)
        self.assertEqual(d.action, "stay")
        self.assertEqual(d.to_model, STRONG.ref)

    def test_window_exhaustion_prefers_free(self):
        plan = PlanState(window_used_pct=95)
        d = choose({"class": "standard", "risk": []}, OPTIONS, plan=plan)
        self.assertEqual(d.action, "free_fallback")
        self.assertEqual(d.to_model, FREE.ref)

    def test_measured_failure_of_cheap_tier_escalates(self):
        stats = {CHEAP.ref: OutcomeStats(1, 20), WORK.ref: OutcomeStats(19, 20)}
        d = choose({"class": "standard", "risk": [], "tier_hint": "T1"}, OPTIONS,
                   stats=stats, target_success=0.85)
        self.assertNotEqual(d.to_model, CHEAP.ref)
        self.assertEqual(d.evidence, "measured")

    def test_good_cheap_tier_wins_by_expected_cost(self):
        stats = {CHEAP.ref: OutcomeStats(19, 20)}
        d = choose({"class": "standard", "risk": [], "tier_hint": "T1"}, OPTIONS,
                   stats=stats, target_success=0.80)
        self.assertEqual(d.to_model, CHEAP.ref)

    def test_shadow_price_raises_effective_cost(self):
        p = PlanState(window_used_pct=85)
        self.assertGreater(p.effective_multiplier(), 1.0)
        gate = {"class": "standard", "risk": [], "tier_hint": "T1"}
        d0 = choose(gate, [CHEAP, STRONG], plan=PlanState())
        d1 = choose(gate, [CHEAP, STRONG], plan=p)
        self.assertGreater(d1.expected_cost, d0.expected_cost)

    def test_switch_penalty_can_favor_delegation_over_mid_session_switch(self):
        # A large cached prefix makes switching expensive; delegation keeps root cache.
        gate = {"class": "complex", "risk": [], "tier_hint": "T3+", "delegate": True}
        stats = {CHEAP.ref: OutcomeStats(19, 20)}
        d = choose(gate, [CHEAP, STRONG], current_model=STRONG.ref, stats=stats,
                   prefix_tokens=800_000, card_tokens=1500, target_success=0.80)
        self.assertEqual(d.action, "delegate")
        self.assertEqual(d.to_model, CHEAP.ref)
        self.assertEqual(d.switch_penalty, 0.0)

    def test_no_delegation_forces_explicit_switch(self):
        gate = {"class": "complex", "risk": [], "tier_hint": "T3+", "delegate": True}
        stats = {CHEAP.ref: OutcomeStats(19, 20)}
        d = choose(gate, [CHEAP, STRONG], current_model=STRONG.ref, stats=stats,
                   prefix_tokens=800_000, card_tokens=1500, target_success=0.80,
                   allow_delegation=False)
        self.assertEqual(d.action, "switch")

    def test_unknown_outcomes_label_evidence_as_prior(self):
        d = choose({"class": "standard", "risk": []}, [CHEAP, WORK, STRONG])
        self.assertEqual(d.evidence, "prior")

    def test_switch_penalty_uses_cache_write_rate(self):
        pen = switch_penalty(STRONG, prefix_tokens=100_000, card_tokens=1000)
        self.assertAlmostEqual(pen, (101_000 * 2.5) / 1_000_000)

    def test_price_row_cost_uses_explicit_token_mix(self):
        row = {"input_cost": "0.15", "output_cost": "0.60", "cache_read_cost": "0.003"}
        c = price_row_cost(row, fresh_input=800, cache_read=50_000, output=150)
        self.assertAlmostEqual(c, 0.00036)

    def test_cli(self):
        gate = json.dumps({"class": "complex", "risk": ["security"], "delegate": True})
        opts = json.dumps([{"ref": o.ref, "tier": o.tier, "cost": o.cost,
                            "capability": o.capability} for o in OPTIONS])
        out = subprocess.check_output(
            [sys.executable, "-m", "autorouter.decide", "--gate-json", gate, "--options", opts],
            cwd=ROOT, text=True)
        d = json.loads(out)
        self.assertEqual(d["action"], "escalate")
        self.assertEqual(d["to_model"], STRONG.ref)


    def test_fallback_is_the_cheapest_cascade_with_a_finite_cost(self):
        # Neither model clears the target or its break-even point.
        stats = {CHEAP.ref: OutcomeStats(0, 50), STRONG.ref: OutcomeStats(25, 50)}
        d = choose({"risk": [], "tier_hint": "T2"}, [CHEAP, STRONG], stats=stats, card_tokens=0)
        self.assertIn("minimum-cost cascade fallback", d.reason)
        self.assertTrue(math.isfinite(d.expected_cost))
        costs = {o.ref: cascade_expected_cost(stats[o.ref].lower_bound(), o.cost, STRONG.cost)
                 for o in (CHEAP, STRONG)}
        self.assertEqual(d.to_model, min(costs, key=costs.get))

    def test_cli_never_treats_an_unknown_cost_as_free(self):
        rows = {"models": [
            {"key": "go/unpriced", "tier": "T4", "capability": 0.9, "est_cost_per_request": None},
            {"key": "go/priced", "tier": "T4", "capability": 0.9, "est_cost_per_request": 0.01}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scored.json"
            path.write_text(json.dumps(rows))
            p = subprocess.run([sys.executable, "-m", "autorouter.decide", "--gate-json", "{}",
                                "--options", str(path)], cwd=ROOT, text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(p.stdout)["to_model"], "go/priced")
        self.assertNotIn("Infinity", p.stdout)
        self.assertIn("go/unpriced", p.stderr)


if __name__ == "__main__":
    unittest.main()
