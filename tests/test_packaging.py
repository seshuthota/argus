"""Packaging guards: package data ships inside `argus`, and the core CLI has no hard web dependency."""

from __future__ import annotations

import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

import argus
from argus import schema_validator
from argus.evaluators import macros

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_ROOT = Path(argus.__file__).resolve().parent


class PackagingTests(unittest.TestCase):
    def test_lock_covers_all_extras(self) -> None:
        """requirements.txt is compiled with --all-extras: every declared dependency must be pinned in it."""
        import re

        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        project = data["project"]
        declared = list(project["dependencies"])
        for extra_deps in project.get("optional-dependencies", {}).values():
            declared.extend(extra_deps)
        lock = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
        pinned = {m.group(1).lower().replace("_", "-") for m in re.finditer(r"^([A-Za-z0-9_.\-]+)==", lock, re.M)}
        for req in declared:
            name = re.split(r"[<>=!~\[; ]", req, maxsplit=1)[0].lower().replace("_", "-")
            self.assertIn(name, pinned, f"{name} (from pyproject) is missing from requirements.txt")

    def test_schema_lives_inside_package(self) -> None:
        self.assertTrue(schema_validator.SCHEMA_PATH.is_file())
        self.assertEqual(schema_validator.SCHEMA_PATH.resolve().parent.parent, PKG_ROOT)
        self.assertIn("properties", schema_validator.load_schema())

    def test_macro_file_lives_inside_package(self) -> None:
        self.assertTrue(macros.MACRO_FILE.is_file())
        self.assertEqual(macros.MACRO_FILE.resolve().parent.parent, PKG_ROOT)

    def test_pyproject_declares_package_data_and_entry_point(self) -> None:
        data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["name"], "argus-evals")
        self.assertEqual(data["project"]["scripts"]["argus"], "argus.cli:cli")
        package_data = data["tool"]["setuptools"]["package-data"]["argus"]
        for pattern in ("schemas/*.json", "evaluators/*.yaml", "reporting/templates/*", "reporting/static/**/*"):
            self.assertIn(pattern, package_data)

    def test_cli_imports_without_web_extra(self) -> None:
        # Simulate an install without fastapi/uvicorn: importing the CLI must still work.
        code = (
            "import sys\n"
            "sys.modules['fastapi'] = None\n"
            "sys.modules['uvicorn'] = None\n"
            "import argus.cli\n"
            "assert 'argus.reporting.explorer' not in sys.modules\n"
        )
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=REPO_ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
