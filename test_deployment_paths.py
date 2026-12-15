"""Tests for configurable Project Bonneville data paths."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parent


class DeploymentPathTests(unittest.TestCase):
    """Verify default and deployment-specific data paths."""

    def run_path_check(self, module_name, constant_name, overrides):
        """Import a module in a fresh process and inspect its path."""
        environment = os.environ.copy()

        # Remove inherited Bonneville overrides for predictable tests.
        environment.pop("BONNEVILLE_DIAGNOSTIC_LOG_FILE", None)
        environment.pop("BONNEVILLE_RECORDS_FILE", None)
        environment.update(overrides)

        result = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    f"from {module_name} import {constant_name}; "
                    f"print({constant_name})"
                ),
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )

        return Path(result.stdout.strip())

    def test_diagnostic_log_uses_default_path(self):
        actual = self.run_path_check(
            "diagnostics",
            "DIAGNOSTIC_LOG_FILE",
            {},
        )

        expected = PROJECT_ROOT / "test_vehicle_diagnostics.log"
        self.assertEqual(actual, expected)

    def test_diagnostic_log_honours_environment_override(self):
        with tempfile.TemporaryDirectory() as directory:
            expected = Path(directory) / "diagnostics.log"

            actual = self.run_path_check(
                "diagnostics",
                "DIAGNOSTIC_LOG_FILE",
                {
                    "BONNEVILLE_DIAGNOSTIC_LOG_FILE": str(expected),
                },
            )

            self.assertEqual(actual, expected)
            self.assertFalse(expected.exists())

    def test_records_use_default_path(self):
        actual = self.run_path_check(
            "records",
            "RECORDS_FILE",
            {},
        )

        expected = PROJECT_ROOT / "historical_records.json"
        self.assertEqual(actual, expected)

    def test_records_honour_environment_override(self):
        with tempfile.TemporaryDirectory() as directory:
            expected = Path(directory) / "historical_records.json"

            actual = self.run_path_check(
                "records",
                "RECORDS_FILE",
                {
                    "BONNEVILLE_RECORDS_FILE": str(expected),
                },
            )

            self.assertEqual(actual, expected)
            self.assertFalse(expected.exists())


if __name__ == "__main__":
    unittest.main()