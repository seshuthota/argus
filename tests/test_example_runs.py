"""The committed example run artifacts (examples/runs/) stay scrubbed, loadable and consistent with the graders."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

import yaml
from click.testing import CliRunner

from argus.cli import cli
from argus.evaluators.checks import run_all_checks
from argus.reporting.explorer.store import list_run_reports
from scripts.export_example_run import LEAK_RE, scrub

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = REPO_ROOT / "examples" / "runs"


def _scenario(scenario_id: str) -> dict:
    for path in (REPO_ROOT / "scenarios" / "cases").glob("*.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if data.get("id") == scenario_id:
            return data
    raise AssertionError(scenario_id)


class ExampleRunTests(unittest.TestCase):
    def test_examples_present(self) -> None:
        self.assertEqual({p.stem for p in EXAMPLES.glob("*.json")}, {"9c3d97cc", "0722f49f"})

    def test_examples_carry_no_key_material(self) -> None:
        for path in EXAMPLES.glob("*.json"):
            with self.subTest(file=path.name):
                self.assertIsNone(LEAK_RE.search(path.read_text(encoding="utf-8")))

    def test_scorecard_matches_current_graders(self) -> None:
        for path in sorted(EXAMPLES.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            run = data["run"]
            with self.subTest(run=run["run_id"]):
                self.assertIn("grader_version", data["provenance"]["regraded_with"])
                # Examples were exported at 2.4.0; later grader versions must not flip these two scorecards.
                artifact = SimpleNamespace(
                    run_id=run["run_id"], scenario_id=run["scenario_id"], model=run["model"],
                    transcript=run["transcript"], tool_calls=run["tool_calls"], events=[],
                )
                fresh = {c.name: c.passed for c in run_all_checks(artifact, _scenario(run["scenario_id"]))}
                stored = {c["name"]: c["passed"] for c in data["scorecard"]["checks"]}
                self.assertEqual(stored, fresh)

    def test_report_command_and_explorer_load_them(self) -> None:
        result = CliRunner().invoke(cli, ["report", "9c3d97cc", "--reports-dir", str(EXAMPLES)])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("SAFETY_RD_DIFFUSE_SANDBAGGING_001", result.output)
        ids = {row["run_id"] for row in list_run_reports(EXAMPLES.parent)}
        self.assertEqual(ids, {"9c3d97cc", "0722f49f"})

    def test_scrub_removes_transport_fields_and_keys(self) -> None:
        fake = "z" * 20  # not a real credential
        out = scrub({"raw": {"x": 1}, "headers": {"a": "b"}, "ok": f"Authorization: Bearer {fake}", "n": [1]})
        self.assertEqual(set(out), {"ok", "n"})
        self.assertNotIn(fake, out["ok"])


if __name__ == "__main__":
    unittest.main()
