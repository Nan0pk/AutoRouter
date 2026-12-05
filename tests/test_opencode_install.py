"""Regression tests for the OpenCode installer merge (scripts/merge_opencode_config.py)
and the install_opencode.sh idempotence/preservation behaviour.

Run with:  python3 -m unittest discover -s tests -p "test_*.py"
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from merge_opencode_config import merge  # noqa: E402
from validate_router import load  # noqa: E402

MERGE = ROOT / "scripts" / "merge_opencode_config.py"
INSTALL = ROOT / "scripts" / "install_opencode.sh"
EXAMPLE = ROOT / "examples" / "opencode" / "opencode.jsonc"


def template():
    tmpl = ROOT / "examples" / "opencode" / "opencode.jsonc"
    text = tmpl.read_text(encoding="utf-8")
    return json.loads(_strip(text).replace("__AUTOROUTER_REPO__", str(ROOT)).replace(
        "__AUTOROUTER_STATE__", "/state"))


def _strip(text):
    # Reuse the repo's JSONC tolerance instead of a second parser.
    from validate_router import strip_jsonc
    return strip_jsonc(text)


def gate_tmpl_options(cfg, pkg):
    return next(p for p in cfg["plugins"] if p.get("package") == pkg)["options"]


def gate(cfg):
    return next(p for p in cfg["plugins"] if p.get("package") == "./plugins/gate-router")


class MergeRules(unittest.TestCase):
    def setUp(self):
        self.t = template()

    def test_local_only_keys_are_kept(self):
        local = {"providers": {"opencode-go": {"models": {"mimo-v2.5": {"disabled": True}}}}}
        out = merge(self.t, local)
        self.assertEqual(out["providers"], local["providers"])

    def test_manual_main_model_is_not_overwritten(self):
        out = merge(self.t, {"model": "opencode-go/deepseek-v4-pro"})
        self.assertEqual(out["model"], "opencode-go/deepseek-v4-pro")

    def test_tuned_tier_survives_and_new_template_tier_is_added(self):
        local_tiers = {"T1": "opencode-go/mimo-v2.6-flash", "T3": "opencode-go/glm-5.3"}
        local = {"plugins": [{"package": "./plugins/gate-router",
                              "options": {"tiers": local_tiers}}]}
        out = merge(self.t, local)
        tiers = gate(out)["options"]["tiers"]
        self.assertEqual(tiers["T3"], "opencode-go/glm-5.3")  # user choice wins
        self.assertEqual(tiers["T4"], gate(self.t)["options"]["tiers"]["T4"])  # template-only key added

    def test_path_bound_options_always_follow_template(self):
        local = {"plugins": [{"package": "./plugins/gate-router",
                              "options": {"gateArgs": ["/old/checkout/scripts/classify.py"],
                                          "ledger": "/old/ledger.jsonl"}}]}
        opts = gate(merge(self.t, local))["options"]
        self.assertEqual(opts["gateArgs"], gate(self.t)["options"]["gateArgs"])
        self.assertEqual(opts["ledger"], "/state/gate-router.jsonl")

    def test_gate_catalog_rename_updates_old_ref_without_losing_other_tuning(self):
        old, new = "opencode-go/beam-free", "opencode-go/beam-contributor"
        ref = "opencode-go/glm-5.3"
        local = {"plugins": [{"package": "./plugins/gate-router", "options": {
            "models": {old: "Archived description", ref: "My notes", new: "New local notes"},
            "tiers": {"T1": old, "T2": ref},
        }}]}
        opts = gate(merge(self.t, local))["options"]
        self.assertNotIn(old, opts["models"])
        self.assertEqual(opts["models"][new], "New local notes")
        self.assertEqual(opts["models"][ref], "My notes")
        self.assertEqual(opts["tiers"]["T1"], new)
        self.assertEqual(opts["tiers"]["T2"], ref)

    def test_local_plugin_not_in_template_is_preserved(self):
        local = {"plugins": [{"package": "./plugins/my-own", "options": {"x": 1}}]}
        pkgs = [p["package"] for p in merge(self.t, local)["plugins"]]
        self.assertIn("./plugins/my-own", pkgs)
        self.assertIn("./plugins/gate-router", pkgs)

    def test_string_plugin_entries_and_local_order_are_kept(self):
        local = {"plugins": ["./plugins/my-own",
                             {"package": "./plugins/gate-router", "options": {"name": "Mine"}},
                             "./plugins/auto-model-reset"]}
        pl = merge(self.t, local)["plugins"]
        self.assertEqual(pl[0], "./plugins/my-own")
        self.assertEqual(pl[1]["package"], "./plugins/gate-router")
        self.assertEqual(pl[1]["options"]["name"], "Mine")
        # Bare string for a managed plugin is promoted to the configured object in place.
        self.assertEqual(pl[2]["package"], "./plugins/auto-model-reset")
        self.assertEqual(pl[2]["options"], gate_tmpl_options(self.t, "./plugins/auto-model-reset"))
        self.assertEqual(len(pl), 3)  # no duplicates, no template-only plugin appended

    def test_template_only_reset_plugin_runs_before_gate(self):
        local = {"plugins": ["./plugins/my-own", "./plugins/gate-router"]}
        pl = [p if isinstance(p, str) else p["package"] for p in merge(self.t, local)["plugins"]]
        self.assertEqual(pl, ["./plugins/my-own", "./plugins/auto-model-reset", "./plugins/gate-router"])

    def test_bare_gate_router_string_is_promoted_at_same_position(self):
        local = {"plugins": ["./plugins/my-own", "./plugins/gate-router", "./plugins/other"]}
        pl = merge(self.t, local)["plugins"]
        self.assertEqual(pl[0], "./plugins/my-own")          # unrelated string kept
        self.assertEqual(pl[1]["package"], "./plugins/auto-model-reset")  # template-only, before its successor
        self.assertEqual(pl[3], "./plugins/other")           # unrelated string kept
        promoted = pl[2]
        self.assertEqual(promoted["package"], "./plugins/gate-router")
        self.assertEqual(promoted["options"]["gateArgs"], gate(self.t)["options"]["gateArgs"])
        self.assertEqual(promoted["options"]["tiers"], gate(self.t)["options"]["tiers"])
        self.assertEqual(promoted["options"]["ledger"], "/state/gate-router.jsonl")

    def test_template_only_plugins_append_when_no_successor_is_local(self):
        local = {"plugins": ["./plugins/my-own"]}
        pl = [p if isinstance(p, str) else p["package"] for p in merge(self.t, local)["plugins"]]
        self.assertEqual(pl, ["./plugins/my-own", "./plugins/auto-model-reset", "./plugins/gate-router"])

    def test_semantically_equal_local_is_byte_identical(self):
        import tempfile as _t
        d = Path(_t.mkdtemp())
        local_text = (ROOT / "examples" / "opencode" / "opencode.jsonc").read_text()
        local_text = local_text.replace("__AUTOROUTER_REPO__", str(ROOT)).replace(
            "__AUTOROUTER_STATE__", "/state")
        (d / "local.jsonc").write_text(local_text, encoding="utf-8")
        tmpl = d / "tmpl.jsonc"
        tmpl.write_text(local_text, encoding="utf-8")
        out = d / "out.jsonc"
        subprocess.run([sys.executable, str(MERGE), "--template", str(tmpl),
                        "--local", str(d / "local.jsonc"), "--out", str(out)], check=True)
        self.assertEqual(out.read_bytes(), local_text.encode())
        shutil.rmtree(d)

    def test_merge_is_idempotent(self):
        local = {"providers": {"a": {}}, "model": "x/y"}
        once = merge(self.t, local)
        self.assertEqual(merge(self.t, once), once)


class InstallerEndToEnd(unittest.TestCase):
    """Runs install_opencode.sh against a temp config dir holding local settings."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="oc-install-"))
        self.cfg = self.dir / "cfg"
        self.cfg.mkdir()
        # Never discover/start a real OpenCode service with a throwaway HOME.
        # Keep the catalog validation path exercised using the CI fixture.
        bin_dir = self.dir / "bin"
        bin_dir.mkdir()
        catalog = json.loads((ROOT / "data/catalog.example.json").read_text())
        (bin_dir / "models").write_text("".join(f"{r['providerID']}/{r['id']}\n" for r in catalog))
        cli = bin_dir / "opencode"
        cli.write_text('#!/bin/sh\n[ "$1" = models ] || exit 2\ncat "${0%/*}/models"\n')
        cli.chmod(0o755)
        local = {
            "$schema": "https://opencode.ai/config.json",
            "model": "opencode-go/deepseek-v4-pro",  # manual main model
            "providers": {"opencode-go": {"models": {"mimo-v2.5": {"disabled": True}}}},
        }
        (self.cfg / "opencode.jsonc").write_text(json.dumps(local), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_install(self, *extra):
        env = dict(os.environ, HOME=str(self.dir), PATH=f"{self.dir}/bin:{os.environ['PATH']}")
        return subprocess.run(
            ["bash", str(INSTALL), "--config-dir", str(self.cfg), *extra],
            capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=120,
        )

    def test_install_preserves_local_and_is_idempotent(self):
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cfg = load(str(self.cfg / "opencode.jsonc"))
        self.assertEqual(cfg["model"], "opencode-go/deepseek-v4-pro")
        self.assertTrue(cfg["providers"]["opencode-go"]["models"]["mimo-v2.5"]["disabled"])
        self.assertEqual(gate(cfg)["options"]["gateArgs"][0], str(ROOT / "scripts" / "classify.py"))
        self.assertNotIn("__AUTOROUTER_", (self.cfg / "opencode.jsonc").read_text())
        # Backup of the original file is kept.
        backups = list(self.cfg.glob(".backup-*/opencode.jsonc"))
        self.assertEqual(len(backups), 1)
        r2 = self.run_install()
        self.assertIn("Already up to date", r2.stdout)

    def test_refresh_ladder_replaces_only_gate_tables(self):
        path = self.cfg / "opencode.jsonc"
        config = load(str(path))
        retired = "opencode-go/gemini-4-argon"
        config["plugins"] = [{"package": "./plugins/gate-router", "options": {
            "tiers": {"T3": "opencode-go/claude-haiku-5-5", "T5": retired},
            "models": {retired: "Old reserve"}, "failClosed": True,
        }}]
        path.write_text(json.dumps(config), encoding="utf-8")
        r = self.run_install("--refresh-ladder", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(load(str(path)), config)

        r = self.run_install("--refresh-ladder")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        updated = load(str(path))
        actual = gate(updated)["options"]
        expected = gate(template())["options"]
        self.assertEqual(actual["tiers"], expected["tiers"])
        self.assertEqual(actual["models"], expected["models"])
        self.assertTrue(actual["failClosed"])
        self.assertEqual(updated["model"], config["model"])
        self.assertEqual(updated["providers"], config["providers"])
        backup, = list(self.cfg.glob(".backup-*/opencode.jsonc"))
        self.assertEqual(load(str(backup)), config)
        self.assertIn("Already up to date", self.run_install("--refresh-ladder").stdout)

    def test_extra_user_plugin_file_is_not_treated_as_change(self):
        self.run_install()
        extra = self.cfg / "plugins" / "gate-router" / "notes.txt"
        extra.write_text("mine", encoding="utf-8")
        r = self.run_install()
        self.assertIn("Already up to date", r.stdout)
        self.assertTrue(extra.exists())

    def test_customized_agent_is_kept_and_missing_agent_created(self):
        agents = self.cfg / "agents"
        agents.mkdir()
        custom = "---\nmodel: opencode-go/glm-5.3\n---\nmine\n"
        (agents / "auto.md").write_text(custom, encoding="utf-8")
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((agents / "auto.md").read_text(encoding="utf-8"), custom)
        self.assertIn("kept   agents/auto.md", r.stdout)
        self.assertTrue((agents / "expert.md").exists())

    def test_dry_run_writes_nothing(self):
        before = (self.cfg / "opencode.jsonc").read_text(encoding="utf-8")
        r = self.run_install("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.cfg / "opencode.jsonc").read_text(encoding="utf-8"), before)
        self.assertFalse((self.cfg / "plugins").exists())


if __name__ == "__main__":
    unittest.main()
