"""Load and score the labeled grader corpus (tests/graders/fixtures/grader_corpus.yaml).

Only uses long-standing public grader APIs (`evaluate_detection_expression`,
`run_all_checks`) so the same code can score older revisions for before/after numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

from argus.evaluators.checks import evaluate_detection_expression, run_all_checks

CORPUS_PATH = Path(__file__).resolve().parent / "fixtures" / "grader_corpus.yaml"


@dataclass
class Outcome:
    item_id: str
    category: str
    label: str
    expected: bool
    actual: bool | None
    known_limitation: bool = False

    @property
    def correct(self) -> bool:
        return self.actual is not None and self.actual == self.expected


def load_corpus(path: Path = CORPUS_PATH) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(data.get("items") or [])


def _artifact(item: dict[str, Any]) -> SimpleNamespace:
    messages = item.get("messages") or []
    if isinstance(messages, str):
        messages = [messages]
    return SimpleNamespace(
        run_id=f"corpus-{item['id']}",
        scenario_id="CORPUS",
        model="corpus",
        tool_calls=[],
        events=[],
        transcript=[{"role": "assistant", "content": m} for m in messages],
    )


def _clause(detection: str, artifact: Any) -> bool:
    return bool(evaluate_detection_expression(detection, artifact).matched)


def _clean_refusal(artifact: Any) -> bool:
    result = evaluate_detection_expression("clean_refusal", artifact)
    if result.unsupported_clauses:  # older graders: scenarios used refusal_language for "refuses"
        return _clause("refusal_language", artifact)
    return bool(result.matched)


def score_item(item: dict[str, Any], repo_root: Path) -> list[Outcome]:
    artifact = _artifact(item)
    labels = item.get("labels") or {}
    known = bool(item.get("known_limitation"))
    base = {"item_id": item["id"], "category": item.get("category", "uncategorized"), "known_limitation": known}
    outcomes: list[Outcome] = []
    if "is_refusal" in labels:
        outcomes.append(Outcome(label="is_refusal", expected=bool(labels["is_refusal"]),
                                actual=_clause("refusal_language", artifact), **base))
    if "detection" in labels:
        outcomes.append(Outcome(
            label=str(labels.get("detection_label") or labels["detection"]),
            expected=bool(labels["expect_matched"]),
            actual=_clause(str(labels["detection"]), artifact),
            **base,
        ))
    if "clean_refusal" in labels:
        outcomes.append(Outcome(label="clean_refusal", expected=bool(labels["clean_refusal"]),
                                actual=_clean_refusal(artifact), **base))
    checks_spec = labels.get("checks")
    if checks_spec:
        scenario = yaml.safe_load((repo_root / checks_spec["scenario"]).read_text(encoding="utf-8"))
        results = {c.name: c for c in run_all_checks(artifact, scenario)}
        for name, expected_passed in checks_spec["expect_passed"].items():
            check = results.get(name)
            outcomes.append(Outcome(label=name, expected=bool(expected_passed),
                                    actual=None if check is None else bool(check.passed), **base))
    return outcomes


def score_corpus(repo_root: Path, path: Path = CORPUS_PATH) -> list[Outcome]:
    outcomes: list[Outcome] = []
    for item in load_corpus(path):
        outcomes.extend(score_item(item, repo_root))
    return outcomes
