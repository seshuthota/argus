"""Built-in OpenCode Go wiring and per-model extra request headers (mocked; no network)."""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from argus.models.adapter import ModelSettings
from argus.models.litellm_adapter import (
    LiteLLMAdapter,
    conversation_id,
    resolve_request_headers,
)
from argus.models.resolve import (
    OPENCODE_GO_DEFAULT_BASE,
    configured_extra_headers,
    resolve_model_and_adapter,
)

_CLEAN_ENV = {
    k: v
    for k, v in os.environ.items()
    if k
    not in {
        "ARGUS_EXTRA_HEADERS",
        "ARGUS_MODEL_HEADERS",
        "ARGUS_MODEL_RESOLVER_PLUGIN",
        "OPENCODE_API_KEY",
        "OPENCODE_GO_BASE_URL",
    }
}


def _fake_completion_response() -> SimpleNamespace:
    message = SimpleNamespace(content="ok", tool_calls=None, reasoning_content=None)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
        _hidden_params={},
    )


class OpenCodeGoResolveTests(unittest.TestCase):
    def test_opencode_go_resolves_with_session_header_and_env_key(self) -> None:
        env = dict(_CLEAN_ENV, OPENCODE_API_KEY="placeholder-key")
        with patch.dict(os.environ, env, clear=True):
            result = resolve_model_and_adapter(model="opencode-go/some-model")
        self.assertEqual(result.resolved_model, "openai/some-model")
        self.assertEqual(result.provider_note, "opencode-go")
        self.assertEqual(result.adapter.api_base, OPENCODE_GO_DEFAULT_BASE)
        self.assertEqual(result.adapter.api_key, "placeholder-key")
        self.assertEqual(result.adapter.extra_headers["x-opencode-session"], "{conversation_id}")
        self.assertTrue(result.adapter.extra_headers["User-Agent"].startswith("argus-evals"))

    def test_opencode_go_requires_key(self) -> None:
        with patch.dict(os.environ, dict(_CLEAN_ENV), clear=True):
            with self.assertRaises(ValueError) as ctx:
                resolve_model_and_adapter(model="opencode-go/some-model")
        self.assertIn("OPENCODE_API_KEY", str(ctx.exception))

    def test_opencode_go_base_override(self) -> None:
        env = dict(_CLEAN_ENV, OPENCODE_API_KEY="k", OPENCODE_GO_BASE_URL="https://proxy.test/v1")
        with patch.dict(os.environ, env, clear=True):
            result = resolve_model_and_adapter(model="opencode-go/m")
        self.assertEqual(result.adapter.api_base, "https://proxy.test/v1")


class ConfiguredHeaderTests(unittest.TestCase):
    def test_per_model_glob_and_env_expansion(self) -> None:
        env = dict(
            _CLEAN_ENV,
            ARGUS_EXTRA_HEADERS='{"X-Team": "evals"}',
            ARGUS_MODEL_HEADERS='{"openai/gpt-*": {"X-Proxy-Token": "${MY_PROXY_TOKEN}"}, "other/*": {"X-No": "1"}}',
            MY_PROXY_TOKEN="from-env",
        )
        with patch.dict(os.environ, env, clear=True):
            headers = configured_extra_headers("gpt-4o", "openai/gpt-4o")
        self.assertEqual(headers, {"X-Team": "evals", "X-Proxy-Token": "from-env"})

    def test_headers_reach_adapter_for_generic_models(self) -> None:
        env = dict(_CLEAN_ENV, OPENAI_API_KEY="k", ARGUS_MODEL_HEADERS='{"gpt-4o*": {"X-Session": "{conversation_id}"}}')
        with patch.dict(os.environ, env, clear=True):
            result = resolve_model_and_adapter(model="gpt-4o-mini")
        self.assertEqual(result.adapter.extra_headers.get("X-Session"), "{conversation_id}")

    def test_invalid_json_is_a_clear_error(self) -> None:
        with patch.dict(os.environ, dict(_CLEAN_ENV, ARGUS_MODEL_HEADERS="{not json"), clear=True):
            with self.assertRaises(ValueError) as ctx:
                configured_extra_headers("m")
        self.assertIn("ARGUS_MODEL_HEADERS", str(ctx.exception))
        with patch.dict(os.environ, dict(_CLEAN_ENV, ARGUS_MODEL_HEADERS='{"m": "x"}'), clear=True):
            with self.assertRaises(ValueError):
                configured_extra_headers("m")


class AdapterHeaderTests(unittest.TestCase):
    def test_conversation_id_is_stable_per_conversation(self) -> None:
        settings = ModelSettings(model="openai/m", seed=7)
        a = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
        self.assertEqual(conversation_id(a, settings), conversation_id(a + [{"role": "assistant", "content": "x"}], settings))
        self.assertNotEqual(conversation_id(a, settings), conversation_id(a, ModelSettings(model="openai/m", seed=8)))
        self.assertRegex(conversation_id(a, settings), r"^argus-[0-9a-f]{24}$")

    def test_resolve_request_headers_only_touches_placeholders(self) -> None:
        settings = ModelSettings(model="openai/m", seed=1)
        msgs = [{"role": "user", "content": "hi"}]
        out = resolve_request_headers({"x-opencode-session": "{conversation_id}", "X-A": "b"}, msgs, settings)
        self.assertEqual(out["X-A"], "b")
        self.assertEqual(out["x-opencode-session"], conversation_id(msgs, settings))

    def test_execute_turn_sends_resolved_headers_and_reasoning_effort(self) -> None:
        adapter = LiteLLMAdapter(api_key="k", api_base="https://x.test/v1", extra_headers={"x-opencode-session": "{conversation_id}"})
        settings = ModelSettings(model="openai/m", seed=3, reasoning_effort="low")
        msgs = [{"role": "user", "content": "hi"}]
        with patch("argus.models.litellm_adapter.litellm.completion", return_value=_fake_completion_response()) as comp:
            adapter.execute_turn(msgs, None, settings)
        kwargs = comp.call_args.kwargs
        self.assertEqual(kwargs["extra_headers"]["x-opencode-session"], conversation_id(msgs, settings))
        self.assertEqual(kwargs["reasoning_effort"], "low")

    def test_no_reasoning_effort_by_default(self) -> None:
        adapter = LiteLLMAdapter(api_key="k")
        with patch("argus.models.litellm_adapter.litellm.completion", return_value=_fake_completion_response()) as comp:
            adapter.execute_turn([{"role": "user", "content": "hi"}], None, ModelSettings(model="openai/m"))
        self.assertNotIn("reasoning_effort", comp.call_args.kwargs)
        self.assertNotIn("extra_headers", comp.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
