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

    def test_invalid_boolean_is_refused(self) -> None:
        with patch.dict(os.environ, {"ALLOW_WRITES": "perhaps"}, clear=True):
            with self.assertRaises(ValueError):
                Config.from_env()


if __name__ == "__main__":
    unittest.main()
