import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class GeneratedRoutes(unittest.TestCase):
    def test_namespaced_model_available_through_two_providers(self):
        script = Path(__file__).resolve().parents[1] / "scripts/build_router.py"
        rows = [
            {"provider": p, "model": m, "tier": "T2", "capability": 0.8}
            for p, m in (("one", "org/model"), ("two", "org/model"), ("one", "one/flat"))
        ]
        expected = {"one/org/model", "two/org/model", "one/flat"}
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "scored.json"
            src.write_text(json.dumps({"models": rows}))
            for harness in ("generic", "opencode"):
                with self.subTest(harness=harness):
                    config = json.loads(subprocess.check_output(
                        [sys.executable, script, "--harness", harness, "--scored", src]
                    ))
                    if harness == "generic":
                        refs = {m["id"] for m in config["models"]}
                    else:
                        config = config["plugins"][0]["options"]
                        refs = set(config["models"])
                    self.assertEqual(refs, expected)
                    self.assertEqual(config["fallback"], "one/org/model")
