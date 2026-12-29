from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app.db import Database
from app.models import StoveState, measurement_record

from tests.helpers import fixture


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temporary.name) / "domopoel.db")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def record(self) -> dict:
        state = StoveState.from_payload(fixture("model8_category2.json"))
        return measurement_record(state, fixture("model8_status.json"), "2026-12-21T19:21:00+00:00")

    def test_measurement_roundtrip(self) -> None:
        measurement_id = self.database.insert_measurement(self.record())
        self.assertGreater(measurement_id, 0)
        latest = self.database.latest_measurement()
        self.assertEqual(latest["ambient_temperature"], 18.0)
        self.assertEqual(latest["setpoint"], 21)
        self.assertIsInstance(latest["raw_json"], dict)
        self.assertEqual(len(self.database.list_measurements()), 1)

    def test_alarm_is_deduplicated_then_cleared(self) -> None:
        first = self.database.raise_alarm("stove", 7, "AL7")
        second = self.database.raise_alarm("stove", 7, "AL7")
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        self.assertEqual(len(self.database.list_alarms(active_only=True)), 1)
        cleared = self.database.clear_active_alarms("stove")
        self.assertEqual(len(cleared), 1)
        self.assertEqual(self.database.list_alarms(active_only=True), [])

    def test_interrupted_command_is_not_pending_again(self) -> None:
        command_id = self.database.create_command("setpoint", {"temperature": 20})
        self.database.update_command(command_id, "sending", "write_started")
        self.assertEqual(self.database.recover_interrupted_commands(), [command_id])
        command = self.database.list_commands()[0]
        self.assertEqual(command["status"], "unknown")
        self.assertEqual(self.database.pending_commands(), [])

    def test_schedule_roundtrip_and_delete(self) -> None:
        schedule_id = self.database.create_schedule("Matin", [1, 2, 3], 360, 480, 21, 10)
        schedule = self.database.list_schedules()[0]
        self.assertEqual(schedule["id"], schedule_id)
        self.assertEqual(schedule["weekdays"], [1, 2, 3])
        self.assertTrue(schedule["enabled"])
        self.assertTrue(self.database.delete_schedule(schedule_id))
        self.assertEqual(self.database.list_schedules(), [])

    def test_initialize_retries_a_locked_database(self) -> None:
        path = Path(self.temporary.name) / "locked.db"
        real_connect = Database._connect
        attempts = 0

        def connect_with_one_lock(instance: Database) -> sqlite3.Connection:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise sqlite3.OperationalError("database is locked")
            return real_connect(instance)

        with patch.object(Database, "_connect", connect_with_one_lock):
            database = Database(path)

        self.assertEqual(attempts, 2)
        self.assertIsNone(database.latest_measurement())

    def test_initialize_does_not_retry_other_sqlite_errors(self) -> None:
        path = Path(self.temporary.name) / "invalid.db"
        with patch.object(
            Database,
            "_connect",
            side_effect=sqlite3.OperationalError("disk I/O error"),
        ) as connect:
            with self.assertRaises(sqlite3.OperationalError):
                Database(path)
        self.assertEqual(connect.call_count, 1)

    def test_concurrent_initialize(self) -> None:
        path = Path(self.temporary.name) / "concurrent.db"
        barrier = threading.Barrier(2)

        def initialize() -> Database:
            barrier.wait()
            return Database(path)

        with ThreadPoolExecutor(max_workers=2) as executor:
            databases = list(executor.map(lambda _: initialize(), range(2)))

        self.assertEqual(len(databases), 2)
        self.assertIsNone(databases[0].latest_measurement())


if __name__ == "__main__":
    unittest.main()
