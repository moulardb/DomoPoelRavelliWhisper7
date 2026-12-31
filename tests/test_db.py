from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.db import Database
from app.models import StoveState, measurement_record

from tests.helpers import fixture


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temporary.name) / "domopoel.db")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def record(self, captured_at: str = "2026-12-21T19:21:00+00:00") -> dict:
        state = StoveState.from_payload(fixture("model8_category2.json"))
        return measurement_record(state, fixture("model8_status.json"), captured_at)

    def test_poll_interval_defaults_and_persists(self) -> None:
        self.assertEqual(self.database.get_poll_interval(), 30)
        self.database.set_poll_interval(1)
        self.assertEqual(self.database.get_poll_interval(), 1)
        self.database.set_poll_interval(60)
        reopened = Database(self.database.path)
        self.assertEqual(reopened.get_poll_interval(), 60)

    def test_poll_interval_validation(self) -> None:
        for value in (0, -1, 61, 1.5, "30", True, None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.database.set_poll_interval(value)
        self.assertEqual(self.database.get_poll_interval(), 30)

    def test_measurement_roundtrip(self) -> None:
        measurement_id = self.database.insert_measurement(self.record())
        self.assertGreater(measurement_id, 0)
        latest = self.database.latest_measurement()
        self.assertEqual(latest["ambient_temperature"], 18.0)
        self.assertEqual(latest["setpoint"], 21)
        self.assertIsInstance(latest["raw_json"], dict)
        self.assertEqual(len(self.database.list_measurements()), 1)

    def test_pellet_measurements_include_one_previous_and_lean_fields(self) -> None:
        timestamps = [
            "2026-08-31T23:58:00+00:00",
            "2026-08-31T23:59:00+00:00",
            "2026-09-01T00:00:00+00:00",
            "2026-09-01T00:05:00+00:00",
            "2026-09-02T00:00:00+00:00",
        ]
        for captured_at in timestamps:
            self.database.insert_measurement(self.record(captured_at))

        rows = self.database.list_pellet_measurements(
            "2026-09-01T00:00:00+00:00",
            "2026-09-02T00:00:00+00:00",
        )
        self.assertEqual(
            [row["captured_at"] for row in rows],
            timestamps[1:4],
        )
        self.assertEqual(
            set(rows[0]),
            {"id", "captured_at", "status", "power", "alarm_code", "alarm_text"},
        )
        self.assertEqual(
            self.database.pellet_measurement_range(),
            (timestamps[0], timestamps[-1]),
        )

    def test_auto_vacuum_is_enabled(self) -> None:
        with self.database._connect() as connection:
            mode = connection.execute("PRAGMA auto_vacuum").fetchone()[0]
        self.assertEqual(mode, 1)

    def test_existing_database_is_migrated_to_auto_vacuum(self) -> None:
        path = Path(self.temporary.name) / "legacy.db"
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE legacy (id INTEGER)")
        connection.execute("INSERT INTO legacy VALUES (1)")
        connection.commit()
        connection.close()

        database = Database(path)

        with database._connect() as connection:
            mode = connection.execute("PRAGMA auto_vacuum").fetchone()[0]
            preserved = connection.execute("SELECT COUNT(*) FROM legacy").fetchone()[0]
        self.assertEqual(mode, 1)
        self.assertEqual(preserved, 1)

    def test_downsample_keeps_last_five_minute_point_and_current_day(self) -> None:
        timestamps = [
            "2026-12-21T23:58:00+00:00",
            "2026-12-21T23:59:00+00:00",
            "2026-12-22T00:01:00+00:00",
            "2026-12-22T00:04:00+00:00",
            "2026-12-22T00:05:00+00:00",
            "2026-12-22T00:09:00+00:00",
            "2026-12-22T00:10:00+00:00",
            "2026-12-22T23:30:00+00:00",
            "2026-12-22T23:31:00+00:00",
        ]
        for index, captured_at in enumerate(timestamps):
            record = self.record(captured_at)
            record["ambient_temperature"] = float(index)
            self.database.insert_measurement(record)
        self.database.raise_alarm("stove", 7, "AL7")
        self.database.create_command("setpoint", {"temperature": 21})

        deleted = self.database.downsample_measurements_before(
            date(2026, 12, 23), ZoneInfo("Europe/Paris")
        )

        self.assertEqual(deleted, 3)
        wal_path = Path(str(self.database.path) + "-wal")
        self.assertTrue(not wal_path.exists() or wal_path.stat().st_size == 0)
        measurements = self.database.list_measurements()
        remaining = {item["captured_at"]: item for item in measurements}
        self.assertEqual(
            set(remaining),
            {
                "2026-12-21T23:59:00+00:00",
                "2026-12-22T00:04:00+00:00",
                "2026-12-22T00:09:00+00:00",
                "2026-12-22T00:10:00+00:00",
                "2026-12-22T23:30:00+00:00",
                "2026-12-22T23:31:00+00:00",
            },
        )
        self.assertEqual(remaining["2026-12-21T23:59:00+00:00"]["ambient_temperature"], 1.0)
        self.assertEqual(remaining["2026-12-22T00:04:00+00:00"]["ambient_temperature"], 3.0)
        self.assertEqual(remaining["2026-12-22T00:09:00+00:00"]["ambient_temperature"], 5.0)
        self.assertEqual(len(self.database.list_alarms()), 1)
        self.assertEqual(len(self.database.list_commands()), 1)
        second = self.database.downsample_measurements_before(
            date(2026, 12, 23), ZoneInfo("Europe/Paris")
        )
        self.assertEqual(second, 0)

    def test_thermostat_off_is_atomic_and_pending_command_is_unique(self) -> None:
        self.assertFalse(self.database.thermostat_state()["enabled"])
        self.database.set_thermostat_enabled(True)
        self.database.set_thermostat_start_blocked(True)
        command_id = self.database.create_thermostat_command(False)
        self.assertFalse(self.database.thermostat_state()["enabled"])
        self.assertFalse(self.database.thermostat_state()["start_blocked"])
        command = self.database.latest_thermostat_command()
        self.assertEqual(command["id"], command_id)
        self.assertEqual(command["payload"], {"enabled": False, "source": "api"})
        with self.assertRaisesRegex(ValueError, "already pending"):
            self.database.create_thermostat_command(True)

    def test_manual_on_arms_and_automation_cannot_override_off(self) -> None:
        self.database.set_thermostat_start_blocked(True)
        command_id = self.database.create_thermostat_command(True)
        state = self.database.thermostat_state()
        self.assertTrue(state["enabled"])
        self.assertFalse(state["start_blocked"])
        self.assertEqual(self.database.latest_thermostat_command()["id"], command_id)

        off_id = self.database.create_thermostat_command(False)
        self.database.update_command(off_id, "applied", "done")
        with self.assertRaisesRegex(ValueError, "not enabled"):
            self.database.create_thermostat_command(True, "automation")

    def test_apply_thermostat_arm_cannot_override_off(self) -> None:
        on_id = self.database.create_thermostat_command(True)
        self.database.create_thermostat_command(False)

        applied = self.database.apply_thermostat_arm(on_id, {"armed": True})

        self.assertFalse(applied)
        commands = {
            command["id"]: command for command in self.database.list_commands()
        }
        self.assertEqual(commands[on_id]["status"], "rejected")
        self.assertEqual(commands[on_id]["response"], "superseded_by_off")
        self.assertFalse(self.database.thermostat_state()["enabled"])

    def test_interrupted_thermostat_write_disarms_automation(self) -> None:
        self.database.set_thermostat_enabled(True)
        self.database.set_thermostat_start_blocked(True)
        command_id = self.database.create_thermostat_command(True, "automation")
        self.database.update_command(command_id, "sending", "write_started")
        self.assertEqual(self.database.recover_interrupted_commands(), [command_id])
        self.assertFalse(self.database.thermostat_state()["enabled"])
        self.assertFalse(self.database.thermostat_state()["start_blocked"])
        self.assertEqual(
            self.database.latest_thermostat_command()["status"],
            "unknown",
        )

    def test_stove_config_payload_roundtrip(self) -> None:
        payload = {"model": 8, "params": [[175, 3], [187, 6]]}
        self.database.update_config_payload(6, payload)
        snapshot = self.database.config_payload(6)
        self.assertEqual(snapshot["payload"], payload)
        self.assertIsNotNone(snapshot["updated_at"])
        self.assertIsNone(self.database.config_payload(11))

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
