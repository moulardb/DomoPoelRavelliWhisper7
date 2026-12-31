from __future__ import annotations

import copy
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app.collector import Collector
from app.db import Database
from app.ravelli import ModuleError

from tests.helpers import FakeClient, FakeNotifier, make_config


class CollectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temporary.name) / "domopoel.db"
        self.database = Database(self.db_path)
        self.client = FakeClient()
        self.notifier = FakeNotifier()
        self.now = datetime(2026, 12, 21, 19, 21, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def collector(self, **overrides) -> Collector:
        config = make_config(self.db_path, **overrides)
        return Collector(config, self.database, self.client, self.notifier, lambda: self.now)

    def set_main(
        self,
        status: int = 5,
        ambient: int = 18,
        setpoint: int = 21,
        alarm: int = 0,
    ) -> None:
        values = dict(self.client.payload["params"])
        values.update({2: status, 3: alarm, 6: ambient, 50: setpoint})
        self.client.payload["params"] = [[key, value] for key, value in values.items()]
        self.client.payload["alr"] = "AL7" if alarm else ""

    def test_poll_interval_is_read_from_database(self) -> None:
        collector = self.collector()
        self.assertEqual(collector._poll_interval(), 30.0)
        self.database.set_poll_interval(1)
        self.assertEqual(collector._poll_interval(), 1.0)

    def test_poll_stores_measurement_without_writing(self) -> None:
        record = self.collector().poll_once()
        self.assertIsNotNone(record)
        latest = self.database.latest_measurement()
        self.assertEqual(latest["ambient_temperature"], 18.0)
        self.assertEqual(latest["setpoint"], 21)
        self.assertEqual(self.client.writes, [])

    def test_poll_stores_sanitized_config_snapshots(self) -> None:
        collector = self.collector()
        collector.poll_once()
        main = self.database.config_payload(2)
        ducting = self.database.config_payload(6)
        self.assertEqual(main["payload"]["model"], 8)
        self.assertNotIn("localWeb", main["payload"])
        self.assertEqual(ducting["payload"], self.client.ducting_payload)
        self.assertIn(6, self.client.register_reads)

    def test_history_retention_runs_once_per_local_day(self) -> None:
        collector = self.collector()
        with patch.object(
            self.database, "downsample_measurements_before", return_value=0
        ) as retention:
            collector.poll_once()
            collector.poll_once()
            self.assertEqual(retention.call_count, 1)
            self.now += timedelta(days=1)
            collector.poll_once()
            self.assertEqual(retention.call_count, 2)

    def test_history_retention_failure_is_retried_without_stopping_collection(self) -> None:
        collector = self.collector()
        with patch.object(
            self.database,
            "downsample_measurements_before",
            side_effect=[Exception("locked"), 0],
        ) as retention:
            with self.assertLogs(level="ERROR"):
                first = collector.poll_once()
            second = collector.poll_once()
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(retention.call_count, 2)

    def test_stove_alarm_is_deduplicated_and_cleared(self) -> None:
        collector = self.collector()
        self.client.payload["params"] = [[key, 7 if key == 3 else value] for key, value in self.client.payload["params"]]
        self.client.payload["alr"] = "AL7"
        collector.poll_once()
        collector.poll_once()
        active = self.database.list_alarms(active_only=True)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["source"], "stove")
        self.client.payload["params"] = [[key, 0 if key == 3 else value] for key, value in self.client.payload["params"]]
        self.client.payload["alr"] = ""
        collector.poll_once()
        self.assertEqual(self.database.list_alarms(active_only=True), [])
        self.assertTrue(any(call["title"] == "Alarme terminée" for call in self.notifier.calls))

    def test_communication_failure_is_deduplicated_and_recovers(self) -> None:
        collector = self.collector()
        self.client.fail_reads = True
        self.assertIsNone(collector.poll_once())
        self.assertIsNone(collector.poll_once())
        active = self.database.list_alarms(active_only=True)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["source"], "communication")
        self.client.fail_reads = False
        collector.poll_once()
        self.assertEqual(self.database.list_alarms(active_only=True), [])

    def test_manual_setpoint_is_applied_once_when_enabled(self) -> None:
        collector = self.collector(allow_writes=True)
        command_id = self.database.create_command("setpoint", {"temperature": 19})
        collector.poll_once()
        collector.poll_once()
        self.assertEqual(self.client.writes, [(50, 19)])
        self.assertEqual(self.database.list_commands()[0]["status"], "applied")
        self.assertEqual(self.database.list_commands()[0]["id"], command_id)

    def test_out_of_bounds_setpoint_is_rejected_without_writing(self) -> None:
        collector = self.collector(allow_writes=True)
        self.database.create_command("setpoint", {"temperature": 0})
        self.database.create_command("setpoint", {"temperature": 29})
        collector.poll_once()
        self.assertEqual(self.client.writes, [])
        commands = self.database.list_commands()
        self.assertEqual(len(commands), 2)
        for command in commands:
            self.assertEqual(command["status"], "rejected")
            self.assertEqual(command["response"], "invalid_setpoint")

    def test_alarm_blocks_setpoint(self) -> None:
        collector = self.collector(allow_writes=True)
        self.client.payload["params"] = [[key, 7 if key == 3 else value] for key, value in self.client.payload["params"]]
        self.client.payload["alr"] = "AL7"
        self.database.create_command("setpoint", {"temperature": 19})
        collector.poll_once()
        self.assertEqual(self.client.writes, [])
        self.assertEqual(self.database.list_commands()[0]["status"], "rejected")

    def test_missing_alarm_register_blocks_setpoint(self) -> None:
        collector = self.collector(allow_writes=True)
        self.client.payload["params"] = [item for item in self.client.payload["params"] if item[0] != 3]
        self.database.create_command("setpoint", {"temperature": 19})
        collector.poll_once()
        self.assertEqual(self.client.writes, [])
        command = self.database.list_commands()[0]
        self.assertEqual(command["status"], "rejected")
        self.assertEqual(command["response"], "alarm_register_unread")

    def test_interrupted_command_is_not_retried(self) -> None:
        collector = self.collector(allow_writes=True)
        command_id = self.database.create_command("setpoint", {"temperature": 19})
        self.database.update_command(command_id, "sending", "write_started")
        collector.poll_once()
        self.assertEqual(self.client.writes, [])
        self.assertEqual(self.database.list_commands()[0]["status"], "unknown")

    def test_failed_write_is_not_retried(self) -> None:
        collector = self.collector(allow_writes=True)
        self.client.fail_write = True
        self.database.create_command("setpoint", {"temperature": 19})
        collector.poll_once()
        self.client.fail_write = False
        collector.poll_once()
        self.assertEqual(self.client.writes, [(50, 19)])
        self.assertEqual(self.database.list_commands()[0]["status"], "unknown")

    def test_active_schedule_is_applied_only_once(self) -> None:
        collector = self.collector(allow_writes=True, scheduler_enabled=True)
        self.database.create_schedule("Soir", [1], 19 * 60, 21 * 60, 22, 0)
        collector.poll_once()
        collector.poll_once()
        self.assertEqual(self.client.writes, [(50, 22)])
        self.assertEqual(len(self.database.list_commands()), 1)

    def test_schedule_is_inactive_when_scheduler_is_disabled(self) -> None:
        collector = self.collector(allow_writes=True, scheduler_enabled=False)
        self.database.create_schedule("Soir", [1], 19 * 60, 21 * 60, 22, 0)
        collector.poll_once()
        self.assertEqual(self.client.writes, [])
        self.assertEqual(self.database.list_commands(), [])

    def test_thermostat_on_only_arms_even_below_threshold(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=0, ambient=18, setpoint=21)
        command_id = self.database.create_thermostat_command(True)

        collector.poll_once()

        self.assertEqual(self.client.power_writes, [])
        self.assertTrue(self.database.thermostat_state()["enabled"])
        command = self.database.latest_thermostat_command()
        self.assertEqual(command["id"], command_id)
        self.assertEqual(command["payload"]["source"], "api")
        self.assertEqual(command["status"], "applied")
        self.assertIn('"armed":true', command["response"])
        self.assertIn('"started":false', command["response"])

        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True])
        command = self.database.latest_thermostat_command()
        self.assertEqual(command["payload"]["source"], "automation")
        self.assertIn('"started":true', command["response"])

        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True])

    def test_thermostat_automation_requires_strict_threshold(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=0, ambient=19, setpoint=21)
        self.database.set_thermostat_enabled(True)

        collector.poll_once()
        self.assertEqual(self.client.power_writes, [])
        self.assertIsNone(self.database.latest_thermostat_command())

        self.set_main(status=0, ambient=18, setpoint=21)
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True])

    def test_thermostat_on_requires_delta(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=0, ambient=18)
        self.client.payload["params"] = [
            item for item in self.client.payload["params"] if item[0] != 9
        ]
        self.database.create_thermostat_command(True)
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [])
        self.assertFalse(self.database.thermostat_state()["enabled"])
        self.assertEqual(
            self.database.latest_thermostat_command()["status"],
            "rejected",
        )

    def test_thermostat_on_rejects_out_of_bounds_setpoint(self) -> None:
        collector = self.collector(allow_writes=True)
        for setpoint in (0, 29):
            with self.subTest(setpoint=setpoint):
                self.set_main(status=0, ambient=18, setpoint=setpoint)
                self.database.create_thermostat_command(True)
                collector.poll_once()
                self.assertEqual(self.client.power_writes, [])
                self.assertFalse(self.database.thermostat_state()["enabled"])
                command = self.database.latest_thermostat_command()
                self.assertEqual(command["status"], "rejected")
                self.assertEqual(command["response"], "setpoint_out_of_bounds")

    def test_thermostat_automation_rejects_out_of_bounds_setpoint(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=0, ambient=18, setpoint=29)
        self.database.set_thermostat_enabled(True)
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [])
        self.assertFalse(self.database.thermostat_state()["enabled"])
        self.assertIsNone(self.database.latest_thermostat_command())

    def test_thermostat_off_disarms_and_stops_during_alarm(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=5, ambient=18, alarm=7)
        self.database.set_thermostat_enabled(True)
        command_id = self.database.create_thermostat_command(False)
        self.assertFalse(self.database.thermostat_state()["enabled"])
        collector.poll_once()
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [False])
        self.assertFalse(self.database.thermostat_state()["enabled"])
        self.assertEqual(
            self.database.latest_thermostat_command()["id"], command_id
        )
        self.assertEqual(
            self.database.latest_thermostat_command()["status"],
            "applied",
        )

    def test_thermostat_off_sends_stop_when_already_off_and_delta_missing(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=0, ambient=18, alarm=0)
        self.client.payload["params"] = [
            item for item in self.client.payload["params"] if item[0] != 9
        ]
        self.database.set_thermostat_enabled(True)
        self.database.create_thermostat_command(False)

        collector.poll_once()
        collector.poll_once()

        self.assertEqual(self.client.power_writes, [False])
        command = self.database.latest_thermostat_command()
        self.assertEqual(command["status"], "applied")
        self.assertIn('"stopped":true', command["response"])
        self.assertNotIn("already_off", command["response"])

    def test_thermostat_off_sends_stop_when_pre_write_read_fails(self) -> None:
        collector = self.collector(allow_writes=True)
        self.database.create_thermostat_command(False)
        original_get_registers = self.client.get_registers
        reads = 0

        def fail_thermostat_read(category: int = 2) -> dict:
            nonlocal reads
            if category == 2:
                reads += 1
                if reads >= 2:
                    raise ModuleError("fresh read failed")
            return original_get_registers(category)

        self.client.get_registers = fail_thermostat_read
        collector.poll_once()

        self.assertEqual(self.client.power_writes, [False])
        command = self.database.latest_thermostat_command()
        self.assertEqual(command["status"], "applied")
        self.assertIn('"read_before":false', command["response"])

    def test_thermostat_failed_start_disarms_and_is_not_retried(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=0, ambient=18)
        self.client.fail_write = True
        self.database.create_thermostat_command(True)
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [])
        self.assertTrue(self.database.thermostat_state()["enabled"])
        self.assertEqual(
            self.database.latest_thermostat_command()["status"],
            "applied",
        )

        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True])
        self.assertFalse(self.database.thermostat_state()["enabled"])
        command = self.database.latest_thermostat_command()
        self.assertEqual(command["payload"]["source"], "automation")
        self.assertEqual(command["status"], "unknown")
        self.client.fail_write = False
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True])
        self.assertTrue(
            any(
                alarm["source"] == "thermostat"
                for alarm in self.database.list_alarms(active_only=True)
            )
        )

    def test_thermostat_blocks_duplicate_start_until_stove_leaves_off(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=0, ambient=18)
        self.database.set_thermostat_enabled(True)

        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True])
        self.assertTrue(self.database.thermostat_state()["start_blocked"])

        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True])
        self.assertTrue(self.database.thermostat_state()["start_blocked"])

        self.set_main(status=2, ambient=18)
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True])
        self.assertFalse(self.database.thermostat_state()["start_blocked"])

        self.set_main(status=0, ambient=18)
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True, True])
        self.assertTrue(self.database.thermostat_state()["start_blocked"])

    def test_thermostat_off_during_start_remains_disarmed_and_stops_next_poll(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=0, ambient=18)
        on_id = self.database.create_thermostat_command(True)
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [])
        self.assertEqual(self.database.latest_thermostat_command()["id"], on_id)
        original_set_power = self.client.set_power

        def start_then_request_off(on: bool) -> None:
            original_set_power(on)
            if on:
                self.database.create_thermostat_command(False)

        self.client.set_power = start_then_request_off
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True])
        self.assertFalse(self.database.thermostat_state()["enabled"])
        off_id = self.database.latest_thermostat_command()["id"]
        self.assertNotEqual(off_id, on_id)

        self.set_main(status=5, ambient=18)
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [True, False])
        self.assertFalse(self.database.thermostat_state()["enabled"])
        commands = {
            command["id"]: command for command in self.database.list_commands()
        }
        self.assertEqual(commands[on_id]["status"], "applied")
        self.assertEqual(commands[off_id]["status"], "applied")

    def test_thermostat_alarm_disarms_without_start(self) -> None:
        collector = self.collector(allow_writes=True)
        self.set_main(status=0, ambient=18, alarm=7)
        self.database.set_thermostat_enabled(True)
        collector.poll_once()
        self.assertEqual(self.client.power_writes, [])
        self.assertFalse(self.database.thermostat_state()["enabled"])

    def test_collection_failure_disarms_thermostat(self) -> None:
        collector = self.collector(allow_writes=True)
        self.database.set_thermostat_enabled(True)
        self.client.fail_reads = True
        self.assertIsNone(collector.poll_once())
        self.assertFalse(self.database.thermostat_state()["enabled"])
        self.assertEqual(self.client.power_writes, [])


if __name__ == "__main__":
    unittest.main()
