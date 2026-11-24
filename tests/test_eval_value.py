import sys
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"eval"))
import run_eval


class EvidencePilot(unittest.TestCase):
    def run_arm(self, arm, checks, prompt="fix the typo"):
        task = {**run_eval.load_tasks()[0], "prompt":prompt, "checks":[]}
        results = [dict(status="ok",reason=None,total=1,passed=int(n is None),
                        checks=[dict(name=n or "fixed",ok=n is None,detail="")]) for n in checks]
        with patch.object(run_eval,"run_behavior",side_effect=results):
            return run_eval.run_task(arm,task,"stub",run_eval.load_pins())

    def test_continuation_requires_same_failing_check(self):
        for arm,tiers in (("workhorse_control",["T2"]*3),("evidence_rescue",["T2","T2","T3"])):
            r=self.run_arm(arm,["a","a",None])
            self.assertTrue(r["success"])
            self.assertEqual([a["tier"] for a in r["attempts"]],tiers)
        self.assertEqual(len(self.run_arm("evidence_rescue",["a",None])["attempts"]),2)
        self.assertEqual(len(self.run_arm("evidence_rescue",["a","b"])["attempts"]),2)
        self.assertEqual(len(self.run_arm("evidence_rescue",[None])["attempts"]),1)

    def test_high_risk_starts_strong(self):
        r=self.run_arm("evidence_rescue",[None],"prevent data loss")
        self.assertEqual(r["attempts"][0]["tier"],"T3")
