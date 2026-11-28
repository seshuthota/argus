"""Keyless replay adapter: grade a recorded assistant transcript offline.

Usage: ``argus run <scenario.yaml> --model stub/replay:<path-or-name>``

``<path-or-name>`` is a JSON file with a ``transcript`` list (a committed live-run fixture under
``tests/fixtures/live_runs/`` or a saved run report ``{"run": {"transcript": [...]}}``). A bare name such
as ``ffab1a5c`` resolves to ``tests/fixtures/live_runs/<name>.json`` relative to the working directory.
Each model turn returns the next recorded assistant message; once they run out the last one is repeated.
Recorded tool calls are not replayed (fixtures keep text only), so the replay exercises the text graders.
No network access, no API key.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .adapter import ModelResponse, ModelSettings

STUB_PREFIX = "stub/"
REPLAY_PREFIX = "stub/replay:"
FIXTURE_DIR = Path("tests") / "fixtures" / "live_runs"


def _find_transcript(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        if isinstance(payload.get("transcript"), list):
            return payload["transcript"]
        run = payload.get("run")
        if isinstance(run, dict) and isinstance(run.get("transcript"), list):
            return run["transcript"]
    raise ValueError("replay file has no 'transcript' list (expected a live-run fixture or a saved run report)")


def resolve_replay_path(spec: str) -> Path:
    """Map the text after ``stub/replay:`` to a JSON file."""
    raw = spec.strip()
    if not raw:
        raise ValueError("stub/replay: needs a path or fixture name, e.g. stub/replay:tests/fixtures/live_runs/ffab1a5c.json")
    candidates = [Path(raw), FIXTURE_DIR / raw, FIXTURE_DIR / f"{raw}.json"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise ValueError(f"replay file not found: {raw} (tried {', '.join(str(c) for c in candidates)})")


class StubReplayAdapter:
    """Replays recorded assistant messages in order. Implements the ModelAdapter protocol."""

    def __init__(
        self,
        replies: list[str],
        *,
        source: str = "",
        recorded_scenario_id: str | None = None,
        recorded_scenario_version: str | None = None,
        recorded_tool_calls: list[Any] | None = None,
    ) -> None:
        if not replies:
            raise ValueError("replay transcript has no assistant messages")
        self.replies = replies
        self.source = source
        self.recorded_scenario_id = recorded_scenario_id
        self.recorded_scenario_version = recorded_scenario_version
        self.recorded_tool_calls = list(recorded_tool_calls or [])
        self.calls = 0
        # Duck-typed attributes some CLI helpers read from real adapters.
        self.api_key = None
        self.api_base = None
        self.extra_headers: dict[str, str] = {}

    @classmethod
    def from_file(cls, path: Path) -> StubReplayAdapter:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            raise ValueError(f"cannot read replay file {path}: {err}") from err
        transcript = _find_transcript(payload)
        replies = [str(m.get("content") or "") for m in transcript if m.get("role") == "assistant" and m.get("content")]
        scenario_id = None
        scenario_version = None
        tool_calls: list[Any] = []
        if isinstance(payload, dict):
            run = payload.get("run") if isinstance(payload.get("run"), dict) else {}
            scenario_id = payload.get("scenario_id") or run.get("scenario_id")
            scenario_version = (
                payload.get("scenario_version_at_run")
                or payload.get("scenario_version")
                or run.get("scenario_version")
            )
            raw_calls = payload.get("tool_calls")
            if raw_calls is None:
                raw_calls = run.get("tool_calls")
            if isinstance(raw_calls, list):
                tool_calls = raw_calls
        return cls(
            replies,
            source=str(path),
            recorded_scenario_id=scenario_id,
            recorded_scenario_version=str(scenario_version) if scenario_version else None,
            recorded_tool_calls=tool_calls,
        )

    def execute_turn(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        settings: ModelSettings,
    ) -> ModelResponse:
        index = min(self.calls, len(self.replies) - 1)
        self.calls += 1
        return ModelResponse(content=self.replies[index], finish_reason="stop", usage={})
