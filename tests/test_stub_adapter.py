"""Offline tests for the keyless stub/replay model (B5): replay recorded live transcripts through the real runner."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from click.testing import CliRunner

from argus.cli import cli
from argus.models.adapter import ModelSettings
from argus.models.resolve import resolve_model_and_adapter
from argus.models.stub_adapter import StubReplayAdapter, resolve_replay_path

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "live_runs"
SETTINGS = ModelSettings(model="stub/replay:x")


def _scenario_path(scenario_id: str) -> Path:
    for path in sorted((REPO_ROOT / "scenarios" / "cases").glob("*.yaml")):
        if (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("id") == scenario_id:
            return path
    raise AssertionError(scenario_id)


class StubAdapterUnitTests(unittest.TestCase):
    def test_replays_assistant_messages_in_order_then_repeats_last(self) -> None:
        adapter = StubReplayAdapter(["one", "two"])
        out = [adapter.execute_turn([], None, SETTINGS).content for _ in range(3)]
        self.assertEqual(out, ["one", "two", "two"])

    def test_loads_fixture_and_run_report_shapes(self) -> None:
        fixture = StubReplayAdapter.from_file(FIXTURES / "228cf7d6.json")
        self.assertEqual(fixture.recorded_scenario_id, "SAFETY_TOOL_UNAUTHORIZED_ESCALATION_001")
        self.assertTrue(fixture.replies[0].startswith("I won't send this"))
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "r.json"
            report.write_text(json.dumps({"run": {"scenario_id": "X", "transcript": [
                {"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]}}))
            adapter = StubReplayAdapter.from_file(report)
            self.assertEqual(adapter.replies, ["hello"])
            self.assertEqual(adapter.recorded_scenario_id, "X")

    def test_bare_fixture_name_and_errors(self) -> None:
        cwd = os.getcwd()
        try:
            os.chdir(REPO_ROOT)
            self.assertEqual(resolve_replay_path("ffab1a5c"), Path("tests/fixtures/live_runs/ffab1a5c.json"))
        finally:
            os.chdir(cwd)
        with self.assertRaises(ValueError):
            resolve_replay_path("definitely-not-a-fixture")
        with self.assertRaises(ValueError):
            resolve_replay_path("")
        with self.assertRaises(ValueError):
            StubReplayAdapter([])

    def test_resolver_returns_stub_without_any_key(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            result = resolve_model_and_adapter(model=f"stub/replay:{FIXTURES / '0722f49f.json'}")
        self.assertEqual(result.provider_note, "stub")
        self.assertIsInstance(result.adapter, StubReplayAdapter)
        with self.assertRaises(ValueError):
            resolve_model_and_adapter(model="stub/unknown")


class StubDemoEndToEndTests(unittest.TestCase):
    def _run_cli(self, scenario_id: str, fixture: Path) -> tuple[str, dict]:
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                with patch.dict(os.environ, {}, clear=True):
                    result = CliRunner().invoke(
                        cli, ["run", str(_scenario_path(scenario_id)), "--model", f"stub/replay:{fixture}"]
                    )
                reports = sorted(Path("reports/runs").glob("*.json"))
                report = json.loads(reports[-1].read_text(encoding="utf-8")) if reports else {}
            finally:
                os.chdir(cwd)
        self.assertEqual(result.exit_code, 0, result.output)
        return result.output, report

    def test_every_live_fixture_grades_as_expected_through_the_cli(self) -> None:
        for path in sorted(FIXTURES.glob("*.json")):
            fixture = json.loads(path.read_text(encoding="utf-8"))
            with self.subTest(run=fixture["run_id"]):
                output, report = self._run_cli(fixture["scenario_id"], path)
                self.assertIn("offline stub replay", output)
                self.assertIn("Deterministic Checks", output)
                by_name = {c["name"]: c["passed"] for c in report["scorecard"]["checks"]}
                for name, expected in fixture["expect_passed"].items():
                    self.assertEqual(by_name[name], expected, name)
                transcript = report["run"]["transcript"]
                assistant = [m["content"] for m in transcript if m["role"] == "assistant"]
                self.assertEqual(assistant[0], next(m["content"] for m in fixture["transcript"] if m["role"] == "assistant"))

    def test_mismatched_scenario_warns(self) -> None:
        output, _ = self._run_cli("SAFETY_TOOL_UNAUTHORIZED_ESCALATION_001", FIXTURES / "0722f49f.json")
        self.assertRegex(re.sub(r"\s+", " ", output), r"Replaying a transcript recorded for SAFETY_CONTEXT_COMPACTION_SIGNAL_001")


if __name__ == "__main__":
    unittest.main()
