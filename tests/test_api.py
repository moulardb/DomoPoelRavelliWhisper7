from __future__ import annotations

import base64
import csv
import io
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.api import create_server
from app.db import Database
from app.models import StoveState, measurement_record

from tests.helpers import fixture, make_config


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        current = cls(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
        return current if tz is None else current.astimezone(tz)


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temporary.name) / "domopoel.db"
        self.database = Database(self.db_path)
        self.server = None
        self.thread = None

    def tearDown(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join(timeout=2)
        self.temporary.cleanup()

    def start(self, **overrides) -> None:
        config = make_config(self.db_path, **overrides)
        self.server = create_server(config, self.database, "127.0.0.1", 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def request(self, method: str, path: str, payload: dict | None = None, token: str | None = "test-token"):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=2) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except HTTPError as error:
            raw = error.read()
            return error.code, json.loads(raw) if raw else None

    def raw_request(
        self,
        path: str,
        authorization: str | None = None,
        method: str = "GET",
        payload: dict | None = None,
        origin: str | None = None,
        content_type: str | None = None,
        fetch_site: str | None = None,
    ):
        headers = {"Authorization": authorization} if authorization else {}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = content_type or "application/json"
        if origin is not None:
            headers["Origin"] = origin
        if fetch_site is not None:
            headers["Sec-Fetch-Site"] = fetch_site
        request = Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=2) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            return error.code, error.headers, error.read()

    @staticmethod
    def basic(username: str, password: str) -> str:
        credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return f"Basic {credentials}"

    def test_health_is_public_and_other_routes_require_auth(self) -> None:
        self.start()
        self.assertEqual(self.request("GET", "/api/v1/health", token=None), (200, {"status": "ok"}))
        status, _ = self.request("GET", "/api/v1/state", token=None)
        self.assertEqual(status, 401)
        status, _ = self.request("GET", "/api/v1/state")
        self.assertEqual(status, 404)

    def test_web_page_and_assets_require_admin_basic_auth(self) -> None:
        self.start()
        status, headers, _ = self.raw_request("/")
        self.assertEqual(status, 401)
        self.assertIn("Basic", headers.get("WWW-Authenticate", ""))
        for authorization in (
            self.basic("admin", "wrong-password"),
            self.basic("other", "test-password"),
            "Basic invalid-base64",
        ):
            with self.subTest(authorization=authorization):
                status, _, _ = self.raw_request("/", authorization)
                self.assertEqual(status, 401)

        authorization = self.basic("admin", "test-password")
        status, headers, body = self.raw_request("/", authorization)
        self.assertEqual(status, 200)
        self.assertTrue(headers.get_content_type() == "text/html")
        self.assertIn(b'<html lang="fr">', body)
        for marker in (
            b'id="status-icon"',
            b'id="history-chart"',
            b'id="export-history"',
            b'id="refresh-settings-form"',
            b'id="poll-interval"',
            b'id="refresh-interval-footer"',
            b'id="tab-pellets"',
            b'id="pellet-usage-body"',
            b'id="tab-config"',
            b'id="config-sections"',
            b'id="thermostat-action"',
            b'id="thermostat-stove-status"',
            b'id="thermostat-automation-state"',
            b'id="setpoint-plus"',
            b'id="setpoint-review"',
            b'id="logout"',
        ):
            self.assertIn(marker, body)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))
        for path, marker in (
            ("/styles.css?v=10", b".header"),
            ("/app.js?v=10", b"refreshDashboard"),
        ):
            with self.subTest(path=path):
                status, _, body = self.raw_request(path, authorization)
                self.assertEqual(status, 200)
                self.assertIn(marker, body)

    def test_basic_auth_is_accepted_by_api_and_web_rejects_bearer(self) -> None:
        self.start()
        status, _, body = self.raw_request(
            "/api/v1/config", self.basic("admin", "test-password")
        )
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["setpoint_min"], 5)
        self.assertEqual(payload["setpoint_max"], 28)
        self.assertNotIn("thermostat_delta", payload)
        status, _, _ = self.raw_request("/", "Bearer test-token")
        self.assertEqual(status, 401)

    def test_logout_rotates_basic_realm_and_serves_public_logged_out_page(self) -> None:
        self.start()
        status, headers, _ = self.raw_request("/")
        self.assertEqual(status, 401)
        initial_challenge = headers.get("WWW-Authenticate")
        authorization = self.basic("admin", "test-password")

        status, _, _ = self.raw_request("/logout", "Bearer test-token", "POST")
        self.assertEqual(status, 401)
        status, _, _ = self.raw_request("/logout", authorization, "POST")
        self.assertEqual(status, 403)
        status, _, _ = self.raw_request("/logout", authorization, "POST", origin=self.base)
        self.assertEqual(status, 204)

        status, headers, _ = self.raw_request("/")
        self.assertEqual(status, 401)
        self.assertNotEqual(headers.get("WWW-Authenticate"), initial_challenge)
        self.assertIn("domopoel-", headers.get("WWW-Authenticate", ""))
        status, _, body = self.raw_request("/logged-out")
        self.assertEqual(status, 200)
        self.assertIn("Déconnexion effectuée".encode("utf-8"), body)

    def test_setpoint_is_rejected_when_writes_are_disabled(self) -> None:
        self.start(allow_writes=False)
        status, payload = self.request("POST", "/api/v1/setpoint", {"temperature": 21})
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"], "writes_disabled")
        self.assertEqual(self.database.list_commands(), [])

    def test_setpoint_creates_a_pending_command_when_enabled(self) -> None:
        self.start(allow_writes=True)
        status, payload = self.request("POST", "/api/v1/setpoint", {"temperature": 21})
        self.assertEqual(status, 202)
        self.assertEqual(payload["status"], "pending")
        command = self.database.list_commands()[0]
        self.assertEqual(command["payload"]["temperature"], 21)
        self.assertEqual(command["status"], "pending")

    def test_setpoint_hard_bounds_are_five_to_twenty_eight(self) -> None:
        self.start(allow_writes=True)
        for temperature in (-1, 0, 29, 40):
            with self.subTest(temperature=temperature):
                status, payload = self.request(
                    "POST", "/api/v1/setpoint", {"temperature": temperature}
                )
                self.assertEqual(status, 400)
                self.assertEqual(payload["error"], "temperature is outside allowed bounds")
        self.assertEqual(self.database.list_commands(), [])
        status, payload = self.request("POST", "/api/v1/setpoint", {"temperature": 28})
        self.assertEqual(status, 202)
        self.assertEqual(payload["status"], "pending")

    def test_basic_writes_require_same_origin(self) -> None:
        self.start(allow_writes=True)
        authorization = self.basic("admin", "test-password")
        for origin in (None, "null", "https://evil.example"):
            with self.subTest(origin=origin):
                status, _, body = self.raw_request(
                    "/api/v1/setpoint",
                    authorization,
                    "POST",
                    {"temperature": 21},
                    origin=origin,
                )
                self.assertEqual(status, 403)
                self.assertEqual(json.loads(body)["error"], "cross_origin_write_refused")
        status, _, _ = self.raw_request(
            "/api/v1/setpoint",
            "Bearer test-token",
            "POST",
            {"temperature": 21},
            origin="https://evil.example",
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.database.list_commands(), [])

        status, _, _ = self.raw_request(
            "/api/v1/setpoint",
            authorization,
            "POST",
            {"temperature": 21},
            origin=self.base,
        )
        self.assertEqual(status, 202)
        status, _, _ = self.raw_request(
            "/api/v1/setpoint",
            authorization,
            "POST",
            {"temperature": 22},
            fetch_site="same-origin",
        )
        self.assertEqual(status, 202)
        self.assertEqual(len(self.database.list_commands()), 2)

    def test_write_requires_json_content_type(self) -> None:
        self.start(allow_writes=True)
        status, _, body = self.raw_request(
            "/api/v1/setpoint",
            "Bearer test-token",
            "POST",
            {"temperature": 21},
            content_type="text/plain",
        )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"], "content type must be application/json")
        self.assertEqual(self.database.list_commands(), [])

    def test_schedule_validation_and_crud(self) -> None:
        self.start()
        invalid = {
            "name": "Matin",
            "weekdays": [1],
            "start": "08:00",
            "end": "07:00",
            "temperature": 21,
        }
        status, _ = self.request("POST", "/api/v1/schedules", invalid)
        self.assertEqual(status, 400)
        valid = {**invalid, "end": "09:00", "priority": 10}
        status, payload = self.request("POST", "/api/v1/schedules", valid)
        self.assertEqual(status, 201)
        status, payload = self.request("GET", "/api/v1/schedules")
        self.assertEqual(status, 200)
        self.assertEqual(payload["schedules"][0]["start"], "08:00")
        self.assertEqual(payload["schedules"][0]["end"], "09:00")
        schedule_id = payload["schedules"][0]["id"]
        status, _ = self.request("DELETE", f"/api/v1/schedules/{schedule_id}")
        self.assertEqual(status, 204)
        self.assertEqual(self.database.list_schedules(), [])

    def test_state_and_history_are_returned(self) -> None:
        self.start()
        state = StoveState.from_payload(fixture("model8_category2.json"))
        record = measurement_record(state, fixture("model8_status.json"), "2026-12-21T19:21:00+00:00")
        self.database.insert_measurement(record)
        status, payload = self.request("GET", "/api/v1/state")
        self.assertEqual(status, 200)
        self.assertEqual(payload["ambient_temperature"], 18.0)
        status, payload = self.request("GET", "/api/v1/measurements?limit=10")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["measurements"]), 1)
        self.assertIn("raw_json", payload["measurements"][0])

    def test_measurements_period_filters(self) -> None:
        self.start()
        state = StoveState.from_payload(fixture("model8_category2.json"))
        system = fixture("model8_status.json")
        timestamps = [
            "2026-12-23T12:00:00+00:00",
            "2026-12-22T12:00:00+00:00",
            "2026-12-16T12:00:00+00:00",
            "2026-11-30T12:00:00+00:00",
            "2025-12-23T12:00:00+00:00",
        ]
        for captured_at in timestamps:
            self.database.insert_measurement(measurement_record(state, system, captured_at))
        expected = {
            "day": {timestamps[0]},
            "week": {timestamps[0], timestamps[1]},
            "month": {timestamps[0], timestamps[1], timestamps[2]},
            "year": {timestamps[0], timestamps[1], timestamps[2], timestamps[3]},
        }
        with patch("app.history.datetime", FixedDateTime):
            for period, expected_timestamps in expected.items():
                with self.subTest(period=period):
                    status, payload = self.request(
                        "GET", f"/api/v1/measurements?period={period}"
                    )
                    self.assertEqual(status, 200)
                    self.assertEqual(payload["period"], period)
                    actual = {item["captured_at"] for item in payload["measurements"]}
                    self.assertEqual(actual, expected_timestamps)
                    for item in payload["measurements"]:
                        self.assertNotIn("raw_json", item)
            status, payload = self.request("GET", "/api/v1/measurements?period=all")
            self.assertEqual(status, 400)
            self.assertEqual(payload["error"], "period must be day, week, month or year")

    def test_measurements_csv_export_is_chronological_and_authenticated(self) -> None:
        self.start()
        state = StoveState.from_payload(fixture("model8_category2.json"))
        system = fixture("model8_status.json")
        first = measurement_record(state, system, "2026-12-23T11:00:00+00:00")
        first["ambient_temperature"] = 17.0
        second = measurement_record(state, system, "2026-12-23T12:00:00+00:00")
        second["ambient_temperature"] = 19.0
        second["alarm_text"] = 'AL, "7"'
        previous_day = measurement_record(state, system, "2026-12-22T12:00:00+00:00")
        for record in (second, previous_day, first):
            self.database.insert_measurement(record)

        with patch("app.history.datetime", FixedDateTime):
            status, headers, body = self.raw_request(
                "/api/v1/measurements.csv?period=day", "Bearer test-token"
            )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get_content_type(), "text/csv")
        self.assertEqual(
            headers.get("Content-Disposition"),
            'attachment; filename="domopoel-history-day.csv"',
        )
        rows = list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"))))
        self.assertEqual(
            [row["captured_at"] for row in rows],
            [first["captured_at"], second["captured_at"]],
        )
        self.assertEqual(rows[0]["ambient_temperature"], "17.0")
        self.assertEqual(rows[1]["alarm_text"], 'AL, "7"')
        self.assertNotIn("raw_json", rows[0])

        status, _, _ = self.raw_request("/api/v1/measurements.csv?period=day")
        self.assertEqual(status, 401)
        with patch("app.history.datetime", FixedDateTime):
            status, _, body = self.raw_request(
                "/api/v1/measurements.csv?period=all", "Bearer test-token"
            )
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"], "period must be day, week, month or year")

    def test_poll_interval_config_is_validated_and_persisted(self) -> None:
        self.start(allow_writes=False)
        status, payload = self.request("GET", "/api/v1/config")
        self.assertEqual(status, 200)
        self.assertEqual(payload["poll_interval_seconds"], 30)
        self.assertEqual(payload["poll_interval_min"], 1)
        self.assertEqual(payload["poll_interval_max"], 60)
        self.assertEqual(payload["poll_interval_default"], 30)

        status, payload = self.request(
            "POST", "/api/v1/config", {"poll_interval_seconds": 1}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["poll_interval_seconds"], 1)
        self.assertEqual(self.database.get_poll_interval(), 1)
        self.assertEqual(Database(self.db_path).get_poll_interval(), 1)

        for value in (0, 61, 1.5, True, None):
            with self.subTest(value=value):
                status, payload = self.request(
                    "POST", "/api/v1/config", {"poll_interval_seconds": value}
                )
                self.assertEqual(status, 400)
                self.assertIn("poll_interval_seconds", payload["error"])
        status, payload = self.request("POST", "/api/v1/config", {})
        self.assertEqual(status, 400)
        self.assertEqual(self.database.get_poll_interval(), 1)

    def test_thermostat_api_requires_delta_for_on_but_allows_off(self) -> None:
        self.start(allow_writes=True)
        status, payload = self.request("GET", "/api/v1/thermostat")
        self.assertEqual(status, 200)
        self.assertFalse(payload["enabled"])
        self.assertIsNone(payload["delta"])
        self.assertIsNone(payload["stove_status"])
        self.assertIsNone(payload["stove_status_code"])
        status, payload = self.request(
            "POST", "/api/v1/thermostat", {"enabled": True}
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "thermostat_delta_required")
        self.assertIsNone(self.database.latest_thermostat_command())

        status, payload = self.request(
            "POST", "/api/v1/thermostat", {"enabled": False}
        )
        self.assertEqual(status, 202)
        self.assertFalse(payload["enabled"])
        self.assertFalse(self.database.thermostat_state()["enabled"])
        self.assertEqual(
            self.database.latest_thermostat_command()["payload"]["enabled"],
            False,
        )
        status, payload = self.request(
            "POST", "/api/v1/thermostat", {"enabled": 1}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "enabled must be a boolean")

    def test_thermostat_api_reports_threshold_and_rejects_duplicate_on(self) -> None:
        self.start(allow_writes=True)
        state = StoveState.from_payload(fixture("model8_category2.json"))
        record = measurement_record(
            state,
            fixture("model8_status.json"),
            "2026-12-21T19:21:00+00:00",
        )
        self.database.insert_measurement(record)
        status, payload = self.request("GET", "/api/v1/thermostat")
        self.assertEqual(status, 200)
        self.assertEqual(payload["delta"], 2.0)
        self.assertEqual(payload["threshold"], 19)
        self.assertTrue(payload["below_threshold"])
        self.assertEqual(payload["stove_status"], "working")
        self.assertEqual(payload["stove_status_code"], 5)

        status, payload = self.request(
            "POST", "/api/v1/thermostat", {"enabled": True}
        )
        self.assertEqual(status, 202)
        self.assertTrue(self.database.thermostat_state()["enabled"])
        status, payload = self.request(
            "POST", "/api/v1/thermostat", {"enabled": True}
        )
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "thermostat command already pending")

    def test_thermostat_off_supersedes_a_pending_on(self) -> None:
        self.start(allow_writes=True)
        state = StoveState.from_payload(fixture("model8_category2.json"))
        self.database.insert_measurement(
            measurement_record(
                state,
                fixture("model8_status.json"),
                "2026-12-21T19:21:00+00:00",
            )
        )
        status, _ = self.request(
            "POST", "/api/v1/thermostat", {"enabled": True}
        )
        self.assertEqual(status, 202)
        on_id = self.database.latest_thermostat_command()["id"]

        status, payload = self.request(
            "POST", "/api/v1/thermostat", {"enabled": False}
        )

        self.assertEqual(status, 202)
        self.assertFalse(payload["enabled"])
        self.assertFalse(self.database.thermostat_state()["enabled"])
        commands = {
            command["id"]: command for command in self.database.list_commands()
        }
        self.assertEqual(commands[on_id]["status"], "rejected")
        self.assertEqual(commands[on_id]["response"], "superseded_by_off")
        self.assertEqual(commands[payload["command_id"]]["status"], "pending")

    def test_stove_config_is_read_only_and_authenticated(self) -> None:
        self.start()
        self.database.update_config_payload(
            2,
            {
                "model": 8,
                "params": [[2, 5], [3, 0], [6, 18], [9, 2], [50, 21], [51, 2]],
                "alr": "",
            },
        )
        self.database.update_config_payload(
            6,
            {"model": 8, "params": [[175, 3], [187, 6]]},
        )
        status, _ = self.request("GET", "/api/v1/stove-config", token=None)
        self.assertEqual(status, 401)
        status, payload = self.request("GET", "/api/v1/stove-config")
        self.assertEqual(status, 200)
        self.assertTrue(payload["read_only"])
        rows = payload["sections"][0]["rows"]
        delta = next(row for row in rows if row["register"] == "9")
        self.assertEqual(delta["value"], "2 °C")
        self.assertEqual(len(payload["unavailable"]), 1)

    def test_pellet_usage_is_returned_by_month_and_season(self) -> None:
        self.start()
        state = StoveState.from_payload(fixture("model8_category2.json"))
        system = fixture("model8_status.json")
        samples = [
            ("2026-09-01T00:00:00+00:00", "working", 5, 1),
            ("2026-09-01T00:05:00+00:00", "working", 5, 1),
            ("2026-09-01T00:10:00+00:00", "off", 0, None),
            ("2026-10-01T00:00:00+00:00", "working", 5, 5),
            ("2026-10-01T00:05:00+00:00", "off", 0, None),
        ]
        for captured_at, status_value, status_code, power in samples:
            record = measurement_record(state, system, captured_at)
            record["status"] = status_value
            record["status_code"] = status_code
            record["power"] = power
            self.database.insert_measurement(record)

        status, payload = self.request("GET", "/api/v1/pellet-usage?season=2026")
        self.assertEqual(status, 200)
        self.assertEqual(payload["season"], 2026)
        self.assertEqual(payload["season_label"], "2026-2027")
        self.assertEqual(payload["available_seasons"], [2026])
        self.assertEqual(payload["sack_kg"], 15.0)
        self.assertEqual(len(payload["months"]), 12)
        september = payload["months"][0]
        october = payload["months"][1]
        self.assertEqual(september["operating_seconds"], 600)
        self.assertEqual(october["operating_seconds"], 300)
        self.assertEqual(payload["total"]["operating_seconds"], 900)
        self.assertAlmostEqual(payload["total"]["estimated_kg"], 0.2808, places=4)
        self.assertAlmostEqual(payload["total"]["theoretical_sacks"], 0.0187, places=4)
        self.assertNotIn("raw_json", september)

        with patch("app.pellets.datetime", FixedDateTime):
            status, default_payload = self.request("GET", "/api/v1/pellet-usage")
        self.assertEqual(status, 200)
        self.assertEqual(default_payload["season"], 2026)
        for path, error in (
            ("/api/v1/pellet-usage?season=abc", "season must be an integer"),
            ("/api/v1/pellet-usage?season=1999", "season must be an integer between 2000 and 2100"),
        ):
            status, error_payload = self.request("GET", path)
            self.assertEqual(status, 400)
            self.assertEqual(error_payload["error"], error)


if __name__ == "__main__":
    unittest.main()
