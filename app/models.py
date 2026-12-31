from __future__ import annotations

from dataclasses import dataclass
from typing import Any


STATUS_BY_CODE = {
    0: "off",
    1: "waiting_start",
    2: "ignition",
    4: "flame_present",
    5: "working",
    7: "final_cleaning",
    8: "eco_stop",
}


THERMOSTAT_DELTA_REGISTER = 9
THERMOSTAT_DELTA_MIN = 0.5
THERMOSTAT_DELTA_MAX = 10.0


class PayloadError(ValueError):
    pass


class UnsupportedModelError(PayloadError):
    def __init__(self, model: int) -> None:
        super().__init__(f"unsupported stove model: {model}")
        self.model = model


def validated_thermostat_delta(registers: dict[int, int]) -> float | None:
    value = registers.get(THERMOSTAT_DELTA_REGISTER)
    if (
        type(value) is not int
        or not THERMOSTAT_DELTA_MIN <= value <= THERMOSTAT_DELTA_MAX
    ):
        return None
    return float(value)


@dataclass(frozen=True, slots=True)
class StoveState:
    model: int
    registers: dict[int, int]
    flame: int | None
    alarm_text: str
    chrono: int | None

    @classmethod
    def from_payload(cls, payload: Any) -> "StoveState":
        if not isinstance(payload, dict):
            raise PayloadError("module answer must be an object")
        model = payload.get("model")
        if type(model) is not int:
            raise PayloadError("model must be an integer")
        if model != 8:
            raise UnsupportedModelError(model)
        params = payload.get("params")
        if not isinstance(params, list):
            raise PayloadError("params must be a list")
        registers: dict[int, int] = {}
        for item in params:
            if not isinstance(item, list) or len(item) != 2:
                raise PayloadError("each register must be a pair")
            register, value = item
            if type(register) is not int or type(value) is not int:
                raise PayloadError("register ids and values must be integers")
            registers[register] = value
        if 2 not in registers:
            raise PayloadError("status register 2 is missing")
        flame = payload.get("flame")
        if type(flame) is not int or flame == 255:
            flame = None
        chrono = payload.get("chrono")
        if type(chrono) is not int:
            chrono = None
        return cls(
            model=model,
            registers=registers,
            flame=flame,
            alarm_text=str(payload.get("alr") or "").strip(),
            chrono=chrono,
        )

    @property
    def status_code(self) -> int:
        return self.registers[2]

    @property
    def status(self) -> str:
        return STATUS_BY_CODE.get(self.status_code, "unknown")

    @property
    def ambient_temperature(self) -> float | None:
        value = self.registers.get(6)
        return float(value) if value else None

    @property
    def setpoint(self) -> int | None:
        value = self.registers.get(50)
        if value is None or value == 41:
            return None
        return value

    @property
    def thermostat_delta(self) -> float | None:
        return validated_thermostat_delta(self.registers)

    @property
    def power(self) -> int | None:
        return self.registers.get(51)

    @property
    def alarm_code(self) -> int | None:
        return self.registers.get(3)

    @property
    def has_alarm(self) -> bool:
        return bool(self.alarm_code) or bool(self.alarm_text)

    @property
    def is_on(self) -> bool:
        return self.status_code != 0 and not self.has_alarm

    @property
    def extractor_raw(self) -> int | None:
        return self.registers.get(5)

    def sanitized_payload(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "params": [[key, self.registers[key]] for key in sorted(self.registers)],
            "flame": self.flame,
            "chrono": self.chrono,
            "alr": self.alarm_text,
        }


def sanitized_config_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise PayloadError("module answer must be an object")
    model = payload.get("model")
    if type(model) is not int:
        raise PayloadError("model must be an integer")
    if model != 8:
        raise UnsupportedModelError(model)
    params = payload.get("params")
    if not isinstance(params, list):
        raise PayloadError("params must be a list")
    registers: dict[int, int] = {}
    for item in params:
        if not isinstance(item, list) or len(item) != 2:
            raise PayloadError("each register must be a pair")
        register, value = item
        if type(register) is not int or type(value) is not int:
            raise PayloadError("register ids and values must be integers")
        registers[register] = value
    return {
        "model": model,
        "params": [[key, registers[key]] for key in sorted(registers)],
    }


def measurement_record(state: StoveState, system: dict[str, Any], captured_at: str) -> dict[str, Any]:
    rssi = system.get("rssi")
    firmware_update = system.get("fwUpdate")
    return {
        "captured_at": captured_at,
        "model": state.model,
        "status_code": state.status_code,
        "status": state.status,
        "ambient_temperature": state.ambient_temperature,
        "setpoint": state.setpoint,
        "power": state.power,
        "alarm_code": state.alarm_code,
        "alarm_text": state.alarm_text,
        "chrono": state.chrono,
        "flame": state.flame,
        "extractor_raw": state.extractor_raw,
        "rssi": rssi if type(rssi) is int else None,
        "firmware_update": firmware_update is True,
        "raw_json": state.sanitized_payload(),
    }
