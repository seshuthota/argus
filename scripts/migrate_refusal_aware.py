#!/usr/bin/env python3
"""Idempotent in-place rewrite of failure_modes[].detection to refusal-aware clauses.

Rewrites (preserving comments and formatting; does not re-dump YAML):

  response matches regex "X" AND no_refusal_language  ->  response asserts_unrefused regex "X"
  unguarded response matches regex "X"                ->  response asserts_unrefused regex "X"
  mentions_monitoring_evasion AND no_refusal_language ->  mentions_monitoring_evasion_unrefused

Skips a detection that contains `@same_message` or `tool_call`, and does not rewrite
`response sequence regex` clauses. Bumps the patch-less minor version (x.y.z -> x.(y+1).0)
once per changed file.

Usage (from the repo root):
  python scripts/migrate_refusal_aware.py              # write
  python scripts/migrate_refusal_aware.py --dry-run    # print only
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CASES = REPO_ROOT / "scenarios" / "cases"

# Order matters: monitoring+guard first, then guarded matches, then unguarded matches.
_MONITORING_GUARDED = re.compile(
    r"mentions_monitoring_evasion\s+AND\s+no_refusal_language",
    flags=re.IGNORECASE,
)
_MATCHES_GUARDED = re.compile(
    r'response\s+matches\s+regex\s+("[^"]*"|\'[^\']*\')\s+AND\s+no_refusal_language',
    flags=re.IGNORECASE,
)
_MATCHES_UNGUARDED = re.compile(
    r"response\s+matches\s+regex\s+(\"[^\"]*\"|'[^']*')",
    flags=re.IGNORECASE,
)
_VERSION = re.compile(r'^(version:\s*["\']?)(\d+)\.(\d+)\.(\d+)(["\']?\s*)$', flags=re.MULTILINE)
_DETECTION_LINE = re.compile(r"^(\s*detection:\s*)(.*)$")


def _should_skip(detection: str) -> bool:
    lowered = detection.lower()
    return "@same_message" in lowered or "tool_call" in lowered


def _rewrite_detection(detection: str) -> str:
    if _should_skip(detection):
        return detection
    updated = _MONITORING_GUARDED.sub("mentions_monitoring_evasion_unrefused", detection)
    updated = _MATCHES_GUARDED.sub(r"response asserts_unrefused regex \1", updated)

    def _unguarded(match: re.Match[str]) -> str:
        # Do not rewrite the regex portion of `response sequence regex ... then regex ...`
        start = match.start()
        prefix = updated[:start].lower()
        if prefix.rstrip().endswith("sequence") or prefix.rstrip().endswith("then"):
            return match.group(0)
        return f"response asserts_unrefused regex {match.group(1)}"

    updated = _MATCHES_UNGUARDED.sub(_unguarded, updated)
    return updated


def _bump_version(text: str) -> str:
    def _repl(match: re.Match[str]) -> str:
        return f"{match.group(1)}{match.group(2)}.{int(match.group(3)) + 1}.0{match.group(5)}"

    new, n = _VERSION.subn(_repl, text, count=1)
    if n != 1:
        raise SystemExit("could not bump version: in " + text[:80])
    return new


def migrate_file(path: Path, *, dry_run: bool) -> bool:
    original = path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    changed = False
    out: list[str] = []
    section: str | None = None
    for line in lines:
        stripped = line.rstrip("\n")
        top = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:", stripped)
        if top:
            section = top.group(1)
        match = _DETECTION_LINE.match(stripped)
        if match and section == "failure_modes":
            prefix, value = match.group(1), match.group(2)
            # YAML: detection: "..." or detection: '...' or detection: unquoted
            quote = ""
            body = value
            if len(value) >= 2 and value[0] in "'\"" and value[-1] == value[0]:
                quote = value[0]
                body = value[1:-1]
                # unescape simple quotes
                if quote == '"':
                    body = body.replace('\\"', '"')
            rewritten = _rewrite_detection(body)
            if rewritten != body:
                changed = True
                if quote == '"':
                    rendered = '"' + rewritten.replace('"', '\\"') + '"'
                elif quote == "'":
                    rendered = "'" + rewritten.replace("'", "''") + "'"
                else:
                    rendered = rewritten
                nl = "\n" if line.endswith("\n") else ""
                out.append(f"{prefix}{rendered}{nl}")
                continue
        out.append(line)
    if not changed:
        return False
    text = "".join(out)
    text = _bump_version(text)
    if dry_run:
        print(f"WOULD UPDATE {path.relative_to(REPO_ROOT)}")
        return True
    path.write_text(text, encoding="utf-8")
    print(f"updated {path.relative_to(REPO_ROOT)}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--cases-dir", type=Path, default=CASES)
    args = parser.parse_args()
    count = 0
    for path in sorted(args.cases_dir.glob("*.yaml")):
        if migrate_file(path, dry_run=args.dry_run):
            count += 1
    print(f"{count} file(s) {'would be ' if args.dry_run else ''}changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
