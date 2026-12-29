from __future__ import annotations

import json
import sqlite3
import time
from datetime import date, datetime, time as datetime_time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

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
                """
            )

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

    def update_command(self, command_id: int, status: str, response: Any) -> None:
        if not isinstance(response, str):
            response = json.dumps(response, separators=(",", ":"))
        with self._connect() as connection:
            connection.execute(
                "UPDATE commands SET status = ?, response = ?, updated_at = ? WHERE id = ?",
                (status, response, utc_now(), command_id),
            )

    def recover_interrupted_commands(self) -> list[int]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id FROM commands WHERE status = 'sending'"
            ).fetchall()
            connection.execute(
                """
                UPDATE commands
                SET status = 'unknown', response = 'interrupted_after_write_started', updated_at = ?
                WHERE status = 'sending'
                """,
                (utc_now(),),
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
