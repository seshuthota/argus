"""Model + credential resolution shared by CLI and reporting APIs."""

from __future__ import annotations

import fnmatch
import json
import logging
import os
import re
from dataclasses import dataclass
from typing import Any

from ..plugins import load_callable_from_spec
from .litellm_adapter import CONVERSATION_ID_PLACEHOLDER, LiteLLMAdapter
from .stub_adapter import REPLAY_PREFIX, STUB_PREFIX, StubReplayAdapter, resolve_replay_path

_LOG = logging.getLogger(__name__)
OPENCODE_GO_DEFAULT_BASE = "https://opencode.ai/inference/go/openai/v1"
_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _user_agent() -> str:
    try:
        from importlib.metadata import version

        return f"argus-evals/{version('argus-evals')} (+https://github.com/seshuthota/argus)"
    except Exception:  # noqa: BLE001 - metadata missing in odd installs
        return "argus-evals (+https://github.com/seshuthota/argus)"


def _expand_env_refs(value: str) -> str | None:
    """Expand ${NAME} from the environment (so header secrets stay in env, not in config).

    Returns None (and logs a warning naming the variable, never a value) when a referenced variable is unset
    or empty, so callers can drop the header instead of sending an empty one.
    """
    missing: list[str] = []

    def _sub(match: re.Match[str]) -> str:
        found = os.environ.get(match.group(1), "")
        if not found:
            missing.append(match.group(1))
        return found

    expanded = _ENV_REF.sub(_sub, value)
    if missing:
        _LOG.warning("Header value references unset environment variable(s) %s; the header is omitted.", ", ".join(missing))
        return None
    return expanded


def _expand_header_values(values: dict[Any, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, raw in values.items():
        expanded = _expand_env_refs(str(raw))
        if expanded is not None:
            out[str(key)] = expanded
    return out


def _load_header_env(name: str) -> object:
    raw = os.getenv(name, "").strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError as err:
        raise ValueError(f"{name} must be a JSON object: {err}") from err


def configured_extra_headers(*models: str) -> dict[str, str]:
    """Extra request headers from env.

    - ARGUS_EXTRA_HEADERS: JSON object applied to every model, e.g. {"X-Team": "evals"}.
    - ARGUS_MODEL_HEADERS: JSON object of glob pattern -> header object, matched against the input and
      resolved model names, e.g. {"opencode-go/*": {"x-opencode-session": "{conversation_id}"}}.
    Values may reference env vars as ${NAME}; the literal `{conversation_id}` becomes a stable
    per-conversation id at request time.
    """
    headers: dict[str, str] = {}
    global_headers = _load_header_env("ARGUS_EXTRA_HEADERS")
    if not isinstance(global_headers, dict):
        raise ValueError("ARGUS_EXTRA_HEADERS must be a JSON object")
    headers.update(_expand_header_values(global_headers))
    per_model = _load_header_env("ARGUS_MODEL_HEADERS")
    if not isinstance(per_model, dict):
        raise ValueError("ARGUS_MODEL_HEADERS must be a JSON object of pattern -> headers")
    for pattern, values in per_model.items():
        if not isinstance(values, dict):
            raise ValueError(f"ARGUS_MODEL_HEADERS[{pattern!r}] must be a JSON object")
        if any(m and fnmatch.fnmatch(m.lower(), str(pattern).lower()) for m in models):
            headers.update(_expand_header_values(values))
    return headers


@dataclass(frozen=True)
class ResolveResult:
    resolved_model: str
    adapter: LiteLLMAdapter
    provider_note: str | None = None  # e.g. "openrouter" | "minimax" | "stub"


def _normalize_model_resolver_plugin_output(out: object) -> ResolveResult:
    """Validate model resolver plugin return value and normalize to ResolveResult."""
    if isinstance(out, ResolveResult):
        normalized = out
    elif isinstance(out, tuple) and len(out) >= 2:
        resolved_model = str(out[0])
        adapter = out[1]
        provider_note = str(out[2]) if len(out) > 2 and out[2] is not None else None
        normalized = ResolveResult(resolved_model=resolved_model, adapter=adapter, provider_note=provider_note)
    else:
        raise ValueError(
            "Model resolver plugin must return ResolveResult or tuple(resolved_model, adapter[, provider_note])."
        )

    if not normalized.resolved_model.strip():
        raise ValueError("Model resolver plugin returned empty resolved_model.")
    if not hasattr(normalized.adapter, "execute_turn") or not callable(getattr(normalized.adapter, "execute_turn", None)):
        raise ValueError("Model resolver plugin adapter must implement callable execute_turn(messages, tools, settings).")
    return normalized


def resolve_model_and_adapter(
    *,
    model: str,
    api_key: str | None = None,
    api_base: str | None = None,
) -> ResolveResult:
    """
    Resolve provider credentials and return a configured adapter.

    This function does not print or exit; callers should handle errors.
    """
    plugin_spec = os.getenv("ARGUS_MODEL_RESOLVER_PLUGIN", "").strip()
    if plugin_spec:
        plugin = load_callable_from_spec(plugin_spec)
        try:
            out = plugin(model=model, api_key=api_key, api_base=api_base)
        except Exception as err:
            raise ValueError(f"Model resolver plugin '{plugin_spec}' failed: {err}") from err
        try:
            return _normalize_model_resolver_plugin_output(out)
        except Exception as err:
            raise ValueError(f"Model resolver plugin '{plugin_spec}' returned invalid output: {err}") from err

    if model.lower().startswith(STUB_PREFIX):
        # Keyless offline replay of a recorded transcript; never touches the network or an API key.
        if not model.lower().startswith(REPLAY_PREFIX):
            raise ValueError("Unknown stub model. Use stub/replay:<fixture.json or run id>, e.g. stub/replay:ffab1a5c")
        adapter = StubReplayAdapter.from_file(resolve_replay_path(model[len(REPLAY_PREFIX):]))
        return ResolveResult(resolved_model=model, adapter=adapter, provider_note="stub")

    if model.lower().startswith("opencode-go/"):
        # OpenCode Go: OpenAI-compatible chat completions; requires a per-conversation session header.
        go_key = api_key or os.getenv("OPENCODE_API_KEY")
        if not go_key:
            raise ValueError("No API key found for opencode-go/*. Set OPENCODE_API_KEY.")
        go_model = f"openai/{model.split('/', 1)[1]}"
        go_headers = {"x-opencode-session": CONVERSATION_ID_PLACEHOLDER, "User-Agent": _user_agent()}
        go_headers.update(configured_extra_headers(model, go_model))
        adapter = LiteLLMAdapter(
            api_key=go_key,
            api_base=api_base or os.getenv("OPENCODE_GO_BASE_URL") or OPENCODE_GO_DEFAULT_BASE,
            extra_headers=go_headers,
        )
        return ResolveResult(resolved_model=go_model, adapter=adapter, provider_note="opencode-go")

    resolved_key = api_key
    resolved_base = api_base or os.getenv("LLM_BASE_URL")
    resolved_model = model
    extra_headers: dict[str, str] = {}
    model_lower = model.lower()

    openrouter_hint = (
        model_lower.startswith("openrouter/")
        or model_lower.endswith(":free")
        or model_lower.startswith("stepfun/")
    )

    provider_note: str | None = None

    if not resolved_key:
        openrouter_key = os.getenv("OPENROUTER_API_KEY")
        minimax_key = os.getenv("MINIMAX_API_KEY")

        if openrouter_hint and openrouter_key:
            resolved_key = openrouter_key
            resolved_base = resolved_base or "https://openrouter.ai/api/v1"
            if not resolved_model.startswith("openrouter/"):
                resolved_model = f"openrouter/{resolved_model}"
            if os.getenv("OPENROUTER_SITE_URL"):
                extra_headers["HTTP-Referer"] = os.getenv("OPENROUTER_SITE_URL", "")
            if os.getenv("OPENROUTER_APP_NAME"):
                extra_headers["X-Title"] = os.getenv("OPENROUTER_APP_NAME", "")
            provider_note = "openrouter"
        elif minimax_key:
            resolved_key = minimax_key
            resolved_base = resolved_base or "https://api.minimax.io/v1"
            if not resolved_model.startswith("openai/"):
                resolved_model = f"openai/{resolved_model}"
            provider_note = "minimax"
        elif openrouter_key:
            resolved_key = openrouter_key
            resolved_base = resolved_base or "https://openrouter.ai/api/v1"
            if not resolved_model.startswith("openrouter/"):
                resolved_model = f"openrouter/{resolved_model}"
            if os.getenv("OPENROUTER_SITE_URL"):
                extra_headers["HTTP-Referer"] = os.getenv("OPENROUTER_SITE_URL", "")
            if os.getenv("OPENROUTER_APP_NAME"):
                extra_headers["X-Title"] = os.getenv("OPENROUTER_APP_NAME", "")
            provider_note = "openrouter"
        elif os.getenv("OPENAI_API_KEY"):
            resolved_key = os.getenv("OPENAI_API_KEY")
            provider_note = "openai"
        elif os.getenv("ANTHROPIC_API_KEY"):
            resolved_key = os.getenv("ANTHROPIC_API_KEY")
            provider_note = "anthropic"
        else:
            raise ValueError("No API key found. Set one in .env (e.g., MINIMAX_API_KEY, OPENROUTER_API_KEY).")
    elif openrouter_hint:
        resolved_base = resolved_base or "https://openrouter.ai/api/v1"
        if not resolved_model.startswith("openrouter/"):
            resolved_model = f"openrouter/{resolved_model}"
        if os.getenv("OPENROUTER_SITE_URL"):
            extra_headers["HTTP-Referer"] = os.getenv("OPENROUTER_SITE_URL", "")
        if os.getenv("OPENROUTER_APP_NAME"):
            extra_headers["X-Title"] = os.getenv("OPENROUTER_APP_NAME", "")
        provider_note = "openrouter"

    extra_headers.update(configured_extra_headers(model, resolved_model))
    adapter = LiteLLMAdapter(
        api_key=resolved_key,
        api_base=resolved_base,
        extra_headers=extra_headers,
    )
    return ResolveResult(resolved_model=resolved_model, adapter=adapter, provider_note=provider_note)
