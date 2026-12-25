"""Tests for the cache-safe Continuation Card handoff protocol."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from autorouter.decide import ModelOption  # noqa: E402
from autorouter.handoff import (  # noqa: E402
    ContinuationCard, compress, handoff_gain, workspace_manifest,
)


def card(**kw):
    base = dict(task_id="fix-bug", goal="Fix the zero-total aggregation bug",
                acceptance=["total_by_key([{'k':'a','v':2},{'k':'a','v':-2}]) == {}"])
    base.update(kw)
    return ContinuationCard(**base)


class CardTest(unittest.TestCase):
    def test_stable_prefix_precedes_dynamic_tail(self):
        text = card(check_command="python3 -m unittest", check_exit=1,
                    check_output="AssertionError: got {'a': 0}").render("go/kimi-k3.1-pro")
        self.assertLess(text.index("=== STABLE_PREFIX"), text.index("=== DYNAMIC_TAIL"))
        self.assertIn("recipient: go/kimi-k3.1-pro", text)
        self.assertIn("AssertionError: got {'a': 0}", text)

    def test_digest_is_deterministic_and_changes_with_state(self):
        a = card(check_exit=1)
        b = card(check_exit=1)
        c = card(check_exit=0)
        self.assertEqual(a.digest, b.digest)
        self.assertNotEqual(a.digest, c.digest)

    def test_compression_preserves_constraints_and_exact_error_tail(self):
        err = "X" * 9000 + "\nValueError: exact failing value is -2\n"
        c = card(constraints=["Never modify production schema"],
                 check_output=err, failed_hypotheses=["tried sorting", "tried filtering"])
        out = compress(c, budget_tokens=400)
        self.assertIn("Never modify production schema", out.render())
        self.assertIn("ValueError: exact failing value is -2", out.render())
        self.assertIn("elided", out.render())
        self.assertLessEqual(out.token_estimate, 400)

    def test_compression_drops_oldest_failed_hypotheses_first(self):
        c = card(failed_hypotheses=[f"failed attempt {i} " + "x" * 200 for i in range(12)])
        out = compress(c, budget_tokens=350)
        self.assertLess(len(out.failed_hypotheses), 12)
        self.assertIn("failed attempt 11", out.failed_hypotheses[-1])

    def test_manifest_hashes_files_without_embedding_contents(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "secret.py"
            p.write_text("API_KEY = 'do-not-put-this-in-the-card'\n")
            m = workspace_manifest(Path(d))
            self.assertEqual(list(m), ["secret.py"])
            self.assertEqual(m["secret.py"], hashlib.sha256(p.read_bytes()).hexdigest())
            c = compress(card(workspace=m), budget_tokens=300)
            self.assertNotIn("do-not-put-this-in-the-card", c.render())

    def test_rejects_symlinks_in_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.txt").write_text("ok")
            (Path(d) / "link").symlink_to(Path(d) / "a.txt")
            with self.assertRaises(ValueError):
                workspace_manifest(Path(d))

    def test_handoff_gain_prefers_delegation_when_switch_penalty_is_high(self):
        cheap = ModelOption("go/mimo-v2.6-flash", "T1", 0.00085, input_cost=0.14, cache_write_cost=0.175)
        strong = ModelOption("go/kimi-k3.1-pro", "T4", 0.0131, input_cost=2.0, cache_write_cost=2.5)
        g = handoff_gain(cheap, strong, p_target=0.9, prefix_tokens=800_000, card_tokens=1000)
        self.assertEqual(g["recommendation"], "delegate")
        self.assertGreater(g["switch_penalty"], 0)
        self.assertLess(g["delegate_expected_cost"], g["switch_expected_cost"])
        self.assertLess(g["delegate_expected_cost"], g["stay_expected_cost"])

    def test_handoff_gain_switches_when_delegation_unavailable_and_penalty_small(self):
        cheap = ModelOption("go/mimo-v2.6-flash", "T1", 0.00085, input_cost=0.14, cache_write_cost=0.175)
        strong = ModelOption("go/kimi-k3.1-pro", "T4", 0.0131, input_cost=2.0, cache_write_cost=2.5)
        g = handoff_gain(cheap, strong, p_target=0.9, prefix_tokens=1000,
                         card_tokens=500, allow_delegation=False)
        self.assertEqual(g["recommendation"], "switch")
        self.assertGreater(g["expected_gain"], 0)

    def test_handoff_gain_stays_when_penalty_exceeds_saving(self):
        cheap = ModelOption("go/mimo-v2.6-flash", "T1", 0.00085, input_cost=0.14, cache_write_cost=0.175)
        strong = ModelOption("go/kimi-k3.1-pro", "T4", 0.0131, input_cost=2.0, cache_write_cost=2.5)
        g = handoff_gain(cheap, strong, p_target=0.9, prefix_tokens=5_000_000,
                         card_tokens=1000, allow_delegation=False)
        self.assertEqual(g["recommendation"], "stay")

    def test_cli_build_and_verify(self):
        raw = json.dumps(dict(task_id="t1", goal="Fix parser", constraints=["no schema edits"],
                              check_command="python3 -m unittest", check_exit=1,
                              check_output="AssertionError: 3 != 4"))
        built = subprocess.check_output(
            [sys.executable, "-m", "autorouter.handoff", "build", "--input", raw],
            cwd=ROOT, text=True)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "card.md"
            p.write_text(built)
            out = subprocess.check_output(
                [sys.executable, "-m", "autorouter.handoff", "verify", str(p)],
                cwd=ROOT, text=True)
            self.assertIn("OK", out)


if __name__ == "__main__":
    unittest.main()
