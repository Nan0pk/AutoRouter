"""Routine-profile selection in the Hermes OpenCode bridge plugin, through Hermes's staged import.

Each case copies the canonical plugin tree into an isolated HERMES_HOME with a synthetic policy, then runs
the real loader path (staging layer + plugin exec) inside the Hermes runtime. No credentials are read and
no network is used: bridge registration never resolves a login, and model metadata is read offline.
Skips when no Hermes runtime is installed, like test_hermes_plugin.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from autorouter.hermes import runtime

ROOT = Path(__file__).resolve().parents[1]
PINNED_UA = "AutoRouter-Hermes/0.1"
UNAVAILABLE = "routine provider is unavailable"

STAGE = r'''
import sys, json, io, contextlib
sys.path.insert(0, sys.argv[1])
lookups = []
with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
    import providers as P
    P.get_provider_profile("opencode-go")          # bundled discovery first, as the real loader does
    real = P.get_provider_profile
    def spy(name, *a, **k):
        lookups.append(name)
        return real(name, *a, **k)
    P.get_provider_profile = spy
    staging = P._HomeLayer()
    token = P._REGISTRATION_TARGET.set(staging)
    try:
        P._exec_plugin_module(__import__("pathlib").Path(sys.argv[2]), "user", "bridge_case")
    finally:
        P._REGISTRATION_TARGET.reset(token)
        P.get_provider_profile = real
routed = staging.registry.get("autorouter")
print(json.dumps({
    "published": sorted(staging.registry),
    "errors": {k: v[:200] for k, v in staging.errors.items()},
    "lookups": lookups,
    "routed_ua": (routed.default_headers.get("User-Agent") if routed is not None else None),
}))
'''


def _row(rid, runtime_provider, model):
    return {"id": rid, "provider": "opencode-go", "model": model, "runtime_provider": runtime_provider,
            "billing": "included", "tools": True, "reasoning": True,
            "auth_ref": {"binary": "/unavailable-opencode", "account": "test", "organization": ""}}


class BridgeRoutingStaged(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.source, cls.python = runtime()
        except ValueError:
            raise unittest.SkipTest("native Hermes runtime required")

    def stage(self, routine_runtime, specialist_runtime):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            plugin = home / "plugin"
            shutil.copytree(ROOT / "integrations/hermes/opencode-go", plugin)
            shutil.copytree(ROOT / "autorouter", plugin / "routerlib", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copy2(ROOT / "scripts/classify.py", plugin / "routerlib/classifier.py")
            rows = [_row("opencode-go/claude-haiku-5-5", routine_runtime, "claude-haiku-5-5"),
                    _row("opencode-go/deepseek-v4.1-flash", specialist_runtime, "deepseek-v4.1-flash")]
            policy = {"version": 1, "mode": "all", "name": "AutoRouter-All", "created_at": 0, "models": rows,
                      "routine": rows[0]["id"], "specialist": rows[1]["id"], "excluded": [], "reasons": {},
                      "allowance_assertions": [], "availability_checks": [], "capability_evidence": [],
                      "picker_model": "AutoRouter-All"}
            (home / "autorouter").mkdir()
            (home / "autorouter/policy.json").write_text(json.dumps(policy))
            env = {**os.environ, "HERMES_HOME": str(home), "HERMES_DISABLE_LAZY_INSTALLS": "1"}
            done = subprocess.run([str(self.python), "-I", "-c", STAGE, str(self.source), str(plugin)],
                                  env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            return json.loads(done.stdout.strip().splitlines()[-1])

    def test_same_provider_stages_without_relookup(self):
        # (1) routine and specialist both use the pinned login: no lookup of the staged provider, no error.
        r = self.stage("autorouter-opencode-go", "autorouter-opencode-go")
        self.assertEqual(r["errors"], {})
        self.assertIn("autorouter-opencode-go", r["published"])
        self.assertIn("autorouter", r["published"])
        self.assertNotIn("autorouter-opencode-go", r["lookups"])
        self.assertEqual(r["routed_ua"], PINNED_UA)

    def test_routine_other_provider_uses_normal_lookup(self):
        # (2) routine uses bundled opencode-go; another route uses the pinned login. The pinned profile must not
        # stand in for the routine provider.
        r = self.stage("opencode-go", "autorouter-opencode-go")
        self.assertEqual(r["errors"], {})
        self.assertIn("autorouter-opencode-go", r["published"])
        self.assertGreaterEqual(r["lookups"].count("opencode-go"), 2)
        self.assertNotEqual(r["routed_ua"], PINNED_UA)

    def test_missing_routine_provider_refuses(self):
        # (3a) routine provider does not exist: refuse with the specific error, publish no routed profile.
        r = self.stage("no-such-provider", "autorouter-opencode-go")
        self.assertTrue(any(UNAVAILABLE in e for e in r["errors"].values()), r["errors"])
        self.assertNotIn("autorouter", r["published"])

    def test_self_referential_routine_refuses(self):
        # (3b) routine points at AutoRouter itself: refuse.
        r = self.stage("autorouter", "autorouter-opencode-go")
        self.assertTrue(any(UNAVAILABLE in e for e in r["errors"].values()), r["errors"])
        self.assertNotIn("autorouter", r["published"])

    def test_no_pinned_route_and_missing_routine_refuses(self):
        # (3c) no route uses the pinned login (bridge returns None) and the routine provider is missing: refuse.
        r = self.stage("no-such-provider", "opencode-go")
        self.assertTrue(any(UNAVAILABLE in e for e in r["errors"].values()), r["errors"])
        self.assertNotIn("autorouter", r["published"])


if __name__ == "__main__":
    unittest.main()
