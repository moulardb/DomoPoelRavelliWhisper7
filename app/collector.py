from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timezone
from typing import Any, Callable

from .config import Config, DEFAULT_POLL_INTERVAL, SETPOINT_MAX, SETPOINT_MIN
from .db import Database
from .models import (
    PayloadError,
    StoveState,
    UnsupportedModelError,
    measurement_record,
    sanitized_config_payload,
)
from .notifier import NtfyNotifier
from .ravelli import ModuleError, RavelliClient


class Collector:
    def __init__(
        self,
        config: Config,
        database: Database,
        client: RavelliClient,
        notifier: NtfyNotifier,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config
        self.database = database
        self.client = client
        self.notifier = notifier
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._stop = threading.Event()
        self._recovered = False
        self._retention_done_on: date | None = None

    def poll_once(self) -> dict[str, Any] | None:
        self._recover_interrupted_commands()
        ducting_payload = None
        try:
            info = self.client.get_info()
            model = info.get("model")
            if type(model) is not int:
                raise PayloadError("model must be an integer")
            if model != 8:
                raise UnsupportedModelError(model)
            state = StoveState.from_payload(self.client.get_registers(2))
            if state.model != model:
                raise PayloadError("model changed during poll")
            system = self.client.get_status()
            try:
                ducting_payload = sanitized_config_payload(
                    self.client.get_registers(6)
                )
            except (ModuleError, PayloadError, ValueError) as error:
                logging.warning(
                    "ducting config read failed: %s", type(error).__name__
                )
        except ModuleError as error:
            self._poll_failure("communication", error)
            self._disarm_thermostat_on_poll_failure(
                f"collection_failed:{type(error).__name__}"
            )
            return None
        except (PayloadError, ValueError) as error:
            self._poll_failure("module", error)
            self._disarm_thermostat_on_poll_failure(
                f"collection_failed:{type(error).__name__}"
            )
            return None
        record = measurement_record(
            state,
            system,
            self._now().astimezone(timezone.utc).isoformat(),
        )
        self.database.insert_measurement(record)
        self.database.update_config_payload(2, state.sanitized_payload())
        if ducting_payload is not None:
            self.database.update_config_payload(6, ducting_payload)
        self._poll_recovered()
        self._sync_stove_alarm(state)
        thermostat_handled = self.process_commands()
        if not thermostat_handled:
            self.apply_thermostat()
        if self.config.allow_writes and self.config.scheduler_enabled:
            self.apply_schedule()
        self._downsample_history()
        return record

    def _downsample_history(self) -> None:
        current_day = self._now().astimezone(self.config.timezone).date()
        if self._retention_done_on == current_day:
            return
        try:
            deleted = self.database.downsample_measurements_before(
                current_day, self.config.timezone
            )
        except Exception as error:
            logging.error("history retention failed: %s", type(error).__name__)
            return
        self._retention_done_on = current_day
        if deleted:
            logging.info("history retention removed %d old measurements", deleted)

    def _poll_interval(self) -> float:
        try:
            return float(self.database.get_poll_interval())
        except Exception as error:
            logging.error("poll interval read failed: %s", error)
            return float(DEFAULT_POLL_INTERVAL)

    def run_forever(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self.poll_once()
            except Exception as error:
                logging.error("collector iteration failed: %s", type(error).__name__)
            elapsed = time.monotonic() - started
            self._stop.wait(max(0, self._poll_interval() - elapsed))

    def stop(self) -> None:
        self._stop.set()

    def process_commands(self) -> bool:
        thermostat_handled = False
        for command in self.database.pending_commands():
            if command.get("kind") == "thermostat":
                thermostat_handled = True
            self._execute_command(command)
        return thermostat_handled

    def apply_thermostat(self) -> None:
        state = self.database.thermostat_state()
        if not state["enabled"]:
            return
        if not self.config.allow_writes:
            self._thermostat_failure("writes_disabled")
            return
        try:
            current = StoveState.from_payload(self.client.get_registers(2))
        except Exception as error:
            self._thermostat_failure(f"read_failed:{type(error).__name__}")
            return
        if current.status_code != 0 and state["start_blocked"]:
            self.database.set_thermostat_start_blocked(False)
            state["start_blocked"] = False
        if current.alarm_code is None:
            self._thermostat_failure("alarm_register_unread")
            return
        if current.status == "unknown":
            self._thermostat_failure("stove_status_unknown")
            return
        if current.has_alarm:
            self._thermostat_failure("stove_alarm_active")
            return
        ambient = current.ambient_temperature
        setpoint = current.setpoint
        if ambient is None or setpoint is None:
            self._thermostat_failure("temperature_or_setpoint_unread")
            return
        if not SETPOINT_MIN <= setpoint <= SETPOINT_MAX:
            self._thermostat_failure("setpoint_out_of_bounds")
            return
        delta = current.thermostat_delta
        if delta is None:
            self._thermostat_failure("thermostat_delta_required")
            return
        self._clear_thermostat_alarms()
        threshold = setpoint - delta
        if (
            not ambient < threshold
            or current.status_code != 0
            or state["start_blocked"]
        ):
            return
        try:
            command_id = self.database.create_thermostat_command(
                True, "automation"
            )
        except ValueError:
            return
        command = self.database.latest_thermostat_command()
        if command and command["id"] == command_id:
            self._execute_thermostat_command(command)

    def apply_schedule(self) -> None:
        current = self._now().astimezone(self.config.timezone)
        minute = current.hour * 60 + current.minute
        weekday = current.isoweekday()
        active = [
            schedule
            for schedule in self.database.list_schedules(enabled_only=True)
            if weekday in schedule["weekdays"]
            and schedule["start_minute"] <= minute < schedule["end_minute"]
        ]
        state = self.database.scheduler_state()
        if not active:
            if state["schedule_id"] is not None or state["target"] is not None:
                self.database.set_scheduler_state(None, None)
            return
        schedule = active[0]
        if (
            state["schedule_id"] == schedule["id"]
            and state["target"] == schedule["temperature"]
        ):
            return
        command = {
            "id": self.database.create_command(
                "setpoint",
                {
                    "temperature": schedule["temperature"],
                    "source": "schedule",
                    "schedule_id": schedule["id"],
                },
            ),
            "kind": "setpoint",
            "payload": {
                "temperature": schedule["temperature"],
                "source": "schedule",
                "schedule_id": schedule["id"],
            },
        }
        self.database.set_scheduler_state(schedule["id"], schedule["temperature"])
        self._execute_command(command)

    def _execute_thermostat_command(self, command: dict[str, Any]) -> bool:
        command_id = int(command["id"])
        payload = command.get("payload")
        enabled = payload.get("enabled") if isinstance(payload, dict) else None
        source = payload.get("source") if isinstance(payload, dict) else None
        if type(enabled) is not bool:
            self.database.update_command(command_id, "rejected", "invalid_power_state")
            return False
        if enabled and source not in {"api", "automation"}:
            self.database.set_thermostat_enabled(False)
            self.database.update_command(command_id, "rejected", "invalid_command_source")
            return False
        if enabled and not self.database.thermostat_state()["enabled"]:
            self.database.update_command(command_id, "rejected", "superseded_by_off")
            return False
        if not enabled:
            self.database.set_thermostat_enabled(False)
        if not self.config.allow_writes:
            if enabled:
                self.database.set_thermostat_enabled(False)
            self.database.update_command(command_id, "blocked", "writes_disabled")
            return False
        try:
            current = StoveState.from_payload(self.client.get_registers(2))
        except Exception as error:
            if not enabled:
                return self._send_power_off(command_id, None)
            reason = f"pre_write_read_failed:{type(error).__name__}"
            self.database.update_command(command_id, "failed", reason)
            self._thermostat_failure(reason)
            return False
        if not enabled:
            return self._send_power_off(command_id, current)
        if current.alarm_code is None:
            self.database.update_command(
                command_id, "rejected", "alarm_register_unread"
            )
            self._thermostat_failure("alarm_register_unread")
            return False
        if current.status == "unknown":
            self.database.update_command(
                command_id, "rejected", "stove_status_unknown"
            )
            self._thermostat_failure("stove_status_unknown")
            return False
        if current.has_alarm:
            self.database.update_command(
                command_id, "rejected", "stove_alarm_active"
            )
            self._thermostat_failure("stove_alarm_active")
            return False
        ambient = current.ambient_temperature
        setpoint = current.setpoint
        if ambient is None or setpoint is None:
            self.database.update_command(
                command_id, "rejected", "temperature_or_setpoint_unread"
            )
            self._thermostat_failure("temperature_or_setpoint_unread")
            return False
        if not SETPOINT_MIN <= setpoint <= SETPOINT_MAX:
            self.database.update_command(
                command_id, "rejected", "setpoint_out_of_bounds"
            )
            self._thermostat_failure("setpoint_out_of_bounds")
            return False
        delta = current.thermostat_delta
        if delta is None:
            self.database.update_command(
                command_id, "rejected", "thermostat_delta_required"
            )
            self._thermostat_failure("thermostat_delta_required")
            return False
        threshold = setpoint - delta
        if source == "api":
            armed = self.database.apply_thermostat_arm(
                command_id,
                {
                    "armed": True,
                    "started": False,
                    "reason": "automation_armed",
                    "threshold": threshold,
                },
            )
            if not armed:
                return False
            self._clear_thermostat_alarms()
            logging.info(
                "thermostat command %d armed automation without a power write",
                command_id,
            )
            return True
        should_start = ambient < threshold and current.status_code == 0
        if not should_start:
            reason = (
                "stove_already_active"
                if ambient < threshold
                else "above_threshold"
            )
            self.database.update_command(
                command_id,
                "applied",
                {"started": False, "reason": reason, "threshold": threshold},
            )
            self._clear_thermostat_alarms()
            return True
        if not self.database.claim_thermostat_command(command_id, True):
            return False
        try:
            self.client.set_power(True)
        except Exception as error:
            reason = f"write_result_unknown:{type(error).__name__}"
            self.database.update_command(command_id, "unknown", reason)
            self._thermostat_failure(reason)
            return False
        if self.database.thermostat_state()["enabled"]:
            self.database.set_thermostat_start_blocked(True)
        self.database.update_command(
            command_id,
            "applied",
            {"started": True, "threshold": threshold},
        )
        self._clear_thermostat_alarms()
        logging.info("thermostat command %d started the stove", command_id)
        return True

    def _send_power_off(
        self, command_id: int, current: StoveState | None
    ) -> bool:
        self.database.set_thermostat_enabled(False)
        self.database.set_thermostat_start_blocked(False)
        if not self.database.claim_thermostat_command(command_id, False):
            return False
        try:
            self.client.set_power(False)
        except Exception as error:
            reason = f"write_result_unknown:{type(error).__name__}"
            self.database.update_command(command_id, "unknown", reason)
            self._thermostat_failure(reason)
            return False
        self.database.update_command(
            command_id,
            "applied",
            {"stopped": True, "read_before": current is not None},
        )
        self._clear_thermostat_alarms()
        logging.info("thermostat command %d stopped the stove", command_id)
        return True

    def _disarm_thermostat_on_poll_failure(self, message: str) -> None:
        if self.database.thermostat_state()["enabled"]:
            self._thermostat_failure(message)

    def _thermostat_failure(self, message: str) -> None:
        self.database.set_thermostat_enabled(False)
        alarm_id = self.database.raise_alarm("thermostat", None, message)
        if alarm_id is not None:
            self._notify("Thermostat désactivé", message, "urgent")
        logging.error("thermostat disabled: %s", message)

    def _clear_thermostat_alarms(self) -> None:
        self.database.clear_active_alarms("thermostat")

    def _execute_command(self, command: dict[str, Any]) -> bool:
        command_id = int(command["id"])
        if command.get("kind") == "thermostat":
            return self._execute_thermostat_command(command)
        if command.get("kind") != "setpoint":
            self.database.update_command(command_id, "rejected", "unsupported_command")
            return False
        payload = command.get("payload")
        temperature = payload.get("temperature") if isinstance(payload, dict) else None
        if (
            type(temperature) is not int
            or not SETPOINT_MIN <= temperature <= SETPOINT_MAX
        ):
            self.database.update_command(command_id, "rejected", "invalid_setpoint")
            return False
        if not self.config.allow_writes:
            self.database.update_command(command_id, "blocked", "writes_disabled")
            return False
        try:
            current = StoveState.from_payload(self.client.get_registers(2))
        except Exception as error:
            self.database.update_command(
                command_id,
                "failed",
                f"pre_write_read_failed:{type(error).__name__}",
            )
            self._notify("Commande non envoyée", "Lecture préalable impossible", "high")
            return False
        if current.alarm_code is None:
            self.database.update_command(command_id, "rejected", "alarm_register_unread")
            self._notify("Commande refusée", "Le registre d’alarme est illisible", "urgent")
            return False
        if current.status == "unknown":
            self.database.update_command(command_id, "rejected", "stove_status_unknown")
            self._notify("Commande refusée", "L’état du poêle est inconnu", "urgent")
            return False
        if current.has_alarm:
            self.database.update_command(command_id, "rejected", "stove_alarm_active")
            self._notify("Commande refusée", "Une alarme du poêle est active", "urgent")
            return False
        self.database.update_command(command_id, "sending", "write_started")
        try:
            self.client.set_register(50, temperature)
        except Exception as error:
            self.database.update_command(
                command_id,
                "unknown",
                f"write_result_unknown:{type(error).__name__}",
            )
            self._notify(
                "Commande à vérifier",
                "Le module n’a pas confirmé la consigne ; aucune répétition automatique",
                "urgent",
            )
            return False
        self.database.update_command(
            command_id,
            "applied",
            {"register": 50, "value": temperature},
        )
        logging.info("setpoint command %d applied", command_id)
        return True

    def _recover_interrupted_commands(self) -> None:
        if self._recovered:
            return
        self._recovered = True
        for command_id in self.database.recover_interrupted_commands():
            self._notify(
                "Commande interrompue",
                f"Commande {command_id} à vérifier sur le poêle",
                "urgent",
            )

    def _poll_failure(self, source: str, error: Exception) -> None:
        message = type(error).__name__
        logging.warning("poll failed: %s", message)
        alarm_id = self.database.raise_alarm(source, None, message)
        if alarm_id is not None:
            self._notify("Collecte en échec", message, "urgent")

    def _poll_recovered(self) -> None:
        for source in ("communication", "module"):
            for alarm in self.database.clear_active_alarms(source):
                self._notify("Collecte rétablie", alarm["message"], "low", "white_check_mark")

    def _sync_stove_alarm(self, state: StoveState) -> None:
        active = [
            alarm
            for alarm in self.database.list_alarms(active_only=True, limit=1000)
            if alarm["source"] == "stove"
        ]
        if state.has_alarm:
            message = state.alarm_text or f"Code {state.alarm_code or 'inconnu'}"
            for alarm in active:
                if alarm["code"] != state.alarm_code or alarm["message"] != message:
                    self.database.clear_alarm(int(alarm["id"]))
            alarm_id = self.database.raise_alarm("stove", state.alarm_code, message)
            if alarm_id is not None:
                self._notify("Alarme du poêle", message, "urgent", "warning,skull")
            return
        for alarm in self.database.clear_active_alarms("stove"):
            self._notify("Alarme terminée", alarm["message"], "low", "white_check_mark")

    def _notify(self, title: str, message: str, priority: str, tags: str = "warning") -> None:
        try:
            self.notifier.notify(title, message, priority, tags)
        except Exception as error:
            logging.error("notification failed: %s", type(error).__name__)
