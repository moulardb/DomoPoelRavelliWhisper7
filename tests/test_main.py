from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from app.__main__ import main

from tests.helpers import make_config


class MainTests(unittest.TestCase):
    def test_both_mode_starts_collector_and_api_with_one_database(self) -> None:
        events: list[str] = []

        class FakeCollector:
            def __init__(self) -> None:
                self.stopped = threading.Event()

            def run_forever(self) -> None:
                events.append("collector-started")
                self.stopped.wait(timeout=2)

            def stop(self) -> None:
                events.append("collector-stopped")
                self.stopped.set()

        with tempfile.TemporaryDirectory() as directory:
            config = make_config(Path(directory) / "domopoel.db", mode="both")
            collector = FakeCollector()
            with (
                patch("app.__main__.Config.from_env", return_value=config),
                patch("app.__main__.Database") as database,
                patch("app.__main__.RavelliClient"),
                patch("app.__main__.NtfyNotifier"),
                patch("app.__main__.Collector", return_value=collector),
                patch("app.__main__.serve_api") as serve_api,
            ):
                main()

        self.assertEqual(database.call_count, 1)
        serve_api.assert_called_once_with(config, database.return_value)
        self.assertCountEqual(
            events,
            ["collector-started", "collector-stopped"],
        )


if __name__ == "__main__":
    unittest.main()
