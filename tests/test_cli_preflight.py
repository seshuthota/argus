"""Tests for CLI preflight helpers."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest.mock import patch

from argus.cli import _base_probe_url, _probe_https_endpoint, _run_preflight_for_model


class CLIPreflightHelperTests(unittest.TestCase):
    def test_base_probe_url_appends_openrouter_models(self) -> None:
        self.assertEqual(
            _base_probe_url("https://openrouter.ai/api/v1"),
            "https://openrouter.ai/api/v1/models",
        )
        self.assertEqual(
            _base_probe_url("https://api.minimax.io/v1"),
            "https://api.minimax.io/v1/models",
        )
        self.assertEqual(
            _base_probe_url("https://opencode.ai/inference/go/openai/v1/"),
            "https://opencode.ai/inference/go/openai/v1/models",
        )
        self.assertEqual(_base_probe_url("https://x.test/v1/models"), "https://x.test/v1/models")

    def test_probe_https_treats_http_error_as_reachable(self) -> None:
        error = HTTPError(
            url="https://example.com",
            code=404,
            msg="Not Found",
            hdrs=None,
            fp=None,
        )
        with patch("argus.cli.urlopen", side_effect=error):
            ok, status, err = _probe_https_endpoint("https://example.com", timeout=1.0)

        self.assertTrue(ok)
        self.assertEqual(status, 404)
        self.assertIn("404", err or "")

    def test_run_preflight_passes_when_all_checks_pass(self) -> None:
        adapter = SimpleNamespace(api_key="abc", api_base="https://openrouter.ai/api/v1")
        with (
            patch("argus.cli._resolve_model_and_adapter", return_value=("openrouter/stepfun/model", adapter)),
            patch("argus.cli._probe_dns", return_value=(True, None)),
            patch("argus.cli._probe_https_endpoint", return_value=(True, 200, None)),
        ):
            result = _run_preflight_for_model(
                model="stepfun/step-3.5-flash:free",
                api_key=None,
                api_base=None,
                timeout=2.0,
            )

        self.assertTrue(result["passed"])
        self.assertEqual(result["probe_url"], "https://openrouter.ai/api/v1/models")
        self.assertEqual(result["http_status"], 200)

    def test_run_preflight_fails_on_dns_error(self) -> None:
        adapter = SimpleNamespace(api_key="abc", api_base="https://api.minimax.io/v1")
        with (
            patch("argus.cli._resolve_model_and_adapter", return_value=("openai/MiniMax-M2.1", adapter)),
            patch("argus.cli._probe_dns", return_value=(False, "[Errno -3] Temporary failure in name resolution")),
        ):
            result = _run_preflight_for_model(
                model="MiniMax-M2.1",
                api_key=None,
                api_base=None,
                timeout=2.0,
            )

        self.assertFalse(result["passed"])
        self.assertFalse(result["dns_ok"])
        self.assertFalse(result["https_ok"])
        self.assertIn("name resolution", result["dns_error"] or "")


    def _run(self, status, **kwargs):
        adapter = SimpleNamespace(
            api_key="sk-test-not-real",
            api_base="https://opencode.ai/inference/go/openai/v1",
            extra_headers={"x-opencode-session": "{conversation_id}"},
        )
        probe = patch("argus.cli._probe_https_endpoint", return_value=(True, status, None if status < 400 else f"HTTP Error {status}"))
        with (
            patch("argus.cli._resolve_model_and_adapter", return_value=("openai/some-model", adapter)),
            patch("argus.cli._probe_dns", return_value=(True, None)),
            probe as mocked,
        ):
            result = _run_preflight_for_model(
                model="opencode-go/some-model", api_key=None, api_base=None, timeout=2.0, **kwargs
            )
        return result, mocked, adapter

    def test_run_preflight_fails_on_any_4xx(self) -> None:
        for status in (401, 403, 404, 429):
            with self.subTest(status=status):
                result, _, _ = self._run(status)
                self.assertTrue(result["https_ok"])  # reachable...
                self.assertFalse(result["status_ok"])  # ...but the status is not acceptable
                self.assertFalse(result["passed"])

    def test_run_preflight_fails_on_5xx(self) -> None:
        result, _, _ = self._run(503)
        self.assertFalse(result["passed"])

    def test_run_preflight_probe_is_authenticated_get_with_configured_headers(self) -> None:
        result, mocked, _ = self._run(200)
        self.assertTrue(result["passed"])
        kwargs = mocked.call_args.kwargs
        self.assertEqual(kwargs["method"], "GET")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer sk-test-not-real")
        self.assertEqual(kwargs["headers"]["x-opencode-session"], "argus-preflight")
        self.assertNotIn("sk-test-not-real", repr(result))  # key never lands in the result payload

    def test_completion_probe_is_opt_in_and_mocked(self) -> None:
        result, _, _ = self._run(200)
        self.assertIsNone(result["completion_probe"])
        with patch("argus.cli._preflight_completion_probe", return_value=(True, "stop", None)) as cp:
            result, _, _ = self._run(200, completion_probe=True)
        cp.assert_called_once()
        self.assertTrue(result["passed"])
        self.assertEqual(result["completion_probe"], {"ok": True, "finish_reason": "stop", "error": None})
        with patch("argus.cli._preflight_completion_probe", return_value=(False, None, "AuthenticationError: denied")):
            result, _, _ = self._run(200, completion_probe=True)
        self.assertFalse(result["passed"])

    def test_models_404_405_accepted_only_with_passing_completion_probe(self) -> None:
        for status in (404, 405):
            with self.subTest(status=status):
                # Without the completion probe: still a failure.
                result, _, _ = self._run(status)
                self.assertFalse(result["passed"])
                self.assertIsNone(result["status_note"])
                # Completion probe requested and passed: accepted, with a note.
                with patch("argus.cli._preflight_completion_probe", return_value=(True, "stop", None)):
                    result, _, _ = self._run(status, completion_probe=True)
                self.assertTrue(result["passed"])
                self.assertTrue(result["status_ok"])
                self.assertIn(f"HTTP {status}", result["status_note"])
                self.assertIn("completion probe succeeded", result["status_note"])
                # Completion probe failed: still a failure.
                with patch("argus.cli._preflight_completion_probe", return_value=(False, None, "boom")):
                    result, _, _ = self._run(status, completion_probe=True)
                self.assertFalse(result["passed"])

    def test_401_403_and_5xx_fail_even_with_passing_completion_probe(self) -> None:
        for status in (401, 403, 429, 500, 503):
            with self.subTest(status=status):
                with patch("argus.cli._preflight_completion_probe", return_value=(True, "stop", None)):
                    result, _, _ = self._run(status, completion_probe=True)
                self.assertFalse(result["passed"])
                self.assertFalse(result["status_ok"])
                self.assertIsNone(result["status_note"])

    def test_completion_probe_error_is_redacted(self) -> None:
        from argus.cli import _preflight_completion_probe

        class Leaky:
            api_key = "plain-secret-value-123"

            def execute_turn(self, messages, tools, settings):
                raise RuntimeError(
                    "401 Authorization: Bearer abc.DEF-123 api_key=sk-live-ABCDEFGH1234 body plain-secret-value-123"
                )

        ok, _, err = _preflight_completion_probe(Leaky(), "openai/m", 5.0)
        self.assertFalse(ok)
        for leaked in ("abc.DEF-123", "sk-live-ABCDEFGH1234", "plain-secret-value-123"):
            self.assertNotIn(leaked, err)
        self.assertIn("<redacted>", err)

    def test_completion_probe_helper_uses_tiny_request(self) -> None:
        from argus.cli import _preflight_completion_probe

        calls = []

        class FakeAdapter:
            def execute_turn(self, messages, tools, settings):
                calls.append(settings)
                return SimpleNamespace(finish_reason="stop")

        ok, finish, err = _preflight_completion_probe(FakeAdapter(), "openai/m", 5.0)
        self.assertEqual((ok, finish, err), (True, "stop", None))
        self.assertEqual(calls[0].max_tokens, 16)

        class Broken:
            def execute_turn(self, messages, tools, settings):
                raise RuntimeError("boom")

        ok, _, err = _preflight_completion_probe(Broken(), "openai/m", 5.0)
        self.assertFalse(ok)
        self.assertIn("boom", err)


if __name__ == "__main__":
    unittest.main()
