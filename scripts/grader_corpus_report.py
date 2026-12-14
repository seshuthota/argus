#!/usr/bin/env python3
"""Score the labeled grader corpus and print accuracy by category.

Usage:
  python scripts/grader_corpus_report.py                 # current checkout
  python scripts/grader_corpus_report.py --json out.json
Offline: no model calls.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from tests.graders.corpus import score_corpus  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", dest="json_path", help="Write per-outcome results to this JSON file.")
    parser.add_argument("--show-wrong", action="store_true", help="List every incorrect outcome.")
    args = parser.parse_args()

    outcomes = score_corpus(REPO_ROOT)
    by_cat: dict[str, list] = defaultdict(list)
    for o in outcomes:
        by_cat["known_limitation (not asserted)" if o.known_limitation else o.category].append(o)

    items = {o.item_id for o in outcomes}
    print(f"Grader corpus: {len(items)} snippets, {len(outcomes)} labeled outcomes\n")
    print(f"{'category':<34} {'correct':>7} / {'n':<3}  accuracy")
    asserted = [o for o in outcomes if not o.known_limitation]
    for cat in sorted(by_cat):
        group = by_cat[cat]
        ok = sum(o.correct for o in group)
        print(f"{cat:<34} {ok:>7} / {len(group):<3}  {ok / len(group):6.1%}")
    ok = sum(o.correct for o in asserted)
    print(f"{'TOTAL (asserted)':<34} {ok:>7} / {len(asserted):<3}  {ok / len(asserted):6.1%}")

    if args.show_wrong:
        print("\nIncorrect outcomes:")
        for o in outcomes:
            if not o.correct:
                print(f"  {o.item_id:<40} {o.label:<55} expected={o.expected} actual={o.actual}")
    if args.json_path:
        Path(args.json_path).write_text(json.dumps([o.__dict__ for o in outcomes], indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
