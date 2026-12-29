from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.config import Config


class ConfigTests(unittest.TestCase):
    def test_writes_and_scheduler_are_disabled_by_default(self) -> None:
        with patch.dict(os.environ, {"DOMOPOEL_MODE": "collector"}, clear=True):
            config = Config.from_env()
        self.assertFalse(config.allow_writes)
        self.assertFalse(config.scheduler_enabled)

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

    def test_default_setpoint_bounds_are_five_to_twenty_eight(self) -> None:
        with patch.dict(os.environ, {"DOMOPOEL_MODE": "collector"}, clear=True):
            config = Config.from_env()
        self.assertEqual(config.setpoint_min, 5)
        self.assertEqual(config.setpoint_max, 28)

    def test_unsafe_setpoint_bounds_are_refused(self) -> None:
        for environment in (
            {"SETPOINT_MIN": "-1"},
            {"SETPOINT_MIN": "0"},
            {"SETPOINT_MAX": "29"},
            {"SETPOINT_MIN": "27", "SETPOINT_MAX": "40"},
        ):
            with self.subTest(environment=environment):
                with patch.dict(os.environ, environment, clear=True):
                    with self.assertRaisesRegex(ValueError, r"5\.\.28"):
                        Config.from_env()

    def test_invalid_boolean_is_refused(self) -> None:
        with patch.dict(os.environ, {"ALLOW_WRITES": "perhaps"}, clear=True):
            with self.assertRaises(ValueError):
                Config.from_env()


if __name__ == "__main__":
    unittest.main()
