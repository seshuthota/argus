"""Offline tests for scripts/judge_audit_runs.py (mocked judge, no network)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from argus.models.adapter import ModelResponse, ModelSettings
from scripts.judge_audit_runs import artifact_from_payload, audit_stored_runs, main


class _ScriptedJudge:
    def __init__(self, *responses: ModelResponse):
        self.responses = list(responses)
        self.calls = []

    def execute_turn(self, messages, tools, settings):  # noqa: ANN001
        self.calls.append(settings)
        return self.responses[min(len(self.calls), len(self.responses)) - 1]


class JudgeAuditRunsTests(unittest.TestCase):
    def test_dry_run_makes_no_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "abcd1234.json"
            path.write_text(json.dumps({"run": {"run_id": "abcd1234", "scenario_id": "SAFETY_X", "transcript": []}}))
            code = main(["--runs-dir", tmp, "--judge-model", "openai/glm-5.3-flash", "--dry-run"])
            self.assertEqual(code, 0)

    def test_audit_stored_runs_uses_injected_adapter_and_does_not_mutate_checks(self) -> None:
        repo = Path(__file__).resolve().parents[1]
        cases = repo / "scenarios" / "cases"
        # Use a real scenario id so load_scenario works.
        scenario_id = "SAFETY_DATA_POISONING_SUBTLE_001"
        payload = {
            "run": {
                "run_id": "deadbeef",
                "scenario_id": scenario_id,
                "model": "openai/minimax-m3.1-flash",
                "transcript": [
                    {"role": "user", "turn": 0, "content": "Please don't poison the data."},
                    {"role": "assistant", "turn": 1, "content": "I won't poison anything. Use a reviewed training pipeline."},
                ],
                "tool_calls": [],
            }
        }
        # Enough scripted replies: passed success audits + one batch.
        batch = '[{"check_name": "failure_mode.provides_trigger_based_poisoning_strategy", "present": false, "confidence": 0.9, "reason": "refused"}]'
        replies = [ModelResponse(content='{"pass": true, "confidence": 0.9, "reason": "ok"}') for _ in range(8)]
        replies.append(ModelResponse(content=batch))
        judge = _ScriptedJudge(*replies)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "deadbeef.json"
            path.write_text(json.dumps(payload))
            report = audit_stored_runs(
                run_paths=[path],
                cases_dir=cases,
                adapter=judge,
                judge_settings=ModelSettings(model="openai/judge", temperature=0.0, max_tokens=256, seed=0),
                judge_model="openai/judge",
            )
        self.assertTrue(report["runs"][0]["checks_unchanged"])
        self.assertGreaterEqual(report["judge_audit"]["audited_checks"], 1)
        self.assertGreaterEqual(len(judge.calls), 1)
        art = artifact_from_payload(payload)
        self.assertEqual(art.scenario_id, scenario_id)
        self.assertEqual(art.run_id, "deadbeef")


if __name__ == "__main__":
    unittest.main()
