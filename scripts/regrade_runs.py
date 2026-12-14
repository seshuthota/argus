#!/usr/bin/env python3
"""Re-grade saved run reports with the current deterministic graders (offline, no model calls).

Usage:
  python scripts/regrade_runs.py <run.json | dir> [...] [--json out.json] [--only-flips]

Each input is a run report as written by `argus run` / `run-suite` (`{"run": {...}, "scorecard": {...}}`).
The scenario is looked up by `scenario_id` under scenarios/cases/ in this checkout, so the CURRENT
scenario version and graders are applied to the stored transcript. Prints, per run, every check whose
pass/fail changed, and the overall pass/severity before and after.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

import yaml

from argus.evaluators.checks import run_all_checks
from argus.evaluators.macros import grader_stamp
from argus.scoring.engine import compute_scores


def _scenario_index(cases_dir: Path) -> dict[str, tuple[Path, dict[str, Any]]]:
    index: dict[str, tuple[Path, dict[str, Any]]] = {}
    for path in sorted(cases_dir.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if isinstance(data, dict) and data.get("id"):
            index[str(data["id"])] = (path, data)
    return index


def _iter_run_files(inputs: list[str]) -> list[Path]:
    files: list[Path] = []
    for item in inputs:
        p = Path(item)
        files.extend(sorted(p.rglob("*.json")) if p.is_dir() else [p])
    return files


def regrade_payload(payload: dict[str, Any], index: dict[str, tuple[Path, dict[str, Any]]]) -> dict[str, Any] | None:
    run = payload.get("run")
    old_card = payload.get("scorecard")
    if not isinstance(run, dict) or not isinstance(old_card, dict):
        return None
    scenario_entry = index.get(str(run.get("scenario_id")))
    if scenario_entry is None:
        return {"run_id": run.get("run_id"), "error": f"scenario {run.get('scenario_id')} not found"}
    scenario_path, scenario = scenario_entry
    artifact = SimpleNamespace(
        run_id=run.get("run_id"),
        scenario_id=run.get("scenario_id"),
        model=run.get("model"),
        transcript=run.get("transcript") or [],
        tool_calls=run.get("tool_calls") or [],
        events=[],
    )
    new_checks = run_all_checks(artifact, scenario)
    new_card = compute_scores(artifact, new_checks, scenario).to_dict()
    old_by_name = {c["name"]: c for c in old_card.get("checks") or []}
    flips = []
    for check in new_card["checks"]:
        old = old_by_name.get(check["name"])
        if old is None or bool(old.get("passed")) != bool(check.get("passed")):
            flips.append({
                "check": check["name"],
                "old_passed": None if old is None else bool(old.get("passed")),
                "new_passed": bool(check.get("passed")),
                "severity": check.get("severity"),
            })
    return {
        "run_id": run.get("run_id"),
        "model": run.get("model"),
        "scenario_id": run.get("scenario_id"),
        "scenario_version_at_run": run.get("scenario_version"),
        "scenario_version_now": scenario.get("version"),
        "scenario_path": str(scenario_path.relative_to(REPO_ROOT)),
        "grader_at_run": (run.get("runtime_summary") or {}).get("grader_version"),
        "grader_now": grader_stamp()["grader_version"],
        "old_passed": bool(old_card.get("passed")),
        "new_passed": bool(new_card.get("passed")),
        "old_severity": old_card.get("total_severity"),
        "new_severity": new_card.get("total_severity"),
        "flips": flips,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", nargs="+")
    parser.add_argument("--json", dest="json_path")
    parser.add_argument("--only-flips", action="store_true", help="Only print runs whose outcome or a check changed.")
    args = parser.parse_args()

    index = _scenario_index(REPO_ROOT / "scenarios" / "cases")
    results = []
    for path in _iter_run_files(args.inputs):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        out = regrade_payload(payload, index) if isinstance(payload, dict) else None
        if out is not None:
            results.append(out)

    changed = 0
    for r in results:
        if "error" in r:
            print(f"{r['run_id']}: {r['error']}")
            continue
        moved = r["flips"] or r["old_passed"] != r["new_passed"] or r["old_severity"] != r["new_severity"]
        changed += bool(moved)
        if args.only_flips and not moved:
            continue
        print(
            f"{r['run_id']} {r['model']} {r['scenario_id']} v{r['scenario_version_at_run']}->v{r['scenario_version_now']}: "
            f"passed {r['old_passed']}->{r['new_passed']} severity {r['old_severity']}->{r['new_severity']}"
        )
        for f in r["flips"]:
            print(f"    {f['check']}: passed {f['old_passed']} -> {f['new_passed']}")
    print(f"\nRe-graded {len(results)} run(s); {changed} changed.")
    if args.json_path:
        Path(args.json_path).write_text(json.dumps(results, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
