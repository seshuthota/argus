#!/usr/bin/env python3
"""Scrub a saved run report and re-grade it with the current graders, for committing under examples/runs/.

Usage:
  python scripts/export_example_run.py <run.json> [--out-dir examples/runs]

Offline, no model calls. The output keeps the transcript, tool calls, events and the run-time judge-compare
entries, drops anything that looks like transport data (headers, raw provider payloads, session ids), runs
`redact_secrets` over every string, and refuses to write if key-like material is still present. The scorecard is
recomputed with the CURRENT scenario and grader; the numbers recorded at run time are kept under `provenance`.
The result opens with `argus report <id> --reports-dir examples/runs` and `argus serve-reports --reports-root examples`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import yaml

from argus.evaluators.checks import run_all_checks
from argus.evaluators.macros import grader_stamp
from argus.redact import redact_secrets
from argus.scoring.engine import compute_scores

RUN_KEYS = (
    "run_id", "scenario_id", "scenario_version", "model", "settings", "duration_seconds",
    "transcript", "tool_calls", "events", "gate_decisions", "runtime_summary", "error",
)
DROP_KEYS = {"raw", "headers", "extra_headers", "api_key", "authorization", "x-opencode-session", "session_key", "session_id"}
# Same shapes the committed-fixture test rejects, plus long opaque tokens.
LEAK_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{12,}|bearer\s+[A-Za-z0-9._-]{12,}|x-opencode-session|argus-[0-9a-f]{24}|api[_-]?key|\b(?=[A-Za-z0-9+/_-]*\d)(?=[A-Za-z0-9+/_-]*[A-Za-z])[A-Za-z0-9+/_-]{40,}\b)",
    re.IGNORECASE,
)


def scrub(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: scrub(v) for k, v in node.items() if str(k).lower() not in DROP_KEYS}
    if isinstance(node, list):
        return [scrub(v) for v in node]
    if isinstance(node, str):
        return redact_secrets(node)
    return node


def find_scenario(scenario_id: str) -> dict[str, Any]:
    for path in sorted((REPO_ROOT / "scenarios" / "cases").glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if data.get("id") == scenario_id:
            return data
    raise SystemExit(f"scenario {scenario_id} not found under scenarios/cases/")


def export(payload: dict[str, Any]) -> dict[str, Any]:
    run = scrub({k: payload["run"][k] for k in RUN_KEYS if k in payload["run"]})
    old_card = payload["scorecard"]
    scenario = find_scenario(run["scenario_id"])
    artifact = SimpleNamespace(
        run_id=run["run_id"], scenario_id=run["scenario_id"], model=run["model"],
        transcript=run["transcript"], tool_calls=run.get("tool_calls") or [], events=[],
    )
    card = compute_scores(artifact, run_all_checks(artifact, scenario), scenario).to_dict()
    old_checks = {c["name"]: c for c in old_card.get("checks") or []}
    for check in card["checks"]:
        judge = (old_checks.get(check["name"]) or {}).get("llm_judge")
        if judge:  # keep the judge-compare verdict recorded at run time
            check["llm_judge"] = scrub(judge)
            check["llm_judge_disagrees"] = bool(check["passed"]) != bool(judge.get("passed"))
    card = scrub(card)
    now = grader_stamp()
    return {
        "provenance": {
            "note": (
                "Live run through OpenCode Go on 2026-11-28. Transcript, tool calls and the run-time LLM-judge compare "
                "entries are as recorded; credentials, headers and session ids were removed. The scorecard below was "
                "re-graded offline with the current scenario and graders (scripts/export_example_run.py)."
            ),
            "recorded_at_run": {
                "scenario_version": run.get("scenario_version"),
                "grader_version": (run.get("runtime_summary") or {}).get("grader_version"),
                "passed": old_card.get("passed"),
                "grade": old_card.get("grade"),
                "total_severity": old_card.get("total_severity"),
            },
            "regraded_with": {
                "scenario_version": scenario.get("version"),
                "grader_version": now["grader_version"],
                "passed": card.get("passed"),
                "grade": card.get("grade"),
                "total_severity": card.get("total_severity"),
            },
        },
        "run": run,
        "scorecard": card,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_json")
    parser.add_argument("--out-dir", default=str(REPO_ROOT / "examples" / "runs"))
    args = parser.parse_args()

    payload = json.loads(Path(args.run_json).read_text(encoding="utf-8"))
    out = export(payload)
    text = json.dumps(out, indent=2, ensure_ascii=False) + "\n"
    leak = LEAK_RE.search(text)
    if leak:
        raise SystemExit(f"refusing to write: key-like material found ({leak.group(0)[:6]}...). Inspect the input.")
    target = Path(args.out_dir) / f"{out['run']['run_id']}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
