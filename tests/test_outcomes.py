"""Tests for the privacy-preserving outcome ledger and counterfactual replay."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from autorouter import outcomes, value  # noqa: E402


class OutcomeLedgerTest(unittest.TestCase):
    def test_clean_whitelists_and_hashes_identifiers(self):
        row = outcomes.clean({
            "session": "raw-session-id", "decision_id": "dec-1", "model": "go/mimo",
            "prompt": "SECRET PROMPT", "check_output": "SECRET ERROR",
            "api_key": "sk-secret", "check_exit": 1, "outcome": "failed",
            "cost": 0.001, "retries": 2,
        })
        text = json.dumps(row)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("sk-secret", text)
        self.assertEqual(row["session"], value.key("raw-session-id"))
        self.assertEqual(row["decision_id"], value.key("dec-1"))
        self.assertEqual(row["check_exit"], 1)
        self.assertEqual(row["outcome"], "failed")

    def test_append_is_opt_in_and_writes_0600(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "state"
            path = home / "outcomes.jsonl"
            orig = value.home
            value.home = lambda: home
            try:
                self.assertFalse(outcomes.append({"model": "go/mimo", "outcome": "passed"}, path))
                self.assertFalse(path.exists())
                value.enable()
                self.assertTrue(outcomes.append({"session": "s1", "model": "go/mimo", "outcome": "passed"}, path))
                rows = outcomes.read(path)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["outcome"], "passed")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            finally:
                value.home = orig

    def test_an_interrupted_write_does_not_break_the_ledger(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "outcomes.jsonl"
            path.write_text('{"model":"a","outcome":"passed"}\n\n{"model":"a","outc')
            self.assertEqual(outcomes.read(path), [{"model": "a", "outcome": "passed"}])

    def test_summarize_produces_wilson_bounds_and_slos(self):
        rows = [
            {"model": "go/mimo", "outcome": "passed", "escalated": 0, "retries": 0},
            {"model": "go/mimo", "outcome": "failed", "escalated": 1, "retries": 1},
            {"model": "go/kimi", "outcome": "passed", "escalated": 0, "retries": 0},
        ]
        s = outcomes.summarize(rows)
        self.assertEqual(s["n"], 3)
        self.assertAlmostEqual(s["success_rate"], 2 / 3, places=3)
        self.assertAlmostEqual(s["escalation_rate"], 1 / 3, places=3)
        self.assertEqual(s["stats"]["go/mimo"].trials, 2)
        self.assertLess(s["stats"]["go/mimo"].lower_bound(), 0.5)

    def test_counterfactual_is_labelled_non_causal_and_prices_all_arms(self):
        rows = [{"model": "go/mimo", "retries": 0}, {"model": "go/kimi", "retries": 1}]
        costs = {"go/mimo": 0.001, "go/deepseek": 0.002, "go/kimi": 0.013}
        c = outcomes.counterfactual(rows, costs, "go/deepseek", "go/kimi")
        self.assertIn("non-causal", c["status"])
        self.assertEqual(c["n_priced"], 2)
        self.assertAlmostEqual(c["actual_mean_cost"], (0.001 + 0.026) / 2)
        self.assertAlmostEqual(c["fixed_workhorse_mean_cost"], 0.003)
        self.assertEqual(len(c["actual_ci95"]), 2)


if __name__ == "__main__":
    unittest.main()
