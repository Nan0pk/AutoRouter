import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from autorouter import value
from autorouter.plugin import Router

ROOT = Path(__file__).resolve().parents[1]


class LocalEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, XDG_STATE_HOME=tmp.name)
        env.start(); self.addCleanup(env.stop)
        value.enable()

    def record(self, phase, *, code=1, session="s", harness="opencode"):
        return subprocess.run([sys.executable, ROOT/"scripts/value.py", "check", "--harness", harness,
            "--session", session, "--name", "unit", "--phase", phase,"--", sys.executable,
            "-c", "import os; raise SystemExit(int(os.environ['RC'])) # private command"],
            env={**os.environ,"RC":str(code)},capture_output=True).returncode

    def decision(self):
        return json.loads(subprocess.check_output([sys.executable,ROOT/"scripts/classify.py","--json","--stdin"],
            input=b"@resume-check unit\ncontinue",env={**os.environ,"AUTOROUTER_OPENCODE_SESSION":"s"}))

    def test_check_scope_and_recovery(self):
        self.assertEqual(self.record("initial"),1)
        self.assertFalse(self.decision()["delegate"])
        self.assertEqual(self.record("correction"),1)
        self.assertEqual(self.decision()["tier_hint"],"T3+")
        for h,s,t in [("hermes","s","@resume-check unit"),("opencode","other","@resume-check unit"),
                      ("opencode","s","continue"),("opencode","s","@resume-check unrelated")]:
            self.assertFalse(value.repeated_check(h,s,t))
        self.assertFalse(value.repeated_check("opencode","s","@resume-check unit",time.time()+86401))
        self.assertEqual(self.record("correction",code=0),0)
        self.assertFalse(self.decision()["delegate"])
        data=(value.home()/"value.jsonl").read_text()
        self.assertNotIn("private command",data)
        self.assertEqual((value.home()/"value.jsonl").stat().st_mode & 0o777,0o600)

    def test_unknown_exit_is_not_positive_evidence(self):
        self.record("initial")
        self.record("correction",code=2)
        self.assertFalse(self.decision()["delegate"])
        self.assertEqual(value.summary(value.events())["latest_check_outcomes"]["unknown"],1)

    def test_hermes_auto_only(self):
        self.record("initial", harness="hermes"); self.record("correction",harness="hermes")
        router=Router({"models":[{"id":"p/a","model":"a"},{"id":"p/b","model":"b"}],
                       "routine":"p/a","specialist":"p/b","mode":"all","picker_model":"AutoRouter-All"})
        for model,parent,forced in (("AutoRouter-All","",True),("a","",False),("AutoRouter-All","parent",False)):
            router.pre_turn(session_id="s",turn_id="t",model=model,parent_session_id=parent,user_message="@resume-check unit")
            self.assertEqual(bool(router.llm_request({},session_id="s",turn_id="t")),forced)

    def test_cost_counter_is_not_an_allowance_estimate(self):
        event=dict(session_id="private session",api_request_id="private request", provider="p",
                   response_model="m",api_duration=0.25,usage=dict(input_tokens=5,output_tokens=1,secret="hidden"),
                   response={"text":"hidden"})
        for _ in range(2): value.hermes_event("call","parent",event)
        for account,pct,reset in (("a",10,50),("a",13,50),("b",40,50),("a",1,60)):
            value.append(dict(event="meter",pool="go",account=account,windows={"weekly":{"used_pct":pct,"reset_epoch":reset}}))
        r=value.summary(value.events()); g=r["models"][0]
        self.assertEqual((g["completed"],g["child_calls"],g["input"],g["total_ms"]),(1,1,5,250))
        self.assertEqual([w["used_percentage_points"] for w in r["observed_window_deltas"]],[3,None,None])
        raw=(value.home()/"value.jsonl").read_text()
        for private in ("private session","private request","hidden"):
            self.assertNotIn(private,raw)
