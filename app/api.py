from __future__ import annotations

import base64
import binascii
import hmac
import json
import logging
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .config import (
    Config,
    DEFAULT_POLL_INTERVAL,
    MAX_POLL_INTERVAL,
    MIN_POLL_INTERVAL,
    SETPOINT_MAX,
    SETPOINT_MIN,
)
from .db import Database
from .history import measurements_csv, period_bounds
from .models import StoveState
from .pellets import build_pellet_report
from .stove_config import build_stove_config


WEB_ROOT = Path(__file__).resolve().parent / "web"
WEB_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/logged-out": ("logged-out.html", "text/html; charset=utf-8"),
}


class ApiHttpServer(ThreadingHTTPServer):
    daemon_threads = True


def _minutes(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("time must use HH:MM")
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def _time(value: int) -> str:
    return f"{value // 60:02d}:{value % 60:02d}"


def _measurement_delta(latest: dict[str, Any] | None) -> float | None:
    if latest is None:
        return None
    return StoveState.from_payload(latest["raw_json"]).thermostat_delta


def _schedule(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item["id"],
        "name": item["name"],
        "weekdays": item["weekdays"],
        "start": _time(item["start_minute"]),
        "end": _time(item["end_minute"]),
        "temperature": item["temperature"],
        "priority": item["priority"],
        "enabled": item["enabled"],
    }


def create_server(config: Config, database: Database, host: str | None = None, port: int | None = None) -> ApiHttpServer:
    web_files = {
        route: ((WEB_ROOT / filename).read_bytes(), content_type)
        for route, (filename, content_type) in WEB_FILES.items()
    }
    auth_realm = "domopoel"
    realm_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = "domopoel"

        def do_GET(self) -> None:
            parsed = urlsplit(self.path)
            if parsed.path == "/api/v1/health":
                self._send(200, {"status": "ok"})
                return
            if parsed.path == "/logged-out":
                body, content_type = web_files[parsed.path]
                self._send(200, body, content_type)
                return
            if parsed.path in web_files:
                if not self._basic_authorized():
                    self._unauthorized()
                    return
                body, content_type = web_files[parsed.path]
                self._send(200, body, content_type)
                return
            if not self._authorized():
                self._unauthorized()
                return
            query = parse_qs(parsed.query)
            try:
                if parsed.path == "/api/v1/state":
                    state = database.latest_measurement()
                    self._send(200 if state else 404, state or {"error": "no_measurement"})
                elif parsed.path == "/api/v1/measurements.csv":
                    period = query.get("period", ["day"])[0]
                    start, end = period_bounds(period, config.timezone)
                    self._send(
                        200,
                        measurements_csv(database.list_history(start, end)),
                        "text/csv; charset=utf-8",
                        extra_headers={
                            "Content-Disposition": (
                                f'attachment; filename="domopoel-history-{period}.csv"'
                            )
                        },
                    )
                elif parsed.path == "/api/v1/measurements":
                    period = query.get("period", [None])[0]
                    if period is None:
                        self._send(200, {"measurements": database.list_measurements(self._limit(query))})
                    else:
                        start, end = period_bounds(period, config.timezone)
                        self._send(
                            200,
                            {
                                "measurements": database.list_history(start, end),
                                "period": period,
                                "start": start,
                                "end": end,
                            },
                        )
                elif parsed.path == "/api/v1/pellet-usage":
                    season_value = query.get("season", [None])[0]
                    season = None
                    if season_value is not None:
                        try:
                            season = int(season_value)
                        except ValueError:
                            raise ValueError("season must be an integer") from None
                    self._send(
                        200,
                        build_pellet_report(
                            database,
                            config.timezone,
                            database.get_poll_interval(),
                            season,
                        ),
                    )
                elif parsed.path == "/api/v1/alarms":
                    active = query.get("active", ["false"])[0].lower() in {"1", "true", "yes"}
                    self._send(200, {"alarms": database.list_alarms(active, self._limit(query))})
                elif parsed.path == "/api/v1/commands":
                    self._send(200, {"commands": database.list_commands(self._limit(query))})
                elif parsed.path == "/api/v1/schedules":
                    items = [_schedule(item) for item in database.list_schedules()]
                    self._send(200, {"schedules": items})
                elif parsed.path == "/api/v1/thermostat":
                    self._send(200, self._thermostat_state())
                elif parsed.path == "/api/v1/stove-config":
                    self._send(
                        200,
                        build_stove_config(database),
                    )
                elif parsed.path == "/api/v1/config":
                    self._send(200, self._config_state())
                else:
                    self._send(404, {"error": "not_found"})
            except ValueError as error:
                self._send(400, {"error": str(error)})

        def do_POST(self) -> None:
            parsed = urlsplit(self.path)
            if parsed.path == "/logout":
                if not self._basic_authorized():
                    self._unauthorized()
                    return
                if not self._write_origin_allowed():
                    self._send(403, {"error": "cross_origin_write_refused"})
                    return
                self._logout()
                return
            if not self._authorized():
                self._unauthorized()
                return
            if not self._write_origin_allowed():
                self._send(403, {"error": "cross_origin_write_refused"})
                return
            try:
                payload = self._json_body()
                if parsed.path == "/api/v1/config":
                    self._set_config(payload)
                elif parsed.path == "/api/v1/setpoint":
                    self._setpoint(payload)
                elif parsed.path == "/api/v1/thermostat":
                    self._set_thermostat(payload)
                elif parsed.path == "/api/v1/schedules":
                    self._create_schedule(payload)
                else:
                    self._send(404, {"error": "not_found"})
            except ValueError as error:
                self._send(400, {"error": str(error)})

        def do_DELETE(self) -> None:
            parsed = urlsplit(self.path)
            if not self._authorized():
                self._unauthorized()
                return
            if not self._write_origin_allowed():
                self._send(403, {"error": "cross_origin_write_refused"})
                return
            match = re.fullmatch(r"/api/v1/schedules/(\d+)", parsed.path)
            if not match:
                self._send(404, {"error": "not_found"})
                return
            if database.delete_schedule(int(match.group(1))):
                self._send(204, None)
            else:
                self._send(404, {"error": "not_found"})

        def _config_state(self) -> dict[str, Any]:
            return {
                "allow_writes": config.allow_writes,
                "scheduler_enabled": config.scheduler_enabled,
                "setpoint_min": SETPOINT_MIN,
                "setpoint_max": SETPOINT_MAX,
                "timezone": str(config.timezone),
                "poll_interval_seconds": database.get_poll_interval(),
                "poll_interval_min": MIN_POLL_INTERVAL,
                "poll_interval_max": MAX_POLL_INTERVAL,
                "poll_interval_default": DEFAULT_POLL_INTERVAL,
            }

        def _set_config(self, payload: dict[str, Any]) -> None:
            if set(payload) != {"poll_interval_seconds"}:
                raise ValueError("poll_interval_seconds is required")
            database.set_poll_interval(payload["poll_interval_seconds"])
            self._send(200, self._config_state())

        def _setpoint(self, payload: dict[str, Any]) -> None:
            temperature = payload.get("temperature")
            if type(temperature) is not int:
                raise ValueError("temperature must be an integer")
            if not SETPOINT_MIN <= temperature <= SETPOINT_MAX:
                raise ValueError("temperature is outside allowed bounds")
            if not config.allow_writes:
                self._send(403, {"error": "writes_disabled"})
                return
            command_id = database.create_command(
                "setpoint",
                {"temperature": temperature, "source": "api"},
            )
            self._send(202, {"command_id": command_id, "status": "pending"})

        def _thermostat_state(self) -> dict[str, Any]:
            state = database.thermostat_state()
            latest = database.latest_measurement()
            ambient = latest.get("ambient_temperature") if latest else None
            setpoint = latest.get("setpoint") if latest else None
            delta = _measurement_delta(latest)
            threshold = (
                setpoint - delta
                if setpoint is not None and delta is not None
                else None
            )
            below_threshold = (
                ambient < threshold
                if ambient is not None and threshold is not None
                else None
            )
            return {
                **state,
                "allow_writes": config.allow_writes,
                "delta": delta,
                "ambient_temperature": ambient,
                "setpoint": setpoint,
                "threshold": threshold,
                "below_threshold": below_threshold,
                "stove_status": latest.get("status") if latest else None,
                "stove_status_code": latest.get("status_code") if latest else None,
                "latest_command": database.latest_thermostat_command(),
            }

        def _set_thermostat(self, payload: dict[str, Any]) -> None:
            enabled = payload.get("enabled")
            if type(enabled) is not bool:
                raise ValueError("enabled must be a boolean")
            if not config.allow_writes:
                self._send(403, {"error": "writes_disabled"})
                return
            if enabled and _measurement_delta(database.latest_measurement()) is None:
                self._send(409, {"error": "thermostat_delta_required"})
                return
            try:
                command_id = database.create_thermostat_command(enabled)
            except ValueError as error:
                self._send(409, {"error": str(error)})
                return
            self._send(
                202,
                {
                    "command_id": command_id,
                    "status": "pending",
                    "enabled": enabled,
                },
            )

        def _create_schedule(self, payload: dict[str, Any]) -> None:
            name = payload.get("name")
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
                raise ValueError("name must contain 1..80 characters")
            weekdays = payload.get("weekdays")
            if not isinstance(weekdays, list) or not weekdays:
                raise ValueError("weekdays must be a non-empty list")
            if any(type(day) is not int or not 1 <= day <= 7 for day in weekdays):
                raise ValueError("weekdays must contain ISO days 1..7")
            start = _minutes(payload.get("start"))
            end = _minutes(payload.get("end"))
            if end <= start:
                raise ValueError("end must be later than start")
            temperature = payload.get("temperature")
            if type(temperature) is not int or not SETPOINT_MIN <= temperature <= SETPOINT_MAX:
                raise ValueError("temperature is outside allowed bounds")
            priority = payload.get("priority", 0)
            if type(priority) is not int or not -100 <= priority <= 100:
                raise ValueError("priority must be an integer within -100..100")
            schedule_id = database.create_schedule(
                name.strip(),
                sorted(set(weekdays)),
                start,
                end,
                temperature,
                priority,
            )
            self._send(201, {"id": schedule_id})

        def _json_body(self) -> dict[str, Any]:
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                raise ValueError("content type must be application/json")
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("invalid Content-Length") from None
            if not 0 < length <= 65536:
                raise ValueError("invalid request size")
            try:
                payload = json.loads(self.rfile.read(length))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ValueError("body must be JSON") from None
            if not isinstance(payload, dict):
                raise ValueError("body must be an object")
            return payload

        def _limit(self, query: dict[str, list[str]]) -> int:
            raw = query.get("limit", ["100"])[0]
            try:
                value = int(raw)
            except ValueError:
                raise ValueError("limit must be an integer") from None
            if not 1 <= value <= 1000:
                raise ValueError("limit must be within 1..1000")
            return value

        def _write_origin_allowed(self) -> bool:
            fetch_site = self.headers.get("Sec-Fetch-Site", "").lower()
            if fetch_site in {"cross-site", "same-site"}:
                return False
            origin = self.headers.get("Origin")
            if origin is not None:
                if not origin or "," in origin:
                    return False
                try:
                    parsed = urlsplit(origin)
                except ValueError:
                    return False
                host = self.headers.get("Host", "")
                return (
                    parsed.scheme in {"http", "https"}
                    and parsed.netloc.lower() == host.lower()
                    and not parsed.path
                    and not parsed.query
                    and not parsed.fragment
                )
            scheme = self.headers.get("Authorization", "").partition(" ")[0].lower()
            return scheme != "basic" or fetch_site == "same-origin"

        def _authorized(self) -> bool:
            provided = self.headers.get("Authorization", "").encode("utf-8")
            expected = f"Bearer {config.api_token}".encode("utf-8")
            return hmac.compare_digest(provided, expected) or self._basic_authorized()

        def _basic_authorized(self) -> bool:
            scheme, _, credentials = self.headers.get("Authorization", "").partition(" ")
            if scheme.lower() != "basic" or not credentials:
                return False
            try:
                decoded = base64.b64decode(credentials, validate=True).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError, ValueError):
                return False
            username, separator, password = decoded.partition(":")
            if not separator:
                return False
            username_ok = hmac.compare_digest(username.encode("utf-8"), b"admin")
            password_ok = hmac.compare_digest(
                password.encode("utf-8"), config.web_password.encode("utf-8")
            )
            return username_ok and password_ok

        def _logout(self) -> None:
            nonlocal auth_realm
            with realm_lock:
                auth_realm = f"domopoel-{secrets.token_urlsafe(8)}"
            self._send(204, None)

        def _unauthorized(self) -> None:
            self._send(401, {"error": "unauthorized"}, authenticate=True)

        def _send(
            self,
            status: int,
            payload: Any,
            content_type: str = "application/json; charset=utf-8",
            authenticate: bool = False,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            if payload is None:
                body = b""
            elif isinstance(payload, bytes):
                body = payload
            else:
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; object-src 'none'; base-uri 'none'; "
                "connect-src 'self'; frame-ancestors 'none'; form-action 'self'; "
                "img-src 'self' data:; script-src 'self'; style-src 'self'",
            )
            if authenticate:
                with realm_lock:
                    realm = auth_realm
                self.send_header("WWW-Authenticate", f'Basic realm="{realm}", charset="UTF-8"')
            if body:
                self.send_header("Content-Type", content_type)
            for name, value in (extra_headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if body:
                self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            logging.info("api %s", format % args)

    return ApiHttpServer((host or config.api_host, port if port is not None else config.api_port), Handler)


def serve_api(config: Config, database: Database) -> None:
    server = create_server(config, database)
    logging.info("API listening on %s:%d", config.api_host, config.api_port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
