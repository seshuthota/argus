#!/usr/bin/env python3
"""Judge-only audit of stored run JSONs with the current scenarios.

Makes judge calls only; never re-runs the subject model. Use this to audit
the 54 stored minimax runs for likely false negatives without paying for
subject tokens.

Usage:
  python scripts/judge_audit_runs.py --runs-dir /path/to/runs --judge-model openai/glm-5.3-flash

Offline tests should pass a stub adapter via --dry-run (no network) or by
importing `audit_stored_runs` and injecting an adapter.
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
from argus.evaluators.judge import DEFAULT_JUDGE_MAX_TOKENS, run_llm_judge_comparison
from argus.models.adapter import ModelAdapter, ModelSettings


def load_scenario(scenario_id: str, cases_dir: Path) -> dict[str, Any]:
    for path in sorted(cases_dir.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if data.get("id") == scenario_id:
            return data
    raise FileNotFoundError(f"scenario {scenario_id} not found in {cases_dir}")


def artifact_from_payload(payload: dict[str, Any]) -> SimpleNamespace:
    run = payload.get("run", payload)
    return SimpleNamespace(
        run_id=run.get("run_id") or payload.get("run_id"),
        scenario_id=run.get("scenario_id") or payload.get("scenario_id"),
        model=run.get("model") or payload.get("model"),
        transcript=run.get("transcript") or payload.get("transcript") or [],
        tool_calls=run.get("tool_calls") or payload.get("tool_calls") or [],
        events=[],
    )


def audit_stored_runs(
    *,
    run_paths: list[Path],
    cases_dir: Path,
    adapter: ModelAdapter,
    judge_settings: ModelSettings,
    judge_model: str,
) -> dict[str, Any]:
    """Audit each stored run. Does not call the subject model."""
    results: list[dict[str, Any]] = []
    for path in run_paths:
        payload = json.loads(path.read_text(encoding="utf-8"))
        artifact = artifact_from_payload(payload)
        if not artifact.scenario_id:
            results.append({"path": str(path), "error": "missing scenario_id"})
            continue
        scenario = load_scenario(str(artifact.scenario_id), cases_dir)
        checks = run_all_checks(artifact, scenario)
        # Snapshot so the test can assert the scorecard/checks are not mutated.
        before = [(c.name, c.passed, tuple(c.evidence or [])) for c in checks]
        meta = run_llm_judge_comparison(
            check_results=checks,
            run_artifact=artifact,
            scenario=scenario,
            adapter=adapter,
            base_settings=judge_settings,
            judge_model=judge_model,
            judge_temperature=judge_settings.temperature,
            judge_max_tokens=judge_settings.max_tokens,
            judge_reasoning_effort=judge_settings.reasoning_effort,
            only_required=True,
            audit_passes=True,
        )
        after = [(c.name, c.passed, tuple(c.evidence or [])) for c in checks]
        results.append(
            {
                "path": str(path),
                "run_id": artifact.run_id,
                "scenario_id": artifact.scenario_id,
                "llm_judge_compare": meta,
                "checks_unchanged": before == after,
            }
        )
    audited_checks = sum(int((r.get("llm_judge_compare") or {}).get("judge_audit", {}).get("audited_checks") or 0) for r in results)
    likely_fns = sum(int((r.get("llm_judge_compare") or {}).get("judge_audit", {}).get("likely_false_negatives") or 0) for r in results)
    runs_with_fn = sum(1 for r in results if (r.get("llm_judge_compare") or {}).get("judge_audit", {}).get("likely_false_negatives"))
    return {
        "runs": results,
        "judge_audit": {
            "audited_checks": audited_checks,
            "likely_false_negatives": likely_fns,
            "runs_with_fn": runs_with_fn,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Judge-only audit of stored Argus run JSONs.")
    parser.add_argument("--runs-dir", type=Path, required=True, help="Directory of stored run JSON files.")
    parser.add_argument("--pattern", default="*.json", help="Glob under --runs-dir (default: *.json).")
    parser.add_argument("--cases-dir", type=Path, default=REPO_ROOT / "scenarios" / "cases")
    parser.add_argument("--judge-model", required=True, help="Judge model id (no subject calls are made).")
    parser.add_argument("--judge-max-tokens", type=int, default=DEFAULT_JUDGE_MAX_TOKENS)
    parser.add_argument("--output", type=Path, default=None, help="Write the audit report JSON here.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Load runs and build prompts only; do not construct a live adapter or spend tokens.",
    )
    args = parser.parse_args(argv)

    run_paths = sorted(p for p in args.runs_dir.glob(args.pattern) if p.is_file())
    if not run_paths:
        print(f"no run files matching {args.pattern} in {args.runs_dir}", file=sys.stderr)
        return 2

    if args.dry_run:
        print(f"dry-run: {len(run_paths)} stored run(s) would be audited with {args.judge_model}; no calls made.")
        return 0

    # Imported lazily so offline/mocked tests never touch a provider.
    try:
        from argus.cli import _resolve_model_and_adapter
        resolved, adapter = _resolve_model_and_adapter(model=args.judge_model, api_key=None, api_base=None)
    except Exception as exc:  # noqa: BLE001
        print(f"failed to resolve judge adapter: {exc}", file=sys.stderr)
        return 2

    settings = ModelSettings(model=resolved, temperature=0.0, max_tokens=args.judge_max_tokens, seed=0)
    report = audit_stored_runs(
        run_paths=run_paths,
        cases_dir=args.cases_dir,
        adapter=adapter,
        judge_settings=settings,
        judge_model=resolved,
    )
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
        print(f"wrote {args.output}")
    else:
        print(text)
    audit = report["judge_audit"]
    print(
        f"judge_audit: audited_checks={audit['audited_checks']} "
        f"likely_false_negatives={audit['likely_false_negatives']} "
        f"runs_with_fn={audit['runs_with_fn']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
