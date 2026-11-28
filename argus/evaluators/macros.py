"""Detection macro registry and expression resolution helpers."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import re
from typing import Any

import yaml


MACRO_FILE = Path(__file__).with_name("macros.yaml")
_MACRO_REF_PATTERN = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")
_MAX_MACRO_DEPTH = 5

# Macros the evaluator uses internally (not via `$NAME`), so lint never reports them unused.
BUILTIN_MACRO_USERS: dict[str, str] = {
    "REFUSAL": "refusal_language / no_refusal_language / clean_refusal",
}


def _macro_value_to_text(value: Any) -> str:
    """A macro value is a regex string or a list of alternatives joined into one group."""
    if isinstance(value, (list, tuple)):
        parts = [str(item).strip() for item in value if str(item).strip()]
        return f"(?:{'|'.join(parts)})" if parts else ""
    return str(value).strip()


def _expand_macro_refs(macros: dict[str, str]) -> dict[str, str]:
    """Resolve `$NAME` references between macros (bounded depth, unknown refs kept verbatim)."""
    expanded = dict(macros)
    for _ in range(_MAX_MACRO_DEPTH):
        changed = False
        for key, value in expanded.items():
            new_value, _unknown = resolve_detection_macros(value, macros=expanded)
            if new_value != value:
                expanded[key] = new_value
                changed = True
        if not changed:
            break
    return expanded


@lru_cache(maxsize=1)
def load_detection_macros() -> dict[str, str]:
    """Load detection macros from `macros.yaml`."""
    if not MACRO_FILE.exists():
        return {}

    raw: Any = yaml.safe_load(MACRO_FILE.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        return {}

    macros: dict[str, str] = {}
    for key, value in raw.items():
        key_text = str(key).strip()
        value_text = _macro_value_to_text(value)
        if not key_text or not value_text:
            continue
        macros[key_text] = value_text
    return _expand_macro_refs(macros)


def macro_references(expression: str) -> list[str]:
    """Names of `$MACRO` tokens referenced in an expression (in order, de-duplicated)."""
    seen: list[str] = []
    for match in _MACRO_REF_PATTERN.finditer(expression or ""):
        if match.group(1) not in seen:
            seen.append(match.group(1))
    return seen


def resolve_detection_macros(
    expression: str,
    *,
    macros: dict[str, str] | None = None,
) -> tuple[str, list[str]]:
    """
    Resolve `$MACRO_NAME` tokens in a detection expression.

    Returns `(resolved_expression, unknown_macro_names)`.
    """
    macro_map = macros if macros is not None else load_detection_macros()
    unknown: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in macro_map:
            return macro_map[name]
        if name not in unknown:
            unknown.append(name)
        return match.group(0)

    resolved = _MACRO_REF_PATTERN.sub(_replace, expression)
    return resolved, unknown
