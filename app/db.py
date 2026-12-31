from __future__ import annotations

import json
import sqlite3
import time
from datetime import date, datetime, time as datetime_time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .config import DEFAULT_POLL_INTERVAL, MAX_POLL_INTERVAL, MIN_POLL_INTERVAL
from .history import RETENTION_BUCKET_MINUTES


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        deadline = time.monotonic() + 10
        while True:
            try:
                self._initialize_once()
                return
            except sqlite3.OperationalError as error:
                message = str(error).lower()
                if "locked" not in message and "busy" not in message:
                    raise
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

    def _initialize_once(self) -> None:
        with self._connect() as connection:
            auto_vacuum = connection.execute("PRAGMA auto_vacuum").fetchone()[0]
            if auto_vacuum != 1:
                connection.execute("PRAGMA auto_vacuum = FULL")
                connection.execute("VACUUM")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS measurements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    captured_at TEXT NOT NULL,
                    model INTEGER NOT NULL,
                    status_code INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    ambient_temperature REAL,
                    setpoint INTEGER,
                    power INTEGER,
                    alarm_code INTEGER,
                    alarm_text TEXT NOT NULL,
                    chrono INTEGER,
                    flame INTEGER,
                    extractor_raw INTEGER,
                    rssi INTEGER,
                    firmware_update INTEGER NOT NULL,
                    raw_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS measurements_captured_at
                    ON measurements(captured_at);
                CREATE TABLE IF NOT EXISTS alarms (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    raised_at TEXT NOT NULL,
                    cleared_at TEXT,
                    source TEXT NOT NULL,
                    code INTEGER,
                    message TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS alarms_active
                    ON alarms(source, cleared_at);
                CREATE TABLE IF NOT EXISTS commands (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL,
                    response TEXT
                );
                CREATE INDEX IF NOT EXISTS commands_status
                    ON commands(status, id);
                CREATE TABLE IF NOT EXISTS schedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    weekdays TEXT NOT NULL,
                    start_minute INTEGER NOT NULL,
                    end_minute INTEGER NOT NULL,
                    temperature INTEGER NOT NULL,
                    priority INTEGER NOT NULL,
                    enabled INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scheduler_state (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    schedule_id INTEGER,
                    target INTEGER,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS thermostat_state (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    enabled INTEGER NOT NULL,
                    start_blocked INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stove_config (
                    category INTEGER PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            thermostat_columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(thermostat_state)")
            }
            if "start_blocked" not in thermostat_columns:
                connection.execute(
                    "ALTER TABLE thermostat_state ADD COLUMN start_blocked INTEGER NOT NULL DEFAULT 0"
                )
            connection.execute(
                "INSERT OR IGNORE INTO thermostat_state (id, enabled, updated_at) VALUES (1, 0, ?)",
                (utc_now(),),
            )
            connection.execute(
                "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                ("poll_interval_seconds", str(DEFAULT_POLL_INTERVAL), utc_now()),
            )

    def get_poll_interval(self) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT value FROM settings WHERE key = ?",
                ("poll_interval_seconds",),
            ).fetchone()
        if row is None:
            return DEFAULT_POLL_INTERVAL
        try:
            value = int(row["value"])
        except (TypeError, ValueError):
            return DEFAULT_POLL_INTERVAL
        if not MIN_POLL_INTERVAL <= value <= MAX_POLL_INTERVAL:
            return DEFAULT_POLL_INTERVAL
        return value

    def set_poll_interval(self, value: int) -> int:
        if type(value) is not int:
            raise ValueError("poll_interval_seconds must be an integer")
        if not MIN_POLL_INTERVAL <= value <= MAX_POLL_INTERVAL:
            raise ValueError(
                f"poll_interval_seconds must be within {MIN_POLL_INTERVAL}..{MAX_POLL_INTERVAL}"
            )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                ("poll_interval_seconds", str(value), utc_now()),
            )
        return value

    def insert_measurement(self, record: dict[str, Any]) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO measurements (
                    captured_at, model, status_code, status, ambient_temperature,
                    setpoint, power, alarm_code, alarm_text, chrono, flame,
                    extractor_raw, rssi, firmware_update, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["captured_at"],
                    record["model"],
                    record["status_code"],
                    record["status"],
                    record["ambient_temperature"],
                    record["setpoint"],
                    record["power"],
                    record["alarm_code"],
                    record["alarm_text"],
                    record["chrono"],
                    record["flame"],
                    record["extractor_raw"],
                    record["rssi"],
                    int(record["firmware_update"]),
                    json.dumps(record["raw_json"], separators=(",", ":")),
                ),
            )
            return int(cursor.lastrowid)

    def latest_measurement(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM measurements ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return self._measurement(row) if row else None

    def list_measurements(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM measurements ORDER BY id DESC LIMIT ?",
                (self._limit(limit),),
            ).fetchall()
            return [self._measurement(row) for row in rows]

    def list_history(self, start: str, end: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, captured_at, status_code, status, ambient_temperature,
                    setpoint, power, alarm_code, alarm_text, flame
                FROM measurements
                WHERE captured_at >= ? AND captured_at < ?
                ORDER BY id DESC
                """,
                (start, end),
            ).fetchall()
            return [dict(row) for row in rows]

    def list_pellet_measurements(self, start: str, end: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            previous = connection.execute(
                """
                SELECT id, captured_at, status, power, alarm_code, alarm_text
                FROM measurements
                WHERE captured_at < ?
                ORDER BY captured_at DESC, id DESC
                LIMIT 1
                """,
                (start,),
            ).fetchone()
            rows = connection.execute(
                """
                SELECT id, captured_at, status, power, alarm_code, alarm_text
                FROM measurements
                WHERE captured_at >= ? AND captured_at < ?
                ORDER BY captured_at, id
                """,
                (start, end),
            ).fetchall()
            return [dict(row) for row in ([previous] if previous else []) + rows]

    def pellet_measurement_range(self) -> tuple[str | None, str | None]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT MIN(captured_at), MAX(captured_at) FROM measurements"
            ).fetchone()
            return row[0], row[1]

    def downsample_measurements_before(self, day: date, tz: ZoneInfo) -> int:
        start = (
            datetime.combine(day, datetime_time.min, tzinfo=tz)
            .astimezone(timezone.utc)
            .isoformat()
        )
        with self._connect() as connection:
            connection.execute(
                "CREATE TEMP TABLE retention_keep (bucket TEXT PRIMARY KEY, id INTEGER NOT NULL)"
            )
            rows = connection.execute(
                "SELECT id, captured_at FROM measurements WHERE captured_at < ? ORDER BY id",
                (start,),
            )
            while True:
                batch = rows.fetchmany(1000)
                if not batch:
                    break
                for row in batch:
                    captured = datetime.fromisoformat(row["captured_at"])
                    if captured.tzinfo is None:
                        captured = captured.replace(tzinfo=timezone.utc)
                    local = captured.astimezone(tz)
                    minute = local.hour * 60 + local.minute
                    bucket_minute = (
                        minute // RETENTION_BUCKET_MINUTES
                    ) * RETENTION_BUCKET_MINUTES
                    bucket = (
                        f"{local.date().isoformat()}T{bucket_minute // 60:02d}:"
                        f"{bucket_minute % 60:02d}"
                    )
                    connection.execute(
                        """
                        INSERT INTO retention_keep (bucket, id) VALUES (?, ?)
                        ON CONFLICT(bucket) DO UPDATE SET id = excluded.id
                        """,
                        (bucket, row["id"]),
                    )
            cursor = connection.execute(
                """
                DELETE FROM measurements
                WHERE captured_at < ?
                    AND id NOT IN (SELECT id FROM retention_keep)
                """,
                (start,),
            )
            deleted = cursor.rowcount
            connection.execute("DROP TABLE retention_keep")
        with self._connect() as connection:
            checkpoint = connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if checkpoint and checkpoint[0] != 0:
                raise sqlite3.OperationalError("WAL checkpoint busy")
        return deleted

    @staticmethod
    def _measurement(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["firmware_update"] = bool(item["firmware_update"])
        item["raw_json"] = json.loads(item["raw_json"])
        return item

    def raise_alarm(self, source: str, code: int | None, message: str) -> int | None:
        with self._connect() as connection:
            existing = connection.execute(
                """
                SELECT id FROM alarms
                WHERE source = ? AND cleared_at IS NULL AND code IS ? AND message = ?
                """,
                (source, code, message),
            ).fetchone()
            if existing:
                return None
            cursor = connection.execute(
                """
                INSERT INTO alarms (raised_at, source, code, message)
                VALUES (?, ?, ?, ?)
                """,
                (utc_now(), source, code, message),
            )
            return int(cursor.lastrowid)

    def clear_alarm(self, alarm_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM alarms WHERE id = ? AND cleared_at IS NULL",
                (alarm_id,),
            ).fetchone()
            if not row:
                return None
            connection.execute(
                "UPDATE alarms SET cleared_at = ? WHERE id = ?",
                (utc_now(), alarm_id),
            )
            item = dict(row)
            item["cleared_at"] = utc_now()
            return item

    def clear_active_alarms(self, source: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM alarms WHERE source = ? AND cleared_at IS NULL",
                (source,),
            ).fetchall()
            cleared_at = utc_now()
            connection.execute(
                "UPDATE alarms SET cleared_at = ? WHERE source = ? AND cleared_at IS NULL",
                (cleared_at, source),
            )
            result = []
            for row in rows:
                item = dict(row)
                item["cleared_at"] = cleared_at
                result.append(item)
            return result

    def list_alarms(self, active_only: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        query = "SELECT * FROM alarms"
        if active_only:
            query += " WHERE cleared_at IS NULL"
        query += " ORDER BY id DESC LIMIT ?"
        with self._connect() as connection:
            rows = connection.execute(query, (self._limit(limit),)).fetchall()
            return [dict(row) for row in rows]

    def create_command(self, kind: str, payload: dict[str, Any]) -> int:
        now = utc_now()
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO commands (created_at, updated_at, kind, payload, status)
                VALUES (?, ?, ?, ?, 'pending')
                """,
                (now, now, kind, json.dumps(payload, separators=(",", ":"))),
            )
            return int(cursor.lastrowid)

    def create_thermostat_command(self, enabled: bool, source: str = "api") -> int:
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        if source not in {"api", "automation"}:
            raise ValueError("invalid thermostat command source")
        now = utc_now()
        with self._connect() as connection:
            pending = connection.execute(
                """
                SELECT id, payload, status FROM commands
                WHERE kind = 'thermostat' AND status IN ('pending', 'sending')
                ORDER BY id
                """
            ).fetchall()
            pending_states = [
                (row, json.loads(row["payload"]).get("enabled")) for row in pending
            ]
            if enabled:
                if pending:
                    raise ValueError("thermostat command already pending")
                current = connection.execute(
                    "SELECT enabled FROM thermostat_state WHERE id = 1"
                ).fetchone()
                if source == "api" and current["enabled"]:
                    raise ValueError("thermostat already enabled")
                if source == "automation" and not current["enabled"]:
                    raise ValueError("thermostat not enabled")
                if source == "api":
                    connection.execute(
                        "UPDATE thermostat_state SET enabled = 1, start_blocked = 0, updated_at = ? WHERE id = 1",
                        (now,),
                    )
            else:
                if any(state is False for _, state in pending_states):
                    raise ValueError("thermostat command already pending")
                connection.execute(
                    "UPDATE thermostat_state SET enabled = 0, start_blocked = 0, updated_at = ? WHERE id = 1",
                    (now,),
                )
                for row, state in pending_states:
                    if state is True and row["status"] == "pending":
                        connection.execute(
                            "UPDATE commands SET status = 'rejected', response = 'superseded_by_off', updated_at = ? WHERE id = ?",
                            (now, row["id"]),
                        )
            cursor = connection.execute(
                """
                INSERT INTO commands (created_at, updated_at, kind, payload, status)
                VALUES (?, ?, 'thermostat', ?, 'pending')
                """,
                (
                    now,
                    now,
                    json.dumps(
                        {"enabled": enabled, "source": source},
                        separators=(",", ":"),
                    ),
                ),
            )
            return int(cursor.lastrowid)

    def pending_commands(self) -> list[dict[str, Any]]:
        return self.list_commands(pending_only=True, limit=100)

    def list_commands(self, limit: int = 100, pending_only: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM commands"
        if pending_only:
            query += " WHERE status = 'pending'"
        query += " ORDER BY id LIMIT ?" if pending_only else " ORDER BY id DESC LIMIT ?"
        with self._connect() as connection:
            rows = connection.execute(query, (self._limit(limit),)).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["payload"] = json.loads(item["payload"])
                result.append(item)
            return result

    def latest_thermostat_command(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM commands WHERE kind = 'thermostat' ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            item = dict(row)
            item["payload"] = json.loads(item["payload"])
            return item

    def thermostat_state(self) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT enabled, start_blocked, updated_at FROM thermostat_state WHERE id = 1"
            ).fetchone()
            if not row:
                return {
                    "enabled": False,
                    "start_blocked": False,
                    "updated_at": None,
                }
            return {
                "enabled": bool(row["enabled"]),
                "start_blocked": bool(row["start_blocked"]),
                "updated_at": row["updated_at"],
            }

    def set_thermostat_start_blocked(self, blocked: bool) -> None:
        if type(blocked) is not bool:
            raise ValueError("blocked must be a boolean")
        with self._connect() as connection:
            connection.execute(
                "UPDATE thermostat_state SET start_blocked = ?, updated_at = ? WHERE id = 1",
                (int(blocked), utc_now()),
            )

    def set_thermostat_enabled(self, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        with self._connect() as connection:
            connection.execute(
                "UPDATE thermostat_state SET enabled = ?, updated_at = ? WHERE id = 1",
                (int(enabled), utc_now()),
            )

    def update_config_payload(self, category: int, payload: dict[str, Any]) -> None:
        if type(category) is not int or category <= 0 or not isinstance(payload, dict):
            raise ValueError("invalid stove config payload")
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO stove_config (category, payload, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(category) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (
                    category,
                    json.dumps(payload, separators=(",", ":")),
                    utc_now(),
                ),
            )

    def config_payload(self, category: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload, updated_at FROM stove_config WHERE category = ?",
                (category,),
            ).fetchone()
            if not row:
                return None
            return {
                "payload": json.loads(row["payload"]),
                "updated_at": row["updated_at"],
            }

    def update_command(self, command_id: int, status: str, response: Any) -> None:
        if not isinstance(response, str):
            response = json.dumps(response, separators=(",", ":"))
        with self._connect() as connection:
            connection.execute(
                "UPDATE commands SET status = ?, response = ?, updated_at = ? WHERE id = ?",
                (status, response, utc_now(), command_id),
            )

    def apply_thermostat_arm(self, command_id: int, response: dict[str, Any]) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT kind, payload, status FROM commands WHERE id = ?",
                (command_id,),
            ).fetchone()
            if (
                row is None
                or row["kind"] != "thermostat"
                or row["status"] != "pending"
            ):
                return False
            payload = json.loads(row["payload"])
            if payload.get("enabled") is not True or payload.get("source") != "api":
                return False
            cursor = connection.execute(
                """
                UPDATE commands SET status = 'applied', response = ?, updated_at = ?
                WHERE id = ? AND status = 'pending'
                  AND EXISTS (
                      SELECT 1 FROM thermostat_state WHERE id = 1 AND enabled = 1
                  )
                """,
                (
                    json.dumps(response, separators=(",", ":")),
                    utc_now(),
                    command_id,
                ),
            )
            return cursor.rowcount == 1

    def claim_thermostat_command(self, command_id: int, enabled: bool) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT kind, payload, status FROM commands WHERE id = ?",
                (command_id,),
            ).fetchone()
            if (
                row is None
                or row["kind"] != "thermostat"
                or row["status"] != "pending"
                or json.loads(row["payload"]).get("enabled") is not enabled
            ):
                return False
            if enabled:
                state = connection.execute(
                    "SELECT enabled FROM thermostat_state WHERE id = 1"
                ).fetchone()
                if not state["enabled"]:
                    connection.execute(
                        "UPDATE commands SET status = 'rejected', response = 'superseded_by_off', updated_at = ? WHERE id = ?",
                        (utc_now(), command_id),
                    )
                    return False
            cursor = connection.execute(
                """
                UPDATE commands SET status = 'sending', response = 'write_started', updated_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (utc_now(), command_id),
            )
            return cursor.rowcount == 1

    def recover_interrupted_commands(self) -> list[int]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id FROM commands WHERE status = 'sending'"
            ).fetchall()
            now = utc_now()
            connection.execute(
                """
                UPDATE thermostat_state SET enabled = 0, start_blocked = 0, updated_at = ?
                WHERE EXISTS (
                    SELECT 1 FROM commands
                    WHERE kind = 'thermostat' AND status = 'sending'
                )
                """,
                (now,),
            )
            connection.execute(
                """
                UPDATE commands
                SET status = 'unknown', response = 'interrupted_after_write_started', updated_at = ?
                WHERE status = 'sending'
                """,
                (now,),
            )
            return [int(row["id"]) for row in rows]

    def create_schedule(
        self,
        name: str,
        weekdays: list[int],
        start_minute: int,
        end_minute: int,
        temperature: int,
        priority: int,
    ) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO schedules (
                    name, weekdays, start_minute, end_minute,
                    temperature, priority, enabled, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    name,
                    json.dumps(weekdays),
                    start_minute,
                    end_minute,
                    temperature,
                    priority,
                    utc_now(),
                ),
            )
            return int(cursor.lastrowid)

    def list_schedules(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM schedules"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY priority DESC, id"
        with self._connect() as connection:
            rows = connection.execute(query).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["weekdays"] = json.loads(item["weekdays"])
                item["enabled"] = bool(item["enabled"])
                result.append(item)
            return result

    def delete_schedule(self, schedule_id: int) -> bool:
        with self._connect() as connection:
            cursor = connection.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
            return cursor.rowcount > 0

    def scheduler_state(self) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM scheduler_state WHERE id = 1").fetchone()
            return dict(row) if row else {"schedule_id": None, "target": None}

    def set_scheduler_state(self, schedule_id: int | None, target: int | None) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO scheduler_state (id, schedule_id, target, updated_at)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    schedule_id = excluded.schedule_id,
                    target = excluded.target,
                    updated_at = excluded.updated_at
                """,
                (schedule_id, target, utc_now()),
            )

    @staticmethod
    def _limit(limit: int) -> int:
        return max(1, min(limit, 1000))
