from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
