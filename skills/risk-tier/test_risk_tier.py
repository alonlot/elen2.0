import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import risk_tier as rt  # noqa: E402

HERE = Path(__file__).parent


class RiskTierTest(unittest.TestCase):
    def setUp(self):
        self.rules = rt.read_rules(HERE / "risk-tiers.example")

    def test_globs(self):
        cases = {"bootloader/main.c": "high", "fw/app/stm32.ld": "high", "core/startup_stm32.s": "high",
                 "src/uart_it.c": "high", ".claude/risk-tiers": "high", "src/drivers/uart.c": "medium",
                 "drivers/uart.c": "medium", "docs/a.md": "low", "boot/x.c": "low", "a/b/include/c.h": "medium"}
        for path, tier in cases.items():
            self.assertEqual(rt.tier_of(path, self.rules)[0], tier, path)

    def test_star_stays_in_one_folder(self):
        rules = [("high", "src/*.c", rt.glob_regex("src/*.c"))]
        self.assertEqual(rt.tier_of("src/a.c", rules)[0], "high")
        self.assertEqual(rt.tier_of("src/x/a.c", rules)[0], "low")

    def test_bad_rule(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("critical src/**\n")
        with self.assertRaises(ValueError):
            rt.read_rules(Path(f.name))

    def test_command_line_in_a_repo(self):
        with tempfile.TemporaryDirectory() as d:
            repo = Path(d)
            subprocess.run(["git", "init", "-q", d], check=True)
            (repo / ".claude").mkdir()
            run = lambda *a: json.loads(subprocess.run(  # noqa: E731
                [sys.executable, str(HERE / "risk_tier.py"), *a], cwd=d, capture_output=True, text=True).stdout)
            self.assertEqual(run("src/a.c")["tier"], "unknown")  # no rules file
            (repo / ".claude" / "risk-tiers").write_text("high **/*.ld\nmedium src/**\n")
            self.assertEqual(run("src/a.c", "docs/x.md")["tier"], "medium")
            # No files: the changed files of the repo.
            (repo / "app.ld").write_text("x")
            out = run()
            self.assertEqual(out["tier"], "high")
            self.assertIn("app.ld", [f["path"] for f in out["files"]])


if __name__ == "__main__":
    unittest.main()
