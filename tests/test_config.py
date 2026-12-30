from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.config import Config, SETPOINT_MAX, SETPOINT_MIN


class ConfigTests(unittest.TestCase):
    def test_writes_and_scheduler_are_disabled_by_default(self) -> None:
        with patch.dict(os.environ, {"DOMOPOEL_MODE": "collector"}, clear=True):
            config = Config.from_env()
        self.assertFalse(config.allow_writes)
        self.assertFalse(config.scheduler_enabled)
        self.assertIsNone(config.thermostat_delta)

    def test_thermostat_delta_is_optional_and_validated(self) -> None:
        with patch.dict(
            os.environ,
            {"DOMOPOEL_MODE": "collector", "THERMOSTAT_DELTA": "2.5"},
            clear=True,
        ):
            config = Config.from_env()
        self.assertEqual(config.thermostat_delta, 2.5)
        for value in ("abc", "0", "10.5", "nan"):
            with self.subTest(value=value):
                with patch.dict(
                    os.environ,
                    {"DOMOPOEL_MODE": "collector", "THERMOSTAT_DELTA": value},
                    clear=True,
                ):
                    with self.assertRaises(ValueError):
                        Config.from_env()

    def test_api_token_is_required(self) -> None:
        with patch.dict(os.environ, {"DOMOPOEL_MODE": "api"}, clear=True):
            with self.assertRaises(ValueError):
                Config.from_env()

    def test_both_mode_is_accepted_with_an_api_token(self) -> None:
        with patch.dict(
            os.environ,
            {
                "DOMOPOEL_MODE": "both",
                "API_TOKEN": "test-token",
                "WEB_PASSWORD": "test-password",
            },
            clear=True,
        ):
            config = Config.from_env()
        self.assertEqual(config.mode, "both")

    def test_both_mode_requires_an_api_token(self) -> None:
        with patch.dict(os.environ, {"DOMOPOEL_MODE": "both"}, clear=True):
            with self.assertRaises(ValueError):
                Config.from_env()

    def test_web_password_is_required(self) -> None:
        with patch.dict(
            os.environ,
            {"DOMOPOEL_MODE": "api", "API_TOKEN": "test-token"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "WEB_PASSWORD"):
                Config.from_env()

    def test_setpoint_bounds_are_program_constants(self) -> None:
        self.assertEqual(SETPOINT_MIN, 5)
        self.assertEqual(SETPOINT_MAX, 28)

    def test_legacy_docker_setpoint_variables_are_ignored(self) -> None:
        with patch.dict(
            os.environ,
            {
                "DOMOPOEL_MODE": "collector",
                "SETPOINT_MIN": "0",
                "SETPOINT_MAX": "40",
            },
            clear=True,
        ):
            config = Config.from_env()
        self.assertEqual(config.mode, "collector")
        self.assertFalse(hasattr(config, "setpoint_min"))
        self.assertFalse(hasattr(config, "setpoint_max"))
        self.assertEqual((SETPOINT_MIN, SETPOINT_MAX), (5, 28))

    def test_invalid_boolean_is_refused(self) -> None:
        with patch.dict(os.environ, {"ALLOW_WRITES": "perhaps"}, clear=True):
            with self.assertRaises(ValueError):
                Config.from_env()


if __name__ == "__main__":
    unittest.main()
