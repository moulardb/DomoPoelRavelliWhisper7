from __future__ import annotations

import copy
import unittest

from app.models import (
    PayloadError,
    StoveState,
    UnsupportedModelError,
    measurement_record,
    sanitized_config_payload,
)

from tests.helpers import fixture


class StoveStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = fixture("model8_category2.json")

    def test_decodes_model8_measurements(self) -> None:
        state = StoveState.from_payload(self.payload)
        self.assertEqual(state.model, 8)
        self.assertEqual(state.status_code, 5)
        self.assertEqual(state.status, "working")
        self.assertEqual(state.ambient_temperature, 18.0)
        self.assertEqual(state.setpoint, 21)
        self.assertEqual(state.thermostat_delta, 2.0)
        self.assertEqual(state.power, 2)
        self.assertEqual(state.alarm_code, 0)
        self.assertFalse(state.has_alarm)
        self.assertTrue(state.is_on)
        self.assertEqual(state.extractor_raw, 100)

    def test_sanitized_payload_excludes_network_and_identity_fields(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["name"] = "private-name"
        payload["network"] = "private-network"
        payload["netatmo"] = [False, False, "private", 0, 0]
        state = StoveState.from_payload(payload)
        sanitized = state.sanitized_payload()
        self.assertNotIn("name", sanitized)
        self.assertNotIn("network", sanitized)
        self.assertNotIn("netatmo", sanitized)

    def test_alarm_code_and_text_are_detected(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["params"] = [[3 if key == 3 else key, 7 if key == 3 else value] for key, value in payload["params"]]
        payload["alr"] = "AL7"
        state = StoveState.from_payload(payload)
        self.assertTrue(state.has_alarm)
        self.assertFalse(state.is_on)
        self.assertEqual(state.alarm_code, 7)

    def test_manual_setpoint_is_not_a_temperature(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["params"] = [[key, 41 if key == 50 else value] for key, value in payload["params"]]
        self.assertIsNone(StoveState.from_payload(payload).setpoint)

    def test_thermostat_delta_uses_register_nine_and_validates_range(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["params"] = [[key, 3 if key == 9 else value] for key, value in payload["params"]]
        self.assertEqual(StoveState.from_payload(payload).thermostat_delta, 3.0)

        for value in (0, 11):
            with self.subTest(value=value):
                payload = copy.deepcopy(self.payload)
                payload["params"] = [[key, value if key == 9 else item] for key, item in payload["params"]]
                self.assertIsNone(StoveState.from_payload(payload).thermostat_delta)

        payload = copy.deepcopy(self.payload)
        payload["params"] = [item for item in payload["params"] if item[0] != 9]
        self.assertIsNone(StoveState.from_payload(payload).thermostat_delta)

    def test_unknown_status_is_explicit(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["params"] = [[key, 99 if key == 2 else value] for key, value in payload["params"]]
        self.assertEqual(StoveState.from_payload(payload).status, "unknown")

    def test_unsupported_model_is_refused(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["model"] = 7
        with self.assertRaises(UnsupportedModelError):
            StoveState.from_payload(payload)

    def test_missing_status_is_refused(self) -> None:
        payload = copy.deepcopy(self.payload)
        payload["params"] = [item for item in payload["params"] if item[0] != 2]
        with self.assertRaises(PayloadError):
            StoveState.from_payload(payload)

    def test_config_payload_excludes_network_and_identity_fields(self) -> None:
        sanitized = sanitized_config_payload(
            {
                "model": 8,
                "params": [[187, 6]],
                "ssid": "private-network",
                "name": "private-name",
                "localWeb": 1,
            }
        )
        self.assertEqual(sanitized, {"model": 8, "params": [[187, 6]]})

    def test_measurement_record_contains_only_sanitized_raw_data(self) -> None:
        state = StoveState.from_payload(self.payload)
        record = measurement_record(state, fixture("model8_status.json"), "2026-12-21T19:21:00+00:00")
        self.assertEqual(record["ambient_temperature"], 18.0)
        self.assertEqual(record["rssi"], -65)
        self.assertFalse(record["firmware_update"])
        self.assertNotIn("board", record["raw_json"])


if __name__ == "__main__":
    unittest.main()
